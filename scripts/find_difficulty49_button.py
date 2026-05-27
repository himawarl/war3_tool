from __future__ import annotations

import argparse
import ctypes
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import mss
import numpy as np

DEFAULT_TEMPLATE = Path("asserts/scripts/anchors/click_26_f2d805bff2.png")
DEFAULT_DEBUG_OUT = Path(".war3_tool/find_difficulty49_debug.png")


@dataclass(slots=True)
class Match:
    found: bool
    confidence: float
    bbox: tuple[int, int, int, int] | None
    center: tuple[int, int] | None
    scale: float
    method: str


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Use OpenCV to find the Warcraft III difficulty 49 button."
    )
    parser.add_argument(
        "--screen",
        type=Path,
        help="Existing screenshot path. If omitted, captures the current desktop.",
    )
    parser.add_argument(
        "--template",
        type=Path,
        default=DEFAULT_TEMPLATE,
        help=f"Difficulty 49 template path. Default: {DEFAULT_TEMPLATE}",
    )
    parser.add_argument(
        "--parent",
        type=Path,
        help="Optional parent template. If found, the button search is limited around it.",
    )
    parser.add_argument(
        "--region",
        help="Optional search region x,y,w,h in screen coordinates.",
    )
    parser.add_argument("--threshold", type=float, default=0.85)
    parser.add_argument("--parent-threshold", type=float, default=0.68)
    parser.add_argument("--min-scale", type=float, default=0.75)
    parser.add_argument("--max-scale", type=float, default=1.35)
    parser.add_argument("--scale-step", type=float, default=0.03)
    parser.add_argument("--debug-out", type=Path, default=DEFAULT_DEBUG_OUT)
    parser.add_argument(
        "--click",
        action="store_true",
        help="Move the real mouse and click the matched button center.",
    )
    args = parser.parse_args()

    screen = load_screen(args.screen)
    template = read_image(args.template)
    search_rect = parse_region(args.region, screen.shape)
    parent_match: Match | None = None

    if args.parent:
        parent_template = read_image(args.parent)
        parent_scope = crop_rect(screen, search_rect)
        parent_match_local = find_template_multiscale(
            parent_scope,
            parent_template,
            threshold=args.parent_threshold,
            min_scale=args.min_scale,
            max_scale=args.max_scale,
            scale_step=args.scale_step,
            method="edge",
        )
        parent_match = offset_match(parent_match_local, search_rect[0], search_rect[1])
        if parent_match.found and parent_match.bbox:
            search_rect = expand_rect(
                parent_match.bbox,
                screen.shape,
                left=240,
                top=120,
                right=420,
                bottom=720,
            )

    search_image = crop_rect(screen, search_rect)
    match_local = find_template_multiscale(
        search_image,
        template,
        threshold=args.threshold,
        min_scale=args.min_scale,
        max_scale=args.max_scale,
        scale_step=args.scale_step,
        method="normal",
    )
    match = offset_match(match_local, search_rect[0], search_rect[1])
    debug_path = write_debug_image(
        screen,
        match=match,
        search_rect=search_rect,
        parent_match=parent_match,
        output_path=args.debug_out,
    )

    result = asdict(match)
    result["debug_out"] = str(debug_path)
    result["template"] = str(args.template)
    result["parent"] = str(args.parent) if args.parent else ""
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if args.click:
        if not match.found or match.center is None:
            raise SystemExit("No match found; not clicking.")
        windows_click(match.center)
    return 0 if match.found else 2


def load_screen(path: Path | None) -> np.ndarray:
    if path is not None:
        return read_image(path)
    with mss.MSS() as screenshotter:
        monitor = screenshotter.monitors[0]
        shot = screenshotter.grab(monitor)
    image = np.array(shot)
    return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)


def read_image(path: Path) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(f"Image not found or unreadable: {path}")
    return image


def parse_region(raw_region: str | None, shape: tuple[int, ...]) -> tuple[int, int, int, int]:
    height, width = shape[:2]
    if not raw_region:
        return (0, 0, width, height)
    parts = [int(part.strip()) for part in raw_region.split(",")]
    if len(parts) != 4:
        raise ValueError("--region must be x,y,w,h")
    x, y, rect_width, rect_height = parts
    return clamp_rect((x, y, rect_width, rect_height), shape)


def crop_rect(image: np.ndarray, rect: tuple[int, int, int, int]) -> np.ndarray:
    x, y, width, height = rect
    return image[y : y + height, x : x + width]


def expand_rect(
    rect: tuple[int, int, int, int],
    shape: tuple[int, ...],
    *,
    left: int,
    top: int,
    right: int,
    bottom: int,
) -> tuple[int, int, int, int]:
    x, y, width, height = rect
    return clamp_rect(
        (x - left, y - top, width + left + right, height + top + bottom),
        shape,
    )


def clamp_rect(
    rect: tuple[int, int, int, int],
    shape: tuple[int, ...],
) -> tuple[int, int, int, int]:
    height, width = shape[:2]
    x, y, rect_width, rect_height = rect
    left = max(0, x)
    top = max(0, y)
    right = min(width, x + rect_width)
    bottom = min(height, y + rect_height)
    return (left, top, max(1, right - left), max(1, bottom - top))


def find_template_multiscale(
    image: np.ndarray,
    template: np.ndarray,
    *,
    threshold: float,
    min_scale: float,
    max_scale: float,
    scale_step: float,
    method: str,
) -> Match:
    source = preprocess_for_match(image, method)
    best = Match(False, -1.0, None, None, 1.0, method)
    scale = min_scale
    while scale <= max_scale + 1e-9:
        resized_template = resize_template(template, scale)
        if resized_template.shape[0] > image.shape[0] or resized_template.shape[1] > image.shape[1]:
            scale += scale_step
            continue
        processed_template = preprocess_for_match(resized_template, method)
        result = cv2.matchTemplate(source, processed_template, cv2.TM_CCOEFF_NORMED)
        _min_value, max_value, _min_location, max_location = cv2.minMaxLoc(result)
        if max_value > best.confidence:
            tpl_height, tpl_width = processed_template.shape[:2]
            x, y = max_location
            best = Match(
                found=max_value >= threshold,
                confidence=float(max_value),
                bbox=(int(x), int(y), int(tpl_width), int(tpl_height)),
                center=(int(x + tpl_width / 2), int(y + tpl_height / 2)),
                scale=round(float(scale), 4),
                method=method,
            )
        scale += scale_step
    return best


def preprocess_for_match(image: np.ndarray, method: str) -> np.ndarray:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if method == "edge":
        return cv2.Canny(gray, 60, 160)
    return gray


def resize_template(template: np.ndarray, scale: float) -> np.ndarray:
    if abs(scale - 1.0) < 1e-9:
        return template
    width = max(4, round(template.shape[1] * scale))
    height = max(4, round(template.shape[0] * scale))
    return cv2.resize(template, (width, height), interpolation=cv2.INTER_AREA)


def offset_match(match: Match, offset_x: int, offset_y: int) -> Match:
    bbox = None
    center = None
    if match.bbox is not None:
        x, y, width, height = match.bbox
        bbox = (x + offset_x, y + offset_y, width, height)
    if match.center is not None:
        center = (match.center[0] + offset_x, match.center[1] + offset_y)
    return Match(match.found, match.confidence, bbox, center, match.scale, match.method)


def write_debug_image(
    image: np.ndarray,
    *,
    match: Match,
    search_rect: tuple[int, int, int, int],
    parent_match: Match | None,
    output_path: Path,
) -> Path:
    output = image.copy()
    draw_rect(output, search_rect, (255, 128, 0), "search")
    if parent_match and parent_match.bbox:
        draw_rect(output, parent_match.bbox, (255, 0, 255), f"parent {parent_match.confidence:.3f}")
    if match.bbox:
        color = (0, 255, 0) if match.found else (0, 0, 255)
        label = f"difficulty49 {match.confidence:.3f} scale {match.scale:.2f}"
        draw_rect(output, match.bbox, color, label)
        if match.center:
            cv2.drawMarker(output, match.center, color, cv2.MARKER_CROSS, 24, 2)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output_path), output)
    return output_path


def draw_rect(
    image: np.ndarray,
    rect: tuple[int, int, int, int],
    color: tuple[int, int, int],
    label: str,
) -> None:
    x, y, width, height = rect
    cv2.rectangle(image, (x, y), (x + width, y + height), color, 2)
    cv2.putText(
        image,
        label,
        (x, max(20, y - 8)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        color,
        2,
        cv2.LINE_AA,
    )


def windows_click(point: tuple[int, int]) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetCursorPos(int(point[0]), int(point[1]))
    time.sleep(0.08)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.06)
    user32.mouse_event(0x0004, 0, 0, 0, 0)


if __name__ == "__main__":
    raise SystemExit(main())
