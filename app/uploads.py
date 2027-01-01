"""Uploaded images, normalized to grayscale PNGs in /data/uploads/.

Images are cleaned up when they're saved (rotation from phone EXIF data,
transparency flattened onto white, shrunk to MAX_EDGE), so every later
preview and print starts from a small, predictable file.

The newest KEEP uploads are kept, plus any image a saved script refers to.
"""
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime

from PIL import Image, ImageOps

from settings import DATA_DIR

try:                                    # iPhone photos (HEIC)
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:                       # optional: JPG/PNG still work
    pass

DIR = os.path.join(DATA_DIR, "uploads")
INDEX = os.path.join(DIR, "index.json")
KEEP = 50
MAX_EDGE = 2000                 # longest side kept, in pixels
MAX_PIXELS = 50_000_000         # refuse anything bigger (decompression bombs)
ID_RE = re.compile(r"^[0-9a-f]{12}$")
_LOCK = threading.Lock()

Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def _index():
    try:
        with open(INDEX) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write_index(data):
    fd, tmp = tempfile.mkstemp(dir=DIR)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(tmp, 0o644)
    os.replace(tmp, INDEX)


def path(uid):
    return os.path.join(DIR, f"{uid}.png")


def exists(uid):
    return bool(uid) and bool(ID_RE.match(uid)) and os.path.exists(path(uid))


def name(uid):
    return _index().get(uid, {}).get("name", "image") if exists(uid) else ""


def load(uid):
    """The stored grayscale image. Raises ValueError if it's gone."""
    if not exists(uid):
        raise ValueError("That image is no longer available. Upload it again.")
    with Image.open(path(uid)) as im:
        return im.convert("L")


def _normalize(stream):
    try:
        img = Image.open(stream)
        try:
            img.draft("RGB", (MAX_EDGE, MAX_EDGE))   # fast JPEG downscale
        except Exception:
            pass
        img = ImageOps.exif_transpose(img)         # phone photos stand upright
        img.load()
    except Image.DecompressionBombError:
        raise ValueError("That image is too large. Try one under 50 megapixels.")
    except Exception:
        raise ValueError("That file isn't an image the app can read. Try JPG, PNG, GIF, WebP, or HEIC.")

    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, "white")
        flat.paste(rgba, mask=rgba.getchannel("A"))
        img = flat
    img = img.convert("L")
    img.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
    return img


def save(file_storage):
    """Store an uploaded file. Returns (id, display name). Raises ValueError."""
    img = _normalize(file_storage.stream)
    display = os.path.basename(file_storage.filename or "image").strip()[:80] or "image"
    return _store(img, display)


# ---------- images from a web address ----------
MAX_DOWNLOAD = 25 * 1024 * 1024
URL_TIMEOUT = 15
_UA = "Mozilla/5.0 (receipt-printer; home use)"
_OG_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)(?::src)?["\'][^>]*>', re.I)
_CONTENT_RE = re.compile(r'content=["\']([^"\']+)["\']', re.I)


def _download(url):
    """GET a URL with size and time limits. Returns (bytes, content_type, final_url)."""
    import requests
    try:
        with requests.get(url, stream=True, timeout=URL_TIMEOUT,
                          headers={"User-Agent": _UA, "Accept": "image/*,text/html;q=0.8,*/*;q=0.5"},
                          allow_redirects=True) as r:
            if r.status_code >= 400:
                raise ValueError(f"That address returned an error ({r.status_code}).")
            declared = r.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > MAX_DOWNLOAD:
                raise ValueError("That image is too big (25 MB max).")
            chunks, total = [], 0
            for chunk in r.iter_content(64 * 1024):
                total += len(chunk)
                if total > MAX_DOWNLOAD:
                    raise ValueError("That image is too big (25 MB max).")
                chunks.append(chunk)
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return b"".join(chunks), ctype, r.url
    except ValueError:
        raise
    except requests.exceptions.Timeout:
        raise ValueError("That address took too long to respond.")
    except requests.exceptions.RequestException:
        raise ValueError("Couldn't download from that address. Check the link and the Pi's internet connection.")


def save_url(url):
    """Download an image from a web address and store it.

    If the address is a web page instead of an image (for example a photo
    page), the page's preview image (og:image) is used.
    Returns (id, display name). Raises ValueError.
    """
    import io
    from urllib.parse import urljoin, urlparse, unquote
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("Enter a web address starting with http:// or https://")
    if len(url) > 2000:
        raise ValueError("That web address is too long.")

    data, ctype, final = _download(url)
    if ctype in ("text/html", "application/xhtml+xml") or data[:200].lstrip()[:1] == b"<" \
            and b"<svg" not in data[:500].lower():
        page = data[:500_000].decode("utf-8", "replace")
        tag = _OG_RE.search(page)
        found = tag and _CONTENT_RE.search(tag.group(0))
        if not found:
            raise ValueError("That address is a web page, not an image. "
                             "Right-click the picture and copy the image address instead.")
        import html as _html
        data, ctype, final = _download(urljoin(final, _html.unescape(found.group(1))))
    if ctype == "image/svg+xml" or b"<svg" in data[:500].lower():
        raise ValueError("SVG images aren't supported. Try a PNG or JPG version.")

    img = _normalize(io.BytesIO(data))
    parsed = urlparse(final)
    leaf = unquote(os.path.basename(parsed.path)).strip()
    display = (leaf or parsed.netloc or "web image")[:80]
    return _store(img, display)


def _store(img, display):
    uid = uuid.uuid4().hex[:12]
    with _LOCK:
        os.makedirs(DIR, exist_ok=True)
        os.chmod(DIR, 0o755)                     # Editor scripts may read these
        fd, tmp = tempfile.mkstemp(dir=DIR, suffix=".png")
        with os.fdopen(fd, "wb") as f:
            img.save(f, "PNG", optimize=True)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path(uid))
        data = _index()
        data[uid] = {"name": display, "size": list(img.size),
                     "time": datetime.now().isoformat(timespec="seconds")}
        _write_index(data)
        _prune(data)
    return uid, display


def _referenced():
    """Upload ids mentioned in saved scripts (e.g. an edited Image preset)."""
    try:
        import scripts_store
        text = " ".join(s.get("code", "") for s in scripts_store.load_all().values())
        return set(re.findall(r"[0-9a-f]{12}", text))
    except Exception:
        return set()


def _prune(data):
    newest = sorted(data, key=lambda k: data[k].get("time", ""), reverse=True)
    keep = set(newest[:KEEP]) | _referenced()
    changed = False
    for uid in list(data):
        if uid not in keep:
            try:
                os.remove(path(uid))
            except FileNotFoundError:
                pass
            del data[uid]
            changed = True
    if changed:
        _write_index(data)
