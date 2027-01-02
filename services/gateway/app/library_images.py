"""What the library stores for an uploaded picture.

A picture that is no bigger than `MAX_SIDE` and carries no metadata is kept byte for byte.
Anything else is decoded, turned upright from its rotation tag, shrunk to fit if need be, and
saved again in the same type with no metadata, so a phone's GPS position never reaches the people
who open it. The colour profile is the one thing carried over: without it colours come out wrong,
and it says nothing about who took the picture or where. An animated picture that has to be saved
again keeps its first frame only.
"""

from __future__ import annotations

import io
import warnings

from fastapi import HTTPException
from PIL import Image, ImageOps

MAX_SIDE = 1600
MAX_PIXELS = 40_000_000
JPEG_QUALITY = 90

# A second guard behind the explicit check below: Pillow warns above this and raises above twice it.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
warnings.filterwarnings("error", category=Image.DecompressionBombWarning)

# The formats Pillow may report for each sniffed type. MPO is a phone's JPEG with extra frames.
_FORMATS = {"image/jpeg": ("JPEG", "MPO"), "image/png": ("PNG",), "image/webp": ("WEBP",)}
# What `Image.info` may hold for a picture with nothing to remove: how to draw it, nothing else.
_HARMLESS = frozenset(
    [
        "adobe",
        "adobe_transform",
        "background",
        "chromaticity",
        "dpi",
        "duration",
        "gamma",
        "icc_profile",
        "interlace",
        "jfif",
        "jfif_density",
        "jfif_unit",
        "jfif_version",
        "loop",
        "progression",
        "progressive",
        "srgb",
        "timestamp",
        "transparency",
    ]
)


def _refuse(detail: str) -> HTTPException:
    return HTTPException(status_code=422, detail=detail)


def _too_many_pixels() -> HTTPException:
    return _refuse(f"That picture has too many pixels. The limit is {MAX_PIXELS // 10**6} million.")


def _has_metadata(image: Image.Image, data: bytes) -> bool:
    """True if anything besides the picture is in the file. Call after `load()`: a PNG may keep its
    text and EXIF after the pixels."""
    if set(image.info) - _HARMLESS or getattr(image, "private_chunks", None):
        return True
    if image.format == "JPEG":
        # APP segments `info` does not mention (a thumbnail, a maker's own), then anything
        # appended after the end of the picture.
        known = {"APP0": b"JFIF\0", "APP2": b"ICC_PROFILE\0", "APP14": b"Adobe"}
        for marker, content in image.applist:
            if marker not in known or not content.startswith(known[marker]):
                return True
        return not data.endswith(b"\xff\xd9")
    if image.format == "PNG":
        return not data.endswith(b"IEND\xaeB`\x82")
    return len(data) != int.from_bytes(data[4:8], "little") + 8  # WebP: the RIFF length


def _saved_again(image: Image.Image, image_format: str) -> bytes:
    icc = image.info.get("icc_profile")
    image = ImageOps.exif_transpose(image)  # first: the tag is about to be dropped
    if max(image.size) > MAX_SIDE:
        # Palette and see-through-colour pictures must become real channels to be resampled.
        if image.mode == "P":
            image = image.convert("RGBA" if "transparency" in image.info else "RGB")
        elif image.mode in ("RGB", "L") and "transparency" in image.info:
            image = image.convert("RGBA" if image.mode == "RGB" else "LA")
        elif image.mode == "1":
            image = image.convert("L")
        image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    # `save` copies comments and EXIF out of `info`, so only the see-through colour stays in it.
    image.info = {k: v for k, v in image.info.items() if k == "transparency"}
    options: dict = {"icc_profile": icc} if icc else {}
    if image_format == "JPEG":
        options |= {"quality": JPEG_QUALITY, "optimize": True}
    elif image_format == "PNG":
        options |= {"optimize": True}
    else:
        options |= {"quality": JPEG_QUALITY}
    out = io.BytesIO()
    image.save(out, format=image_format, **options)
    return out.getvalue()


def prepare_picture(data: bytes, content_type: str) -> bytes:
    """The bytes to store for a picture already sniffed as `content_type`; 422 if unusable."""
    unusable = "That picture could not be opened. Send a JPEG, PNG or WebP picture."
    try:
        with Image.open(io.BytesIO(data)) as image:  # reads the header only
            if image.format not in _FORMATS[content_type]:
                raise _refuse(unusable)
            width, height = image.size
            if width * height > MAX_PIXELS:
                raise _too_many_pixels()
            image.load()  # a cut-off or damaged file fails here, even one to be kept as it is
            if max(width, height) <= MAX_SIDE and not _has_metadata(image, data):
                return data
            return _saved_again(image, _FORMATS[content_type][0])
    except HTTPException:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise _too_many_pixels() from exc
    except Exception as exc:  # whatever Pillow raises on a bad file is the sender's 422
        raise _refuse(unusable) from exc
