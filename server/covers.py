"""Covers: content-addressed image files, /data/covers/<sha256>.jpg.

The name is the SHA-256 of the stored bytes, so a cover never changes
under its name (served immutable) and a box can say which ones it has
by hash. The extension is always .jpg (the contract's); a PNG a box
uploads is kept as it came and served with its own type."""

import hashlib
import io
import os
import re

import srvconfig as cfg

SHA_RE = re.compile(r"^[0-9a-f]{64}$")
REF_RE = re.compile(r"^cover:([0-9a-f]{64})$")
THUMB_PX = 300


def is_sha(s):
    return isinstance(s, str) and bool(SHA_RE.match(s))


def ref_sha(ref):
    """'cover:<sha>' -> sha, else None."""
    m = REF_RE.match(ref) if isinstance(ref, str) else None
    return m.group(1) if m else None


def path(sha):
    return os.path.join(cfg.COVERS, sha + ".jpg")


def have(sha):
    return is_sha(sha) and os.path.isfile(path(sha))


def sniff(data):
    """The image type from the first bytes, or None."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


def read(sha):
    if not is_sha(sha):
        return None
    try:
        with open(path(sha), "rb") as f:
            return f.read()
    except OSError:
        return None


def store(data):
    """Write bytes under their hash (once; atomic). -> sha."""
    sha = hashlib.sha256(data).hexdigest()
    dest = path(sha)
    if not os.path.exists(dest):
        os.makedirs(cfg.COVERS, exist_ok=True)
        tmp = f"{dest}.{os.getpid()}.part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    return sha


def thumbnail(raw, size=THUMB_PX):
    """An image cut down to <= size px as JPEG (Pillow), or the raw bytes
    when Pillow is missing or cannot read them but they still look like a
    JPEG/PNG. None for anything that is not an image."""
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 40_000_000   # a bomb raises, not swaps
        img = Image.open(io.BytesIO(raw))
        img.draft("RGB", (size, size))        # JPEG: decode small
        img = img.convert("RGB")
        img.thumbnail((size, size))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
        return out.getvalue()
    except Exception:
        return raw if sniff(raw) else None
