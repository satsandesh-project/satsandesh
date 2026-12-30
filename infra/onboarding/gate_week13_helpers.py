"""Helpers for the Week 13 machine run (gate_week13.mjs). Needs Pillow and qrcode==8.2.

python gate_week13_helpers.py photo <out.jpg> <megabytes> <width> <height>
    A DRAWN test picture (an arrow pointing up on noise), never a person, stored sideways with
    an EXIF rotation tag and a GPS position, about <megabytes> big.
python gate_week13_helpers.py inspect <file.jpg>
    Prints, as JSON: size, format, how many EXIF tags, whether there is a GPS block, and whether
    the arrow is upright (green at the top centre, brown at the bottom).
python gate_week13_helpers.py qr <link> <qr.png>
    MATCH if the PNG is pixel for pixel the QR code of exactly <link>, made the way the gateway
    makes it; DIFFERENT otherwise. So the link is checked without a QR decoder.
"""

from __future__ import annotations

import io
import json
import sys

from PIL import ExifTags, Image, ImageChops, ImageDraw


def _upright(width: int, height: int, noise: float) -> Image.Image:
    base = Image.new("RGB", (width, height), (244, 232, 205))
    if noise:
        grain = Image.effect_noise((width, height), noise).convert("RGB")
        base = Image.blend(base, grain, 0.45)
    draw = ImageDraw.Draw(base)
    cx, w, h = width // 2, width, height
    draw.polygon(
        [
            (cx, int(h * 0.12)),
            (int(w * 0.15), int(h * 0.5)),
            (int(w * 0.36), int(h * 0.5)),
            (int(w * 0.36), int(h * 0.86)),
            (int(w * 0.64), int(h * 0.86)),
            (int(w * 0.64), int(h * 0.5)),
            (int(w * 0.85), int(h * 0.5)),
        ],
        fill=(47, 93, 80),
    )
    # a brown band low down, inside what a centred square crop of a portrait keeps
    draw.rectangle((0, int(h * 0.74), w, int(h * 0.82)), fill=(138, 62, 15))
    return base


def photo(out: str, megabytes: float, width: int, height: int) -> None:
    """`width` x `height` are the UPRIGHT picture's; it is stored turned, with Orientation 6."""
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif[ExifTags.Base.Make] = "GateTestCamera"
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[ExifTags.GPS.GPSLatitudeRef] = "N"
    gps[ExifTags.GPS.GPSLatitude] = (12.0, 58.0, 30.0)
    gps[ExifTags.GPS.GPSLongitudeRef] = "E"
    gps[ExifTags.GPS.GPSLongitude] = (77.0, 35.0, 10.0)
    target = int(megabytes * 1_000_000)
    best = None
    for noise in (20, 30, 45, 60, 80, 100):
        sideways = _upright(width, height, noise).rotate(90, expand=True)
        for quality in (80, 86, 90, 93, 95):
            buf = io.BytesIO()
            sideways.save(buf, format="JPEG", quality=quality, exif=exif)
            size = buf.tell()
            if best is None or abs(size - target) < abs(len(best) - target):
                best = buf.getvalue()
            if size > target:
                break
        if best and abs(len(best) - target) < target * 0.06:
            break
    with open(out, "wb") as f:
        f.write(best)
    print(json.dumps(inspect_bytes(best)))


def _upright_marks(img: Image.Image) -> bool:
    """True when the pixels AS STORED (not rotated) show the arrow above a level brown band."""
    small = img.convert("RGB").resize((48, 48))
    brown, green = [], []
    for y in range(48):
        for x in range(48):
            r, g, _ = small.getpixel((x, y))
            if r - g > 40 and r < 190:
                brown.append((x, y))
            elif g - r > 22:
                green.append((x, y))
    if not brown or not green:
        return False
    spread = lambda pts, i: max(p[i] for p in pts) - min(p[i] for p in pts)  # noqa: E731
    level = spread(brown, 0) > 30 and spread(brown, 1) < 12
    mean_y = lambda pts: sum(p[1] for p in pts) / len(pts)  # noqa: E731
    return level and mean_y(brown) > mean_y(green) + 6


def inspect_bytes(data: bytes) -> dict:
    img = Image.open(io.BytesIO(data))
    exif = img.getexif()
    info = {
        "bytes": len(data),
        "format": img.format,
        "stored_size": list(img.size),
        "exif_tags": len(exif),
        "has_gps": bool(exif.get_ifd(ExifTags.IFD.GPSInfo)),
        "orientation": exif.get(ExifTags.Base.Orientation),
    }
    info["arrow_upright"] = _upright_marks(img)
    return info


def qr(link: str, png: str) -> None:
    import qrcode

    expected = io.BytesIO()
    qrcode.make(link).save(expected, format="PNG")
    a = Image.open(io.BytesIO(expected.getvalue())).convert("L")
    b = Image.open(png).convert("L")
    same = a.size == b.size and ImageChops.difference(a, b).getbbox() is None
    print("MATCH" if same else "DIFFERENT")


def main() -> None:
    command, *args = sys.argv[1:]
    if command == "photo":
        photo(args[0], float(args[1]), int(args[2]), int(args[3]))
    elif command == "inspect":
        with open(args[0], "rb") as f:
            print(json.dumps(inspect_bytes(f.read())))
    elif command == "qr":
        qr(args[0], args[1])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
