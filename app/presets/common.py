from functools import wraps

from escpos.printer import Dummy
from PIL import Image, ImageOps

PAPER_DOTS = 576   # 80 mm paper at 203 dpi
WIDTH_A = 48       # Font A characters per line
WIDTH_B = 64       # Font B characters per line
IMAGE_BAND = 256   # image rows per command. The MHT-P80E garbles large single
                   # image commands; 128-row bands print cleanly (tested 2027-01-01).

# Byte pairs the printer acts on instantly, even in the middle of image data
# (Epson "Notes of Real-time Commands"): status request, error recovery,
# pulse / power-off / clear buffer. Photos can contain them by chance.
_REALTIME = (b"\x10\x04", b"\x10\x05", b"\x10\x14")


def _prepare(img_source, center):
    """Flatten to 1-bit on white, centered on the paper if asked.

    Done here (not in python-escpos) because its own center + split
    combination leaves a black strip on the right and drops the centering.
    """
    img = img_source if isinstance(img_source, Image.Image) else Image.open(img_source)
    if img.mode != "1":
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, "white")
        flat.paste(rgba, mask=rgba.getchannel("A"))
        img = flat.convert("L").convert("1")           # dither once, whole image
    if center and img.width < PAPER_DOTS:
        canvas = Image.new("1", (PAPER_DOTS, img.height), 1)   # 1 = white paper
        canvas.paste(img, ((PAPER_DOTS - img.width) // 2, 0))
        img = canvas
    return img


def _defuse(img):
    """Remove the single dot that would make a real-time command appear in
    the raster data. Usually a few dots per photo; invisible on paper."""
    ink = ImageOps.invert(img.convert("L")).convert("1", dither=Image.Dither.NONE)
    data = bytearray(ink.tobytes())                    # exactly what gets sent
    changed = False
    for seq in _REALTIME:
        i = data.find(seq)
        while i != -1:
            data[i] = 0x00
            changed = True
            i = data.find(seq, i + 1)
    if not changed:
        return img
    ink = Image.frombytes("1", img.size, bytes(data))
    return ImageOps.invert(ink.convert("L")).convert("1", dither=Image.Dither.NONE)


def new_job():
    """A Dummy printer that knows the paper width and sends images safely."""
    p = Dummy()
    try:
        media = p.profile.profile_data.setdefault("media", {})
        width = media.setdefault("width", {})
        width["pixels"] = PAPER_DOTS
        width["mm"] = 72
    except AttributeError:
        pass

    original_image = p.image

    @wraps(original_image)
    def banded_image(img_source, *args, center=False, fragment_height=IMAGE_BAND, **kwargs):
        img = _defuse(_prepare(img_source, center))
        for top in range(0, img.height, fragment_height):
            band = img.crop((0, top, img.width, min(top + fragment_height, img.height)))
            original_image(band, *args, fragment_height=fragment_height, **kwargs)

    p.image = banded_image          # also covers p.qr(), which draws via image()
    return p


def feed_and_cut(p, lines=3):
    p.text("\n" * lines)
    p.cut()
