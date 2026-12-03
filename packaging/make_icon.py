"""Generate macOS (.icns) and Windows (.ico) application icons."""

from __future__ import annotations

import argparse
import platform
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw


def draw_icon(size: int = 1024) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded squircle background
    pad = int(size * 0.08)
    radius = int(size * 0.21)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(15, 23, 42, 255),
        outline=(59, 130, 246, 220),
        width=int(size * 0.018),
    )

    pad2 = int(size * 0.12)
    draw.rounded_rectangle(
        [pad2, pad2, size - pad2, size - pad2],
        radius=int(radius * 0.85),
        fill=(22, 34, 58, 255),
    )

    # Isometric 3D cube vertices
    cx, cy = size * 0.5, size * 0.52
    r = size * 0.27
    dx = r * 0.866
    dy = r * 0.5

    top = (cx, cy - r)
    tr = (cx + dx, cy - dy)
    br = (cx + dx, cy + dy)
    bot = (cx, cy + r)
    bl = (cx - dx, cy + dy)
    tl = (cx - dx, cy - dy)
    mid = (cx, cy)

    draw.polygon([top, tr, mid, tl], fill=(96, 165, 250, 255))
    draw.polygon([tl, mid, bot, bl], fill=(37, 99, 235, 255))
    draw.polygon([tr, br, bot, mid], fill=(30, 64, 175, 255))

    lw = int(size * 0.014)
    for a, b in [(top, tr), (tr, br), (br, bot), (bot, bl), (bl, tl), (tl, top), (tl, mid), (tr, mid), (mid, bot)]:
        draw.line([a, b], fill=(226, 232, 240, 240), width=lw)

    # Red feature bounding-box brackets
    bx0, by0 = int(cx + dx * 0.15), int(cy - r * 1.08)
    bx1, by1 = int(cx + dx * 1.18), int(cy - dy * 0.1)
    blw = int(size * 0.022)
    c_len = int(size * 0.085)
    red = (239, 68, 68, 255)
    draw.line([(bx0, by0 + c_len), (bx0, by0), (bx0 + c_len, by0)], fill=red, width=blw)
    draw.line([(bx1 - c_len, by0), (bx1, by0), (bx1, by0 + c_len)], fill=red, width=blw)
    draw.line([(bx0, by1 - c_len), (bx0, by1), (bx0 + c_len, by1)], fill=red, width=blw)
    draw.line([(bx1 - c_len, by1), (bx1, by1), (bx1, by1 - c_len)], fill=red, width=blw)

    pr = int(size * 0.036)
    px, py = int(tr[0]), int(tr[1])
    draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=red, outline=(255, 255, 255, 255), width=int(size * 0.01))

    return img


def build_icns(out_icns: Path) -> Path:
    iconset = out_icns.parent / "AppIcon.iconset"
    iconset.mkdir(parents=True, exist_ok=True)
    base = draw_icon(1024)

    for s in (16, 32, 128, 256, 512):
        base.resize((s, s), Image.Resampling.LANCZOS).save(iconset / f"icon_{s}x{s}.png")
        s2 = s * 2
        base.resize((s2, s2), Image.Resampling.LANCZOS).save(iconset / f"icon_{s}x{s}@2x.png")

    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out_icns)], check=True)
    return out_icns


def build_ico(out_ico: Path) -> Path:
    base = draw_icon(1024)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(out_ico, format="ICO", sizes=sizes)
    return out_ico


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--format", choices=["auto", "icns", "ico", "both"], default="auto")
    args = parser.parse_args()

    pkg_dir = Path(__file__).resolve().parent
    fmt = args.format
    if fmt == "auto":
        fmt = "icns" if platform.system() == "Darwin" else "ico"

    if fmt in ("icns", "both"):
        print("Generated macOS icon:", build_icns(pkg_dir / "AppIcon.icns"))
    if fmt in ("ico", "both"):
        print("Generated Windows icon:", build_ico(pkg_dir / "AppIcon.ico"))
