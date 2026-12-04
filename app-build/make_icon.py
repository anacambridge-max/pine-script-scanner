"""Draw the app icon with Pillow and build AppIcon.icns with macOS iconutil.

usage: python make_icon.py <output_dir>      (writes AppIcon.png + AppIcon.icns)
"""
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # background: rounded square, vertical navy gradient
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / S
        gd.line([(0, y), (S, y)], fill=(int(14 + 12 * t), int(22 + 18 * t), int(48 + 30 * t), 255))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([60, 60, S - 60, S - 60], radius=190, fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    green, red = (38, 208, 124, 255), (240, 82, 82, 255)
    # five candles: (x, wick_top, wick_bottom, body_top, body_bottom, colour)
    candles = [
        (225, 560, 800, 620, 760, red),
        (360, 480, 740, 540, 690, green),
        (495, 400, 690, 450, 640, green),
        (630, 300, 600, 360, 550, green),
        (765, 200, 520, 250, 470, green),
    ]
    for x, wt, wb, bt, bb, col in candles:
        d.line([(x, wt), (x, wb)], fill=col, width=14)
        d.rounded_rectangle([x - 42, bt, x + 42, bb], radius=12, fill=col)
    # accent underline
    d.rounded_rectangle([215, 835, 810, 853], radius=9, fill=(255, 255, 255, 60))
    return img


def build(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    img = draw()
    png = out_dir / "AppIcon.png"
    img.save(png)
    iconset = out_dir / "AppIcon.iconset"
    iconset.mkdir(exist_ok=True)
    for base in (16, 32, 128, 256, 512):
        img.resize((base, base), Image.LANCZOS).save(iconset / f"icon_{base}x{base}.png")
        img.resize((base * 2, base * 2), Image.LANCZOS).save(iconset / f"icon_{base}x{base}@2x.png")
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out_dir / "AppIcon.icns")], check=True)
    print("icon ready:", out_dir / "AppIcon.icns")


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
