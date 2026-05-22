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

    color: Color = (255, 247, 237, 255)

    if in_ellipse(px, py, 54, 77, 36, 38) or in_ellipse(px, py, 202, 77, 36, 38):
        color = (124, 45, 18, 255)
    if in_ellipse(px, py, 57, 81, 22, 24) or in_ellipse(px, py, 199, 81, 22, 24):
        color = (254, 215, 170, 255)

    if in_ellipse(px, py, 128, 121, 85, 94):
        color = (226, 82, 16, 255)
    if in_ellipse(px, py, 128, 152, 61, 55):
        color = (255, 247, 237, 255)
    if in_ellipse(px, py, 80, 112, 34, 24) or in_ellipse(px, py, 176, 112, 34, 24):
        color = (255, 247, 237, 255)

    if in_ellipse(px, py, 92, 132, 29, 29) or in_ellipse(px, py, 164, 132, 29, 29):
        color = (17, 24, 39, 255)
    if in_ellipse(px, py, 92, 132, 22, 22) or in_ellipse(px, py, 164, 132, 22, 22):
        color = (248, 250, 252, 255)
    if in_ellipse(px, py, 92, 132, 14, 14) or in_ellipse(px, py, 164, 132, 14, 14):
        color = (245, 158, 11, 255)
    if in_ellipse(px, py, 98, 129, 7, 8) or in_ellipse(px, py, 158, 129, 7, 8):
        color = (17, 24, 39, 255)
    if in_ellipse(px, py, 89, 120, 5, 5) or in_ellipse(px, py, 153, 120, 5, 5):
        color = (255, 255, 255, 255)

    if in_ellipse(px, py, 128, 158, 11, 7):
        color = (17, 24, 39, 255)

    if 205 <= py <= 239 and 88 <= px <= 168:
        color = (41, 37, 36, 255)
    if 204 <= py <= 239 and 113 <= px <= 143:
        color = (248, 250, 252, 255)
    if 210 <= py <= 239 and 119 <= px <= 137:
        color = (220, 38, 38, 255)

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
