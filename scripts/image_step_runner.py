from __future__ import annotations

import argparse
import re
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

from war3_tool.automation import (
    AutomationStep,
    ImageAutomation,
    SearchRegion,
    SourceFrame,
    StepRunner,
    step_from_toml,
    template_target_from_step,
)
from war3_tool.tools.image_finder.service import (
    ImageFindStepConfig,
    WindowTarget,
    foreground_window,
    list_windows,
    read_image,
    resolve_template_image_dir,
    runtime_base_dir,
    window_from_handle,
)

DEFAULT_KEY_DELAY_MS = 50
_PARAM_PATTERN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
WINDOW_SIZE_FILTER_KEYS = (
    "window_min_width",
    "window_min_height",
    "window_max_width",
    "window_max_height",
)
SCHEDULE_ACTION_TYPES = {"schedule", "scheduled", "schedule_step", "scheduled_step", "timer_step"}
TIME_ANCHOR_SET_ACTION_TYPES = {"set_time_anchor", "time_anchor", "mark_time_anchor"}
TIME_ANCHOR_WAIT_ACTION_TYPES = {"wait_time_anchor", "wait_anchor", "await_time_anchor"}
LOOP_STEP_ACTION_TYPES = {"loop_step", "retry_step", "wait_step"}
SCROLL_ACTION_TYPES = {"scroll", "mouse_scroll", "wheel"}
RETRY_STEP_WITH_RECOVERY_ACTION_TYPES = {
    "retry_step_with_recovery",
    "recover_step",
    "retry_recover_step",
}
NO_POST_DELAY_ACTION_TYPES = SCHEDULE_ACTION_TYPES | TIME_ANCHOR_SET_ACTION_TYPES


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Run image automation steps one by one.")
    parser.add_argument("--hwnd", help="Target window handle, supports decimal or 0x hex.")
    parser.add_argument(
        "--pname",
        help="Target process name. Used when --hwnd is not provided.",
    )
    parser.add_argument(
        "--window-role",
        choices=("any", "current", "main", "child", "popup"),
        help="When using --pname, choose which process window to target.",
    )
    parser.add_argument("--title-contains", help="Only use windows whose title contains text.")
    parser.add_argument("--class-contains", help="Only use windows whose class contains text.")
    parser.add_argument("--window-min-width", type=int, help="Minimum target client width.")
    parser.add_argument("--window-min-height", type=int, help="Minimum target client height.")
    parser.add_argument("--window-max-width", type=int, help="Maximum target client width.")
    parser.add_argument("--window-max-height", type=int, help="Maximum target client height.")
    parser.add_argument(
        "--window-timeout-ms",
        type=int,
        help="Milliseconds to wait for the requested window to appear.",
    )
    parser.add_argument(
        "--background-click",
        action="store_true",
        help="Send click messages to the target hwnd without moving the real mouse.",
    )
    parser.add_argument(
        "--source-image",
        help="Offline screenshot image. When set, no live window/screen capture is used.",
    )
    parser.add_argument(
        "--source-region",
        help="Pixel window range inside --source-image: x,y,width,height.",
    )
    parser.add_argument(
        "--template-dir",
        help="Directory containing template images referenced by step TOML files.",
    )
    parser.add_argument(
        "--debug-dir",
        default=str(runtime_base_dir() / "asserts" / "debug_previews"),
        help="Directory for match preview screenshots.",
    )
    parser.add_argument(
        "--step",
        action="append",
        help="Step TOML path. Repeat this option to build an ordered flow.",
    )
    parser.add_argument(
        "--flow",
        help="Merged TOML flow with [steps] and [[actions]].",
    )
    parser.add_argument(
        "--action",
        action="append",
        help="Action for each --step: find, click, or move. Defaults to find.",
    )
    parser.add_argument(
        "--param",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Override a flow parameter. Repeat for multiple parameters.",
    )
    parser.add_argument("--run-step", help="Only run this step id/name. This is the default mode.")
    parser.add_argument("--all", action="store_true", help="Run the full ordered flow.")
    args = parser.parse_args()

    actions = args.action or []
    source_provider = _offline_source_provider(args.source_image, args.source_region)
    if args.flow:
        flow_path = Path(args.flow)
        template_dir = resolve_template_image_dir(args.template_dir, workflow_dir=flow_path.parent)
        steps, flow_actions, flow_groups, default_delay_ms, params, flow_config = _load_flow(
            flow_path,
            template_dir,
            overrides=_parse_param_overrides(args.param),
        )
        window_role = args.window_role or flow_config.get("window_role")
        title_contains = args.title_contains or flow_config.get("title_contains")
        class_contains = args.class_contains or flow_config.get("class_contains")
        window_timeout_ms = _int_or_default(
            args.window_timeout_ms,
            flow_config.get("window_timeout_ms"),
            0,
        )
        size_filters = _window_size_filters(args, flow_config)
        hwnd = _resolve_hwnd(
            args.hwnd,
            args.pname or flow_config.get("pname"),
            window_role,
            title_contains=title_contains,
            class_contains=class_contains,
            size_filters=size_filters,
            timeout_ms=window_timeout_ms,
        )
        automation = ImageAutomation(
            hwnd=hwnd,
            background_click=args.background_click,
            activate_on_start=hwnd is not None and source_provider is None,
            source_provider=source_provider,
        )
        if params:
            printable = ", ".join(f"{key}={value}" for key, value in sorted(params.items()))
            print(f"[params] {printable}")
        runner = StepRunner(
            automation,
            list(steps.values()),
            debug_dir=Path(args.debug_dir),
            retry_mouse_region=_retry_mouse_region(params, flow_config),
        )
        _run_flow_actions(
            automation,
            runner,
            steps,
            flow_actions,
            flow_groups,
            params,
            default_delay_ms=default_delay_ms,
            template_dir=template_dir,
            flow_dir=flow_path.parent,
            rules=_flow_rules(flow_config),
            window_context={
                "pname": args.pname or flow_config.get("pname", ""),
                "window_role": window_role or "",
                "title_contains": title_contains or "",
                "class_contains": class_contains or "",
                "window_timeout_ms": str(window_timeout_ms),
                **{key: str(value) for key, value in size_filters.items()},
            },
        )
        return

    window_timeout_ms = _int_or_default(args.window_timeout_ms, None, 0)
    size_filters = _window_size_filters(args, {})
    hwnd = _resolve_hwnd(
        args.hwnd,
        args.pname,
        args.window_role,
        title_contains=args.title_contains,
        class_contains=args.class_contains,
        size_filters=size_filters,
        timeout_ms=window_timeout_ms,
    )
    automation = ImageAutomation(
        hwnd=hwnd,
        background_click=args.background_click,
        activate_on_start=hwnd is not None and source_provider is None,
        source_provider=source_provider,
    )
    if not args.step:
        parser.error("--step is required unless --flow is provided")
    step_workflow_dir = Path(args.step[0]).parent if args.step else None
    template_dir = resolve_template_image_dir(args.template_dir, workflow_dir=step_workflow_dir)
    steps = [
        step_from_toml(
            step_path,
            template_dir=template_dir,
            action=actions[index] if index < len(actions) else "find",
        )
        for index, step_path in enumerate(args.step)
    ]
    runner = StepRunner(
        automation,
        steps,
        debug_dir=Path(args.debug_dir),
    )

    if args.all:
        results = runner.run_all()
        failed = [result for result in results if not result.ok]
        if failed:
            raise SystemExit(1)
        return

    target_step = args.run_step or steps[0].id
    result = runner.run_step(target_step)
    if not result.ok:
        raise SystemExit(1)


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _offline_source_provider(source_image: str | None, source_region: str | None):
    if not source_image:
        return None
    image = read_image(source_image)
    origin = (0, 0)
    if source_region:
        x, y, width, height = _parse_rect(source_region)
        max_width = image.shape[1]
        max_height = image.shape[0]
        left = max(0, min(max_width - 1, x))
        top = max(0, min(max_height - 1, y))
        right = max(left + 1, min(max_width, x + width))
        bottom = max(top + 1, min(max_height, y + height))
        image = image[top:bottom, left:right].copy()
        origin = (left, top)

    def provider() -> list[SourceFrame]:
        return [SourceFrame(image=image, origin=origin, method="offline")]

    return provider


def _resolve_hwnd(
    hwnd_text: str | None,
    process_name: str | None,
    window_role: str | None = None,
    *,
    current_hwnd: int | None = None,
    title_contains: str | None = None,
    class_contains: str | None = None,
    size_filters: dict[str, int] | None = None,
    timeout_ms: int = 0,
) -> int | None:
    if hwnd_text:
        return int(hwnd_text, 0)
    if not process_name:
        return None

    role = _normalize_window_role(window_role)
    timeout_s = max(0.0, timeout_ms / 1000)
    deadline = time.monotonic() + timeout_s
    matches: list[WindowTarget] = []
    available: list[WindowTarget] = []
    while True:
        windows = list_windows()
        available = [window for window in windows if _process_matches(window, process_name)]
        matches = [
            window
            for window in available
            if _window_matches_filters(window, title_contains, class_contains)
            and _window_matches_size_filters(window, size_filters)
            and _window_is_selectable(window, role)
        ]
        if matches:
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    if not matches and role == "child" and (title_contains or class_contains):
        relaxed_matches = [
            window
            for window in available
            if _window_matches_size_filters(window, size_filters)
            and _window_is_selectable(window, role)
        ]
        if relaxed_matches:
            print(
                "[target] child window filters did not match; "
                "falling back to role-based child selection."
            )
            matches = relaxed_matches
    if not matches and role == "main" and size_filters:
        minimized_matches = [
            window
            for window in available
            if window.minimized
            and _window_matches_filters(window, title_contains, class_contains)
            and _window_is_selectable(window, role)
        ]
        if minimized_matches:
            print(
                "[target] main window size is unavailable while minimized; "
                "selecting minimized main candidate for activation."
            )
            matches = minimized_matches
    if not matches:
        raise ValueError(
            "No selectable window found for "
            f"process={process_name}, role={role}, "
            f"title_contains={title_contains!r}, class_contains={class_contains!r}, "
            f"size_filters={size_filters or {}}, "
            f"timeout_ms={timeout_ms}. "
            f"Available windows: {_format_window_candidates(available)}"
        )

    selected = _select_window(
        matches,
        role,
        current_hwnd=current_hwnd,
        size_filters=size_filters,
    )
    print(f"[target] 0x{selected.hwnd:X} {selected.display_name} role={role}")
    if len(matches) > 1:
        print(f"[target] matched {len(matches)} windows, selected role={role}.")
    return selected.hwnd


def _format_window_candidates(windows: list[WindowTarget]) -> str:
    visible_windows = [window for window in windows if window.visible]
    if not visible_windows:
        return "<none visible>"
    parts = []
    for window in visible_windows[:8]:
        parts.append(
            f"0x{window.hwnd:X} title={window.title!r} "
            f"class={window.class_name!r} minimized={window.minimized} "
            f"client={window.client_size}"
        )
    if len(visible_windows) > 8:
        parts.append(f"... +{len(visible_windows) - 8} more")
    return "; ".join(parts)


def _normalize_window_role(window_role: str | None) -> str:
    role = (window_role or "any").strip().lower()
    aliases = {
        "sub": "child",
        "subwindow": "child",
        "popup": "child",
        "dialog": "child",
        "foreground": "child",
    }
    return aliases.get(role, role if role in {"any", "current", "main", "child"} else "any")


def _select_window(
    matches: list[WindowTarget],
    role: str,
    *,
    current_hwnd: int | None = None,
    size_filters: dict[str, int] | None = None,
) -> WindowTarget:
    if role == "current" and current_hwnd is not None:
        current = window_from_handle(current_hwnd)
        if current is not None and any(window.hwnd == current.hwnd for window in matches):
            return current
    if role == "main":
        return max(matches, key=_main_window_score)
    if role == "child":
        foreground = foreground_window()
        if (
            foreground is not None
            and any(window.hwnd == foreground.hwnd for window in matches)
        ):
            return foreground
        if size_filters:
            return max(matches, key=_child_window_score)
        main = max(matches, key=_main_window_score)
        children = [window for window in matches if window.hwnd != main.hwnd]
        return max(children or matches, key=_child_window_score)
    return _prefer_current_or_main(matches, current_hwnd=current_hwnd)


def _prefer_current_or_main(
    matches: list[WindowTarget],
    *,
    current_hwnd: int | None = None,
) -> WindowTarget:
    if current_hwnd is not None:
        current = window_from_handle(current_hwnd)
        if current is not None and any(window.hwnd == current.hwnd for window in matches):
            return current
    foreground = foreground_window()
    if foreground is not None and any(window.hwnd == foreground.hwnd for window in matches):
        return foreground
    return max(matches, key=_main_window_score)


def _main_window_score(window: WindowTarget) -> tuple[int, int, int, int]:
    width, height = window.client_size
    area = width * height
    title_score = 1 if window.title.strip() else 0
    class_score = 1 if "windowicon" in window.class_name.lower() else 0
    return (title_score, class_score, area, window.hwnd)


def _child_window_score(window: WindowTarget) -> tuple[int, int, int]:
    width, height = window.client_size
    area = width * height
    no_title_score = 1 if not window.title.strip() else 0
    return (area, no_title_score, window.hwnd)


def _process_matches(window: WindowTarget, process_name: str) -> bool:
    query = process_name.strip().lower()
    query_stem = query.removesuffix(".exe")
    candidate = window.process_name.strip().lower()
    candidate_stem = candidate.removesuffix(".exe")
    return query in candidate or query_stem == candidate_stem or query_stem in candidate_stem


def _window_matches_filters(
    window: WindowTarget,
    title_contains: str | None,
    class_contains: str | None,
) -> bool:
    title_filter = (title_contains or "").strip().lower()
    class_filter = (class_contains or "").strip().lower()
    if title_filter and title_filter not in window.title.lower():
        return False
    if class_filter and class_filter not in window.class_name.lower():
        return False
    return True


def _window_matches_size_filters(
    window: WindowTarget,
    size_filters: dict[str, int] | None,
) -> bool:
    if not size_filters:
        return True
    width, height = window.client_size
    min_width = size_filters.get("window_min_width")
    min_height = size_filters.get("window_min_height")
    max_width = size_filters.get("window_max_width")
    max_height = size_filters.get("window_max_height")
    if min_width is not None and width < min_width:
        return False
    if min_height is not None and height < min_height:
        return False
    if max_width is not None and width > max_width:
        return False
    if max_height is not None and height > max_height:
        return False
    return True


def _window_is_selectable(window: WindowTarget, role: str) -> bool:
    if role == "main":
        return window.visible
    return window.visible and not window.minimized and all(size > 0 for size in window.client_size)


def _parse_param_overrides(values: list[str]) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise ValueError(f"Invalid --param value, expected NAME=VALUE: {value}")
        name, raw_value = value.split("=", 1)
        name = name.strip()
        if not name:
            raise ValueError(f"Invalid --param name: {value}")
        overrides[name] = raw_value
    return overrides


def _int_or_default(*values, default: int = 0) -> int:
    fallback = default
    for value in values:
        if value is None or value == "":
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            fallback = default
    return fallback


def _optional_int(value) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def _action_delay_ms(action: dict, default_delay_ms: int) -> int:
    for key in ("delay_min", "delay_minutes"):
        value = action.get(key)
        if value not in (None, ""):
            return max(0, round(float(value) * 60_000))
    for key in ("delay_s", "delay_sec", "delay_seconds"):
        value = action.get(key)
        if value not in (None, ""):
            return max(0, round(float(value) * 1000))
    return int(action.get("delay_ms", default_delay_ms))


def _scheduled_delay_ms(action: dict, default_delay_ms: int) -> int:
    for key in ("after_min", "after_minutes", "schedule_min", "schedule_minutes"):
        value = action.get(key)
        if value not in (None, ""):
            return max(0, round(float(value) * 60_000))
    for key in ("after_s", "after_sec", "after_seconds", "schedule_s", "schedule_seconds"):
        value = action.get(key)
        if value not in (None, ""):
            return max(0, round(float(value) * 1000))
    for key in ("after_ms", "schedule_ms"):
        value = action.get(key)
        if value not in (None, ""):
            return max(0, int(value))
    return _action_delay_ms(action, default_delay_ms)


def _scheduled_payload(action: dict) -> dict:
    payload = dict(action)
    action_type = str(
        payload.get("run_type")
        or payload.get("run_action")
        or payload.get("execute")
        or "click_step"
    ).strip()
    payload["type"] = action_type
    for key in (
        "run_type",
        "run_action",
        "execute",
        "after_ms",
        "after_s",
        "after_sec",
        "after_seconds",
        "after_min",
        "after_minutes",
        "schedule_ms",
        "schedule_s",
        "schedule_seconds",
        "schedule_min",
        "schedule_minutes",
        "delay_ms",
        "delay_s",
        "delay_sec",
        "delay_seconds",
        "delay_min",
        "delay_minutes",
    ):
        payload.pop(key, None)
    return payload


def _action_keys(action: dict) -> list[str]:
    keys = action.get("keys") or action.get("key") or []
    if isinstance(keys, str):
        if "," in keys:
            return [part.strip() for part in keys.split(",") if part.strip()]
        return [part.strip() for part in keys.split() if part.strip()]
    if isinstance(keys, list):
        return [str(part).strip() for part in keys if str(part).strip()]
    return []


def _resolve_flow_path(flow: str, flow_dir: Path) -> Path:
    path = Path(flow)
    if path.is_absolute():
        return path
    candidate = flow_dir / path
    if candidate.exists():
        return candidate
    return Path.cwd() / path


def _window_size_filters(args, flow_config: dict[str, str]) -> dict[str, int]:
    filters: dict[str, int] = {}
    for key in WINDOW_SIZE_FILTER_KEYS:
        arg_name = key.replace("window_", "window_")
        value = getattr(args, arg_name, None)
        if value is None:
            value = flow_config.get(key)
        if value not in (None, ""):
            filters[key] = int(value)
    return filters


def _window_size_filters_from_mapping(*mappings: dict) -> dict[str, int]:
    filters: dict[str, int] = {}
    for key in WINDOW_SIZE_FILTER_KEYS:
        for mapping in mappings:
            value = mapping.get(key)
            if value not in (None, ""):
                filters[key] = int(value)
                break
    return filters


def _clear_window_size_filters(window_context: dict[str, str]) -> None:
    for key in WINDOW_SIZE_FILTER_KEYS:
        window_context.pop(key, None)


def _same_process_name(left: str, right: str) -> bool:
    if not left or not right:
        return False
    return left.strip().lower().removesuffix(".exe") == right.strip().lower().removesuffix(".exe")


def _load_flow(
    path: str | Path,
    template_dir: Path,
    *,
    overrides: dict[str, str] | None = None,
) -> tuple[
    dict[str, AutomationStep],
    list[dict],
    dict[str, list[dict]],
    int,
    dict[str, str],
    dict,
]:
    flow_path = Path(path)
    data = tomllib.loads(flow_path.read_text(encoding="utf-8"))
    params = _load_flow_params(data.get("params", {}), overrides or {})
    data = _render_params(data, params)
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, dict):
        raise ValueError(f"Flow TOML is missing [steps]: {flow_path}")

    steps: dict[str, AutomationStep] = {}
    for key, raw_config in raw_steps.items():
        if not isinstance(raw_config, dict):
            continue
        config = _step_config_from_mapping(raw_config, flow_path, str(key))
        steps[str(key)] = AutomationStep(
            id=str(key),
            target=template_target_from_step(config, template_dir=template_dir, name=str(key)),
            action=str(raw_config.get("action") or "click"),
            button=str(raw_config.get("button") or "left"),
            click_settle_ms=_optional_int(raw_config.get("click_settle_ms")),
        )

    flow = data.get("flow")
    flow_config: dict = {
        str(key): str(value)
        for key, value in flow.items()
        if isinstance(flow, dict) and value is not None
    }
    raw_rules = data.get("rules", [])
    if isinstance(raw_rules, list):
        flow_config["_rules"] = [dict(rule) for rule in raw_rules if isinstance(rule, dict)]
    default_delay_ms = DEFAULT_KEY_DELAY_MS
    if isinstance(flow, dict) and "default_delay_ms" in flow:
        default_delay_ms = int(flow["default_delay_ms"])
    raw_actions = data.get("actions", [])
    if not isinstance(raw_actions, list):
        raw_actions = []
    flow_actions = [dict(action) for action in raw_actions if isinstance(action, dict)]
    flow_groups = _load_flow_groups(data.get("groups", {}))
    return steps, flow_actions, flow_groups, default_delay_ms, params, flow_config


def _flow_rules(flow_config: dict) -> list[dict]:
    raw_rules = flow_config.get("_rules", [])
    if not isinstance(raw_rules, list):
        return []
    return [dict(rule) for rule in raw_rules if isinstance(rule, dict)]


def _load_flow_params(raw_params: object, overrides: dict[str, str]) -> dict[str, str]:
    params: dict[str, str] = {}
    if isinstance(raw_params, dict):
        for name, value in raw_params.items():
            if isinstance(value, dict):
                default = value.get("default", "")
                params[str(name)] = str(default)
            else:
                params[str(name)] = str(value)
    params.update({str(name): str(value) for name, value in overrides.items()})
    return params


def _render_params(value, params: dict[str, str]):
    if isinstance(value, str):
        return _render_param_string(value, params)
    if isinstance(value, list):
        return [_render_params(item, params) for item in value]
    if isinstance(value, dict):
        return {key: _render_params(item, params) for key, item in value.items()}
    return value


def _render_param_string(value: str, params: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in params:
            raise KeyError(f"Unknown flow parameter: {name}")
        return params[name]

    return _PARAM_PATTERN.sub(replace, value)


def _load_flow_groups(raw_groups: object) -> dict[str, list[dict]]:
    if not isinstance(raw_groups, dict):
        return {}
    groups: dict[str, list[dict]] = {}
    for name, actions in raw_groups.items():
        if isinstance(actions, list):
            groups[str(name)] = [dict(action) for action in actions if isinstance(action, dict)]
    return groups


class _FlowRuntime:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.timers: list[threading.Timer] = []
        self.time_anchors: dict[str, float] = {}
        self.action_visits: dict[str, int] = {}

    def schedule(self, delay_ms: int, label: str, callback) -> None:
        due_at = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.localtime(time.time() + delay_ms / 1000),
        )
        print(f"[flow] {label}: scheduled after {delay_ms} ms, due {due_at}")
        timer = threading.Timer(delay_ms / 1000, callback)
        timer.name = f"flow-timer-{label}"
        timer.daemon = False
        self.timers.append(timer)
        timer.start()

    def set_time_anchor(self, name: str, delay_ms: int, label: str) -> None:
        due_at_monotonic = time.monotonic() + delay_ms / 1000
        self.time_anchors[name] = due_at_monotonic
        due_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + delay_ms / 1000))
        print(f"[flow] {label}: set time anchor {name} after {delay_ms} ms, due {due_at}")

    def wait_time_anchor(self, name: str, label: str) -> bool:
        due_at = self.time_anchors.get(name)
        if due_at is None:
            print(f"[flow] {label}: time anchor {name} is missing")
            return False
        remaining = due_at - time.monotonic()
        if remaining > 0:
            print(f"[flow] {label}: wait time anchor {name}, remaining {remaining:.1f} s")
            time.sleep(remaining)
        else:
            print(f"[flow] {label}: time anchor {name} already reached")
        return True


def _step_config_from_mapping(
    data: dict,
    flow_path: Path,
    key: str,
) -> ImageFindStepConfig:
    template = str(data.get("template") or "").strip()
    if not template:
        raise ValueError(f"Flow TOML is missing template for [steps.{key}]: {flow_path}")

    kwargs = {
        "template": template,
        "region": str(data.get("region") or ""),
    }
    aliases = {
        "loop_count": "retry_count",
        "interval_ms": "retry_interval_ms",
    }
    for field, caster in (
        ("threshold", float),
        ("loop_count", int),
        ("interval_ms", int),
        ("min_scale", float),
        ("max_scale", float),
        ("scale_step", float),
        ("min_color_ratio", float),
        ("color_dominance", float),
    ):
        value = data.get(field)
        if value is None and field in aliases:
            value = data.get(aliases[field])
        if value is not None:
            kwargs[field] = caster(value)
    match_mode = data.get("match_mode")
    if match_mode is not None:
        kwargs["match_mode"] = str(match_mode)
    for field in ("color_check", "color_scope", "color_region"):
        value = data.get(field)
        if value not in (None, ""):
            kwargs[field] = str(value)
    return ImageFindStepConfig(**kwargs)


def _run_flow_actions(
    automation: ImageAutomation,
    runner: StepRunner,
    steps: dict[str, AutomationStep],
    actions: list[dict],
    groups: dict[str, list[dict]],
    params: dict[str, str],
    *,
    default_delay_ms: int,
    template_dir: Path,
    flow_dir: Path,
    rules: list[dict] | None = None,
    label_prefix: str = "action",
    window_context: dict[str, str] | None = None,
    runtime: _FlowRuntime | None = None,
) -> None:
    window_context = window_context if window_context is not None else {}
    runtime = runtime or _FlowRuntime()
    rules = rules or []
    action_labels = _flow_action_labels(actions)
    index = 0
    while index < len(actions):
        action = actions[index]
        action_number = index + 1
        label = f"{label_prefix}.{action_number}"
        visit_key = str(action.get("id") or label)
        max_visits = _optional_int(action.get("max_visits") or action.get("max_runs"))
        if max_visits is not None:
            visits = runtime.action_visits.get(visit_key, 0) + 1
            runtime.action_visits[visit_key] = visits
            if visits > max_visits:
                policy, target = _limit_policy(action)
                runner.on_log(
                    f"[flow] {label}: max_visits {max_visits} reached, policy={policy}"
                )
                if policy == "stop":
                    return
                if policy == "goto" and target:
                    if target not in action_labels:
                        raise KeyError(f"Unknown limit action id: {target}")
                    print(f"[flow] {label}: goto {target}")
                    index = action_labels[target]
                    continue
                index += 1
                continue
        if not _action_condition_matches(action, params):
            print(f"[flow] {label}: skipped by condition")
            index += 1
            continue
        action_type = str(action.get("type") or action.get("action") or "key").strip().lower()
        delay_ms = (
            0
            if action_type in NO_POST_DELAY_ACTION_TYPES
            else _action_delay_ms(action, default_delay_ms)
        )
        repeat_value = action.get("repeat", action.get("times", 1))
        if action_type in (
            LOOP_STEP_ACTION_TYPES
            | RETRY_STEP_WITH_RECOVERY_ACTION_TYPES
            | SCROLL_ACTION_TYPES
        ):
            repeat_value = action.get("repeat", 1)
        repeat = max(1, int(repeat_value))
        if repeat > 1:
            print(f"[flow] {label}: repeat {repeat}")
        control = None
        for repeat_index in range(1, repeat + 1):
            repeated_label = label if repeat == 1 else f"{label}.{repeat_index}/{repeat}"
            try:
                with runtime.lock:
                    control = _run_flow_action_once(
                        automation,
                        runner,
                        steps,
                        groups,
                        action,
                        action_type,
                        repeated_label,
                        action_number,
                        params,
                        default_delay_ms,
                        template_dir,
                        flow_dir,
                        rules,
                        window_context,
                        runtime,
                    )
            except Exception as exc:  # noqa: BLE001 - flows keep running unless explicitly stopped.
                policy, target = _failure_policy(action)
                runner.on_log(f"[flow] {repeated_label}: action failed, policy={policy}: {exc}")
                if policy == "stop":
                    raise
                if policy == "goto" and target:
                    control = {"goto": target}
                else:
                    control = None
                break
            if control is not None:
                break
            if delay_ms > 0:
                time.sleep(delay_ms / 1000)
        if control is not None:
            if control.get("goto"):
                target = str(control["goto"])
                if target not in action_labels:
                    raise KeyError(f"Unknown fallback action id: {target}")
                print(f"[flow] {label}: goto {target}")
                index = action_labels[target]
                continue
            if control.get("stop"):
                return
        index += 1


def _flow_action_labels(actions: list[dict]) -> dict[str, int]:
    labels: dict[str, int] = {}
    for index, action in enumerate(actions):
        for field in ("id", "name", "label"):
            value = str(action.get(field) or "").strip()
            if value:
                labels[value] = index
    return labels


def _run_flow_action_once(
    automation: ImageAutomation,
    runner: StepRunner,
    steps: dict[str, AutomationStep],
    groups: dict[str, list[dict]],
    action: dict,
    action_type: str,
    label: str,
    action_index: int,
    params: dict[str, str],
    default_delay_ms: int,
    template_dir: Path,
    flow_dir: Path,
    rules: list[dict],
    window_context: dict[str, str],
    runtime: _FlowRuntime,
) -> dict[str, str] | None:
    if action_type in {"if_process_exists", "process_exists"}:
        process_name = str(action.get("pname") or action.get("process") or "").strip()
        if not process_name:
            raise ValueError(f"Missing pname for process check action {action_index}")
        exists = _process_exists_by_name(process_name)
        print(f"[flow] {label}: process {process_name} exists={exists}")
        target = str(
            action.get("on_exists" if exists else "on_missing")
            or action.get("if_exists" if exists else "if_missing")
            or ""
        ).strip()
        if target:
            return {"goto": target}
        return None

    if action_type in {"kill_process", "terminate_process"}:
        process_name = str(action.get("pname") or action.get("process") or "").strip()
        if not process_name:
            raise ValueError(f"Missing pname for kill process action {action_index}")
        killed = _kill_process_by_name(process_name)
        print(f"[flow] {label}: kill process {process_name} ok={killed}")
        return None

    if action_type in SCHEDULE_ACTION_TYPES:
        delay_ms = _scheduled_delay_ms(action, default_delay_ms)
        scheduled_action = _scheduled_payload(action)
        scheduled_type = str(scheduled_action.get("type") or "click_step").strip().lower()
        scheduled_context = dict(window_context)
        scheduled_label = f"{label}.scheduled"

        def run_scheduled() -> None:
            print(f"[flow] {scheduled_label}: due, running")
            try:
                with runtime.lock:
                    _run_flow_action_once(
                        automation,
                        runner,
                        steps,
                        groups,
                        scheduled_action,
                        scheduled_type,
                        scheduled_label,
                        action_index,
                        params,
                        default_delay_ms,
                        template_dir,
                        flow_dir,
                        rules,
                        scheduled_context,
                        runtime,
                    )
            except Exception as exc:  # noqa: BLE001 - scheduled tasks must report instead of disappearing.
                runner.on_log(f"[flow] {scheduled_label}: scheduled action failed: {exc}")

        runtime.schedule(delay_ms, label, run_scheduled)
        return None

    if action_type in TIME_ANCHOR_SET_ACTION_TYPES:
        anchor_name = str(
            action.get("name") or action.get("anchor") or action.get("id") or ""
        ).strip()
        if not anchor_name:
            raise ValueError(f"Missing name for time anchor action {action_index}")
        runtime.set_time_anchor(anchor_name, _scheduled_delay_ms(action, default_delay_ms), label)
        return None

    if action_type in TIME_ANCHOR_WAIT_ACTION_TYPES:
        anchor_name = str(
            action.get("name") or action.get("anchor") or action.get("id") or ""
        ).strip()
        if not anchor_name:
            raise ValueError(f"Missing name for time anchor wait action {action_index}")
        if not runtime.wait_time_anchor(anchor_name, label):
            missing_policy = str(action.get("on_missing") or action.get("missing") or "continue")
            if missing_policy.strip().lower() in {"stop", "error", "fail"}:
                raise RuntimeError(f"Time anchor is missing: {anchor_name}")
        return None

    if action_type == "goto":
        target = str(action.get("target") or action.get("to") or action.get("goto") or "").strip()
        if not target:
            raise ValueError(f"Missing target for goto action {action_index}")
        return {"goto": target}

    if action_type in {"stop", "end"}:
        print(f"[flow] {label}: stop")
        return {"stop": "1"}

    if action_type == "delay":
        print(f"[flow] {label}: delay {_action_delay_ms(action, default_delay_ms)} ms")
        return None

    explicit_pname = str(action.get("pname") or "").strip()
    context_pname = str(window_context.get("pname") or "").strip()
    inherit_window_context = not explicit_pname or _same_process_name(explicit_pname, context_pname)
    title_contains = str(
        action.get("title_contains")
        or (window_context.get("title_contains") if inherit_window_context else "")
        or ""
    )
    class_contains = str(
        action.get("class_contains")
        or (window_context.get("class_contains") if inherit_window_context else "")
        or ""
    )
    window_timeout_ms = _int_or_default(
        action.get("window_timeout_ms"),
        window_context.get("window_timeout_ms") if inherit_window_context else None,
        0,
    )
    size_filters = _window_size_filters_from_mapping(
        action,
        window_context if inherit_window_context else {},
    )
    _ensure_current_window(
        automation,
        explicit_pname or context_pname,
        str(
            action.get("window_role")
            or action.get("role")
            or window_context.get("window_role")
            or ""
        ),
        title_contains=title_contains,
        class_contains=class_contains,
        size_filters=size_filters,
        timeout_ms=window_timeout_ms,
    )
    if action_type == "text":
        text = str(action.get("value") or "")
        print(f"[flow] {label}: text len={len(text)}")
        automation.type_text(text)
    elif action_type in {"move_region", "mouse_move_region", "move_to_region"}:
        region_text = str(action.get("region") or action.get("value") or "").strip()
        if not region_text:
            raise ValueError(f"Missing region for flow action {action_index}")
        point = automation.move_to_region(_search_region_from_text(region_text))
        print(f"[flow] {label}: move region {region_text} -> {point}")
    elif action_type in SCROLL_ACTION_TYPES:
        amount = _int_or_default(
            action.get("amount"),
            action.get("dy"),
            action.get("value"),
            default=-1,
        )
        count = max(
            1,
            _int_or_default(
                action.get("count"),
                action.get("scroll_count"),
                action.get("times"),
                default=1,
            ),
        )
        interval_ms = max(
            0,
            _int_or_default(
                action.get("interval_ms"),
                action.get("scroll_interval_ms"),
                default=default_delay_ms,
            ),
        )
        print(f"[flow] {label}: scroll {amount} x {count}, interval={interval_ms} ms")
        for scroll_index in range(count):
            automation.scroll(amount)
            if scroll_index < count - 1 and interval_ms > 0:
                time.sleep(interval_ms / 1000)
    elif action_type == "combo":
        keys = action.get("keys") or action.get("key") or []
        if isinstance(keys, str):
            keys = [part.strip() for part in keys.split("+") if part.strip()]
        print(f"[flow] {label}: combo {'+'.join(keys)}")
        automation.press_combo(keys)
    elif action_type in {"keys", "key_sequence", "sequence"}:
        keys = _action_keys(action)
        interval_ms = int(
            action.get("interval_ms", action.get("key_interval_ms", default_delay_ms))
        )
        print(f"[flow] {label}: keys {' '.join(keys)}, interval={interval_ms} ms")
        for key_index, key in enumerate(keys):
            automation.press_key(key)
            if key_index < len(keys) - 1 and interval_ms > 0:
                time.sleep(interval_ms / 1000)
    elif action_type in {"wanjie_equipment_select", "equipment_select"}:
        _run_wanjie_equipment_select(
            automation,
            runner,
            steps,
            rules,
            action,
            label,
            default_delay_ms,
            template_dir,
        )
    elif action_type in LOOP_STEP_ACTION_TYPES:
        step_name = str(action.get("step") or "").strip()
        if step_name not in steps:
            raise KeyError(f"Unknown flow step: {step_name}")
        attempts = max(
            1,
            _int_or_default(
                action.get("attempts"),
                action.get("count"),
                action.get("loop_count"),
                action.get("times"),
                default=1,
            ),
        )
        interval_ms = max(
            0,
            _int_or_default(
                action.get("interval_ms"),
                action.get("check_interval_ms"),
                action.get("retry_interval_ms"),
                default=default_delay_ms,
            ),
        )
        step_action = str(
            action.get("step_action") or action.get("mode") or "click_step"
        ).strip().lower()
        print(
            f"[flow] {label}: loop_step {step_name}, attempts={attempts}, "
            f"interval={interval_ms} ms"
        )
        step = steps[step_name]
        if step_action in {"find", "find_step"}:
            step = _step_with_action(step, "find")
        elif step_action in {"move", "move_step"}:
            step = _step_with_action(step, "move")
        if action.get("click_settle_ms") is not None:
            step = _step_with_click_settle_ms(step, int(action["click_settle_ms"]))
        last_error: RuntimeError | None = None
        for attempt in range(1, attempts + 1):
            try:
                if step is steps[step_name]:
                    runner.run_step(step_name)
                else:
                    StepRunner(
                        automation,
                        [step],
                        debug_dir=runner.debug_dir,
                        on_log=runner.on_log,
                        retry_mouse_region=runner.retry_mouse_region,
                    ).run_step(step.id)
            except RuntimeError as exc:
                last_error = exc
                runner.on_log(f"[flow] {label}.{attempt}/{attempts}: step not ready: {exc}")
                if attempt < attempts and interval_ms > 0:
                    time.sleep(interval_ms / 1000)
                continue
            print(f"[flow] {label}: loop_step matched at {attempt}/{attempts}")
            return None
        policy, target = _failure_policy(action)
        if policy == "stop" and last_error is not None:
            raise last_error
        if policy == "goto" and target:
            return {"goto": target}
        return None
    elif action_type in RETRY_STEP_WITH_RECOVERY_ACTION_TYPES:
        step_name = str(action.get("step") or "").strip()
        if step_name not in steps:
            raise KeyError(f"Unknown flow step: {step_name}")
        recovery_group = str(
            action.get("recovery_group")
            or action.get("recover_group")
            or action.get("run")
            or action.get("group")
            or ""
        ).strip()
        if recovery_group and recovery_group not in groups:
            raise KeyError(f"Unknown flow group: {recovery_group}")
        attempts = max(
            1,
            _int_or_default(
                action.get("attempts"),
                action.get("count"),
                action.get("max_attempts"),
                default=1,
            ),
        )
        print(
            f"[flow] {label}: retry_step_with_recovery {step_name}, "
            f"attempts={attempts}, recovery={recovery_group or '-'}"
        )
        last_error: RuntimeError | None = None
        for attempt in range(1, attempts + 1):
            try:
                runner.run_step(step_name)
            except RuntimeError as exc:
                last_error = exc
                runner.on_log(
                    f"[flow] {label}.{attempt}/{attempts}: step failed: {exc}"
                )
                if attempt < attempts and recovery_group:
                    _run_flow_actions(
                        automation,
                        runner,
                        steps,
                        groups[recovery_group],
                        groups,
                        params,
                        default_delay_ms=default_delay_ms,
                        template_dir=template_dir,
                        flow_dir=flow_dir,
                        rules=rules,
                        label_prefix=f"{label}.recover{attempt}",
                        window_context=window_context,
                        runtime=runtime,
                    )
                continue
            print(f"[flow] {label}: retry_step_with_recovery matched at {attempt}/{attempts}")
            return None
        policy, target = _failure_policy(action)
        if policy == "stop" and last_error is not None:
            raise last_error
        if policy == "goto" and target:
            return {"goto": target}
        return None
    elif action_type in {
        "click_step",
        "find_step",
        "move_step",
        "click_region_step",
        "click_region_center_step",
        "step",
    }:
        step_name = str(action.get("step") or "").strip()
        if step_name not in steps:
            raise KeyError(f"Unknown flow step: {step_name}")
        print(f"[flow] {label}: {action_type} {step_name}")
        step = steps[step_name]
        if action_type == "find_step":
            step = _step_with_action(step, "find")
        elif action_type == "move_step":
            step = _step_with_action(step, "move")
        elif action_type in {"click_region_step", "click_region_center_step"}:
            step = _step_with_action(step, "find")
        if action.get("click_settle_ms") is not None:
            step = _step_with_click_settle_ms(step, int(action["click_settle_ms"]))
        try:
            if step is steps[step_name]:
                result = runner.run_step(step_name)
            else:
                result = StepRunner(
                    automation,
                    [step],
                    debug_dir=runner.debug_dir,
                    on_log=runner.on_log,
                    retry_mouse_region=runner.retry_mouse_region,
                ).run_step(step.id)
            remember_key = str(
                action.get("remember_match_as")
                or action.get("exclude_match_as")
                or ""
            ).strip()
            if _truthy(str(action.get("remember_match", "false"))) and not remember_key:
                remember_key = step.id
            if remember_key:
                padding = int(action.get("exclude_padding", 6))
                automation.remember_match_exclusion(remember_key, result.located, padding=padding)
            if action_type in {"click_region_step", "click_region_center_step"}:
                if not result.ok:
                    raise RuntimeError(
                        f"Template not found for region click: {step_name}, "
                        f"confidence={result.located.match.confidence:.3f}"
                    )
                point = automation.click_region(
                    step.target.region,
                    button=step.button,
                    settle_ms=step.click_settle_ms,
                )
                print(f"[flow] {label}: clicked step region center {point}")
        except RuntimeError as exc:
            policy, target = _failure_policy(action)
            runner.on_log(f"[flow] {label}: step failed, policy={policy}: {exc}")
            if policy == "stop":
                raise
            if policy == "goto" and target:
                return {"goto": target}
            return None
    elif action_type == "loop":
        group_name = str(action.get("run") or action.get("group") or "").strip()
        if group_name not in groups:
            raise KeyError(f"Unknown flow group: {group_name}")
        print(f"[flow] {label}: loop {group_name}")
        _run_flow_actions(
            automation,
            runner,
            steps,
            groups[group_name],
            groups,
            params,
            default_delay_ms=default_delay_ms,
            template_dir=template_dir,
            flow_dir=flow_dir,
            rules=rules,
            label_prefix=f"{label}.{group_name}",
            window_context=window_context,
            runtime=runtime,
        )
    elif action_type in {"flow", "run_flow", "subflow"}:
        nested_flow = str(
            action.get("flow") or action.get("path") or action.get("file") or ""
        ).strip()
        if not nested_flow:
            raise ValueError(f"Missing flow path for flow action {action_index}")
        nested_path = _resolve_flow_path(nested_flow, flow_dir)
        nested_overrides = dict(params)
        raw_action_params = action.get("params")
        if isinstance(raw_action_params, dict):
            nested_overrides.update(
                {str(key): str(value) for key, value in raw_action_params.items()}
            )
        (
            nested_steps,
            nested_actions,
            nested_groups,
            nested_default_delay_ms,
            nested_params,
            nested_config,
        ) = _load_flow(nested_path, template_dir, overrides=nested_overrides)
        print(f"[flow] {label}: flow {nested_path.name}")
        nested_runner = StepRunner(
            automation,
            list(nested_steps.values()),
            debug_dir=runner.debug_dir,
            on_log=runner.on_log,
            retry_mouse_region=_retry_mouse_region(nested_params, nested_config),
        )
        nested_window_context = dict(window_context)
        if nested_config.get("pname"):
            nested_window_context["pname"] = nested_config["pname"]
        if nested_config.get("window_role"):
            nested_window_context["window_role"] = nested_config["window_role"]
        nested_context_keys = (
            "title_contains",
            "class_contains",
            "window_timeout_ms",
            *WINDOW_SIZE_FILTER_KEYS,
        )
        for key in nested_context_keys:
            if nested_config.get(key):
                nested_window_context[key] = nested_config[key]
        _run_flow_actions(
            automation,
            nested_runner,
            nested_steps,
            nested_actions,
            nested_groups,
            nested_params,
            default_delay_ms=nested_default_delay_ms,
            template_dir=template_dir,
            flow_dir=nested_path.parent,
            rules=_flow_rules(nested_config),
            label_prefix=f"{label}.{nested_path.stem}",
            window_context=nested_window_context,
            runtime=runtime,
        )
    elif action_type == "switch_window":
        force = _truthy(str(action.get("force", "false")))
        process_name = str(action["pname"]) if action.get("pname") else ""
        window_role = str(action.get("window_role") or action.get("role") or "any")
        if (
            not force
            and process_name
            and _current_window_matches(
                automation.hwnd,
                process_name,
                window_role,
                title_contains=title_contains,
                class_contains=class_contains,
                size_filters=size_filters,
            )
        ):
            window_context["pname"] = process_name
            window_context["window_role"] = _normalize_window_role(window_role)
            window_context["title_contains"] = title_contains
            window_context["class_contains"] = class_contains
            window_context["window_timeout_ms"] = str(window_timeout_ms)
            _clear_window_size_filters(window_context)
            window_context.update({key: str(value) for key, value in size_filters.items()})
            print(f"[flow] {label}: keep current window for {process_name} role={window_role}")
            return None
        hwnd = _resolve_hwnd(
            str(action["hwnd"]) if action.get("hwnd") else None,
            process_name or None,
            window_role,
            current_hwnd=automation.hwnd,
            title_contains=title_contains,
            class_contains=class_contains,
            size_filters=size_filters,
            timeout_ms=window_timeout_ms,
        )
        if hwnd is None:
            raise ValueError(f"Missing hwnd/pname for switch_window action {action_index}")
        automation.hwnd = hwnd
        automation.activate()
        if action.get("pname"):
            window_context["pname"] = str(action["pname"])
        window_context["window_role"] = _normalize_window_role(window_role)
        window_context["title_contains"] = title_contains
        window_context["class_contains"] = class_contains
        window_context["window_timeout_ms"] = str(window_timeout_ms)
        _clear_window_size_filters(window_context)
        window_context.update({key: str(value) for key, value in size_filters.items()})
        print(f"[flow] {label}: switched window 0x{hwnd:X} role={window_role}")
    elif action_type in {"clear_exclusions", "clear_match_exclusions"}:
        key = str(action.get("key") or action.get("name") or "").strip()
        automation.clear_match_exclusions(key or None)
        print(f"[flow] {label}: clear exclusions {key or '*'}")
    else:
        key = str(action.get("key") or action.get("value") or "").strip()
        if not key:
            raise ValueError(f"Missing key for flow action {action_index}")
        print(f"[flow] {label}: key {key}")
        automation.press_key(key)
    return None


def _ensure_current_window(
    automation: ImageAutomation,
    process_name: str,
    window_role: str | None = None,
    *,
    title_contains: str | None = None,
    class_contains: str | None = None,
    size_filters: dict[str, int] | None = None,
    timeout_ms: int = 0,
) -> None:
    if not process_name:
        return
    if _current_window_matches(
        automation.hwnd,
        process_name,
        window_role,
        title_contains=title_contains,
        class_contains=class_contains,
        size_filters=size_filters,
    ):
        return
    hwnd = _resolve_hwnd(
        None,
        process_name,
        window_role,
        current_hwnd=automation.hwnd,
        title_contains=title_contains,
        class_contains=class_contains,
        size_filters=size_filters,
        timeout_ms=timeout_ms,
    )
    if hwnd is None:
        return
    automation.hwnd = hwnd
    automation.activate()
    role = _normalize_window_role(window_role)
    print(f"[target] refreshed 0x{hwnd:X} for {process_name} role={role}")


def _process_exists_by_name(process_name: str) -> bool:
    name = process_name.strip()
    if not name:
        return False
    normalized = name.lower()
    normalized_stem = normalized.removesuffix(".exe")
    if sys.platform == "win32":
        try:
            completed = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=5,
            )
            output = (completed.stdout or "").lower()
            return normalized in output or f"{normalized_stem}.exe" in output
        except (OSError, subprocess.SubprocessError):
            pass
    return any(_process_matches(window, name) for window in list_windows())


def _kill_process_by_name(process_name: str) -> bool:
    name = process_name.strip()
    if not name:
        return False
    if sys.platform != "win32":
        return False
    try:
        completed = subprocess.run(
            ["taskkill", "/IM", name, "/F", "/T"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0 or not _process_exists_by_name(name)


def _current_window_matches(
    hwnd: int | None,
    process_name: str,
    window_role: str | None = None,
    *,
    title_contains: str | None = None,
    class_contains: str | None = None,
    size_filters: dict[str, int] | None = None,
) -> bool:
    if hwnd is None or not process_name:
        return False
    window = window_from_handle(hwnd)
    if window is None:
        return False
    current = window.process_name.strip().lower().removesuffix(".exe")
    expected = process_name.strip().lower().removesuffix(".exe")
    if current != expected:
        return False
    if not _window_matches_filters(window, title_contains, class_contains):
        return False
    if not _window_matches_size_filters(window, size_filters):
        return False
    role = _normalize_window_role(window_role)
    if role in {"any", "current"}:
        return True
    matches = [
        item
        for item in list_windows()
        if _process_matches(item, process_name)
        and _window_matches_filters(item, title_contains, class_contains)
        and _window_matches_size_filters(item, size_filters)
        and _window_is_selectable(item, role)
    ]
    if not matches:
        return True
    selected = _select_window(
        matches,
        role,
        current_hwnd=hwnd,
        size_filters=size_filters,
    )
    return selected.hwnd == hwnd


def _action_condition_matches(action: dict, params: dict[str, str]) -> bool:
    condition = action.get("when")
    if condition is None or str(condition).strip() == "":
        return True
    return _condition_matches(str(condition), params)


def _condition_matches(condition: str, params: dict[str, str]) -> bool:
    text = condition.strip()
    for operator in ("!=", "=="):
        if operator in text:
            left, right = text.split(operator, 1)
            left_value = _condition_value(left.strip(), params)
            right_value = _condition_value(right.strip(), params)
            equal = _condition_equal(left_value, right_value)
            return not equal if operator == "!=" else equal
    return _truthy(_condition_value(text, params))


def _failure_policy(action: dict) -> tuple[str, str | None]:
    raw = str(
        action.get("on_failure")
        or action.get("on_error")
        or action.get("fallback")
        or "next"
    ).strip()
    return _parse_flow_policy(raw)


def _limit_policy(action: dict) -> tuple[str, str | None]:
    raw = str(action.get("on_limit") or action.get("limit") or "next").strip()
    return _parse_flow_policy(raw)


def _parse_flow_policy(raw: str) -> tuple[str, str | None]:
    normalized = raw.lower()
    for prefix in ("goto:", "goto ", "jump:", "jump "):
        if normalized.startswith(prefix):
            target = raw[len(prefix) :].strip()
            return ("goto", target or None)
    aliases = {
        "ignore": "next",
        "continue": "next",
        "skip": "next",
        "next_action": "next",
        "fail": "stop",
        "error": "stop",
    }
    policy = aliases.get(normalized, normalized if normalized in {"next", "stop"} else "next")
    return (policy, None)


def _run_wanjie_equipment_select(
    automation: ImageAutomation,
    runner: StepRunner,
    steps: dict[str, AutomationStep],
    rules: list[dict],
    action: dict,
    label: str,
    default_delay_ms: int,
    template_dir: Path,
) -> None:
    enabled_rules = _enabled_equipment_rules(rules, action)
    if not enabled_rules:
        print(f"[flow] {label}: no enabled equipment rules")
        return
    left_region = str(action.get("left_region") or "").strip()
    right_region = str(action.get("right_region") or "").strip()
    if not left_region or not right_region:
        raise ValueError(f"Missing left_region/right_region for {label}")
    rounds = max(1, int(action.get("rounds", action.get("times", 15))))
    next_step_name = str(action.get("next_step") or "next_floor").strip()
    next_delay_ms = int(action.get("next_delay_ms", 3000))
    select_delay_ms = int(action.get("select_delay_ms", default_delay_ms))
    tie_break = str(action.get("tie_break") or "left").strip().lower()
    if tie_break not in {"left", "right"}:
        tie_break = "left"

    print(
        f"[flow] {label}: wanjie equipment rounds={rounds}, "
        f"rules={','.join(str(rule.get('id')) for rule in enabled_rules)}"
    )
    for round_index in range(1, rounds + 1):
        side_matches = {
            "left": _match_equipment_side(
                automation,
                enabled_rules,
                left_region,
                template_dir,
                side="left",
                round_index=round_index,
            ),
            "right": _match_equipment_side(
                automation,
                enabled_rules,
                right_region,
                template_dir,
                side="right",
                round_index=round_index,
            ),
        }
        left_score = _equipment_score(enabled_rules, side_matches["left"])
        right_score = _equipment_score(enabled_rules, side_matches["right"])
        if not any(left_score) and not any(right_score):
            print(f"[flow] {label}: round {round_index}, no match, click next floor")
            if next_step_name not in steps:
                raise KeyError(f"Unknown next floor step: {next_step_name}")
            runner.run_step(next_step_name)
            if next_delay_ms > 0:
                time.sleep(next_delay_ms / 1000)
            continue

        chosen_side = _choose_equipment_side(left_score, right_score, tie_break)
        chosen_region = left_region if chosen_side == "left" else right_region
        chosen_result = _best_equipment_match(enabled_rules, side_matches[chosen_side])
        if chosen_result is None:
            raise RuntimeError(f"No located image for chosen equipment side: {chosen_side}")
        chosen_rule = chosen_result.target.name.split(":")[-1]
        print(
            f"[flow] {label}: round {round_index}, choose {chosen_side} by {chosen_rule}, "
            f"left={left_score}, right={right_score}"
        )
        point = automation.click_region(
            _search_region_from_text(chosen_region),
            settle_ms=_optional_int(action.get("click_settle_ms")),
        )
        print(f"[flow] {label}: round {round_index}, clicked {chosen_side} region center {point}")
        if select_delay_ms > 0:
            time.sleep(select_delay_ms / 1000)


def _enabled_equipment_rules(rules: list[dict], action: dict) -> list[dict]:
    selected = action.get("rules") or []
    if isinstance(selected, str):
        selected = [part.strip() for part in selected.split(",") if part.strip()]
    selected_list = [str(item).strip() for item in selected if str(item).strip()]
    selected_ids = set(selected_list)
    enabled: list[dict] = []
    for rule in rules:
        rule_id = str(rule.get("id") or rule.get("name") or "").strip()
        if selected_ids and rule_id not in selected_ids:
            continue
        if not _truthy(str(rule.get("enabled", "true"))):
            continue
        if not str(rule.get("template") or "").strip():
            continue
        item = dict(rule)
        item["_id"] = rule_id
        item["_priority"] = int(item.get("priority", 1000))
        enabled.append(item)
    if selected_ids:
        order = {rule_id: index for index, rule_id in enumerate(selected_list)}
        enabled.sort(key=lambda item: order.get(str(item.get("_id")), 1000))
        return enabled
    enabled.sort(key=lambda item: (int(item.get("_priority", 1000)), str(item.get("_id"))))
    return enabled


def _match_equipment_side(
    automation: ImageAutomation,
    rules: list[dict],
    region: str,
    template_dir: Path,
    *,
    side: str,
    round_index: int,
) -> dict[str, object]:
    matches: dict[str, object] = {}
    for rule in rules:
        rule_id = str(rule.get("_id") or rule.get("id") or "").strip()
        target = template_target_from_step(
            _step_config_from_rule(rule, region),
            template_dir=template_dir,
            name=f"wanjie:{side}:{round_index}:{rule_id}",
        )
        located = automation.wait(target)
        matches[rule_id] = located
        print(
            f"[wanjie] round {round_index} {side} {rule_id}: "
            f"{'found' if located.found else 'not_found'} "
            f"conf={located.match.confidence:.3f}"
        )
    return matches


def _step_config_from_rule(rule: dict, region: str) -> ImageFindStepConfig:
    kwargs = {
        "template": str(rule["template"]),
        "region": region,
    }
    for field, caster in (
        ("threshold", float),
        ("loop_count", int),
        ("interval_ms", int),
        ("min_scale", float),
        ("max_scale", float),
        ("scale_step", float),
        ("min_color_ratio", float),
        ("color_dominance", float),
    ):
        value = rule.get(field)
        if value not in (None, ""):
            kwargs[field] = caster(value)
    match_mode = rule.get("match_mode")
    if match_mode not in (None, ""):
        kwargs["match_mode"] = str(match_mode)
    for field in ("color_check", "color_scope", "color_region"):
        value = rule.get(field)
        if value not in (None, ""):
            kwargs[field] = str(value)
    return ImageFindStepConfig(**kwargs)


def _equipment_score(rules: list[dict], matches: dict[str, object]) -> tuple[int, ...]:
    score: list[int] = []
    for rule in rules:
        score.append(1 if _equipment_rule_matched(rule, matches) else 0)
    return tuple(score)


def _equipment_rule_matched(rule: dict, matches: dict[str, object]) -> bool:
    rule_id = str(rule.get("_id") or rule.get("id") or "").strip()
    located = matches.get(rule_id)
    if not getattr(located, "found", False):
        return False
    for required_id in _equipment_rule_requires(rule):
        required = matches.get(required_id)
        if not getattr(required, "found", False):
            return False
    return True


def _equipment_rule_requires(rule: dict) -> list[str]:
    requires = rule.get("requires") or rule.get("require") or rule.get("all_of") or []
    if isinstance(requires, str):
        return [part.strip() for part in requires.split(",") if part.strip()]
    if isinstance(requires, list):
        return [str(part).strip() for part in requires if str(part).strip()]
    return []


def _choose_equipment_side(
    left_score: tuple[int, ...],
    right_score: tuple[int, ...],
    tie_break: str,
) -> str:
    if left_score > right_score:
        return "left"
    if right_score > left_score:
        return "right"
    return tie_break


def _best_equipment_match(rules: list[dict], matches: dict[str, object]):
    for rule in rules:
        rule_id = str(rule.get("_id") or rule.get("id") or "").strip()
        located = matches.get(rule_id)
        if _equipment_rule_matched(rule, matches):
            return located
    return None


def _condition_value(value: str, params: dict[str, str]) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1]
    if text in params:
        return params[text]
    return text


def _condition_equal(left: str, right: str) -> bool:
    left_normalized = left.strip().lower()
    right_normalized = right.strip().lower()
    boolean_values = {"true", "false", "1", "0", "yes", "no", "on", "off"}
    if left_normalized in boolean_values and right_normalized in boolean_values:
        return _truthy(left_normalized) == _truthy(right_normalized)
    return left == right


def _truthy(value: str) -> bool:
    normalized = value.strip().lower()
    return normalized not in {"", "0", "false", "no", "off", "none", "null"}


def _step_with_action(step: AutomationStep, action: str) -> AutomationStep:
    return AutomationStep(
        id=step.id,
        target=step.target,
        action=action,
        button=step.button,
        click_settle_ms=step.click_settle_ms,
    )


def _step_with_click_settle_ms(step: AutomationStep, click_settle_ms: int) -> AutomationStep:
    return AutomationStep(
        id=step.id,
        target=step.target,
        action=step.action,
        button=step.button,
        click_settle_ms=click_settle_ms,
    )


def _parse_rect(value: str) -> tuple[int, int, int, int]:
    parts = [int(part.strip()) for part in value.split(",") if part.strip()]
    if len(parts) != 4:
        raise ValueError("region must be x,y,width,height")
    return (parts[0], parts[1], max(1, parts[2]), max(1, parts[3]))


def _search_region_from_text(value: str) -> SearchRegion:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if len(parts) != 4:
        raise ValueError("region must be x,y,width,height")
    if any(part.endswith("%") for part in parts):
        values = [float(part.rstrip("%")) for part in parts]
        return SearchRegion.percent(values[0], values[1], values[2], values[3])
    values = [int(float(part)) for part in parts]
    return SearchRegion.pixels(values[0], values[1], max(1, values[2]), max(1, values[3]))


def _retry_mouse_region(params: dict[str, str], flow_config: dict) -> SearchRegion | None:
    value = (
        params.get("retry_mouse_region")
        or params.get("mouse_retry_region")
        or flow_config.get("retry_mouse_region")
        or flow_config.get("mouse_retry_region")
        or ""
    )
    value = str(value).strip()
    if not value:
        return None
    return _search_region_from_text(value)


if __name__ == "__main__":
    main()
