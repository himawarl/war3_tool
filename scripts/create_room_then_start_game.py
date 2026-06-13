from __future__ import annotations

# ruff: noqa: E402,I001

import argparse
import random
import string
import sys
import time
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.create_password_room_flow import (
    run_create_password_room,
)  # noqa: E402
from scripts.image_step_runner import (
    _load_flow as load_action_flow,
)  # noqa: E402
from scripts.image_step_runner import (
    _FlowRuntime,
    _current_window_matches,
    _kill_process_by_name,
    _int_or_default,
    _parse_param_overrides,
    _process_exists_by_name,
    _retry_mouse_region,
    _resolve_hwnd,
    _run_flow_actions,
    _flow_rules,
    _window_size_filters_from_mapping,
)  # noqa: E402
from war3_tool.automation import (  # noqa: E402
    ImageAutomation,
    StepRunner,
    step_from_toml,
)
from war3_tool.tools.image_finder.service import (  # noqa: E402
    resolve_template_image_dir,
    runtime_base_dir,
)

DEFAULT_RUN_COUNT = 10
WORKFLOW_FILE_NAME = "workflow.toml"


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Create a room, then start the Warcraft game flow."
    )
    parser.add_argument("--hwnd", help="Target window handle, supports decimal or 0x hex.")
    parser.add_argument(
        "--pname",
        help="Target process name. Used when --hwnd is not provided.",
    )
    parser.add_argument(
        "--background-click",
        action="store_true",
        help="Use window messages instead of real mouse/keyboard input.",
    )
    parser.add_argument(
        "--template-dir",
        help="Directory containing template images referenced by flow TOML files.",
    )
    parser.add_argument(
        "--flow-dir",
        help=f"Directory containing {WORKFLOW_FILE_NAME} with flow order and subflow files.",
    )
    parser.add_argument(
        "--flow",
        action="append",
        default=[],
        metavar="ID=PATH",
        help="Override a workflow [flows] entry. Repeat for multiple flow files.",
    )
    parser.add_argument(
        "--run-count",
        type=int,
        help="How many full rounds to run. Defaults to 10 or --param run_count.",
    )
    parser.add_argument("--password", help="Room password. Random by default.")
    parser.add_argument("--password-length", type=int, default=6)
    parser.add_argument(
        "--branch-timeout",
        type=float,
        default=1.2,
        help="Seconds to wait when deciding whether room branch 2a or 2b is visible.",
    )
    parser.add_argument(
        "--room-debug-dir",
        default=str(runtime_base_dir() / "asserts" / "debug_previews" / "create_password_room"),
        help="Directory for room creation previews.",
    )
    parser.add_argument(
        "--game-debug-dir",
        default=str(runtime_base_dir() / "asserts" / "debug_previews" / "game_start"),
        help="Directory for game start previews.",
    )
    parser.add_argument(
        "--param",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Override a workflow parameter. Repeat for multiple parameters.",
    )
    parser.add_argument(
        "--room-retry-count",
        type=int,
        default=3,
        help="Room creation attempts when password input is missing, for map download waits.",
    )
    parser.add_argument(
        "--map-download-wait",
        type=float,
        default=30.0,
        help="Seconds to wait before retrying room creation when map download is suspected.",
    )
    args = parser.parse_args()

    workflow = _load_workflow_dir(args.flow_dir)
    if not workflow:
        parser.error(f"--flow-dir with {WORKFLOW_FILE_NAME} is required")
    template_dir = resolve_template_image_dir(
        args.template_dir,
        workflow_dir=workflow["_workflow_dir"],
    )
    workflow_control = _workflow_control(workflow)
    flow_paths = _flow_paths_from_args(args, workflow)
    flow_order = _flow_order_from_workflow(workflow)
    param_overrides = {
        **_workflow_params(workflow),
        **_parse_param_overrides(args.param),
    }
    run_count = _run_count(args.run_count, param_overrides)
    room_flow_key = _required_workflow_key(workflow_control, "room_flow")
    ready_flow_key = _required_workflow_key(workflow_control, "ready_flow")
    ready_step_id = _required_workflow_key(workflow_control, "ready_step")
    pre_room_confirm_steps = _workflow_file_list(
        workflow_control.get("pre_room_confirm_steps"),
        workflow["_workflow_dir"],
    )
    _require_flow_path(flow_paths, room_flow_key)
    _require_flow_path(flow_paths, ready_flow_key)
    room_flow_config = _read_flow_config(flow_paths[room_flow_key])
    ready_flow_config = _read_flow_config(flow_paths[ready_flow_key])
    room_pname = args.pname or room_flow_config.get("pname")
    room_window_role = room_flow_config.get("window_role", "main")
    room_title_contains = room_flow_config.get("title_contains", "")
    room_class_contains = room_flow_config.get("class_contains", "")
    room_window_timeout_ms = _int_or_default(room_flow_config.get("window_timeout_ms"), 0)
    room_size_filters = _window_size_filters_from_mapping(room_flow_config)
    hwnd = _resolve_hwnd(
        args.hwnd,
        room_pname,
        room_window_role,
        title_contains=room_title_contains,
        class_contains=room_class_contains,
        size_filters=room_size_filters,
        timeout_ms=room_window_timeout_ms,
    )
    if hwnd is None:
        parser.error("--hwnd, --pname, or [flow].pname is required for room creation")

    automation = ImageAutomation(
        hwnd=hwnd,
        background_click=args.background_click,
        activate_on_start=True,
    )

    success_count = 0
    failure_count = 0
    for round_index in range(1, run_count + 1):
        print(f"[chain] round {round_index}/{run_count} start")
        try:
            password = args.password or _random_password(args.password_length)
            automation = _ensure_room_ready(
                automation,
                room_flow_path=flow_paths[room_flow_key],
                ready_flow_path=flow_paths[ready_flow_key],
                template_dir=template_dir,
                room_flow_config=room_flow_config,
                ready_flow_config=ready_flow_config,
                ready_step_id=ready_step_id,
                param_overrides=param_overrides,
                password=password,
                branch_timeout=args.branch_timeout,
                room_retry_count=args.room_retry_count,
                map_download_wait=args.map_download_wait,
                room_debug_dir=Path(args.room_debug_dir),
                game_debug_dir=Path(args.game_debug_dir),
                close_process_name=str(workflow_control.get("close_process_before_room") or ""),
                pre_room_confirm_steps=pre_room_confirm_steps,
                retry_error_contains=_string_list(workflow_control.get("room_retry_error_contains")),
                ready_check_count=_int_or_default(workflow_control.get("ready_check_count"), 1),
                ready_check_interval_ms=_int_or_default(
                    workflow_control.get("ready_check_interval_ms"),
                    1000,
                ),
            )

            runtime = _FlowRuntime()
            for flow_key in flow_order:
                if flow_key == room_flow_key:
                    continue
                if flow_key not in flow_paths:
                    raise KeyError(f"Unknown workflow flow id: {flow_key}")
                print(f"[chain] round {round_index}/{run_count}: {flow_key}")
                automation = _run_action_flow(
                    automation,
                    flow_paths[flow_key],
                    template_dir,
                    debug_dir=Path(args.game_debug_dir) / f"round_{round_index}" / flow_key,
                    param_overrides=param_overrides,
                    initial_window_context={},
                    runtime=runtime,
                )
        except Exception as exc:  # noqa: BLE001 - one failed round must not stop the loop.
            failure_count += 1
            print(f"[chain] round {round_index}/{run_count} failed, continue next round: {exc}")
            continue
        success_count += 1
        print(f"[chain] round {round_index}/{run_count} done")
    print(f"[chain] all rounds done, success={success_count}, failed={failure_count}")


def _ensure_room_ready(
    automation: ImageAutomation,
    *,
    room_flow_path: Path,
    ready_flow_path: Path,
    template_dir: Path,
    room_flow_config: dict[str, str],
    ready_flow_config: dict[str, str],
    ready_step_id: str,
    param_overrides: dict[str, str],
    password: str,
    branch_timeout: float,
    room_retry_count: int,
    map_download_wait: float,
    room_debug_dir: Path,
    game_debug_dir: Path,
    close_process_name: str,
    pre_room_confirm_steps: list[Path],
    retry_error_contains: list[str],
    ready_check_count: int,
    ready_check_interval_ms: int,
) -> ImageAutomation:
    for attempt in range(1, max(1, ready_check_count) + 1):
        if _ready_step_visible(
            automation,
            ready_flow_path,
            template_dir,
            debug_dir=game_debug_dir,
            flow_config=ready_flow_config,
            ready_step_id=ready_step_id,
            param_overrides=param_overrides,
            attempt=attempt,
            total_attempts=max(1, ready_check_count),
        ):
            print("[chain] start game button is visible, skip room creation")
            return automation
        if attempt < max(1, ready_check_count) and ready_check_interval_ms > 0:
            print(
                "[chain] start game button not visible, "
                f"retry ready check after {ready_check_interval_ms} ms"
            )
            time.sleep(ready_check_interval_ms / 1000)
    print("[chain] start game button not visible, create room")
    branch = _run_create_room_with_retry(
        automation,
        flow_path=room_flow_path,
        template_dir=template_dir,
        debug_dir=room_debug_dir,
        password=password,
        branch_timeout=branch_timeout,
        retry_count=room_retry_count,
        retry_wait_s=map_download_wait,
        room_flow_config=room_flow_config,
        close_process_name=close_process_name,
        pre_room_confirm_steps=pre_room_confirm_steps,
        retry_error_contains=retry_error_contains,
    )
    print(f"[chain] room ready via branch={branch}")
    return automation


def _load_workflow_dir(flow_dir: str | None) -> dict:
    if not flow_dir:
        return {}
    directory = Path(flow_dir)
    workflow_path = directory / WORKFLOW_FILE_NAME
    data = tomllib.loads(workflow_path.read_text(encoding="utf-8"))
    data["_workflow_dir"] = directory
    data["_workflow_path"] = workflow_path
    return data


def _flow_paths_from_args(args: argparse.Namespace, workflow: dict) -> dict[str, Path]:
    flow_paths: dict[str, Path] = {}
    workflow_dir = workflow.get("_workflow_dir")
    raw_flows = workflow.get("flows", {})
    if isinstance(raw_flows, dict):
        for name, raw_path in raw_flows.items():
            if raw_path is None:
                continue
            flow_paths[str(name)] = _resolve_workflow_file(str(raw_path), workflow_dir)
    flow_paths.update(_parse_flow_overrides(args.flow, workflow_dir))
    return flow_paths


def _parse_flow_overrides(values: list[str], workflow_dir) -> dict[str, Path]:
    overrides: dict[str, Path] = {}
    for value in values:
        if "=" not in value:
            raise ValueError(f"Invalid --flow value, expected ID=PATH: {value}")
        name, raw_path = value.split("=", 1)
        name = name.strip()
        raw_path = raw_path.strip()
        if not name or not raw_path:
            raise ValueError(f"Invalid --flow value, expected ID=PATH: {value}")
        overrides[name] = _resolve_workflow_file(raw_path, workflow_dir)
    return overrides


def _workflow_file_list(raw_value: object, workflow_dir) -> list[Path]:
    if raw_value in (None, ""):
        return []
    values = raw_value if isinstance(raw_value, list) else [raw_value]
    paths: list[Path] = []
    for value in values:
        if value in (None, ""):
            continue
        paths.append(_resolve_workflow_file(str(value), workflow_dir))
    return paths


def _resolve_workflow_file(raw_path: str, workflow_dir) -> Path:
    path = Path(raw_path)
    if path.is_absolute() or workflow_dir is None:
        return path
    return Path(workflow_dir) / path


def _flow_order_from_workflow(workflow: dict) -> list[str]:
    raw_workflow = workflow.get("workflow", {})
    if isinstance(raw_workflow, dict):
        raw_order = raw_workflow.get("order")
        if isinstance(raw_order, list):
            order = [str(item).strip() for item in raw_order if str(item).strip()]
            if order:
                return order
    raise ValueError("[workflow].order is required")


def _workflow_control(workflow: dict) -> dict:
    raw_workflow = workflow.get("workflow", {})
    if not isinstance(raw_workflow, dict):
        raise ValueError("workflow.toml is missing [workflow]")
    return raw_workflow


def _string_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item)]
    if value in (None, ""):
        return []
    return [str(value)]


def _required_workflow_key(workflow_control: dict, key: str) -> str:
    value = str(workflow_control.get(key) or "").strip()
    if not value:
        raise ValueError(f"[workflow].{key} is required")
    return value


def _require_flow_path(flow_paths: dict[str, Path], flow_key: str) -> None:
    if flow_key not in flow_paths:
        raise KeyError(f"workflow [flows] is missing required flow id: {flow_key}")


def _workflow_params(workflow: dict) -> dict[str, str]:
    raw_params = workflow.get("params", {})
    params = {}
    if isinstance(raw_params, dict):
        params = {str(name): str(value) for name, value in raw_params.items() if value is not None}
    raw_workflow = workflow.get("workflow", {})
    if isinstance(raw_workflow, dict) and raw_workflow.get("run_count") is not None:
        params.setdefault("run_count", str(raw_workflow["run_count"]))
    return params


def _run_count(raw_count: int | None, params: dict[str, str]) -> int:
    if raw_count is not None:
        return max(1, int(raw_count))
    for name in ("run_count", "execution_count", "执行次数"):
        value = params.get(name)
        if value not in (None, ""):
            return max(1, int(value))
    return DEFAULT_RUN_COUNT


def _run_create_room_with_retry(
    automation: ImageAutomation,
    *,
    flow_path: str | Path,
    template_dir: Path,
    debug_dir: Path,
    password: str,
    branch_timeout: float,
    retry_count: int,
    retry_wait_s: float,
    room_flow_config: dict[str, str],
    close_process_name: str,
    pre_room_confirm_steps: list[Path],
    retry_error_contains: list[str],
) -> str:
    attempts = max(1, retry_count)
    last_error: RuntimeError | None = None
    for attempt in range(1, attempts + 1):
        _close_process_before_room_creation(close_process_name)
        _switch_to_room_window(automation, room_flow_config)
        _click_pre_room_confirm_steps(
            automation,
            pre_room_confirm_steps,
            template_dir=template_dir,
            debug_dir=debug_dir,
        )
        print(f"[chain] create room attempt {attempt}/{attempts}")
        try:
            return run_create_password_room(
                automation,
                flow_path=flow_path,
                template_dir=template_dir,
                debug_dir=debug_dir,
                password=password,
                branch_timeout=branch_timeout,
            )
        except RuntimeError as exc:
            last_error = exc
            if attempt >= attempts or not _matches_retry_error(exc, retry_error_contains):
                raise
            print(
                "[chain] room password input was not ready; "
                f"wait {retry_wait_s:g}s and retry room creation. error={exc}"
            )
            time.sleep(max(0.0, retry_wait_s))
    if last_error is not None:
        raise last_error
    raise RuntimeError("Room creation failed without an error.")


def _close_process_before_room_creation(process_name: str) -> None:
    process_name = process_name.strip()
    if not process_name or not _process_exists_by_name(process_name):
        return
    print(f"[chain] {process_name} exists before room creation, force closing")
    if not _kill_process_by_name(process_name):
        raise RuntimeError(f"Failed to close {process_name} before room creation.")


def _click_pre_room_confirm_steps(
    automation: ImageAutomation,
    step_paths: list[Path],
    *,
    template_dir: Path,
    debug_dir: Path,
) -> None:
    for step_path in step_paths:
        step = step_from_toml(step_path, template_dir=template_dir, action="click")
        result = automation.find(step.target)
        preview_path = automation.save_preview(
            result,
            debug_dir / f"pre_room_{step.id}_probe.png",
        )
        if not result.found:
            print(
                f"[chain] pre-room confirm skipped: {step.id}, "
                f"confidence={result.match.confidence:.3f}, preview={preview_path}"
            )
            continue
        print(
            f"[chain] pre-room confirm found: {step.id}, "
            f"confidence={result.match.confidence:.3f}"
        )
        automation.click(step.target, button=step.button, settle_ms=step.click_settle_ms)


def _switch_to_room_window(
    automation: ImageAutomation,
    room_flow_config: dict[str, str],
) -> None:
    process_name = room_flow_config.get("pname", "")
    if not process_name:
        return
    window_role = room_flow_config.get("window_role", "main")
    hwnd = _resolve_hwnd(
        None,
        process_name,
        window_role,
        current_hwnd=automation.hwnd,
        title_contains=room_flow_config.get("title_contains", ""),
        class_contains=room_flow_config.get("class_contains", ""),
        size_filters=_window_size_filters_from_mapping(room_flow_config),
        timeout_ms=_int_or_default(room_flow_config.get("window_timeout_ms"), 0),
    )
    if hwnd is not None and hwnd != automation.hwnd:
        automation.hwnd = hwnd
        automation.activate()
        print(f"[chain] room window=0x{hwnd:X} role={window_role}")


def _matches_retry_error(exc: RuntimeError, retry_error_contains: list[str]) -> bool:
    if not retry_error_contains:
        return True
    text = str(exc)
    return any(token in text for token in retry_error_contains)


def _ready_step_visible(
    automation: ImageAutomation,
    flow_path: str | Path,
    template_dir: Path,
    *,
    debug_dir: Path,
    flow_config: dict[str, str],
    ready_step_id: str,
    param_overrides: dict[str, str],
    attempt: int = 1,
    total_attempts: int = 1,
) -> bool:
    process_name = flow_config.get("pname", "")
    window_role = flow_config.get("window_role", "current")
    if process_name:
        try:
            hwnd = _resolve_hwnd(
                None,
                process_name,
                window_role,
                current_hwnd=automation.hwnd,
                title_contains=flow_config.get("title_contains", ""),
                class_contains=flow_config.get("class_contains", ""),
                size_filters=_window_size_filters_from_mapping(flow_config),
                timeout_ms=0,
            )
        except ValueError as exc:
            print(f"[chain] ready window not available: {exc}")
            return False
        if hwnd is not None and hwnd != automation.hwnd:
            automation.hwnd = hwnd
            automation.activate()
            print(f"[chain] ready check window=0x{hwnd:X} role={window_role}")

    ready_step = _load_ready_step(flow_path, template_dir, ready_step_id, param_overrides)
    result = automation.find(ready_step.target)
    preview_path = automation.save_preview(result, debug_dir / f"{ready_step_id}_probe.png")
    prefix = f"{ready_step_id} probe"
    if total_attempts > 1:
        prefix = f"{prefix} {attempt}/{total_attempts}"
    print(
        f"{prefix}: "
        f"found={result.found}, confidence={result.match.confidence:.3f}, "
        f"center={result.screen_center}, preview={preview_path}"
    )
    return bool(result.found)


def _load_ready_step(
    flow_path: str | Path,
    template_dir: Path,
    ready_step_id: str,
    param_overrides: dict[str, str],
):
    steps, *_rest = load_action_flow(
        flow_path,
        template_dir,
        overrides=param_overrides,
    )
    if ready_step_id not in steps:
        raise ValueError(f"Flow TOML is missing [steps.{ready_step_id}]: {flow_path}")
    return steps[ready_step_id]


def _run_action_flow(
    automation: ImageAutomation,
    flow_path: str | Path,
    template_dir: Path,
    *,
    debug_dir: Path,
    param_overrides: dict[str, str],
    initial_window_context: dict[str, str],
    runtime: _FlowRuntime | None = None,
) -> ImageAutomation:
    steps, actions, groups, default_delay_ms, params, flow_config = load_action_flow(
        flow_path,
        template_dir,
        overrides=param_overrides,
    )
    game_start_pname = flow_config.get("pname", "")
    game_window_role = flow_config.get("window_role", "current")
    game_title_contains = flow_config.get("title_contains", "")
    game_class_contains = flow_config.get("class_contains", "")
    game_window_timeout_ms = _int_or_default(flow_config.get("window_timeout_ms"), 0)
    game_size_filters = _window_size_filters_from_mapping(flow_config)
    if game_start_pname and not _current_window_matches(
        automation.hwnd,
        game_start_pname,
        game_window_role,
        title_contains=game_title_contains,
        class_contains=game_class_contains,
        size_filters=game_size_filters,
    ):
        game_start_hwnd = _resolve_hwnd(
            None,
            game_start_pname,
            game_window_role,
            current_hwnd=automation.hwnd,
            title_contains=game_title_contains,
            class_contains=game_class_contains,
            size_filters=game_size_filters,
            timeout_ms=game_window_timeout_ms,
        )
        if game_start_hwnd is not None and game_start_hwnd != automation.hwnd:
            automation.hwnd = game_start_hwnd
            automation.activate()
            print(f"[chain] game flow initial window=0x{game_start_hwnd:X} role={game_window_role}")
    elif game_start_pname:
        print(f"[chain] keep current window for {game_start_pname} role={game_window_role}")
    if params:
        printable = ", ".join(f"{key}={value}" for key, value in sorted(params.items()))
        print(f"[params] {printable}")
    runner = StepRunner(
        automation,
        list(steps.values()),
        debug_dir=debug_dir,
        retry_mouse_region=_retry_mouse_region(params, flow_config),
    )

    window_context = {
        **initial_window_context,
        "pname": flow_config.get("pname", initial_window_context.get("pname", "")),
        "window_role": game_window_role,
        "title_contains": game_title_contains,
        "class_contains": game_class_contains,
        "window_timeout_ms": str(game_window_timeout_ms),
        **{key: str(value) for key, value in game_size_filters.items()},
    }
    _run_flow_actions(
        automation,
        runner,
        steps,
        actions,
        groups,
        params,
        default_delay_ms=default_delay_ms,
        template_dir=template_dir,
        flow_dir=Path(flow_path).parent,
        rules=_flow_rules(flow_config),
        window_context=window_context,
        runtime=runtime,
    )
    return automation


def _random_password(length: int) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(random.choice(alphabet) for _ in range(max(1, length)))


def _read_flow_config(path: str | Path) -> dict[str, str]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    flow = data.get("flow", {})
    if not isinstance(flow, dict):
        return {}
    return {str(key): str(value) for key, value in flow.items() if value is not None}


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    main()
