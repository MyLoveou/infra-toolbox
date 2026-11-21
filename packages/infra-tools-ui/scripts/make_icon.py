"""生成启动器图标（方向 A：接线端子）。

这是 ComfyUI 出图之前的占位实现，用几何图形保证"16 px 仍能认出"的最低要求：
深色圆角底 + 中央竖线（i）+ 顶部橙点 + 两条从左侧汇入的信号线。

产物：
  assets/icon/source.png      1024×1024 原图
  assets/icon/icon.ico        多尺寸
  src-tauri/icons/*.png       打包所需尺寸
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets" / "icon"
TAURI_ICONS = ROOT / "src-tauri" / "icons"

BG = (11, 16, 24, 255)
BORDER = (43, 59, 88, 255)
INK = (232, 238, 252, 255)
WIRE = (96, 165, 250, 255)
SPARK = (251, 146, 60, 255)


def draw(size: int = 1024) -> Image.Image:
    scale = size / 1024
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pen = ImageDraw.Draw(canvas)

    def s(value: float) -> int:
        return round(value * scale)

    pen.rounded_rectangle(
        (s(32), s(32), s(992), s(992)),
        radius=s(220),
        fill=BG,
        outline=BORDER,
        width=s(10),
    )

    wire_width = s(46)
    pen.rounded_rectangle(
        (s(118), s(596), s(238), s(866)),
        radius=s(44),
        fill=(27, 42, 68, 255),
        outline=BORDER,
        width=s(8),
    )

    pen.line(
        [(s(238), s(700)), (s(320), s(700)), (s(462), s(652))],
        fill=WIRE,
        width=wire_width,
        joint="curve",
    )
    pen.line(
        [(s(238), s(790)), (s(320), s(790)), (s(462), s(706))],
        fill=WIRE,
        width=wire_width,
        joint="curve",
    )
    for cx, cy in ((238, 700), (238, 790), (462, 652), (462, 706)):
        pen.ellipse((s(cx - 23), s(cy - 23), s(cx + 23), s(cy + 23)), fill=WIRE)

    pen.rounded_rectangle((s(466), s(300), s(578), s(712)), radius=s(56), fill=INK)
    pen.ellipse((s(466), s(194), s(578), s(306)), fill=SPARK)

    return canvas


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    TAURI_ICONS.mkdir(parents=True, exist_ok=True)

    master = draw(1024)
    master.save(ASSETS / "source.png")

    sizes = [16, 24, 32, 48, 64, 128, 256]
    master.save(ASSETS / "icon.ico", sizes=[(item, item) for item in sizes])

    for name, value in (("32x32.png", 32), ("128x128.png", 128), ("128x128@2x.png", 256), ("icon.png", 512)):
        master.resize((value, value), Image.LANCZOS).save(TAURI_ICONS / name)

    for item in sizes:
        master.resize((item, item), Image.LANCZOS).save(TAURI_ICONS / f"{item}x{item}.png")

    master.save(TAURI_ICONS / "icon.ico", sizes=[(item, item) for item in sizes])
    print(f"wrote {ASSETS / 'source.png'} and {TAURI_ICONS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
