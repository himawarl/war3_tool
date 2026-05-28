from __future__ import annotations

import argparse
import re
import sys
import time
import tomllib
from pathlib import Path

from war3_tool.automation import (
    AutomationStep,
    ImageAutomation,
    SourceFrame,
    StepRunner,
    step_from_toml,
    template_target_from_step,
)
from war3_tool.tools.image_finder.service import (
    ImageFindStepConfig,
    WindowTarget,
    ensure_template_image_dir,
    foreground_window,
    list_windows,
    read_image,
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


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Run image automation steps one by one.")
    parser.add_argument("--hwnd", help="Target window handle, supports decimal or 0x hex.")
    parser.add_argument(
        "--pname",
        help="Target process name, for example War3.exe. Used when --hwnd is not provided.",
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
        default=str(ensure_template_image_dir()),
        help="Directory containing template images referenced by step TOML files.",
    )
    parser.add_argument(
        "--debug-dir",
        default="asserts/debug_previews",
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
        steps, flow_actions, flow_groups, default_delay_ms, params, flow_config = _load_flow(
            args.flow,
            Path(args.template_dir),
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
        runner = StepRunner(automation, list(steps.values()), debug_dir=Path(args.debug_dir))
        _run_flow_actions(
            automation,
            runner,
            steps,
            flow_actions,
            flow_groups,
            params,
            default_delay_ms=default_delay_ms,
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
    steps = [
        step_from_toml(
            step_path,
            template_dir=args.template_dir,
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
    dict[str, str],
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
        )

    flow = data.get("flow")
    flow_config = {
        str(key): str(value)
        for key, value in flow.items()
        if isinstance(flow, dict) and value is not None
    }
    default_delay_ms = DEFAULT_KEY_DELAY_MS
    if isinstance(flow, dict) and "default_delay_ms" in flow:
        default_delay_ms = int(flow["default_delay_ms"])
    raw_actions = data.get("actions", [])
    if not isinstance(raw_actions, list):
        raw_actions = []
    flow_actions = [dict(action) for action in raw_actions if isinstance(action, dict)]
    flow_groups = _load_flow_groups(data.get("groups", {}))
    return steps, flow_actions, flow_groups, default_delay_ms, params, flow_config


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


def _step_config_from_mapping(
    data: dict,
    flow_path: Path,
    key: str,
) -> ImageFindStepConfig:
    template = str(data.get("template") or "").strip()
    if not template:
        raise ValueError(f"Flow TOML is missing template for [steps.{key}]: {flow_path}")

    kwargs = {
        "template": Path(template).name,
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
    ):
        value = data.get(field)
        if value is None and field in aliases:
            value = data.get(aliases[field])
        if value is not None:
            kwargs[field] = caster(value)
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
    label_prefix: str = "action",
    window_context: dict[str, str] | None = None,
) -> None:
    window_context = window_context if window_context is not None else {}
    action_labels = _flow_action_labels(actions)
    index = 0
    while index < len(actions):
        action = actions[index]
        action_number = index + 1
        label = f"{label_prefix}.{action_number}"
        if not _action_condition_matches(action, params):
            print(f"[flow] {label}: skipped by condition")
            index += 1
            continue
        action_type = str(action.get("type") or action.get("action") or "key").strip().lower()
        delay_ms = int(action.get("delay_ms", default_delay_ms))
        repeat = max(1, int(action.get("repeat", action.get("times", 1))))
        if repeat > 1:
            print(f"[flow] {label}: repeat {repeat}")
        control = None
        for repeat_index in range(1, repeat + 1):
            repeated_label = label if repeat == 1 else f"{label}.{repeat_index}/{repeat}"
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
                window_context,
            )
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
    window_context: dict[str, str],
) -> dict[str, str] | None:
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
    elif action_type == "combo":
        keys = action.get("keys") or action.get("key") or []
        if isinstance(keys, str):
            keys = [part.strip() for part in keys.split("+") if part.strip()]
        print(f"[flow] {label}: combo {'+'.join(keys)}")
        automation.press_combo(keys)
    elif action_type in {"click_step", "find_step", "move_step", "step"}:
        step_name = str(action.get("step") or "").strip()
        if step_name not in steps:
            raise KeyError(f"Unknown flow step: {step_name}")
        print(f"[flow] {label}: {action_type} {step_name}")
        step = steps[step_name]
        if action_type == "find_step":
            step = _step_with_action(step, "find")
        elif action_type == "move_step":
            step = _step_with_action(step, "move")
        try:
            if step is steps[step_name]:
                runner.run_step(step_name)
            else:
                StepRunner(
                    automation,
                    [step],
                    debug_dir=runner.debug_dir,
                    on_log=runner.on_log,
                ).run_step(step.id)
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
            label_prefix=f"{label}.{group_name}",
            window_context=window_context,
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
            return left_value != right_value if operator == "!=" else left_value == right_value
    return _truthy(_condition_value(text, params))


def _failure_policy(action: dict) -> tuple[str, str | None]:
    raw = str(
        action.get("on_failure")
        or action.get("on_error")
        or action.get("fallback")
        or "next"
    ).strip()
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


def _condition_value(value: str, params: dict[str, str]) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1]
    if text in params:
        return params[text]
    return text


def _truthy(value: str) -> bool:
    normalized = value.strip().lower()
    return normalized not in {"", "0", "false", "no", "off", "none", "null"}


def _step_with_action(step: AutomationStep, action: str) -> AutomationStep:
    return AutomationStep(
        id=step.id,
        target=step.target,
        action=action,
        button=step.button,
    )


def _parse_rect(value: str) -> tuple[int, int, int, int]:
    parts = [int(part.strip()) for part in value.split(",") if part.strip()]
    if len(parts) != 4:
        raise ValueError("region must be x,y,width,height")
    return (parts[0], parts[1], max(1, parts[2]), max(1, parts[3]))


if __name__ == "__main__":
    main()
