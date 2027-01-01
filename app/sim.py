"""Receipt simulator: turn ESC/POS printer bytes into pictures of the paper.

Covers what python-escpos and the presets produce: fonts A/B, bold,
underline, reverse, double and custom sizes, alignment, line spacing,
character spacing, tabs, upside-down lines, raster / column / graphics
images, native QR codes, feeds, and cuts. Anything it can't draw is
reported as a warning instead of being silently ignored.

    result = simulate(job_bytes)
    result["slips"]      -> list of PIL images (mode "1"), one per cut piece
    result["cut_after"]  -> list of bools: was that slip cut off?
    result["warnings"]   -> list of strings
    result["paper_mm"]   -> paper used, in millimetres
"""
from collections import Counter

from PIL import Image, ImageChops, ImageDraw, ImageFont

PAPER = 576               # printable dots across (72 mm at 203 dpi)
DOTS_PER_MM = 8
DEFAULT_SPACING = 30      # Epson default line feed, in dots
MAX_DOTS = 40_000         # stop after ~5 m of paper
MAX_SLIPS = 30
MAX_IMAGE_W = 2048
MAX_IMAGE_H = 20_000
CELL = {"a": (12, 24), "b": (9, 17)}      # character cell sizes, in dots
FONT_FILES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
]
CODEPAGES = {0: "cp437", 2: "cp850", 3: "cp860", 4: "cp863", 5: "cp865",
             16: "cp1252", 17: "cp866", 18: "cp852", 19: "cp858"}
ESC, GS, FS, DLE = 0x1B, 0x1D, 0x1C, 0x10
WHITE, BLACK = 1, 0       # pixel values in mode "1"


class _Stop(Exception):
    """Stop simulating (too much paper, or the job ended mid-command)."""


_ttf_cache = {}
_table_cache = {}


def _ttf(cell_w, cell_h):
    """Largest monospace font whose glyphs fit the printer's cell."""
    key = (cell_w, cell_h)
    if key in _ttf_cache:
        return _ttf_cache[key]
    font = None
    for path in FONT_FILES:
        try:
            for size in range(cell_h, 5, -1):
                f = ImageFont.truetype(path, size)
                asc, desc = f.getmetrics()
                if f.getlength("M") <= cell_w and asc + desc <= cell_h + 2:
                    font = f
                    break
        except OSError:
            continue
        if font:
            break
    if font is None:
        font = ImageFont.load_default()
    _ttf_cache[key] = font
    return font


def _table(codepage):
    codec = CODEPAGES.get(codepage, "cp437")
    if codec not in _table_cache:
        _table_cache[codec] = bytes(range(256)).decode(codec, errors="replace")
    return _table_cache[codec]


def _invert(img):
    return img.convert("L").point(lambda v: 255 if v < 128 else 0, "1")


def _raster(data, width_bytes, height):
    """Raster bytes (MSB first, 1 = black) -> mode "1" image."""
    return Image.frombytes("1", (width_bytes * 8, height), bytes(data), "raw", "1;I")


class _State:
    def __init__(self):
        self.font = "a"
        self.wm = self.hm = 1          # width / height multipliers
        self.bold = 0
        self.ul = 0                    # underline thickness: 0, 1, 2
        self.rev = 0                   # white on black
        self.upside = 0
        self.align = 0                 # 0 left, 1 center, 2 right
        self.spacing = DEFAULT_SPACING
        self.cs = 0                    # extra dots right of each character
        self.codepage = 0
        self.margin = 0
        self.area = PAPER
        self.tabs = None               # None = every 8 columns


class Simulator:
    def __init__(self):
        self.st = _State()
        self.buf = []                  # [(img or None, width, height)]
        self.buf_w = 0
        self.line_state = None
        self.rows = []                 # [(img or None, x, advance)]
        self.slip_h = 0
        self.ink = False
        self.total = 0
        self.slips, self.cut_after = [], []
        self.warn = Counter()
        self.glyphs, self.cells = {}, {}
        self.bc_h, self.bc_w, self.bc_hri = 162, 3, 0
        self.qr = {"size": 3, "ec": 48, "data": b""}
        self.stored_gfx = None

    # ---------- output ----------
    def _put(self, img, x, advance):
        if advance <= 0 and img is None:
            return
        self.rows.append((img, x, advance))
        self.slip_h += advance
        self.total += advance
        if self.total > MAX_DOTS:
            self.warn[f"Preview stopped after {MAX_DOTS // DOTS_PER_MM // 10} cm of paper."] += 1
            raise _Stop

    def _x(self, align, width, margin, area, upside=False):
        if upside:
            align = {0: 2, 2: 0}.get(align, align)
        if align == 1:
            x = margin + (area - width) // 2
        elif align == 2:
            x = margin + area - width
        else:
            x = margin
        return max(0, x)

    def _area(self):
        return max(1, min(self.st.area, PAPER - self.st.margin))

    def _add(self, img, w, h, ink):
        """Add a character / gap / column image to the current line."""
        if self.buf and self.buf_w + w > self._area():
            self._flush(self.st.spacing)          # automatic wrap
        if not self.buf:
            st = self.st
            self.line_state = (st.align, st.upside, st.margin, self._area())
        self.buf.append((img, w, h))
        self.buf_w += w
        if ink:
            self.ink = True

    def _flush(self, advance):
        """Print the line buffer, then feed `advance` dots (at least the line height)."""
        if not self.buf:
            self._put(None, 0, advance)
            return
        h = max([it[2] for it in self.buf] + [1])
        w = max(1, self.buf_w)
        line = Image.new("1", (w, h), WHITE)
        x = 0
        for img, iw, ih in self.buf:
            if img is not None:
                line.paste(img, (x, h - ih))
            x += iw
        align, upside, margin, area = self.line_state
        if upside:
            line = line.rotate(180)
        self._put(line, self._x(align, w, margin, area, upside), max(advance, h))
        self.buf, self.buf_w = [], 0

    def _place_image(self, img):
        if self.buf:
            self._flush(self.st.spacing)
        x = self._x(self.st.align, img.width, self.st.margin, self._area())
        self._put(img, x, img.height)
        self.ink = True

    def _finish_slip(self, cut):
        if self.slip_h == 0 and not self.rows:
            return
        if self.ink:
            img = Image.new("1", (PAPER, max(1, self.slip_h)), WHITE)
            y = 0
            for line, x, advance in self.rows:
                if line is not None and x < PAPER:
                    if x + line.width > PAPER:
                        line = line.crop((0, 0, PAPER - x, line.height))
                    img.paste(line, (x, y))
                y += advance
            self.slips.append(img)
            self.cut_after.append(cut)
        elif cut:
            self.warn["Blank paper was fed and cut off."] += 1
        self.rows, self.slip_h, self.ink = [], 0, False
        if len(self.slips) >= MAX_SLIPS:
            self.warn[f"Preview stopped after {MAX_SLIPS} receipts."] += 1
            raise _Stop

    def _cut(self):
        if self.buf:
            self._flush(self.st.spacing)
        self._finish_slip(cut=True)

    # ---------- characters ----------
    def _glyph(self, ch, font):
        key = (ch, font)
        g = self.glyphs.get(key)
        if g is None:
            w, h = CELL[font]
            im = Image.new("L", (w, h), 255)
            if ch.strip():
                f = _ttf(w, h)
                d = ImageDraw.Draw(im)
                try:
                    asc, desc = f.getmetrics()
                    base = (h - (asc + desc)) // 2 + asc
                    d.text(((w - f.getlength(ch)) / 2, base), ch, font=f,
                           fill=0, anchor="ls")
                except Exception:
                    d.text((0, 0), ch, font=f, fill=0)
            g = im.point(lambda v: 0 if v < 128 else 255, "1")
            self.glyphs[key] = g
        return g

    def _cell(self, ch):
        st = self.st
        key = (ch, st.font, st.wm, st.hm, st.bold, st.ul, st.rev, st.cs)
        c = self.cells.get(key)
        if c is not None:
            return c
        g = self._glyph(ch, st.font)
        w, h = g.size
        if st.bold:
            shifted = Image.new("1", (w, h), WHITE)
            shifted.paste(g.crop((0, 0, w - 1, h)), (1, 0))
            g = ImageChops.logical_and(g, shifted)
        if st.cs:
            wide = Image.new("1", (w + st.cs, h), WHITE)
            wide.paste(g, (0, 0))
            g = wide
        if st.wm > 1 or st.hm > 1:
            g = g.resize((g.width * st.wm, g.height * st.hm), Image.NEAREST)
        if st.ul:
            g = g.copy()
            ImageDraw.Draw(g).rectangle(
                (0, g.height - st.ul, g.width - 1, g.height - 1), fill=BLACK)
        if st.rev:
            g = _invert(g)
        self.cells[key] = g
        return g

    def _char(self, ch):
        c = self._cell(ch)
        self._add(c, c.width, c.height, bool(ch.strip()) or self.st.rev or self.st.ul)

    def _cell_width(self):
        return (CELL[self.st.font][0] + self.st.cs) * self.st.wm

    def _gap(self, w):
        if w > 0 and self.buf_w + w <= self._area():
            self._add(None, w, 0, False)

    def _tab(self):
        cw = self._cell_width()
        stops = self.st.tabs or list(range(8, 8 * 33, 8))
        for col in stops:
            if col * cw > self.buf_w:
                self._gap(col * cw - self.buf_w)
                return

    # ---------- parsing ----------
    @staticmethod
    def _need(data, end):
        if end > len(data):
            raise _Stop("short")

    def run(self, data):
        i, n = 0, len(data)
        try:
            while i < n:
                b = data[i]
                if b == 0x0A:
                    self._flush(self.st.spacing)
                    i += 1
                elif b == ESC:
                    i = self._esc(data, i)
                elif b == GS:
                    i = self._gs(data, i)
                elif b == FS:
                    i = self._fs(data, i)
                elif b == DLE:
                    i = self._dle(data, i)
                elif b == 0x09:
                    self._tab()
                    i += 1
                elif b == 0x0C:
                    if self.buf:
                        self._flush(self.st.spacing)
                    i += 1
                elif b < 0x20 or b == 0x7F:
                    i += 1
                else:
                    self._char(_table(self.st.codepage)[b])
                    i += 1
            if self.buf:
                self.warn["The last line has no newline after it, so a real "
                          "printer would hold it instead of printing it."] += 1
                self.buf, self.buf_w = [], 0
            self._finish_slip(cut=False)
        except _Stop as e:
            if e.args and e.args[0] == "short":
                self.warn["The job ends in the middle of a printer command."] += 1
            try:
                self._finish_slip(cut=False)
            except _Stop:
                pass
        return self

    def _esc(self, d, i):
        self._need(d, i + 2)
        c = d[i + 1]
        st = self.st
        one = {0x21, 0x45, 0x47, 0x2D, 0x61, 0x4D, 0x33, 0x7B, 0x64, 0x4A,
               0x65, 0x74, 0x52, 0x56, 0x20, 0x3D, 0x55, 0x72, 0x25, 0x3F,
               0x54}
        if c in one:
            self._need(d, i + 3)
            p = d[i + 2]
            if c == 0x21:                      # ESC ! print mode
                st.font = "b" if p & 1 else "a"
                st.bold = 1 if p & 8 else 0
                st.hm = 2 if p & 16 else 1
                st.wm = 2 if p & 32 else 1
                st.ul = 1 if p & 128 else 0
            elif c in (0x45, 0x47):            # bold / double-strike
                st.bold = p & 1
            elif c == 0x2D:
                st.ul = {1: 1, 2: 2, 49: 1, 50: 2}.get(p, 0)
            elif c == 0x61:
                st.align = {1: 1, 2: 2, 49: 1, 50: 2}.get(p, 0)
            elif c == 0x4D:
                st.font = "b" if p in (1, 2, 49, 50) else "a"
            elif c == 0x33:
                st.spacing = p
            elif c == 0x7B:
                st.upside = p & 1
            elif c == 0x64:                    # print and feed n lines
                if p == 0:
                    self._flush(0)
                else:
                    self._flush(st.spacing)
                    self._put(None, 0, (p - 1) * st.spacing)
            elif c == 0x4A:                    # print and feed n dots
                self._flush(p)
            elif c == 0x65:
                self._flush(0)
                self.warn["Reverse paper feed isn't simulated."] += 1
            elif c == 0x74:
                st.codepage = p
            elif c == 0x56 and p & 1:
                self.warn["90° rotated text isn't simulated."] += 1
            elif c == 0x20:
                st.cs = p
            return i + 3
        if c == 0x40:                          # ESC @ initialize
            self.st = _State()
            self.buf, self.buf_w = [], 0
        elif c == 0x32:
            st.spacing = DEFAULT_SPACING
        elif c == 0x2A:
            return self._column_image(d, i)
        elif c == 0x24:                        # absolute position
            self._need(d, i + 4)
            self._gap(d[i + 2] + d[i + 3] * 256 - self.buf_w)
            return i + 4
        elif c == 0x5C:                        # relative position
            self._need(d, i + 4)
            v = d[i + 2] + d[i + 3] * 256
            self._gap(v if v < 32768 else 0)
            return i + 4
        elif c == 0x44:                        # tab stops, NUL-terminated
            j, stops = i + 2, []
            while j < len(d) and d[j] != 0 and len(stops) < 32:
                stops.append(d[j])
                j += 1
            st.tabs = stops or None
            return j + 1
        elif c == 0x63:
            self._need(d, i + 4)
            return i + 4
        elif c == 0x70:
            self._need(d, i + 5)
            self.warn["Cash drawer pulse (nothing prints)."] += 1
            return i + 5
        elif c in (0x69, 0x6D):
            self._cut()
        elif c == 0x4C:
            self.warn["Page mode isn't simulated; printed as normal lines."] += 1
        elif c == 0x57:
            self._need(d, i + 10)
            return i + 10
        elif c == 0x26:                        # user-defined characters
            self._need(d, i + 5)
            y, c1, c2 = d[i + 2], d[i + 3], d[i + 4]
            j = i + 5
            for _ in range(max(0, c2 - c1 + 1)):
                self._need(d, j + 1)
                j += 1 + y * d[j]
            self.warn["Custom characters aren't simulated."] += 1
            return j
        elif c == 0x53:
            pass
        else:
            self.warn[f"Unknown command ESC 0x{c:02X} was skipped."] += 1
        return i + 2

    def _column_image(self, d, i):
        self._need(d, i + 5)
        m, cols = d[i + 2], d[i + 3] + d[i + 4] * 256
        if m in (32, 33):
            bpc, vdots, vscale = 3, 24, 1
        else:
            bpc, vdots, vscale = 1, 8, 3
        hscale = 2 if m in (0, 32) else 1
        start, end = i + 5, i + 5 + cols * bpc
        self._need(d, end)
        img = Image.new("1", (max(1, cols), vdots), WHITE)
        px = img.load()
        for col in range(cols):
            for k in range(bpc):
                v = d[start + col * bpc + k]
                if v:
                    for bit in range(8):
                        if v & (0x80 >> bit):
                            px[col, k * 8 + bit] = BLACK
        img = img.resize((img.width * hscale, vdots * vscale), Image.NEAREST)
        self._add(img, img.width, img.height, True)
        return end

    def _gs(self, d, i):
        self._need(d, i + 2)
        c = d[i + 1]
        st = self.st
        if c in (0x21, 0x42, 0x68, 0x77, 0x48, 0x66, 0x62, 0x61, 0x49,
                 0x72, 0x54, 0x2F, 0x45):
            self._need(d, i + 3)
            p = d[i + 2]
            if c == 0x21:                      # GS ! character size
                st.wm, st.hm = ((p >> 4) & 7) + 1, (p & 7) + 1
            elif c == 0x42:
                st.rev = p & 1
            elif c == 0x68:
                self.bc_h = max(1, p)
            elif c == 0x77:
                self.bc_w = max(1, min(6, p))
            elif c == 0x48:
                self.bc_hri = p & 3
            elif c == 0x2F:
                self.warn["Downloaded bit images aren't simulated."] += 1
            return i + 3
        if c == 0x56:                          # GS V cut
            self._need(d, i + 3)
            m = d[i + 2]
            if m in (65, 66, 97, 98, 103, 104):
                self._need(d, i + 4)
                if self.buf:
                    self._flush(st.spacing)
                self._put(None, 0, d[i + 3])
                self._cut()
                return i + 4
            self._cut()
            return i + 3
        if c == 0x76:                          # GS v 0 raster image
            self._need(d, i + 8)
            m = d[i + 3]
            wb = d[i + 4] + d[i + 5] * 256
            h = d[i + 6] + d[i + 7] * 256
            end = i + 8 + wb * h
            self._need(d, end)
            if 0 < wb * 8 <= MAX_IMAGE_W and 0 < h <= MAX_IMAGE_H:
                img = _raster(d[i + 8:end], wb, h)
                sx, sy = (2 if m & 1 else 1), (2 if m & 2 else 1)
                if sx > 1 or sy > 1:
                    img = img.resize((img.width * sx, img.height * sy), Image.NEAREST)
                self._place_image(img)
            else:
                self.warn["An image was too large to preview."] += 1
            return end
        if c == 0x28:                          # GS ( fn pL pH ...
            self._need(d, i + 5)
            fn, p = d[i + 2], d[i + 3] + d[i + 4] * 256
            end = i + 5 + p
            self._need(d, end)
            body = d[i + 5:end]
            if fn == 0x4C:
                self._graphics(body)
            elif fn == 0x6B:
                self._symbol(body)
            return end
        if c == 0x38:                          # GS 8 L p1-p4 ...
            self._need(d, i + 7)
            fn = d[i + 2]
            p = int.from_bytes(bytes(d[i + 3:i + 7]), "little")
            end = i + 7 + p
            self._need(d, end)
            if fn == 0x4C:
                self._graphics(d[i + 7:end])
            return end
        if c == 0x6B:                          # GS k barcode
            self._need(d, i + 3)
            m = d[i + 2]
            if m <= 6:
                j = i + 3
                while j < len(d) and d[j] != 0:
                    j += 1
                content, end = d[i + 3:j], j + 1
            else:
                self._need(d, i + 4)
                n = d[i + 3]
                end = i + 4 + n
                self._need(d, end)
                content = d[i + 4:end]
            self._barcode(bytes(content))
            return end
        if c in (0x4C, 0x57, 0x50, 0x24, 0x5C):
            self._need(d, i + 4)
            v = d[i + 2] + d[i + 3] * 256
            if c == 0x4C:
                st.margin = min(v, PAPER - 1)
            elif c == 0x57:
                st.area = v or PAPER
            return i + 4
        if c == 0x2A:
            self._need(d, i + 4)
            self.warn["Downloaded bit images aren't simulated."] += 1
            end = i + 4 + d[i + 2] * d[i + 3] * 8
            self._need(d, end)
            return end
        if c == 0x5E:
            self._need(d, i + 5)
            return i + 5
        if c == 0x3A:
            return i + 2
        self.warn[f"Unknown command GS 0x{c:02X} was skipped."] += 1
        return i + 2

    def _graphics(self, body):
        if len(body) < 2:
            return
        fn = body[1]
        if fn == 112 and len(body) >= 10:      # store raster graphics
            bx, by, color = body[3], body[4], body[5]
            x, y = body[6] + body[7] * 256, body[8] + body[9] * 256
            wb = (x + 7) // 8
            raw = body[10:10 + wb * y]
            if color != 49 or not (0 < x <= MAX_IMAGE_W and 0 < y <= MAX_IMAGE_H) \
                    or len(raw) < wb * y:
                return
            img = _raster(raw, wb, y).crop((0, 0, x, y))
            sx, sy = (2 if bx == 2 else 1), (2 if by == 2 else 1)
            if sx > 1 or sy > 1:
                img = img.resize((x * sx, y * sy), Image.NEAREST)
            self.stored_gfx = img
        elif fn in (2, 50):                    # print stored graphics
            if self.stored_gfx is not None:
                self._place_image(self.stored_gfx)
                self.stored_gfx = None
        elif fn == 69:
            self.warn["Logos stored in the printer aren't simulated."] += 1

    def _symbol(self, body):
        if len(body) < 2:
            return
        cn, fn = body[0], body[1]
        if cn != 49:
            if fn in (81, 0x51):
                self.warn["2D barcodes other than QR aren't simulated."] += 1
            return
        if fn == 67 and len(body) > 2:
            self.qr["size"] = max(1, min(16, body[2]))
        elif fn == 69 and len(body) > 2:
            self.qr["ec"] = body[2]
        elif fn == 80:
            self.qr["data"] = bytes(body[3:])
        elif fn == 81:
            self._place_image(self._qr_image())

    def _qr_image(self):
        try:
            import qrcode
            levels = {48: qrcode.constants.ERROR_CORRECT_L,
                      49: qrcode.constants.ERROR_CORRECT_M,
                      50: qrcode.constants.ERROR_CORRECT_Q,
                      51: qrcode.constants.ERROR_CORRECT_H}
            q = qrcode.QRCode(border=0, box_size=self.qr["size"],
                              error_correction=levels.get(self.qr["ec"],
                                                          qrcode.constants.ERROR_CORRECT_M))
            q.add_data(self.qr["data"])
            q.make(fit=True)
            im = q.make_image()
            im = im.get_image() if hasattr(im, "get_image") else im._img
            return im.convert("L").point(lambda v: 0 if v < 128 else 255, "1")
        except Exception:
            return self._placeholder(160, 160, "QR")

    def _barcode(self, content):
        self.warn["Barcodes are drawn as placeholders and won't scan."] += 1
        mod = self.bc_w
        w = min(self._area(), mod * (11 * max(1, len(content)) + 35))
        img = Image.new("1", (w, self.bc_h), WHITE)
        d = ImageDraw.Draw(img)
        x, seed = 10 * mod, 0
        for b in content or b"0":
            seed = (seed * 31 + b) & 0xFFFF
            for bit in range(11):
                if (seed >> bit) & 1 and x + mod <= w - 10 * mod:
                    d.rectangle((x, 0, x + mod - 1, self.bc_h - 1), fill=BLACK)
                x += mod
        if self.bc_hri & 2:
            text = content.decode("ascii", "replace")
            f = _ttf(*CELL["a"])
            tall = Image.new("1", (w, self.bc_h + 28), WHITE)
            tall.paste(img, (0, 0))
            ImageDraw.Draw(tall).text((w / 2, self.bc_h + 4), text, font=f,
                                      fill=BLACK, anchor="mt")
            img = tall
        self._place_image(img)

    def _placeholder(self, w, h, label):
        img = Image.new("1", (w, h), WHITE)
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, w - 1, h - 1), outline=BLACK, width=3)
        d.text((w / 2, h / 2), label, font=_ttf(*CELL["a"]), fill=BLACK, anchor="mm")
        return img

    def _fs(self, d, i):
        self._need(d, i + 2)
        c = d[i + 1]
        if c in (0x2E, 0x26):
            return i + 2
        if c in (0x43, 0x21, 0x2D, 0x57):
            self._need(d, i + 3)
            return i + 3
        if c in (0x70, 0x53):
            self._need(d, i + 4)
            if c == 0x70:
                self.warn["Logos stored in the printer aren't simulated."] += 1
            return i + 4
        self.warn[f"Unknown command FS 0x{c:02X} was skipped."] += 1
        return i + 2

    def _dle(self, d, i):
        self._need(d, i + 2)
        c = d[i + 1]
        if c in (0x04, 0x05):
            return i + 3
        if c == 0x14:
            return i + 5
        return i + 2


def simulate(data):
    sim = Simulator().run(memoryview(bytes(data)).tobytes())
    paper = sim.total
    return {
        "slips": sim.slips,
        "cut_after": sim.cut_after,
        "warnings": [f"{msg} (×{n})" if n > 1 else msg for msg, n in sim.warn.items()],
        "paper_mm": round(paper / DOTS_PER_MM, 1),
    }
