from __future__ import annotations

import ctypes
import re
import sys
import tomllib
from ctypes import wintypes
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import cv2
import mss
import numpy as np

TEMPLATE_IMAGE_DIR_NAME = "template_images"
DEFAULT_STEP_THRESHOLD = 0.85
DEFAULT_STEP_LOOP_COUNT = 1
DEFAULT_STEP_INTERVAL_MS = 100
DEFAULT_STEP_MIN_SCALE = 0.75
DEFAULT_STEP_MAX_SCALE = 1.35
DEFAULT_STEP_SCALE_STEP = 0.03
DEFAULT_STEP_MATCH_MODE = "gray"
MATCH_MODE_GRAY = "gray"
MATCH_MODE_COLOR = "color"
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEFAULT_TEMPLATE_PREFIX = "template"


@dataclass(frozen=True, slots=True)
class WindowTarget:
    hwnd: int
    title: str
    class_name: str
    process_name: str
    rect: tuple[int, int, int, int]
    client_origin: tuple[int, int]
    client_size: tuple[int, int]
    visible: bool
    minimized: bool

    @property
    def display_name(self) -> str:
        title = self.title or "<no title>"
        return f"{self.process_name or '?'} | {self.class_name} | {title}"

    @property
    def client_screen_rect(self) -> tuple[int, int, int, int]:
        x, y = self.client_origin
        width, height = self.client_size
        return (x, y, width, height)

    @property
    def window_screen_rect(self) -> tuple[int, int, int, int]:
        left, top, right, bottom = self.rect
        return (left, top, max(1, right - left), max(1, bottom - top))


@dataclass(frozen=True, slots=True)
class ImageMatch:
    found: bool
    confidence: float
    bbox: tuple[int, int, int, int] | None
    center: tuple[int, int] | None
    scale: float


@dataclass(frozen=True, slots=True)
class ImageFindStepConfig:
    template: str
    region: str = ""
    threshold: float = DEFAULT_STEP_THRESHOLD
    loop_count: int = DEFAULT_STEP_LOOP_COUNT
    interval_ms: int = DEFAULT_STEP_INTERVAL_MS
    min_scale: float = DEFAULT_STEP_MIN_SCALE
    max_scale: float = DEFAULT_STEP_MAX_SCALE
    scale_step: float = DEFAULT_STEP_SCALE_STEP
    match_mode: str = DEFAULT_STEP_MATCH_MODE


def read_image(path: str | Path) -> np.ndarray:
    image_path = Path(path)
    data = np.fromfile(str(image_path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if image is None:
        raise FileNotFoundError(f"Image not found or unreadable: {path}")
    return image


def write_image(path: str | Path, image: np.ndarray) -> Path:
    image_path = Path(path)
    image_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = image_path.suffix or ".png"
    ok, encoded = cv2.imencode(suffix, image)
    if not ok:
        raise ValueError(f"Failed to encode image: {image_path}")
    encoded.tofile(str(image_path))
    return image_path


def runtime_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).resolve().parent
        if executable_dir.name.lower() == "bin":
            return executable_dir.parent
        return executable_dir
    return Path.cwd()


def ensure_template_image_dir(base_dir: str | Path | None = None) -> Path:
    root = Path(base_dir) if base_dir is not None else runtime_base_dir()
    target = root / "asserts" / TEMPLATE_IMAGE_DIR_NAME
    target.mkdir(parents=True, exist_ok=True)
    return target


def resolve_template_image_dir(
    template_dir: str | Path | None = None,
    *,
    workflow_dir: str | Path | None = None,
) -> Path:
    if template_dir:
        return Path(template_dir)
    if workflow_dir:
        candidate = Path(workflow_dir) / TEMPLATE_IMAGE_DIR_NAME
        if candidate.exists():
            return candidate
    return ensure_template_image_dir()


def sanitize_template_name(name: str, fallback: str = _DEFAULT_TEMPLATE_PREFIX) -> str:
    cleaned = _INVALID_FILENAME_CHARS.sub("_", name).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or fallback


def next_template_image_name(
    directory: str | Path,
    *,
    previous_name: str | None = None,
    today: date | None = None,
) -> str:
    if previous_name:
        return increment_template_name(previous_name)
    current_day = today or date.today()
    prefix = f"{_DEFAULT_TEMPLATE_PREFIX}_{current_day:%Y%m%d}_"
    max_index = 0
    for path in Path(directory).glob(f"{prefix}*.png"):
        suffix = path.stem.removeprefix(prefix)
        if suffix.isdigit():
            max_index = max(max_index, int(suffix))
    return f"{prefix}{max_index + 1:03d}"


def increment_template_name(name: str) -> str:
    stem = Path(name).stem
    match = re.search(r"([_\-\s])(\d+)$", stem)
    if match:
        number = match.group(2)
        return f"{stem[: match.start(2)]}{int(number) + 1:0{len(number)}d}"
    return f"{stem}_2"


def unique_template_image_path(directory: str | Path, name: str) -> Path:
    directory_path = Path(directory)
    stem = sanitize_template_name(Path(name).stem)
    path = directory_path / f"{stem}.png"
    if not path.exists():
        return path
    index = 2
    while True:
        candidate = directory_path / f"{stem}_{index}.png"
        if not candidate.exists():
            return candidate
        index += 1


def save_image_find_step(path: str | Path, config: ImageFindStepConfig) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(image_find_step_to_toml(config), encoding="utf-8")
    return target


def load_image_find_step(path: str | Path) -> ImageFindStepConfig:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    template = str(data.get("template") or "").strip()
    if not template:
        raise ValueError(f"Image find step is missing template: {path}")
    return ImageFindStepConfig(
        template=template,
        region=str(data.get("region") or ""),
        threshold=float(data.get("threshold", DEFAULT_STEP_THRESHOLD)),
        loop_count=_toml_int(
            data,
            "loop_count",
            "retry_count",
            default=DEFAULT_STEP_LOOP_COUNT,
        ),
        interval_ms=_toml_int(
            data,
            "interval_ms",
            "retry_interval_ms",
            default=DEFAULT_STEP_INTERVAL_MS,
        ),
        min_scale=float(data.get("min_scale", DEFAULT_STEP_MIN_SCALE)),
        max_scale=float(data.get("max_scale", DEFAULT_STEP_MAX_SCALE)),
        scale_step=float(data.get("scale_step", DEFAULT_STEP_SCALE_STEP)),
        match_mode=normalize_match_mode(str(data.get("match_mode", DEFAULT_STEP_MATCH_MODE))),
    )


def image_find_step_to_toml(config: ImageFindStepConfig) -> str:
    lines = [f'template = "{_toml_escape(Path(config.template).name)}"']
    if config.region.strip():
        lines.append(f'region = "{_toml_escape(config.region.strip())}"')
    if not _float_equal(config.threshold, DEFAULT_STEP_THRESHOLD):
        lines.append(f"threshold = {_format_float(config.threshold)}")
    if int(config.loop_count) != DEFAULT_STEP_LOOP_COUNT:
        lines.append(f"loop_count = {int(config.loop_count)}")
    if int(config.interval_ms) != DEFAULT_STEP_INTERVAL_MS:
        lines.append(f"interval_ms = {int(config.interval_ms)}")
    if not _float_equal(config.min_scale, DEFAULT_STEP_MIN_SCALE):
        lines.append(f"min_scale = {_format_float(config.min_scale)}")
    if not _float_equal(config.max_scale, DEFAULT_STEP_MAX_SCALE):
        lines.append(f"max_scale = {_format_float(config.max_scale)}")
    if not _float_equal(config.scale_step, DEFAULT_STEP_SCALE_STEP):
        lines.append(f"scale_step = {_format_float(config.scale_step)}")
    match_mode = normalize_match_mode(config.match_mode)
    if match_mode != DEFAULT_STEP_MATCH_MODE:
        lines.append(f'match_mode = "{match_mode}"')
    return "\n".join(lines) + "\n"


def _toml_int(data: dict, key: str, alias: str, *, default: int) -> int:
    if key in data:
        return int(data[key])
    if alias in data:
        return int(data[alias])
    return default


def list_windows() -> list[WindowTarget]:
    if sys.platform != "win32":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_windows_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    windows: list[WindowTarget] = []

    def callback(hwnd: int, _lparam: int) -> bool:
        target = window_from_handle(int(hwnd))
        if target is not None:
            windows.append(target)
        return True

    user32.EnumWindows(enum_windows_proc(callback), 0)
    return sorted(
        windows,
        key=lambda item: (
            not item.visible,
            item.minimized,
            item.process_name.lower(),
            item.title.lower(),
        ),
    )


def foreground_window() -> WindowTarget | None:
    if sys.platform != "win32":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    hwnd = int(user32.GetForegroundWindow())
    return window_from_handle(hwnd)


def activate_window(hwnd: int) -> bool:
    if sys.platform != "win32" or hwnd <= 0:
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    return bool(user32.SetForegroundWindow(hwnd))


def resolve_interaction_window(hwnd: int) -> WindowTarget | None:
    """Return the visible same-process window that should receive screenshot/input work."""
    base = window_from_handle(hwnd)
    if base is None or sys.platform != "win32":
        return base

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    for candidate_hwnd in (
        int(user32.GetForegroundWindow()),
        int(user32.GetLastActivePopup(hwnd)),
    ):
        candidate = _same_process_usable_window(candidate_hwnd, base)
        if candidate is not None:
            return candidate
    return base


def window_at_point(
    point: tuple[int, int],
    *,
    exclude_hwnds: set[int] | None = None,
) -> WindowTarget | None:
    if sys.platform != "win32":
        return None
    exclude_hwnds = exclude_hwnds or set()
    x, y = point
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_windows_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found_hwnd: int | None = None

    def callback(hwnd: int, _lparam: int) -> bool:
        nonlocal found_hwnd
        raw_hwnd = int(hwnd)
        if raw_hwnd in exclude_hwnds:
            return True
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return True
        if rect.left <= x < rect.right and rect.top <= y < rect.bottom:
            target = window_from_handle(raw_hwnd)
            if target is not None and target.client_size[0] > 0 and target.client_size[1] > 0:
                found_hwnd = raw_hwnd
                return False
        return True

    user32.EnumWindows(enum_windows_proc(callback), 0)
    return window_from_handle(found_hwnd) if found_hwnd is not None else None


def _same_process_usable_window(hwnd: int, base: WindowTarget) -> WindowTarget | None:
    if hwnd <= 0 or hwnd == base.hwnd:
        return None
    candidate = window_from_handle(hwnd)
    if candidate is None:
        return None
    if candidate.process_name.lower() != base.process_name.lower():
        return None
    if not candidate.visible or candidate.minimized:
        return None
    if candidate.client_size[0] <= 0 or candidate.client_size[1] <= 0:
        return None
    return candidate


def window_from_handle(hwnd: int) -> WindowTarget | None:
    if sys.platform != "win32" or hwnd <= 0:
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if not user32.IsWindow(hwnd):
        return None

    title_length = user32.GetWindowTextLengthW(hwnd)
    title_buffer = ctypes.create_unicode_buffer(title_length + 1)
    user32.GetWindowTextW(hwnd, title_buffer, title_length + 1)

    class_buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, class_buffer, 256)

    rect = wintypes.RECT()
    client_rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    if not user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
        return None

    point = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(point))

    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))

    width = int(client_rect.right - client_rect.left)
    height = int(client_rect.bottom - client_rect.top)
    title = title_buffer.value
    class_name = class_buffer.value
    process_name = _process_name_from_id(int(process_id.value))
    if not title and not class_name and not process_name:
        return None
    if width <= 0 and height <= 0 and not title:
        return None
    return WindowTarget(
        hwnd=int(hwnd),
        title=title,
        class_name=class_name,
        process_name=process_name,
        rect=(int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
        client_origin=(int(point.x), int(point.y)),
        client_size=(width, height),
        visible=bool(user32.IsWindowVisible(hwnd)),
        minimized=bool(user32.IsIconic(hwnd)),
    )


def capture_screen(region: tuple[int, int, int, int] | None = None) -> np.ndarray:
    with mss.MSS() as screenshotter:
        if region is None:
            monitor = screenshotter.monitors[0]
        else:
            x, y, width, height = region
            monitor = {"left": x, "top": y, "width": max(1, width), "height": max(1, height)}
        shot = screenshotter.grab(monitor)
    return cv2.cvtColor(np.array(shot), cv2.COLOR_BGRA2BGR)


def capture_window_client(hwnd: int) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    candidates = capture_window_client_candidates(hwnd)
    if not candidates:
        raise ValueError(f"Window not found or cannot be captured: {hwnd}")
    _method, image, region = candidates[0]
    return image, region


def capture_window_client_candidates(
    hwnd: int,
) -> list[tuple[str, np.ndarray, tuple[int, int, int, int]]]:
    target = window_from_handle(hwnd)
    if target is None:
        raise ValueError(f"Window not found: {hwnd}")
    if target.client_size[0] <= 0 or target.client_size[1] <= 0:
        raise ValueError(f"Window has no client area: {target.display_name}")
    region = target.client_screen_rect
    candidates: list[tuple[str, np.ndarray, tuple[int, int, int, int]]] = []
    image = _capture_window_client_by_handle(hwnd, target.client_size)
    if image is not None and not _looks_blank_capture(image):
        candidates.append(("句柄截图", image, region))
    candidates.append(("窗口位置截图", capture_screen(region), region))
    return candidates


def find_template(
    source: np.ndarray,
    template: np.ndarray,
    *,
    threshold: float,
    min_scale: float = 1.0,
    max_scale: float = 1.0,
    scale_step: float = 0.05,
    match_mode: str = DEFAULT_STEP_MATCH_MODE,
) -> ImageMatch:
    mode = normalize_match_mode(match_mode)
    source_image = _match_image(source, mode)
    best = ImageMatch(False, -1.0, None, None, 1.0)
    scale = min_scale
    while scale <= max_scale + 1e-9:
        scaled_template = _resize_template(template, scale)
        if (
            scaled_template.shape[0] > source_image.shape[0]
            or scaled_template.shape[1] > source_image.shape[1]
        ):
            scale += scale_step
            continue
        template_image = _match_image(scaled_template, mode)
        result = cv2.matchTemplate(source_image, template_image, cv2.TM_CCOEFF_NORMED)
        _min_value, max_value, _min_location, max_location = cv2.minMaxLoc(result)
        if max_value > best.confidence:
            height, width = template_image.shape[:2]
            x, y = max_location
            best = ImageMatch(
                found=max_value >= threshold,
                confidence=float(max_value),
                bbox=(int(x), int(y), int(width), int(height)),
                center=(int(x + width / 2), int(y + height / 2)),
                scale=round(float(scale), 4),
            )
        scale += scale_step
    return best


def normalize_match_mode(value: str) -> str:
    normalized = value.strip().lower()
    aliases = {
        "": MATCH_MODE_GRAY,
        "gray": MATCH_MODE_GRAY,
        "grey": MATCH_MODE_GRAY,
        "grayscale": MATCH_MODE_GRAY,
        "template": MATCH_MODE_GRAY,
        "color": MATCH_MODE_COLOR,
        "colour": MATCH_MODE_COLOR,
        "bgr": MATCH_MODE_COLOR,
        "rgb": MATCH_MODE_COLOR,
    }
    return aliases.get(normalized, MATCH_MODE_GRAY)


def _match_image(image: np.ndarray, match_mode: str) -> np.ndarray:
    if normalize_match_mode(match_mode) == MATCH_MODE_COLOR:
        return image
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def offset_match(match: ImageMatch, offset: tuple[int, int]) -> ImageMatch:
    offset_x, offset_y = offset
    bbox = None
    center = None
    if match.bbox is not None:
        x, y, width, height = match.bbox
        bbox = (x + offset_x, y + offset_y, width, height)
    if match.center is not None:
        center = (match.center[0] + offset_x, match.center[1] + offset_y)
    return ImageMatch(match.found, match.confidence, bbox, center, match.scale)


def draw_match_preview(
    image: np.ndarray,
    match: ImageMatch,
    *,
    search_rect: tuple[int, int, int, int] | None = None,
) -> np.ndarray:
    preview = image.copy()
    if search_rect is not None:
        _draw_rect(preview, search_rect, (255, 128, 0), "search")
    if match.bbox is not None:
        color = (0, 0, 255)
        label = f"{match.confidence:.3f} scale {match.scale:.2f}"
        _draw_rect(preview, match.bbox, color, label)
        if match.center is not None:
            cv2.drawMarker(preview, match.center, color, cv2.MARKER_CROSS, 28, 2)
    return preview


def crop_match(image: np.ndarray, match: ImageMatch, padding: int = 16) -> np.ndarray | None:
    if match.bbox is None:
        return None
    x, y, width, height = match.bbox
    left = max(0, x - padding)
    top = max(0, y - padding)
    right = min(image.shape[1], x + width + padding)
    bottom = min(image.shape[0], y + height + padding)
    return image[top:bottom, left:right].copy()


def qimage_bytes(image: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("Failed to encode preview image.")
    return encoded.tobytes()


def _looks_blank_capture(image: np.ndarray) -> bool:
    if image.size == 0:
        return True
    return float(image.std()) < 1.0


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _format_float(value: float) -> str:
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _float_equal(left: float, right: float) -> bool:
    return abs(float(left) - float(right)) < 1e-9


def _capture_window_client_by_handle(
    hwnd: int,
    client_size: tuple[int, int],
) -> np.ndarray | None:
    if sys.platform != "win32":
        return None
    width, height = client_size
    if width <= 0 or height <= 0:
        return None

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL

    class BitmapInfoHeader(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BitmapInfo(ctypes.Structure):
        _fields_ = [("bmiHeader", BitmapInfoHeader), ("bmiColors", wintypes.DWORD * 3)]

    hdc = user32.GetDC(hwnd)
    if not hdc:
        return None
    mem_dc = gdi32.CreateCompatibleDC(hdc)
    if not mem_dc:
        user32.ReleaseDC(hwnd, hdc)
        return None

    bits = ctypes.c_void_p()
    bitmap_info = BitmapInfo()
    bitmap_info.bmiHeader.biSize = ctypes.sizeof(BitmapInfoHeader)
    bitmap_info.bmiHeader.biWidth = int(width)
    bitmap_info.bmiHeader.biHeight = -int(height)
    bitmap_info.bmiHeader.biPlanes = 1
    bitmap_info.bmiHeader.biBitCount = 32
    bitmap_info.bmiHeader.biCompression = 0
    hbitmap = gdi32.CreateDIBSection(
        mem_dc,
        ctypes.byref(bitmap_info),
        0,
        ctypes.byref(bits),
        None,
        0,
    )
    if not hbitmap or not bits.value:
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hdc)
        return None

    old_object = gdi32.SelectObject(mem_dc, hbitmap)
    pw_client_only = 0x00000001
    ok = bool(user32.PrintWindow(hwnd, mem_dc, pw_client_only))
    if not ok:
        srccopy = 0x00CC0020
        ok = bool(gdi32.BitBlt(mem_dc, 0, 0, int(width), int(height), hdc, 0, 0, srccopy))

    image: np.ndarray | None = None
    if ok:
        raw = ctypes.string_at(bits, int(width) * int(height) * 4)
        bgra = np.frombuffer(raw, dtype=np.uint8).reshape((int(height), int(width), 4))
        image = bgra[:, :, :3].copy()

    if old_object:
        gdi32.SelectObject(mem_dc, old_object)
    gdi32.DeleteObject(hbitmap)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(hwnd, hdc)
    return image


def _resize_template(template: np.ndarray, scale: float) -> np.ndarray:
    if abs(scale - 1.0) < 1e-9:
        return template
    width = max(4, round(template.shape[1] * scale))
    height = max(4, round(template.shape[0] * scale))
    return cv2.resize(template, (width, height), interpolation=cv2.INTER_AREA)


def _draw_rect(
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
        (x, max(18, y - 8)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.58,
        color,
        2,
        cv2.LINE_AA,
    )


def _process_name_from_id(process_id: int) -> str:
    if sys.platform != "win32" or process_id <= 0:
        return ""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    process_query_limited_information = 0x1000
    handle = kernel32.OpenProcess(process_query_limited_information, False, process_id)
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return Path(buffer.value).name
        return ""
    finally:
        kernel32.CloseHandle(handle)
