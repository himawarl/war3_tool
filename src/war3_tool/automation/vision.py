from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from war3_tool.tools.image_finder.service import (
    DEFAULT_STEP_COLOR_DOMINANCE,
    ImageFindStepConfig,
    ImageMatch,
    activate_window,
    capture_screen,
    capture_window_client_candidates,
    draw_match_preview,
    find_template,
    offset_match,
    read_image,
    resolve_interaction_window,
    window_from_handle,
    write_image,
)

Rect = tuple[int, int, int, int]
Point = tuple[int, int]
FALLBACK_THRESHOLD = 0.75
FALLBACK_ATTEMPTS = 5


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
    match_mode: str = "gray"
    color_check: str = ""
    color_scope: str = "match"
    color_region: str = ""
    min_color_ratio: float = 0.0
    color_dominance: float = DEFAULT_STEP_COLOR_DOMINANCE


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
    template_path = _resolve_template_path(config.template, template_dir)
    return TemplateTarget(
        name=name or template_path.stem,
        image_path=template_path,
        region=_region_from_text(config.region),
        options=FindOptions(
            threshold=config.threshold,
            timeout_s=max(0.0, config.loop_count * config.interval_ms / 1000),
            interval_s=max(0.01, config.interval_ms / 1000),
            min_scale=config.min_scale,
            max_scale=config.max_scale,
            scale_step=config.scale_step,
            match_mode=config.match_mode,
            color_check=config.color_check,
            color_scope=config.color_scope,
            color_region=config.color_region,
            min_color_ratio=config.min_color_ratio,
            color_dominance=config.color_dominance,
        ),
    )


def _resolve_template_path(template: str | Path, template_dir: str | Path) -> Path:
    template_path = Path(template)
    if template_path.is_absolute():
        return template_path
    template_dir_path = Path(template_dir)
    candidate = template_dir_path / template_path
    if candidate.exists():
        return candidate
    cwd_candidate = Path.cwd() / template_path
    if cwd_candidate.exists():
        return cwd_candidate
    return candidate


def _fallback_target(target: TemplateTarget) -> TemplateTarget | None:
    if target.options.threshold <= FALLBACK_THRESHOLD:
        return None
    return replace(
        target,
        options=replace(target.options, threshold=FALLBACK_THRESHOLD),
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
        use_interaction_window: bool = False,
        input_controller: Any | None = None,
        source_provider: Callable[[], Iterable[SourceFrame]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.hwnd = hwnd
        self.background_click = background_click
        self.use_interaction_window = use_interaction_window
        self.input_controller = input_controller or _LocalInputController()
        self._source_provider = source_provider
        self._sleep = sleep
        self._match_exclusions: dict[str, list[Rect]] = {}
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
            hwnd = self._target_hwnd()
            return [
                SourceFrame(image=image, origin=(region[0], region[1]), method=method)
                for method, image, region in capture_window_client_candidates(hwnd)
            ]
        return [SourceFrame(capture_screen(), (0, 0), "screen")]

    def _target_hwnd(self) -> int:
        if self.hwnd is None:
            raise RuntimeError("No hwnd is configured.")
        if not self.use_interaction_window:
            return self.hwnd
        return self._interaction_hwnd()

    def _interaction_hwnd(self) -> int:
        if self.hwnd is None:
            raise RuntimeError("No hwnd is configured.")
        target = resolve_interaction_window(self.hwnd)
        if target is not None and target.hwnd != self.hwnd:
            return target.hwnd
        return self.hwnd

    def find(self, target: TemplateTarget) -> LocatedImage:
        template = read_image(target.image_path)
        best: LocatedImage | None = None
        for source in self.sources():
            search_rect = target.region.to_rect(source.size)
            left, top, width, height = search_rect
            search_image = source.image[top : top + height, left : left + width]
            search_image = self._search_image_with_exclusions(
                target.name,
                search_image,
                offset=(left, top),
            )
            local_match = find_template(
                search_image,
                template,
                threshold=target.options.threshold,
                min_scale=target.options.min_scale,
                max_scale=target.options.max_scale,
                scale_step=target.options.scale_step,
                match_mode=target.options.match_mode,
                color_check=target.options.color_check,
                color_scope=target.options.color_scope,
                color_region=target.options.color_region,
                min_color_ratio=target.options.min_color_ratio,
                color_dominance=target.options.color_dominance,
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
        fallback_target = _fallback_target(target)
        if not last_result.found and fallback_target is not None:
            for _attempt in range(FALLBACK_ATTEMPTS):
                fallback_result = self.find(fallback_target)
                if fallback_result.match.confidence > last_result.match.confidence:
                    last_result = fallback_result
                if fallback_result.found:
                    return fallback_result
                self._sleep(max(0.01, fallback_target.options.interval_s))
        return last_result

    def click(
        self,
        target: TemplateTarget,
        *,
        button: str = "left",
        settle_ms: int | None = None,
    ) -> LocatedImage:
        result = self.wait(target)
        if not result.found or result.screen_center is None:
            raise RuntimeError(
                f"Template not found: {target.name}, confidence={result.match.confidence:.3f}"
            )
        if self.hwnd is not None and self.background_click:
            hwnd = self._target_hwnd()
            if not _windows_post_click(hwnd, result.screen_center, button):
                raise RuntimeError(f"Background click failed for hwnd 0x{hwnd:X}")
            return result
        self.input_controller.click(result.screen_center, button, settle_ms=settle_ms)
        return result

    def move_to(self, target: TemplateTarget) -> LocatedImage:
        result = self.wait(target)
        if not result.found or result.screen_center is None:
            raise RuntimeError(
                f"Template not found: {target.name}, confidence={result.match.confidence:.3f}"
            )
        self.input_controller.move_to(result.screen_center)
        return result

    def move_to_region(self, region: SearchRegion) -> Point:
        point = self.region_center(region)
        self.input_controller.move_to(point)
        return point

    def click_region(
        self,
        region: SearchRegion,
        *,
        button: str = "left",
        settle_ms: int | None = None,
    ) -> Point:
        point = self.region_center(region)
        if self.hwnd is not None and self.background_click:
            hwnd = self._target_hwnd()
            if not _windows_post_click(hwnd, point, button):
                raise RuntimeError(f"Background region click failed for hwnd 0x{hwnd:X}")
            return point
        self.input_controller.click(point, button, settle_ms=settle_ms)
        return point

    def region_center(self, region: SearchRegion) -> Point:
        sources = self.sources()
        if not sources:
            raise RuntimeError("No source image available for region center.")
        source = sources[0]
        left, top, width, height = region.to_rect(source.size)
        return (
            source.origin[0] + left + width // 2,
            source.origin[1] + top + height // 2,
        )

    def scroll(self, amount: int) -> None:
        scroll = getattr(self.input_controller, "scroll", None)
        if callable(scroll):
            scroll(int(amount))
            return
        raise RuntimeError("Input controller does not support mouse scrolling.")

    def type_text(self, text: str) -> None:
        if self.hwnd is not None and self.background_click:
            if _windows_post_text(self._target_hwnd(), text):
                return
        type_text = getattr(self.input_controller, "type_text", None)
        if callable(type_text):
            type_text(text)
            return
        for char in text:
            self.input_controller.press_key(char)

    def press_key(self, key: str) -> None:
        if self.hwnd is not None and self.background_click:
            if _windows_post_key(self._target_hwnd(), key):
                return
        press_key = getattr(self.input_controller, "press_key", None)
        if callable(press_key):
            press_key(key)
            return
        raise RuntimeError("Input controller does not support keyboard input.")

    def press_combo(self, keys: Iterable[str]) -> None:
        key_list = [str(key).strip() for key in keys if str(key).strip()]
        if not key_list:
            return
        if self.hwnd is not None and self.background_click:
            if _windows_post_combo(self._target_hwnd(), key_list):
                return
        press_combo = getattr(self.input_controller, "press_combo", None)
        if callable(press_combo):
            press_combo(key_list)
            return
        for key in key_list:
            self.press_key(key)

    def displace_mouse(self, dx: int = 100, dy: int = -100) -> bool:
        current_position = getattr(self.input_controller, "current_position", None)
        move_to = getattr(self.input_controller, "move_to", None)
        if not callable(current_position) or not callable(move_to):
            return False
        point = current_position()
        if point is None:
            return False
        resolved_dx, resolved_dy = self._bounded_displacement(point, dx, dy)
        target = (
            max(0, int(point[0]) + resolved_dx),
            max(0, int(point[1]) + resolved_dy),
        )
        move_to(target)
        self._sleep(0.08)
        return True

    def _bounded_displacement(self, point: Point, dx: int, dy: int) -> tuple[int, int]:
        if self.hwnd is None:
            return (int(dx), int(dy))
        target = window_from_handle(self._target_hwnd())
        if target is None:
            return (int(dx), int(dy))
        left, top = target.client_origin
        width, height = target.client_size
        right = left + max(0, width)
        bottom = top + max(0, height)
        resolved_dx = int(dx)
        resolved_dy = int(dy)
        next_x = int(point[0]) + resolved_dx
        next_y = int(point[1]) + resolved_dy
        if next_x < left or next_x >= right:
            resolved_dx = -resolved_dx
        if next_y < top or next_y >= bottom:
            resolved_dy = -resolved_dy
        return (resolved_dx, resolved_dy)

    def remember_match_exclusion(
        self,
        key: str,
        result: LocatedImage,
        *,
        padding: int = 6,
    ) -> None:
        if not key or result.match.bbox is None:
            return
        x, y, width, height = result.match.bbox
        rect = (
            max(0, x - padding),
            max(0, y - padding),
            max(1, width + padding * 2),
            max(1, height + padding * 2),
        )
        self._match_exclusions.setdefault(key, []).append(rect)

    def clear_match_exclusions(self, key: str | None = None) -> None:
        if key is None:
            self._match_exclusions.clear()
            return
        self._match_exclusions.pop(key, None)

    def _search_image_with_exclusions(
        self,
        key: str,
        image: np.ndarray,
        *,
        offset: Point,
    ) -> np.ndarray:
        exclusions = self._match_exclusions.get(key)
        if not exclusions:
            return image
        masked = image.copy()
        offset_x, offset_y = offset
        image_height, image_width = masked.shape[:2]
        for rect_x, rect_y, rect_width, rect_height in exclusions:
            left = max(0, rect_x - offset_x)
            top = max(0, rect_y - offset_y)
            right = min(image_width, rect_x + rect_width - offset_x)
            bottom = min(image_height, rect_y + rect_height - offset_y)
            if right <= left or bottom <= top:
                continue
            masked[top:bottom, left:right] = 0
        return masked

    def save_preview(self, result: LocatedImage, path: str | Path) -> Path | None:
        if not debug_previews_enabled():
            return None
        return write_image(path, result.preview())


def debug_previews_enabled() -> bool:
    override = os.environ.get("WAR3_TOOL_DEBUG_PREVIEWS", "").strip().lower()
    if override:
        return override in {"1", "true", "yes", "on"}
    return not getattr(sys, "frozen", False)


class _LocalInputController:
    def __init__(self) -> None:
        try:
            from pynput import mouse
        except ImportError as exc:
            raise RuntimeError("pynput is required for mouse input.") from exc
        self._mouse_module = mouse
        self._mouse = mouse.Controller()

    def click(self, point: Point, button: str = "left", settle_ms: int | None = None) -> None:
        self.move_to(point)
        time.sleep(max(0, settle_ms if settle_ms is not None else 120) / 1000)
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

    def scroll(self, amount: int) -> None:
        self._mouse.scroll(0, int(amount))

    def current_position(self) -> Point | None:
        if sys.platform == "win32":
            point = _windows_get_cursor_pos()
            if point is not None:
                return point
        position = self._mouse.position
        return (int(position[0]), int(position[1]))

    def type_text(self, text: str) -> None:
        try:
            from pynput import keyboard
        except ImportError as exc:
            raise RuntimeError("pynput is required for keyboard input.") from exc
        controller = keyboard.Controller()
        controller.type(text)

    def press_key(self, key: str) -> None:
        if sys.platform == "win32" and _windows_send_key(key):
            return
        try:
            from pynput import keyboard
        except ImportError as exc:
            raise RuntimeError("pynput is required for keyboard input.") from exc
        controller = keyboard.Controller()
        resolved = _pynput_key(keyboard, key)
        controller.press(resolved)
        time.sleep(0.02)
        controller.release(resolved)

    def press_combo(self, keys: Iterable[str]) -> None:
        key_list = [str(key).strip() for key in keys if str(key).strip()]
        if sys.platform == "win32" and _windows_send_combo(key_list):
            return
        try:
            from pynput import keyboard
        except ImportError as exc:
            raise RuntimeError("pynput is required for keyboard input.") from exc
        controller = keyboard.Controller()
        resolved_keys = [_pynput_key(keyboard, key) for key in key_list]
        for key in resolved_keys:
            controller.press(key)
            time.sleep(0.01)
        for key in reversed(resolved_keys):
            controller.release(key)
            time.sleep(0.01)


def _pynput_key(keyboard: Any, key: str) -> Any:
    normalized = str(key).strip().lower().replace("control", "ctrl")
    aliases = {
        "esc": "esc",
        "escape": "esc",
        "return": "enter",
        "del": "delete",
        "pgup": "page_up",
        "pgdn": "page_down",
        "win": "cmd",
        "windows": "cmd",
    }
    normalized = aliases.get(normalized, normalized)
    if len(normalized) == 1:
        return normalized
    return getattr(keyboard.Key, normalized, key)


def _windows_set_cursor_pos(point: Point) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    return bool(user32.SetCursorPos(int(point[0]), int(point[1])))


def _windows_get_cursor_pos() -> Point | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    point = wintypes.POINT()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if not user32.GetCursorPos(ctypes.byref(point)):
        return None
    return (int(point.x), int(point.y))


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


def _windows_post_combo(hwnd: int, keys: Iterable[str]) -> bool:
    key_list = [key for key in keys if str(key).strip()]
    if not key_list:
        return True
    ok = True
    for key in key_list:
        ok = _windows_post_key_event(hwnd, key, down=True) and ok
        time.sleep(0.01)
    for key in reversed(key_list):
        ok = _windows_post_key_event(hwnd, key, down=False) and ok
        time.sleep(0.01)
    return ok


def _windows_post_key(hwnd: int, key: str) -> bool:
    ok = _windows_post_key_event(hwnd, key, down=True)
    time.sleep(0.02)
    return _windows_post_key_event(hwnd, key, down=False) and ok


def _windows_send_combo(keys: Iterable[str]) -> bool:
    key_list = [key for key in keys if str(key).strip()]
    if not key_list:
        return True
    ok = True
    for key in key_list:
        ok = _windows_send_key_event(key, down=True) and ok
        time.sleep(0.01)
    for key in reversed(key_list):
        ok = _windows_send_key_event(key, down=False) and ok
        time.sleep(0.01)
    return ok


def _windows_send_key(key: str) -> bool:
    ok = _windows_send_key_event(key, down=True)
    time.sleep(0.02)
    return _windows_send_key_event(key, down=False) and ok


def _windows_send_key_event(key: str, *, down: bool) -> bool:
    if sys.platform != "win32":
        return False
    virtual_key = _windows_virtual_key(key)
    if virtual_key is None:
        return False
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.keybd_event.argtypes = [
        ctypes.c_ubyte,
        ctypes.c_ubyte,
        ctypes.c_uint,
        ctypes.c_ulong,
    ]
    flags = 0 if down else 0x0002
    user32.keybd_event(virtual_key, 0, flags, 0)
    return True


def _windows_post_key_event(hwnd: int, key: str, *, down: bool) -> bool:
    if sys.platform != "win32" or hwnd <= 0:
        return False
    import ctypes
    from ctypes import wintypes

    virtual_key = _windows_virtual_key(key)
    if virtual_key is None:
        return False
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
    message = 0x0100 if down else 0x0101
    lparam = 1 if down else 0xC0000001
    return bool(user32.PostMessageW(wintypes.HWND(hwnd), message, virtual_key, lparam))


def _windows_virtual_key(key: str) -> int | None:
    normalized = str(key).strip().lower().replace("control", "ctrl")
    aliases = {
        "backspace": 0x08,
        "tab": 0x09,
        "enter": 0x0D,
        "return": 0x0D,
        "shift": 0x10,
        "ctrl": 0x11,
        "alt": 0x12,
        "pause": 0x13,
        "capslock": 0x14,
        "esc": 0x1B,
        "escape": 0x1B,
        "space": 0x20,
        "page_up": 0x21,
        "pgup": 0x21,
        "page_down": 0x22,
        "pgdn": 0x22,
        "end": 0x23,
        "home": 0x24,
        "left": 0x25,
        "up": 0x26,
        "right": 0x27,
        "down": 0x28,
        "insert": 0x2D,
        "delete": 0x2E,
        "del": 0x2E,
        "win": 0x5B,
        "windows": 0x5B,
    }
    for number in range(10):
        aliases[f"num{number}"] = 0x60 + number
        aliases[f"numpad{number}"] = 0x60 + number
        aliases[f"num_{number}"] = 0x60 + number
        aliases[f"numpad_{number}"] = 0x60 + number
    if normalized in aliases:
        return aliases[normalized]
    if normalized.startswith("f") and normalized[1:].isdigit():
        number = int(normalized[1:])
        if 1 <= number <= 12:
            return 0x70 + number - 1
    if len(normalized) == 1:
        char = normalized.upper()
        if "A" <= char <= "Z" or "0" <= char <= "9":
            return ord(char)
    return None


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
