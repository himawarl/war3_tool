from __future__ import annotations

import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICON_DIR = ROOT / "src" / "war3_tool" / "resources" / "icons"
ICO_PATH = ICON_DIR / "app.ico"

Color = tuple[int, int, int, int]


def in_ellipse(x: float, y: float, cx: float, cy: float, rx: float, ry: float) -> bool:
    return ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1


def in_rounded_rect(x: float, y: float, size: int, radius: float) -> bool:
    if radius <= x <= size - radius or radius <= y <= size - radius:
        return True

    corner_x = radius if x < radius else size - radius
    corner_y = radius if y < radius else size - radius
    return (x - corner_x) ** 2 + (y - corner_y) ** 2 <= radius**2


def draw_pixel(x: float, y: float, size: int) -> Color:
    scale = size / 256
    px = x / scale
    py = y / scale

    if not in_rounded_rect(px, py, 256, 56):
        return (0, 0, 0, 0)

    color: Color = (15, 23, 42, 255)

    if in_ellipse(px, py, 128, 130, 78, 91):
        color = (210, 72, 25, 255)
    if in_ellipse(px, py, 128, 152, 58, 50):
        color = (255, 247, 237, 255)
    if in_ellipse(px, py, 55, 76, 36, 38) or in_ellipse(px, py, 201, 76, 36, 38):
        color = (124, 45, 18, 255)
    if in_ellipse(px, py, 56, 79, 20, 22) or in_ellipse(px, py, 200, 79, 20, 22):
        color = (254, 215, 170, 255)
    if in_ellipse(px, py, 96, 124, 28, 22) or in_ellipse(px, py, 160, 124, 28, 22):
        color = (17, 24, 39, 255)
    if in_ellipse(px, py, 96, 124, 9, 9) or in_ellipse(px, py, 160, 124, 9, 9):
        color = (248, 250, 252, 255)
    if in_ellipse(px, py, 99, 127, 4, 4) or in_ellipse(px, py, 157, 127, 4, 4):
        color = (17, 24, 39, 255)
    if in_ellipse(px, py, 128, 153, 11, 7):
        color = (17, 24, 39, 255)
    if 206 <= py <= 216 and in_ellipse(px, py, 128, 205, 70, 18):
        color = (96, 165, 250, 255)

    return color


def render(size: int) -> bytes:
    pixels: list[Color] = []
    sample_count = 3
    for y in range(size):
        for x in range(size):
            samples: list[Color] = []
            for sy in range(sample_count):
                for sx in range(sample_count):
                    samples.append(
                        draw_pixel(
                            x + (sx + 0.5) / sample_count,
                            y + (sy + 0.5) / sample_count,
                            size,
                        )
                    )
            alpha = sum(sample[3] for sample in samples) // len(samples)
            if alpha == 0:
                pixels.append((0, 0, 0, 0))
                continue

            red = sum(sample[0] for sample in samples) // len(samples)
            green = sum(sample[1] for sample in samples) // len(samples)
            blue = sum(sample[2] for sample in samples) // len(samples)
            pixels.append((red, green, blue, alpha))

    return build_dib(size, pixels)


def build_dib(size: int, pixels: list[Color]) -> bytes:
    header = struct.pack(
        "<IIIHHIIIIII",
        40,
        size,
        size * 2,
        1,
        32,
        0,
        size * size * 4,
        0,
        0,
        0,
        0,
    )
    xor = bytearray()
    for y in range(size - 1, -1, -1):
        for x in range(size):
            red, green, blue, alpha = pixels[y * size + x]
            xor.extend((blue, green, red, alpha))

    mask_stride = ((size + 31) // 32) * 4
    mask = bytes(mask_stride * size)
    return header + bytes(xor) + mask


def build_ico(sizes: list[int]) -> bytes:
    images = [render(size) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    directory = bytearray()
    offset = 6 + 16 * len(sizes)

    for size, image in zip(sizes, images, strict=True):
        width = 0 if size == 256 else size
        directory.extend(
            struct.pack("<BBBBHHII", width, width, 0, 0, 1, 32, len(image), offset)
        )
        offset += len(image)

    return header + bytes(directory) + b"".join(images)


def main() -> int:
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    ICO_PATH.write_bytes(build_ico([16, 24, 32, 48, 64, 128, 256]))
    print(f"created: {ICO_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
