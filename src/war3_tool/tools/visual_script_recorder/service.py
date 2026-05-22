from __future__ import annotations

import json
import queue
import shutil
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCRIPT_VERSION = "1.0"
DEFAULT_CROP_SIZE = 96
DEFAULT_THRESHOLD = 0.82
DEFAULT_TIMEOUT_MS = 2000
DEFAULT_RETRY_MS = 100
DEFAULT_SETTINGS = {
    "stop_hotkey": "esc",
    "default_timeout_ms": DEFAULT_TIMEOUT_MS,
    "default_retry_ms": DEFAULT_RETRY_MS,
}

CLICK_ANCHOR = "click_anchor"
PRESS_KEY = "press_key"
HOTKEY = "hotkey"
WAIT = "wait"
WAIT_IMAGE = "wait_image"
SCROLL = "scroll"

TIMEOUT_NEXT = "next"
TIMEOUT_STOP = "stop"
TIMEOUT_RETRY_STEP = "retry_step"
TIMEOUT_POLICIES = {TIMEOUT_NEXT, TIMEOUT_STOP, TIMEOUT_RETRY_STEP}

EDGE_SUCCESS = "success"
EDGE_TIMEOUT = "timeout"

MATCH_TEMPLATE = "template"
MATCH_ORB = "orb"
MATCH_TEMPLATE_ORB = "template_orb"


class OptionalDependencyError(RuntimeError):
    """Raised when an optional runtime dependency is required but missing."""


class PlaybackStoppedError(RuntimeError):
    """Raised when playback is stopped by the user."""


class PlaybackError(RuntimeError):
    """Raised when a playback action cannot be completed safely."""


@dataclass(frozen=True, slots=True)
class ScreenFrame:
    image: Any
    origin: tuple[int, int] = (0, 0)


@dataclass(frozen=True, slots=True)
class MatchResult:
    found: bool
    confidence: float
    bbox: tuple[int, int, int, int] | None = None
    click_point: tuple[int, int] | None = None
    method: str = MATCH_TEMPLATE
    message: str = ""

    @property
    def absolute_click_point(self) -> tuple[int, int] | None:
        return self.click_point


@dataclass(slots=True)
class VisualAnchor:
    id: str
    name: str
    image_path: str
    crop_size: tuple[int, int]
    click_offset_ratio: tuple[float, float]
    match_method: str = MATCH_TEMPLATE_ORB
    threshold: float = DEFAULT_THRESHOLD

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["crop_size"] = list(self.crop_size)
        data["click_offset_ratio"] = list(self.click_offset_ratio)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VisualAnchor:
        return cls(
            id=str(data["id"]),
            name=str(data.get("name") or data["id"]),
            image_path=str(data["image_path"]),
            crop_size=_pair(data.get("crop_size"), (DEFAULT_CROP_SIZE, DEFAULT_CROP_SIZE)),
            click_offset_ratio=_float_pair(data.get("click_offset_ratio"), (0.5, 0.5)),
            match_method=str(data.get("match_method") or MATCH_TEMPLATE_ORB),
            threshold=float(data.get("threshold", DEFAULT_THRESHOLD)),
        )


@dataclass(slots=True)
class RecordedAction:
    type: str
    delay_ms: int = 0
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    retry_ms: int = DEFAULT_RETRY_MS
    timeout_policy: str = TIMEOUT_NEXT
    timeout_target_index: int | None = None
    anchor_id: str | None = None
    button: str | None = None
    key: str | None = None
    keys: list[str] = field(default_factory=list)
    amount: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data = {}
        for key, value in asdict(self).items():
            if value is None or value == []:
                continue
            if key == "delay_ms" and value == 0:
                continue
            data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RecordedAction:
        return cls(
            type=str(data["type"]),
            delay_ms=int(data.get("delay_ms", 0)),
            timeout_ms=int(data.get("timeout_ms", DEFAULT_TIMEOUT_MS)),
            retry_ms=int(data.get("retry_ms", DEFAULT_RETRY_MS)),
            timeout_policy=_normalize_timeout_policy(data.get("timeout_policy")),
            timeout_target_index=_optional_int(data.get("timeout_target_index")),
            anchor_id=data.get("anchor_id"),
            button=data.get("button"),
            key=data.get("key"),
            keys=list(data.get("keys", [])),
            amount=data.get("amount"),
        )


@dataclass(slots=True)
class VisualScript:
    version: str = SCRIPT_VERSION
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    anchors: list[VisualAnchor] = field(default_factory=list)
    actions: list[RecordedAction] = field(default_factory=list)
    workflow: dict[str, Any] = field(default_factory=lambda: {"nodes": [], "edges": []})
    settings: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SETTINGS))

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "created_at": self.created_at,
            "anchors": [anchor.to_dict() for anchor in self.anchors],
            "actions": [action.to_dict() for action in self.actions],
            "workflow": self.workflow,
            "settings": self.settings,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VisualScript:
        settings = dict(DEFAULT_SETTINGS)
        settings.update(data.get("settings", {}))
        return cls(
            version=str(data.get("version") or SCRIPT_VERSION),
            created_at=str(data.get("created_at") or datetime.now(UTC).isoformat()),
            anchors=[VisualAnchor.from_dict(item) for item in data.get("anchors", [])],
            actions=[RecordedAction.from_dict(item) for item in data.get("actions", [])],
            workflow=data.get("workflow") or {"nodes": [], "edges": []},
            settings=settings,
        )


def save_script(script: VisualScript, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(script.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_script(path: str | Path) -> VisualScript:
    return VisualScript.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def has_admin_privileges() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def build_linear_workflow(script: VisualScript) -> dict[str, Any]:
    nodes = []
    edges = []
    for index, action in enumerate(script.actions):
        node_id = action_node_id(index)
        nodes.append(
            {
                "id": node_id,
                "action_index": index,
                "name": action_label(action, script.anchors, index),
                "x": index * 240,
                "y": 0,
            }
        )
        if index + 1 < len(script.actions):
            edges.append(
                {
                    "source": node_id,
                    "target": action_node_id(index + 1),
                    "kind": EDGE_SUCCESS,
                }
            )
        if action.timeout_policy == TIMEOUT_RETRY_STEP and action.timeout_target_index is not None:
            edges.append(
                {
                    "source": node_id,
                    "target": action_node_id(action.timeout_target_index),
                    "kind": EDGE_TIMEOUT,
                }
            )
    return {"nodes": nodes, "edges": edges}


def action_node_id(index: int) -> str:
    return f"action_{index + 1}"


def action_label(
    action: RecordedAction,
    anchors: list[VisualAnchor],
    index: int,
) -> str:
    prefix = f"{index + 1}. {action.type}"
    if action.anchor_id:
        anchor_name = anchor_display_name(action.anchor_id, anchors)
        return f"{prefix}: {anchor_name}"
    if action.key:
        return f"{prefix}: {action.key}"
    if action.keys:
        return f"{prefix}: {'+'.join(action.keys)}"
    if action.amount is not None:
        return f"{prefix}: {action.amount}"
    return prefix


def anchor_display_name(anchor_id: str, anchors: list[VisualAnchor]) -> str:
    for anchor in anchors:
        if anchor.id == anchor_id:
            return anchor.name or anchor.id
    return anchor_id


def copy_project_assets(
    script: VisualScript,
    source_project_dir: Path,
    target_project_dir: Path,
) -> None:
    anchor_dir = target_project_dir / "anchors"
    anchor_dir.mkdir(parents=True, exist_ok=True)
    for anchor in script.anchors:
        source = resolve_anchor_image_path(anchor, source_project_dir)
        target = anchor_dir / Path(anchor.image_path).name
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)
        anchor.image_path = target.relative_to(target_project_dir).as_posix()


def create_anchor_from_screenshot(
    image: Any,
    click_point: tuple[int, int],
    anchor_dir: str | Path,
    *,
    crop_size: int | tuple[int, int] = DEFAULT_CROP_SIZE,
    name: str | None = None,
    threshold: float = DEFAULT_THRESHOLD,
    match_method: str = MATCH_TEMPLATE_ORB,
) -> VisualAnchor:
    cv2 = _require_cv2()
    width, height = _normalize_size(crop_size)
    crop, offset_ratio = crop_around_point(image, click_point, (width, height))
    anchor_id = uuid.uuid4().hex[:10]
    anchor_name = name or f"anchor_{anchor_id}"
    target_dir = Path(anchor_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    image_name = f"{_safe_file_stem(anchor_name)}_{anchor_id}.png"
    image_path = target_dir / image_name
    if not cv2.imwrite(str(image_path), crop):
        raise OSError(f"Failed to write anchor image: {image_path}")
    return VisualAnchor(
        id=anchor_id,
        name=anchor_name,
        image_path=image_path.name,
        crop_size=(int(crop.shape[1]), int(crop.shape[0])),
        click_offset_ratio=offset_ratio,
        match_method=match_method,
        threshold=threshold,
    )


def crop_around_point(
    image: Any,
    click_point: tuple[int, int],
    crop_size: tuple[int, int],
) -> tuple[Any, tuple[float, float]]:
    x, y = click_point
    crop_width, crop_height = crop_size
    image_height, image_width = image.shape[:2]
    left = max(0, min(int(x) - crop_width // 2, max(0, image_width - crop_width)))
    top = max(0, min(int(y) - crop_height // 2, max(0, image_height - crop_height)))
    right = min(image_width, left + crop_width)
    bottom = min(image_height, top + crop_height)
    crop = image[top:bottom, left:right].copy()
    actual_width = max(1, right - left)
    actual_height = max(1, bottom - top)
    offset_ratio = (
        _clamp((int(x) - left) / actual_width, 0.0, 1.0),
        _clamp((int(y) - top) / actual_height, 0.0, 1.0),
    )
    return crop, offset_ratio


def click_point_from_match(
    bbox: tuple[int, int, int, int],
    click_offset_ratio: tuple[float, float],
) -> tuple[int, int]:
    left, top, width, height = bbox
    ratio_x, ratio_y = click_offset_ratio
    return (round(left + width * ratio_x), round(top + height * ratio_y))


def point_in_regions(
    point: tuple[int, int],
    regions: list[tuple[int, int, int, int]],
) -> bool:
    x, y = point
    for left, top, width, height in regions:
        if left <= x <= left + width and top <= y <= top + height:
            return True
    return False


def capture_screen(region: dict[str, int] | None = None) -> ScreenFrame:
    try:
        import mss
        import numpy as np
    except ImportError as exc:
        raise OptionalDependencyError("mss and numpy are required for screen capture.") from exc

    cv2 = _require_cv2()
    with mss.mss() as screen:
        monitor = region or screen.monitors[0]
        shot = screen.grab(monitor)
        image = cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)
        return ScreenFrame(image=image, origin=(int(monitor["left"]), int(monitor["top"])))


def resolve_anchor_image_path(anchor: VisualAnchor, project_dir: str | Path | None = None) -> Path:
    raw_path = Path(anchor.image_path)
    if raw_path.is_absolute():
        return raw_path
    if project_dir is None:
        return raw_path
    project_path = Path(project_dir)
    direct = project_path / raw_path
    if direct.exists():
        return direct
    return project_path / "anchors" / raw_path.name


def load_anchor_image(anchor: VisualAnchor, project_dir: str | Path | None = None) -> Any:
    cv2 = _require_cv2()
    image_path = resolve_anchor_image_path(anchor, project_dir)
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(f"Anchor image not found or unreadable: {image_path}")
    return image


def match_anchor(
    screen_image: Any,
    anchor: VisualAnchor,
    *,
    project_dir: str | Path | None = None,
) -> MatchResult:
    template = load_anchor_image(anchor, project_dir)
    method = anchor.match_method
    if method in {MATCH_TEMPLATE, MATCH_TEMPLATE_ORB}:
        result = match_template(screen_image, template, anchor.click_offset_ratio, anchor.threshold)
        if result.found or method == MATCH_TEMPLATE:
            return result
    if method in {MATCH_ORB, MATCH_TEMPLATE_ORB}:
        return match_orb(screen_image, template, anchor.click_offset_ratio, anchor.threshold)
    return MatchResult(False, 0.0, method=method, message=f"Unknown match method: {method}")


def match_template(
    screen_image: Any,
    template_image: Any,
    click_offset_ratio: tuple[float, float] = (0.5, 0.5),
    threshold: float = DEFAULT_THRESHOLD,
) -> MatchResult:
    cv2 = _require_cv2()
    template_is_too_large = (
        screen_image.shape[0] < template_image.shape[0]
        or screen_image.shape[1] < template_image.shape[1]
    )
    if template_is_too_large:
        return MatchResult(
            False,
            0.0,
            method=MATCH_TEMPLATE,
            message="Template is larger than screen.",
        )

    screen_gray = cv2.cvtColor(screen_image, cv2.COLOR_BGR2GRAY)
    template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)
    use_sqdiff = float(template_gray.std()) < 1.0
    cv_method = cv2.TM_SQDIFF_NORMED if use_sqdiff else cv2.TM_CCOEFF_NORMED
    values = cv2.matchTemplate(screen_gray, template_gray, cv_method)
    min_value, max_value, min_location, max_location = cv2.minMaxLoc(values)
    confidence = 1.0 - float(min_value) if use_sqdiff else float(max_value)
    top_left = min_location if use_sqdiff else max_location
    width = int(template_image.shape[1])
    height = int(template_image.shape[0])
    bbox = (int(top_left[0]), int(top_left[1]), width, height)
    found = confidence >= threshold
    return MatchResult(
        found=found,
        confidence=confidence,
        bbox=bbox if found else None,
        click_point=click_point_from_match(bbox, click_offset_ratio) if found else None,
        method=MATCH_TEMPLATE,
        message="" if found else f"Template confidence {confidence:.3f} below {threshold:.3f}.",
    )


def match_orb(
    screen_image: Any,
    template_image: Any,
    click_offset_ratio: tuple[float, float] = (0.5, 0.5),
    threshold: float = 0.35,
    *,
    min_matches: int = 8,
) -> MatchResult:
    cv2 = _require_cv2()
    import numpy as np

    screen_gray = cv2.cvtColor(screen_image, cv2.COLOR_BGR2GRAY)
    template_gray = cv2.cvtColor(template_image, cv2.COLOR_BGR2GRAY)
    detector = cv2.ORB_create(nfeatures=1200)
    template_points, template_desc = detector.detectAndCompute(template_gray, None)
    screen_points, screen_desc = detector.detectAndCompute(screen_gray, None)
    if template_desc is None or screen_desc is None:
        return MatchResult(False, 0.0, method=MATCH_ORB, message="Not enough image features.")

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    matches = sorted(matcher.match(template_desc, screen_desc), key=lambda item: item.distance)
    good_matches = [item for item in matches if item.distance <= 72][:60]
    if len(good_matches) < min_matches:
        return MatchResult(
            False,
            len(good_matches) / min_matches,
            method=MATCH_ORB,
            message="Not enough ORB matches.",
        )

    source_points = np.float32(
        [template_points[item.queryIdx].pt for item in good_matches]
    ).reshape(-1, 1, 2)
    target_points = np.float32(
        [screen_points[item.trainIdx].pt for item in good_matches]
    ).reshape(-1, 1, 2)
    homography, mask = cv2.findHomography(source_points, target_points, cv2.RANSAC, 5.0)
    if homography is None or mask is None:
        return MatchResult(False, 0.0, method=MATCH_ORB, message="ORB homography failed.")

    inliers = int(mask.sum())
    confidence = min(1.0, inliers / max(min_matches, len(good_matches) * 0.65))
    height, width = template_gray.shape
    corners = np.float32([[0, 0], [width, 0], [width, height], [0, height]]).reshape(-1, 1, 2)
    projected = cv2.perspectiveTransform(corners, homography).reshape(-1, 2)
    left, top = projected.min(axis=0)
    right, bottom = projected.max(axis=0)
    bbox = (
        max(0, round(float(left))),
        max(0, round(float(top))),
        max(1, round(float(right - left))),
        max(1, round(float(bottom - top))),
    )
    found = confidence >= threshold
    return MatchResult(
        found=found,
        confidence=confidence,
        bbox=bbox if found else None,
        click_point=click_point_from_match(bbox, click_offset_ratio) if found else None,
        method=MATCH_ORB,
        message="" if found else f"ORB confidence {confidence:.3f} below {threshold:.3f}.",
    )


def dry_run_script(
    script: VisualScript,
    screen_frame: ScreenFrame,
    *,
    project_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    anchors = {anchor.id: anchor for anchor in script.anchors}
    results: list[dict[str, Any]] = []
    for index, action in enumerate(script.actions):
        result: dict[str, Any] = {"index": index, "type": action.type, "ok": True}
        if action.type in {CLICK_ANCHOR, WAIT_IMAGE}:
            if action.anchor_id is None or action.anchor_id not in anchors:
                result.update(ok=False, message="Missing anchor.")
            else:
                match = match_anchor(
                    screen_frame.image,
                    anchors[action.anchor_id],
                    project_dir=project_dir,
                )
                result.update(
                    ok=match.found,
                    confidence=match.confidence,
                    method=match.method,
                    click_point=_add_points(match.click_point, screen_frame.origin)
                    if match.click_point
                    else None,
                    message=match.message,
                )
        results.append(result)
    return results


def playback_script(
    script: VisualScript,
    *,
    project_dir: str | Path | None = None,
    screen_provider: Callable[[], ScreenFrame] = capture_screen,
    input_controller: Any | None = None,
    stop_event: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
    dry_run: bool = False,
) -> None:
    controller = input_controller or InputController()
    local_stop = stop_event or threading.Event()
    stop_listener = _start_stop_listener(local_stop, script.settings.get("stop_hotkey", "esc"))
    anchors = {anchor.id: anchor for anchor in script.anchors}
    try:
        index = 0
        executed_steps = 0
        max_steps = max(1000, len(script.actions) * 100)
        while index < len(script.actions):
            executed_steps += 1
            if executed_steps > max_steps:
                raise PlaybackError("Playback stopped because the workflow appears to be looping.")
            action = script.actions[index]
            step_number = index + 1
            _raise_if_stopped(local_stop)
            if action.delay_ms > 0:
                _sleep_ms(action.delay_ms, local_stop)
            if action.type == WAIT:
                _sleep_ms(action.timeout_ms, local_stop)
                index += 1
            elif action.type == PRESS_KEY and action.key:
                _log(on_log, f"{step_number}: press {action.key}")
                if not dry_run:
                    controller.press_key(action.key)
                index += 1
            elif action.type == HOTKEY and action.keys:
                _log(on_log, f"{step_number}: hotkey {'+'.join(action.keys)}")
                if not dry_run:
                    controller.hotkey(action.keys)
                index += 1
            elif action.type == SCROLL:
                amount = int(action.amount or 0)
                _log(on_log, f"{step_number}: scroll {amount}")
                if not dry_run:
                    controller.scroll(amount)
                index += 1
            elif action.type in {CLICK_ANCHOR, WAIT_IMAGE}:
                if action.anchor_id is None or action.anchor_id not in anchors:
                    raise PlaybackError(f"Action {step_number} references a missing anchor.")
                try:
                    point = _wait_for_anchor(
                        anchors[action.anchor_id],
                        action.timeout_ms,
                        action.retry_ms,
                        screen_provider,
                        project_dir,
                        local_stop,
                    )
                except PlaybackError as exc:
                    index = _next_index_after_timeout(
                        index,
                        action,
                        len(script.actions),
                        on_log,
                        exc,
                    )
                    continue
                _log(on_log, f"{step_number}: found anchor at {point}")
                if action.type == CLICK_ANCHOR and not dry_run:
                    controller.click(point, action.button or "left")
                index += 1
            else:
                raise PlaybackError(f"Unsupported action type: {action.type}")
    finally:
        if stop_listener is not None:
            stop_listener.stop()


def _next_index_after_timeout(
    current_index: int,
    action: RecordedAction,
    action_count: int,
    on_log: Callable[[str], None] | None,
    error: PlaybackError,
) -> int:
    policy = _normalize_timeout_policy(action.timeout_policy)
    if policy == TIMEOUT_STOP:
        raise error
    if policy == TIMEOUT_RETRY_STEP:
        target = action.timeout_target_index
        if target is None or target < 0 or target >= action_count:
            message = f"Invalid timeout target step for action {current_index + 1}."
            raise PlaybackError(message) from error
        _log(on_log, f"{current_index + 1}: timeout, jumping to step {target + 1}.")
        return target
    _log(on_log, f"{current_index + 1}: timeout, continuing to next step.")
    return current_index + 1


class InputController:
    def __init__(self) -> None:
        try:
            from pynput import keyboard, mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for local playback.") from exc
        self._keyboard_module = keyboard
        self._mouse_module = mouse
        self._keyboard = keyboard.Controller()
        self._mouse = mouse.Controller()

    def press_key(self, key: str) -> None:
        resolved = self._resolve_key(key)
        self._keyboard.press(resolved)
        self._keyboard.release(resolved)

    def hotkey(self, keys: list[str]) -> None:
        resolved = [self._resolve_key(key) for key in keys]
        for key in resolved:
            self._keyboard.press(key)
        for key in reversed(resolved):
            self._keyboard.release(key)

    def click(self, point: tuple[int, int], button: str = "left") -> None:
        self._mouse.position = point
        self._mouse.click(self._resolve_button(button))

    def scroll(self, amount: int) -> None:
        self._mouse.scroll(0, amount)

    def _resolve_key(self, raw_value: str) -> Any:
        value = raw_value.lower()
        if len(raw_value) == 1:
            return raw_value
        return getattr(self._keyboard_module.Key, value, raw_value)

    def _resolve_button(self, raw_value: str) -> Any:
        return getattr(self._mouse_module.Button, raw_value.lower(), self._mouse_module.Button.left)


class RecorderSession:
    def __init__(
        self,
        project_dir: str | Path,
        *,
        crop_size: int = DEFAULT_CROP_SIZE,
        on_change: Callable[[VisualScript], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        emergency_stop_key: str | None = None,
        emergency_stop_combo: set[str] | None = None,
        on_stop_requested: Callable[[], None] | None = None,
        ignored_regions: Callable[[], list[tuple[int, int, int, int]]] | None = None,
    ) -> None:
        self.project_dir = Path(project_dir)
        self.anchor_dir = self.project_dir / "anchors"
        self.crop_size = crop_size
        self.on_change = on_change
        self.on_log = on_log
        self.emergency_stop_key = emergency_stop_key.lower() if emergency_stop_key else None
        self.emergency_stop_combo = emergency_stop_combo or set()
        self.on_stop_requested = on_stop_requested
        self.ignored_regions = ignored_regions
        self.script = VisualScript()
        self._mouse_listener: Any | None = None
        self._keyboard_listener: Any | None = None
        self._polling_stop = threading.Event()
        self._polling_thread: threading.Thread | None = None
        self._low_level_hook_thread: threading.Thread | None = None
        self._low_level_hook_thread_id: int | None = None
        self._low_level_hook_handle: int | None = None
        self._low_level_hook_proc: Any | None = None
        self._raw_input_thread: threading.Thread | None = None
        self._raw_input_thread_id: int | None = None
        self._raw_input_window: int | None = None
        self._raw_input_wnd_proc: Any | None = None
        self._capture_queue: queue.Queue[tuple[int, int, str, str] | None] = queue.Queue()
        self._capture_worker: threading.Thread | None = None
        self._started_at = 0.0
        self._last_action_at = 0.0
        self._last_click_at = 0.0
        self._last_click_point: tuple[int, int] | None = None
        self._pressed_keys: set[str] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        try:
            from pynput import keyboard, mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for recording input.") from exc
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.anchor_dir.mkdir(parents=True, exist_ok=True)
        self._started_at = time.monotonic()
        self._last_action_at = self._started_at
        self._polling_stop.clear()
        self._capture_queue = queue.Queue()
        self._capture_worker = threading.Thread(
            target=self._process_capture_queue,
            name="visual-recorder-capture-worker",
            daemon=True,
        )
        self._capture_worker.start()
        self._mouse_listener = mouse.Listener(on_click=self._on_click, on_scroll=self._on_scroll)
        self._keyboard_listener = keyboard.Listener(
            on_press=self._on_key_press,
            on_release=self._on_key_release,
        )
        self._mouse_listener.start()
        self._keyboard_listener.start()
        self._log_windows_privilege_state()
        self._start_raw_input_backend()
        self._start_low_level_mouse_hook_backend()
        self._start_polling_mouse_backend()
        _log(self.on_log, "Recording started.")

    def stop(self) -> VisualScript:
        self._polling_stop.set()
        self._stop_raw_input_backend()
        self._stop_low_level_mouse_hook_backend()
        for listener in (self._mouse_listener, self._keyboard_listener):
            if listener is not None:
                listener.stop()
        if self._polling_thread is not None:
            self._polling_thread.join(timeout=1.0)
        self._capture_queue.put(None)
        if self._capture_worker is not None:
            self._capture_worker.join(timeout=5.0)
        self._mouse_listener = None
        self._keyboard_listener = None
        self._polling_thread = None
        self._low_level_hook_thread = None
        self._low_level_hook_handle = None
        self._low_level_hook_proc = None
        self._raw_input_thread = None
        self._raw_input_window = None
        self._raw_input_wnd_proc = None
        self._capture_worker = None
        _log(self.on_log, "Recording stopped.")
        return self.script

    def _on_click(self, x: int, y: int, button: Any, pressed: bool) -> None:
        if not pressed:
            return
        button_name = getattr(button, "name", button)
        self._capture_mouse_click(int(x), int(y), str(button_name), source="hook")

    def _capture_mouse_click(self, x: int, y: int, button: str, *, source: str) -> None:
        _log(self.on_log, f"Raw click ({source}): ({x}, {y}), button={button}")
        if self._is_ignored_point(int(x), int(y)):
            _log(
                self.on_log,
                f"Ignored click inside recorder control window: ({x}, {y}).",
            )
            return
        if self._is_duplicate_click(x, y):
            return
        self._capture_queue.put((x, y, button, source))

    def _is_duplicate_click(self, x: int, y: int) -> bool:
        now = time.monotonic()
        last_point = self._last_click_point
        if (
            last_point is not None
            and now - self._last_click_at < 0.18
            and abs(last_point[0] - x) <= 3
            and abs(last_point[1] - y) <= 3
        ):
            return True
        self._last_click_at = now
        self._last_click_point = (x, y)
        return False

    def _start_polling_mouse_backend(self) -> None:
        if sys.platform != "win32":
            _log(self.on_log, "Polling mouse backend skipped: non-Windows platform.")
            return
        self._polling_thread = threading.Thread(
            target=self._poll_mouse_buttons,
            name="visual-recorder-mouse-poll",
            daemon=True,
        )
        self._polling_thread.start()
        _log(self.on_log, "Windows polling mouse backend started.")

    def _log_windows_privilege_state(self) -> None:
        if sys.platform != "win32":
            return
        import ctypes

        try:
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001 - best-effort diagnostic only.
            is_admin = False
        _log(self.on_log, f"Windows admin privilege: {is_admin}.")

    def _start_raw_input_backend(self) -> None:
        if sys.platform != "win32":
            return
        self._raw_input_thread = threading.Thread(
            target=self._run_raw_input_backend_safely,
            name="visual-recorder-raw-input",
            daemon=True,
        )
        self._raw_input_thread.start()

    def _stop_raw_input_backend(self) -> None:
        if sys.platform != "win32" or self._raw_input_thread_id is None:
            return
        import ctypes

        ctypes.windll.user32.PostThreadMessageW(self._raw_input_thread_id, 0x0012, 0, 0)

    def _run_raw_input_backend_safely(self) -> None:
        try:
            self._run_raw_input_backend()
        except Exception as exc:  # noqa: BLE001 - backend diagnostics must reach the UI log.
            _log(self.on_log, f"Windows Raw Input backend crashed: {exc}")

    def _run_raw_input_backend(self) -> None:
        import ctypes
        from ctypes import wintypes

        wm_input = 0x00FF
        rid_input = 0x10000003
        ridev_inputsink = 0x00000100
        rim_type_mouse = 0
        ri_mouse_left_button_down = 0x0001
        ri_mouse_right_button_down = 0x0004
        ri_mouse_middle_button_down = 0x0010
        hwnd_message = wintypes.HWND(-3)
        lresult = ctypes.c_ssize_t
        handle = wintypes.HANDLE

        class RawInputDevice(ctypes.Structure):
            _fields_ = [
                ("usUsagePage", wintypes.USHORT),
                ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD),
                ("hwndTarget", wintypes.HWND),
            ]

        class RawInputHeader(ctypes.Structure):
            _fields_ = [
                ("dwType", wintypes.DWORD),
                ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE),
                ("wParam", wintypes.WPARAM),
            ]

        class RawMouseButtons(ctypes.Structure):
            _fields_ = [
                ("usButtonFlags", wintypes.USHORT),
                ("usButtonData", wintypes.USHORT),
            ]

        class RawMouseButtonUnion(ctypes.Union):
            _fields_ = [
                ("ulButtons", wintypes.ULONG),
                ("buttons", RawMouseButtons),
            ]

        class RawMouse(ctypes.Structure):
            _anonymous_ = ("button_union",)
            _fields_ = [
                ("usFlags", wintypes.USHORT),
                ("button_union", RawMouseButtonUnion),
                ("ulRawButtons", wintypes.ULONG),
                ("lLastX", wintypes.LONG),
                ("lLastY", wintypes.LONG),
                ("ulExtraInformation", wintypes.ULONG),
            ]

        class RawInputData(ctypes.Union):
            _fields_ = [("mouse", RawMouse)]

        class RawInput(ctypes.Structure):
            _fields_ = [("header", RawInputHeader), ("data", RawInputData)]

        class Point(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        wnd_proc_type = ctypes.WINFUNCTYPE(
            lresult,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )

        class WindowClass(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", wnd_proc_type),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", handle),
                ("hCursor", handle),
                ("hbrBackground", handle),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", handle),
            ]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.DefWindowProcW.restype = lresult
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            handle,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.GetRawInputData.argtypes = [
            handle,
            wintypes.UINT,
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.UINT),
            wintypes.UINT,
        ]
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        hinstance = kernel32.GetModuleHandleW(None)
        self._raw_input_thread_id = kernel32.GetCurrentThreadId()

        def get_cursor_position() -> tuple[int, int]:
            point = Point()
            user32.GetCursorPos(ctypes.byref(point))
            return (int(point.x), int(point.y))

        def handle_raw_input(lparam: int) -> None:
            size = wintypes.UINT(0)
            header_size = ctypes.sizeof(RawInputHeader)
            user32.GetRawInputData(lparam, rid_input, None, ctypes.byref(size), header_size)
            if size.value == 0:
                return
            buffer = ctypes.create_string_buffer(size.value)
            read = user32.GetRawInputData(
                lparam,
                rid_input,
                buffer,
                ctypes.byref(size),
                header_size,
            )
            if read != size.value:
                return
            raw_input = ctypes.cast(buffer, ctypes.POINTER(RawInput)).contents
            if raw_input.header.dwType != rim_type_mouse:
                return
            button_flags = int(raw_input.data.mouse.buttons.usButtonFlags)
            event_to_button = {
                ri_mouse_left_button_down: "left",
                ri_mouse_right_button_down: "right",
                ri_mouse_middle_button_down: "middle",
            }
            for flag, button in event_to_button.items():
                if button_flags & flag:
                    x, y = get_cursor_position()
                    self._capture_mouse_click(x, y, button, source="rawinput")

        def wnd_proc(hwnd: int, message: int, wparam: int, lparam: int) -> int:
            if message == wm_input:
                handle_raw_input(lparam)
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        class_name = f"War3ToolRawInput{uuid.uuid4().hex}"
        self._raw_input_wnd_proc = wnd_proc_type(wnd_proc)
        window_class = WindowClass(
            ctypes.sizeof(WindowClass),
            0,
            self._raw_input_wnd_proc,
            0,
            0,
            hinstance,
            None,
            None,
            None,
            None,
            class_name,
            None,
        )
        if not user32.RegisterClassExW(ctypes.byref(window_class)):
            _log(
                self.on_log,
                f"Windows Raw Input backend failed to register window class: "
                f"{ctypes.get_last_error()}",
            )
            return
        hwnd = user32.CreateWindowExW(
            0,
            class_name,
            class_name,
            0,
            0,
            0,
            0,
            0,
            hwnd_message,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            _log(
                self.on_log,
                f"Windows Raw Input backend failed to create window: {ctypes.get_last_error()}",
            )
            return
        self._raw_input_window = int(hwnd)
        device = RawInputDevice(0x01, 0x02, ridev_inputsink, hwnd)
        if not user32.RegisterRawInputDevices(
            ctypes.byref(device),
            1,
            ctypes.sizeof(RawInputDevice),
        ):
            _log(
                self.on_log,
                f"Windows Raw Input backend failed to register mouse device: "
                f"{ctypes.get_last_error()}",
            )
            user32.DestroyWindow(hwnd)
            return
        _log(self.on_log, "Windows Raw Input mouse backend started.")

        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        user32.DestroyWindow(hwnd)

    def _start_low_level_mouse_hook_backend(self) -> None:
        if sys.platform != "win32":
            return
        self._low_level_hook_thread = threading.Thread(
            target=self._run_low_level_mouse_hook_safely,
            name="visual-recorder-ll-mouse-hook",
            daemon=True,
        )
        self._low_level_hook_thread.start()

    def _stop_low_level_mouse_hook_backend(self) -> None:
        if sys.platform != "win32":
            return
        if self._low_level_hook_thread_id is None:
            return
        import ctypes

        ctypes.windll.user32.PostThreadMessageW(self._low_level_hook_thread_id, 0x0012, 0, 0)

    def _run_low_level_mouse_hook_safely(self) -> None:
        try:
            self._run_low_level_mouse_hook()
        except Exception as exc:  # noqa: BLE001 - backend diagnostics must reach the UI log.
            _log(self.on_log, f"Windows low-level mouse hook crashed: {exc}")

    def _run_low_level_mouse_hook(self) -> None:
        import ctypes
        from ctypes import wintypes

        wh_mouse_ll = 14
        wm_lbuttondown = 0x0201
        wm_rbuttondown = 0x0204
        wm_mbuttondown = 0x0207
        lresult = ctypes.c_ssize_t

        class Point(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class MouseHookStruct(ctypes.Structure):
            _fields_ = [
                ("pt", Point),
                ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        self._low_level_hook_thread_id = kernel32.GetCurrentThreadId()
        hook_proc_type = ctypes.WINFUNCTYPE(
            lresult,
            ctypes.c_int,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            hook_proc_type,
            wintypes.HINSTANCE,
            wintypes.DWORD,
        ]
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.CallNextHookEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.CallNextHookEx.restype = lresult

        def hook_proc(code: int, wparam: int, lparam: int) -> int:
            if code >= 0:
                event_to_button = {
                    wm_lbuttondown: "left",
                    wm_rbuttondown: "right",
                    wm_mbuttondown: "middle",
                }
                button = event_to_button.get(int(wparam))
                if button is not None:
                    info = ctypes.cast(lparam, ctypes.POINTER(MouseHookStruct)).contents
                    self._capture_mouse_click(
                        int(info.pt.x),
                        int(info.pt.y),
                        button,
                        source="llhook",
                    )
            return user32.CallNextHookEx(self._low_level_hook_handle, code, wparam, lparam)

        self._low_level_hook_proc = hook_proc_type(hook_proc)
        self._low_level_hook_handle = user32.SetWindowsHookExW(
            wh_mouse_ll,
            self._low_level_hook_proc,
            kernel32.GetModuleHandleW(None),
            0,
        )
        if not self._low_level_hook_handle:
            _log(
                self.on_log,
                f"Windows low-level mouse hook failed to start: {ctypes.get_last_error()}",
            )
            return
        _log(self.on_log, "Windows low-level mouse hook started.")

        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        user32.UnhookWindowsHookEx(self._low_level_hook_handle)

    def _poll_mouse_buttons(self) -> None:
        import ctypes
        from ctypes import wintypes

        class Point(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        user32 = ctypes.windll.user32
        buttons = {
            "left": 0x01,
            "right": 0x02,
            "middle": 0x04,
        }
        previous = {name: False for name in buttons}
        while not self._polling_stop.is_set():
            point = Point()
            user32.GetCursorPos(ctypes.byref(point))
            for name, virtual_key in buttons.items():
                is_down = bool(user32.GetAsyncKeyState(virtual_key) & 0x8000)
                if is_down and not previous[name]:
                    self._capture_mouse_click(point.x, point.y, name, source="poll")
                previous[name] = is_down
            time.sleep(0.01)

    def capture_current_cursor(self, button: str = "left") -> None:
        try:
            from pynput import mouse
        except ImportError as exc:
            raise OptionalDependencyError("pynput is required for cursor capture.") from exc
        x, y = mouse.Controller().position
        _log(self.on_log, f"Hotkey capture at cursor: ({int(x)}, {int(y)}).")
        self._capture_queue.put((int(x), int(y), button, "hotkey"))

    def _process_capture_queue(self) -> None:
        while True:
            item = self._capture_queue.get()
            if item is None:
                self._capture_queue.task_done()
                return
            x, y, button, source = item
            self.capture_click_at(x, y, button, source=source)
            self._capture_queue.task_done()

    def capture_click_at(
        self,
        x: int,
        y: int,
        button: str = "left",
        *,
        source: str = "manual",
    ) -> None:
        if self._is_ignored_point(x, y):
            _log(self.on_log, f"Ignored capture inside recorder control window: ({x}, {y}).")
            return
        try:
            screen = capture_screen()
            relative_point = (x - screen.origin[0], y - screen.origin[1])
            anchor = create_anchor_from_screenshot(
                screen.image,
                relative_point,
                self.anchor_dir,
                crop_size=self.crop_size,
                name=f"click_{len(self.script.anchors) + 1}",
            )
            anchor.image_path = f"anchors/{anchor.image_path}"
            action = RecordedAction(
                type=CLICK_ANCHOR,
                anchor_id=anchor.id,
                button=button,
                delay_ms=self._elapsed_since_last_action(),
            )
            with self._lock:
                self.script.anchors.append(anchor)
                self.script.actions.append(action)
            _log(self.on_log, f"Captured anchor ({source}): {anchor.name} at ({x}, {y})")
            self._emit_change()
        except Exception as exc:  # noqa: BLE001 - recorders must not crash input hooks.
            _log(self.on_log, f"Click capture failed: {exc}")

    def _on_key_press(self, key: Any) -> None:
        value = _key_to_string(key)
        normalized = _normalize_key_name(value)
        self._pressed_keys.add(normalized)
        if self._should_stop_for_key(normalized):
            _log(self.on_log, "Emergency stop key/combo pressed.")
            if self.on_stop_requested is not None:
                self.on_stop_requested()
            return
        if normalized in self.emergency_stop_combo:
            return
        with self._lock:
            self.script.actions.append(
                RecordedAction(
                    type=PRESS_KEY,
                    key=value,
                    delay_ms=self._elapsed_since_last_action(),
                )
            )
        _log(self.on_log, f"Captured key: {value}")
        self._emit_change()

    def _on_key_release(self, key: Any) -> None:
        self._pressed_keys.discard(_normalize_key_name(_key_to_string(key)))

    def _should_stop_for_key(self, normalized_key: str) -> bool:
        if normalized_key == self.emergency_stop_key:
            return True
        return bool(self.emergency_stop_combo and self.emergency_stop_combo <= self._pressed_keys)

    def _on_scroll(self, _x: int, _y: int, _dx: int, dy: int) -> None:
        with self._lock:
            self.script.actions.append(
                RecordedAction(
                    type=SCROLL,
                    amount=int(dy),
                    delay_ms=self._elapsed_since_last_action(),
                )
            )
        _log(self.on_log, f"Captured scroll: {dy}")
        self._emit_change()

    def _elapsed_since_last_action(self) -> int:
        now = time.monotonic()
        elapsed = max(0, round((now - self._last_action_at) * 1000))
        self._last_action_at = now
        return elapsed

    def _emit_change(self) -> None:
        if self.on_change is not None:
            self.on_change(self.script)

    def _is_ignored_point(self, x: int, y: int) -> bool:
        if self.ignored_regions is None:
            return False
        return point_in_regions((x, y), self.ignored_regions())


def _wait_for_anchor(
    anchor: VisualAnchor,
    timeout_ms: int,
    retry_ms: int,
    screen_provider: Callable[[], ScreenFrame],
    project_dir: str | Path | None,
    stop_event: threading.Event,
) -> tuple[int, int]:
    deadline = time.monotonic() + timeout_ms / 1000
    last_message = ""
    while time.monotonic() <= deadline:
        _raise_if_stopped(stop_event)
        frame = screen_provider()
        result = match_anchor(frame.image, anchor, project_dir=project_dir)
        if result.found and result.click_point is not None:
            return _add_points(result.click_point, frame.origin)
        last_message = result.message
        _sleep_ms(retry_ms, stop_event)
    raise PlaybackError(f"Anchor not found before timeout: {anchor.name}. {last_message}")


def _start_stop_listener(stop_event: threading.Event, stop_key: str) -> Any | None:
    try:
        from pynput import keyboard
    except ImportError:
        return None

    def on_press(key: Any) -> None:
        if _key_to_string(key).lower() == str(stop_key).lower():
            stop_event.set()

    listener = keyboard.Listener(on_press=on_press)
    listener.start()
    return listener


def _sleep_ms(delay_ms: int, stop_event: threading.Event) -> None:
    end_time = time.monotonic() + max(0, delay_ms) / 1000
    while time.monotonic() < end_time:
        _raise_if_stopped(stop_event)
        time.sleep(min(0.05, max(0, end_time - time.monotonic())))


def _raise_if_stopped(stop_event: threading.Event) -> None:
    if stop_event.is_set():
        raise PlaybackStoppedError("Playback stopped.")


def _require_cv2() -> Any:
    try:
        import cv2
    except ImportError as exc:
        raise OptionalDependencyError("opencv-python is required for image matching.") from exc
    return cv2


def _normalize_size(raw_value: int | tuple[int, int]) -> tuple[int, int]:
    if isinstance(raw_value, int):
        return (raw_value, raw_value)
    return (int(raw_value[0]), int(raw_value[1]))


def _pair(value: Any, fallback: tuple[int, int]) -> tuple[int, int]:
    if not value:
        return fallback
    return (int(value[0]), int(value[1]))


def _float_pair(value: Any, fallback: tuple[float, float]) -> tuple[float, float]:
    if not value:
        return fallback
    return (float(value[0]), float(value[1]))


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _normalize_timeout_policy(value: Any) -> str:
    policy = str(value or TIMEOUT_NEXT)
    return policy if policy in TIMEOUT_POLICIES else TIMEOUT_NEXT


def _safe_file_stem(raw_value: str) -> str:
    safe = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in raw_value)
    return safe.strip("_") or "anchor"


def _key_to_string(key: Any) -> str:
    char = getattr(key, "char", None)
    if char:
        return str(char)
    name = getattr(key, "name", None)
    if name:
        return str(name)
    raw_value = str(key)
    return raw_value.replace("Key.", "")


def _normalize_key_name(raw_value: str) -> str:
    value = raw_value.lower()
    aliases = {
        "ctrl_l": "ctrl",
        "ctrl_r": "ctrl",
        "alt_l": "alt",
        "alt_r": "alt",
        "shift_l": "shift",
        "shift_r": "shift",
    }
    return aliases.get(value, value)


def _add_points(point: tuple[int, int] | None, origin: tuple[int, int]) -> tuple[int, int] | None:
    if point is None:
        return None
    return (point[0] + origin[0], point[1] + origin[1])


def _log(on_log: Callable[[str], None] | None, message: str) -> None:
    if on_log is not None:
        on_log(message)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
