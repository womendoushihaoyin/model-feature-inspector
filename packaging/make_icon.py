"""Generate a sleek macOS .icns application icon (1024x1024 squircle + 3D cube + highlight box)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from PIL import Image, ImageDraw


def draw_icon(size: int = 1024) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded macOS squircle background
    pad = int(size * 0.08)
    radius = int(size * 0.21)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(15, 23, 42, 255),
        outline=(59, 130, 246, 220),
        width=int(size * 0.018),
    )

    # Subtle inner glow card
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

    # 3 faces of isometric 3D print model
    draw.polygon([top, tr, mid, tl], fill=(96, 165, 250, 255))     # Top face (bright blue)
    draw.polygon([tl, mid, bot, bl], fill=(37, 99, 235, 255))      # Left face (deep blue)
    draw.polygon([tr, br, bot, mid], fill=(30, 64, 175, 255))      # Right face (dark blue)

    # Crisp wireframe edges
    lw = int(size * 0.014)
    for a, b in [(top, tr), (tr, br), (br, bot), (bot, bl), (bl, tl), (tl, top), (tl, mid), (tr, mid), (mid, bot)]:
        draw.line([a, b], fill=(226, 232, 240, 240), width=lw)

    # Glowing red/orange feature bounding-box brackets around top-right corner
    bx0, by0 = int(cx + dx * 0.15), int(cy - r * 1.08)
    bx1, by1 = int(cx + dx * 1.18), int(cy - dy * 0.1)
    blw = int(size * 0.022)
    c_len = int(size * 0.085)
    red = (239, 68, 68, 255)
    # Four L-shaped target corners
    # Top-left
    draw.line([(bx0, by0 + c_len), (bx0, by0), (bx0 + c_len, by0)], fill=red, width=blw)
    # Top-right
    draw.line([(bx1 - c_len, by0), (bx1, by0), (bx1, by0 + c_len)], fill=red, width=blw)
    # Bottom-left
    draw.line([(bx0, by1 - c_len), (bx0, by1), (bx0 + c_len, by1)], fill=red, width=blw)
    # Bottom-right
    draw.line([(bx1 - c_len, by1), (bx1, by1), (bx1, by1 - c_len)], fill=red, width=blw)

    # Feature pin dot
    pr = int(size * 0.036)
    px, py = int(tr[0]), int(tr[1])
    draw.ellipse([px - pr, py - pr, px + pr, py + pr], fill=red, outline=(255, 255, 255, 255), width=int(size * 0.01))

    return img


def build_icns(out_icns: Path) -> Path:
    iconset = out_icns.parent / "AppIcon.iconset"
    iconset.mkdir(parents=True, exist_ok=True)
    base = draw_icon(1024)

    sizes = [16, 32, 128, 256, 512]
    for s in sizes:
        base.resize((s, s), Image.Resampling.LANCZOS).save(iconset / f"icon_{s}x{s}.png")
        s2 = s * 2
        base.resize((s2, s2), Image.Resampling.LANCZOS).save(iconset / f"icon_{s}x{s}@2x.png")

    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out_icns)], check=True)
    return out_icns


if __name__ == "__main__":
    pkg_dir = Path(__file__).resolve().parent
    icns = build_icns(pkg_dir / "AppIcon.icns")
    print("Generated icon:", icns)
