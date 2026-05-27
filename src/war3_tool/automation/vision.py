from __future__ import annotations

import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from war3_tool.tools.image_finder.service import (
    ImageFindStepConfig,
    ImageMatch,
    activate_window,
    capture_screen,
    capture_window_client_candidates,
    draw_match_preview,
    find_template,
    offset_match,
    read_image,
    write_image,
)

Rect = tuple[int, int, int, int]
Point = tuple[int, int]


@dataclass(frozen=True, slots=True)
class SearchRegion:
    """Search area inside the current source image.

    Ratio regions are preferred for game windows because they scale with the
    current client size. Pixel regions remain useful for quick one-off tests.
    """

    x: float
    y: float
    width: float
    height: float
    ratio: bool = True

    @classmethod
    def percent(cls, x: float, y: float, width: float, height: float) -> SearchRegion:
        return cls(x / 100, y / 100, width / 100, height / 100, ratio=True)

    @classmethod
    def pixels(cls, x: int, y: int, width: int, height: int) -> SearchRegion:
        return cls(float(x), float(y), float(width), float(height), ratio=False)

    @classmethod
    def full(cls) -> SearchRegion:
        return cls(0.0, 0.0, 1.0, 1.0, ratio=True)

    def to_rect(self, image_size: tuple[int, int]) -> Rect:
        image_width, image_height = image_size
        image_width = max(1, int(image_width))
        image_height = max(1, int(image_height))
        if self.ratio:
            left = round(_clamp(self.x, 0.0, 1.0) * image_width)
            top = round(_clamp(self.y, 0.0, 1.0) * image_height)
            right = round(_clamp(self.x + self.width, 0.0, 1.0) * image_width)
            bottom = round(_clamp(self.y + self.height, 0.0, 1.0) * image_height)
        else:
            left = round(self.x)
            top = round(self.y)
            right = round(self.x + self.width)
            bottom = round(self.y + self.height)
        left = max(0, min(image_width - 1, left))
        top = max(0, min(image_height - 1, top))
        right = max(left + 1, min(image_width, right))
        bottom = max(top + 1, min(image_height, bottom))
        return (left, top, right - left, bottom - top)


@dataclass(frozen=True, slots=True)
class FindOptions:
    threshold: float = 0.85
    min_scale: float = 1.0
    max_scale: float = 1.0
    scale_step: float = 0.05
    timeout_s: float = 3.0
    interval_s: float = 0.1


@dataclass(frozen=True, slots=True)
class TemplateTarget:
    name: str
    image_path: Path
    region: SearchRegion = SearchRegion.full()
    options: FindOptions = FindOptions()


def template_target_from_step(
    config: ImageFindStepConfig,
    *,
    template_dir: str | Path,
    name: str | None = None,
) -> TemplateTarget:
    return TemplateTarget(
        name=name or Path(config.template).stem,
        image_path=Path(template_dir) / Path(config.template).name,
        region=_region_from_text(config.region),
        options=FindOptions(
            threshold=config.threshold,
            timeout_s=max(0.0, config.loop_count * config.interval_ms / 1000),
            interval_s=max(0.01, config.interval_ms / 1000),
            min_scale=config.min_scale,
            max_scale=config.max_scale,
            scale_step=config.scale_step,
        ),
    )


@dataclass(frozen=True, slots=True)
class SourceFrame:
    image: np.ndarray
    origin: Point = (0, 0)
    method: str = "screen"

    @property
    def size(self) -> tuple[int, int]:
        return (int(self.image.shape[1]), int(self.image.shape[0]))


@dataclass(frozen=True, slots=True)
class LocatedImage:
    target: TemplateTarget
    source: SourceFrame
    match: ImageMatch
    search_rect: Rect

    @property
    def found(self) -> bool:
        return self.match.found

    @property
    def center(self) -> Point | None:
        return self.match.center

    @property
    def screen_center(self) -> Point | None:
        if self.match.center is None:
            return None
        return (
            self.source.origin[0] + self.match.center[0],
            self.source.origin[1] + self.match.center[1],
        )

    def preview(self) -> np.ndarray:
        return draw_match_preview(self.source.image, self.match, search_rect=self.search_rect)


class ImageAutomation:
    """Small script-facing wrapper around the image finder service."""

    def __init__(
        self,
        *,
        hwnd: int | None = None,
        background_click: bool = False,
        activate_on_start: bool = False,
        input_controller: Any | None = None,
        source_provider: Callable[[], Iterable[SourceFrame]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.hwnd = hwnd
        self.background_click = background_click
        self.input_controller = input_controller or _LocalInputController()
        self._source_provider = source_provider
        self._sleep = sleep
        if activate_on_start:
            self.activate()

    def activate(self) -> bool:
        if self.hwnd is None:
            return False
        activated = activate_window(self.hwnd)
        if activated:
            self._sleep(0.12)
        return activated

    def sources(self) -> list[SourceFrame]:
        if self._source_provider is not None:
            return list(self._source_provider())
        if self.hwnd is not None:
            return [
                SourceFrame(image=image, origin=(region[0], region[1]), method=method)
                for method, image, region in capture_window_client_candidates(self.hwnd)
            ]
        return [SourceFrame(capture_screen(), (0, 0), "screen")]

    def find(self, target: TemplateTarget) -> LocatedImage:
        template = read_image(target.image_path)
        best: LocatedImage | None = None
        for source in self.sources():
            search_rect = target.region.to_rect(source.size)
            left, top, width, height = search_rect
            search_image = source.image[top : top + height, left : left + width]
            local_match = find_template(
                search_image,
                template,
                threshold=target.options.threshold,
                min_scale=target.options.min_scale,
                max_scale=target.options.max_scale,
                scale_step=target.options.scale_step,
            )
            match = offset_match(local_match, (left, top))
            result = LocatedImage(target, source, match, search_rect)
            if best is None or result.match.confidence > best.match.confidence:
                best = result
        if best is None:
            raise RuntimeError("No source image available for template search.")
        return best

    def wait(self, target: TemplateTarget) -> LocatedImage:
        deadline = time.monotonic() + max(0.0, target.options.timeout_s)
        last_result: LocatedImage | None = None
        while time.monotonic() <= deadline:
            last_result = self.find(target)
            if last_result.found:
                return last_result
            self._sleep(max(0.01, target.options.interval_s))
        if last_result is None:
            last_result = self.find(target)
        return last_result

    def click(self, target: TemplateTarget, *, button: str = "left") -> LocatedImage:
        result = self.wait(target)
        if not result.found or result.screen_center is None:
            raise RuntimeError(
                f"Template not found: {target.name}, confidence={result.match.confidence:.3f}"
            )
        if self.hwnd is not None and self.background_click:
            if not _windows_post_click(self.hwnd, result.screen_center, button):
                raise RuntimeError(f"Background click failed for hwnd 0x{self.hwnd:X}")
            return result
        self.input_controller.click(result.screen_center, button)
        return result

    def move_to(self, target: TemplateTarget) -> LocatedImage:
        result = self.wait(target)
        if not result.found or result.screen_center is None:
            raise RuntimeError(
                f"Template not found: {target.name}, confidence={result.match.confidence:.3f}"
            )
        self.input_controller.move_to(result.screen_center)
        return result

    def type_text(self, text: str) -> None:
        if self.hwnd is not None and self.background_click:
            if _windows_post_text(self.hwnd, text):
                return
        type_text = getattr(self.input_controller, "type_text", None)
        if callable(type_text):
            type_text(text)
            return
        for char in text:
            self.input_controller.press_key(char)

    def press_key(self, key: str) -> None:
        press_key = getattr(self.input_controller, "press_key", None)
        if callable(press_key):
            press_key(key)
            return
        raise RuntimeError("Input controller does not support keyboard input.")

    def save_preview(self, result: LocatedImage, path: str | Path) -> Path:
        return write_image(path, result.preview())


class _LocalInputController:
    def __init__(self) -> None:
        try:
            from pynput import mouse
        except ImportError as exc:
            raise RuntimeError("pynput is required for mouse input.") from exc
        self._mouse_module = mouse
        self._mouse = mouse.Controller()

    def click(self, point: Point, button: str = "left") -> None:
        self.move_to(point)
        if sys.platform == "win32" and _windows_mouse_click(button):
            return
        resolved = getattr(
            self._mouse_module.Button,
            button.lower(),
            self._mouse_module.Button.left,
        )
        self._mouse.click(resolved)

    def move_to(self, point: Point) -> None:
        if sys.platform == "win32" and _windows_set_cursor_pos(point):
            return
        self._mouse.position = point

    def type_text(self, text: str) -> None:
        try:
            from pynput import keyboard
        except ImportError as exc:
            raise RuntimeError("pynput is required for keyboard input.") from exc
        controller = keyboard.Controller()
        controller.type(text)

    def press_key(self, key: str) -> None:
        try:
            from pynput import keyboard
        except ImportError as exc:
            raise RuntimeError("pynput is required for keyboard input.") from exc
        controller = keyboard.Controller()
        resolved = getattr(keyboard.Key, key.lower(), key)
        controller.press(resolved)
        controller.release(resolved)


def _windows_set_cursor_pos(point: Point) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    return bool(user32.SetCursorPos(int(point[0]), int(point[1])))


def _windows_mouse_click(button: str) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    button_name = button.lower()
    if button_name == "right":
        down_flag, up_flag = 0x0008, 0x0010
    elif button_name == "middle":
        down_flag, up_flag = 0x0020, 0x0040
    else:
        down_flag, up_flag = 0x0002, 0x0004
    user32.mouse_event(down_flag, 0, 0, 0, 0)
    time.sleep(0.08)
    user32.mouse_event(up_flag, 0, 0, 0, 0)
    return True


def _windows_post_click(hwnd: int, screen_point: Point, button: str = "left") -> bool:
    if sys.platform != "win32" or hwnd <= 0:
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    if not user32.IsWindow(wintypes.HWND(hwnd)):
        return False

    point = wintypes.POINT(int(screen_point[0]), int(screen_point[1]))
    user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ScreenToClient.restype = wintypes.BOOL
    if not user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(point)):
        return False

    x = int(point.x) & 0xFFFF
    y = int(point.y) & 0xFFFF
    lparam = x | (y << 16)
    button_name = button.lower()
    if button_name == "right":
        down_message, up_message, down_wparam = 0x0204, 0x0205, 0x0002
    elif button_name == "middle":
        down_message, up_message, down_wparam = 0x0207, 0x0208, 0x0010
    else:
        down_message, up_message, down_wparam = 0x0201, 0x0202, 0x0001

    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = wintypes.BOOL
    move_ok = user32.PostMessageW(wintypes.HWND(hwnd), 0x0200, 0, lparam)
    down_ok = user32.PostMessageW(wintypes.HWND(hwnd), down_message, down_wparam, lparam)
    time.sleep(0.04)
    up_ok = user32.PostMessageW(wintypes.HWND(hwnd), up_message, 0, lparam)
    return bool(move_ok and down_ok and up_ok)


def _windows_post_text(hwnd: int, text: str) -> bool:
    if sys.platform != "win32" or hwnd <= 0:
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    if not user32.IsWindow(wintypes.HWND(hwnd)):
        return False
    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = wintypes.BOOL
    wm_char = 0x0102
    ok = True
    for char in text:
        ok = bool(user32.PostMessageW(wintypes.HWND(hwnd), wm_char, ord(char), 0)) and ok
        time.sleep(0.01)
    return ok


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, float(value)))


def _region_from_text(value: str) -> SearchRegion:
    text = value.strip()
    if not text:
        return SearchRegion.full()
    parts = [part.strip() for part in text.split(",") if part.strip()]
    if len(parts) != 4:
        raise ValueError(f"Invalid search region: {value}")
    if any(part.endswith("%") for part in parts):
        values = [float(part.rstrip("%").strip()) for part in parts]
        return SearchRegion.percent(values[0], values[1], values[2], values[3])
    values = [int(part) for part in parts]
    return SearchRegion.pixels(values[0], values[1], values[2], values[3])
