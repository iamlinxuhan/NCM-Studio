#!/usr/bin/env python3
"""从已裁剪的源图重新导出 NCM Studio 应用图标（PNG + ICO）。

    python3 scripts/make_icon.py

源图 ``packaging/ncm-studio-source.png`` 已去掉四周透明留白；这里只负责
高质量缩放到 256 并生成 Windows 多尺寸 ICO。构建时直接使用仓库里提交的
``packaging/ncm-studio.png`` / ``ncm-studio.ico``，不在 CI 现场生成。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "packaging"
SOURCE = OUT_DIR / "ncm-studio-source.png"
SIZE = 256


def build(size: int = SIZE) -> Image.Image:
    image = Image.open(SOURCE).convert("RGBA")
    # 再兜底裁剪一次：源图换新时即使带透明边也能自动去掉。
    alpha = image.getchannel("A").point(lambda value: 255 if value > 24 else 0)
    bbox = alpha.getbbox()
    if bbox:
        left, top, right, bottom = bbox
        side = max(right - left, bottom - top)
        cx, cy = (left + right) // 2, (top + bottom) // 2
        x0, y0 = cx - side // 2, cy - side // 2
        image = image.crop((x0, y0, x0 + side, y0 + side))
    return image.resize((size, size), Image.Resampling.LANCZOS)


def main() -> int:
    if not SOURCE.exists():
        print(f"缺少源图：{SOURCE}")
        return 1
    icon = build()
    png = OUT_DIR / "ncm-studio.png"
    icon.save(png, "PNG")
    print(f"  {png.relative_to(ROOT)}  {png.stat().st_size} 字节")
    ico = OUT_DIR / "ncm-studio.ico"
    icon.save(
        ico,
        "ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"  {ico.relative_to(ROOT)}  {ico.stat().st_size} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
