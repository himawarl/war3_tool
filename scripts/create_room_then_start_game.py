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
    DEFAULT_FLOW as DEFAULT_ROOM_FLOW,
)  # noqa: E402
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
    _resolve_hwnd,
    _run_flow_actions,
    _flow_rules,
    _window_size_filters_from_mapping,
)  # noqa: E402
from war3_tool.automation import (  # noqa: E402
    AutomationStep,
    ImageAutomation,
    StepRunner,
    template_target_from_step,
)
from war3_tool.tools.image_finder.service import ImageFindStepConfig  # noqa: E402
from war3_tool.tools.image_finder.service import ensure_template_image_dir  # noqa: E402

DEFAULT_GAME_FLOW = Path("asserts/image_steps/kk_war3_游戏开始.toml")
DEFAULT_ATTRIBUTE_FLOW = Path("asserts/image_steps/kk_war3_修改属性_10_1.toml")
DEFAULT_INVASION_FLOW = Path("asserts/image_steps/kk_war3_异界入侵_11_1.toml")
DEFAULT_SAVE_FLOW = Path("asserts/image_steps/kk_war3_存档流程.toml")
DEFAULT_RUN_COUNT = 10
WORKFLOW_FILE_NAME = "workflow.toml"
DEFAULT_FLOW_PATHS = {
    "room": DEFAULT_ROOM_FLOW,
    "game": DEFAULT_GAME_FLOW,
    "attribute": DEFAULT_ATTRIBUTE_FLOW,
    "invasion": DEFAULT_INVASION_FLOW,
    "save": DEFAULT_SAVE_FLOW,
}
DEFAULT_FLOW_ORDER = ["game", "attribute", "invasion", "save"]


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Create a room, then start the Warcraft game flow."
    )
    parser.add_argument("--hwnd", help="Target window handle, supports decimal or 0x hex.")
    parser.add_argument(
        "--pname",
        help="Target process name, for example War3.exe. Used when --hwnd is not provided.",
    )
    parser.add_argument(
        "--background-click",
        action="store_true",
        help="Use window messages instead of real mouse/keyboard input.",
    )
    parser.add_argument(
        "--template-dir",
        default=str(ensure_template_image_dir()),
        help="Directory containing template images referenced by flow TOML files.",
    )
    parser.add_argument(
        "--flow-dir",
        help=f"Directory containing {WORKFLOW_FILE_NAME} with flow order and subflow files.",
    )
    parser.add_argument(
        "--room-flow",
        help="Room creation TOML flow. Overrides --flow-dir [flows].room.",
    )
    parser.add_argument(
        "--game-flow",
        help="Game start TOML flow. Overrides --flow-dir [flows].game.",
    )
    parser.add_argument(
        "--attribute-flow",
        help="Attribute modification TOML flow. Overrides --flow-dir [flows].attribute.",
    )
    parser.add_argument(
        "--invasion-flow",
        help="Invasion TOML flow. Overrides --flow-dir [flows].invasion.",
    )
    parser.add_argument(
        "--save-flow",
        help="Save/end-game TOML flow. Overrides --flow-dir [flows].save.",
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
        default="asserts/debug_previews/create_password_room",
        help="Directory for room creation previews.",
    )
    parser.add_argument(
        "--game-debug-dir",
        default="asserts/debug_previews/game_start",
        help="Directory for game start previews.",
    )
    parser.add_argument(
        "--param",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Override a game-flow parameter. Repeat for multiple parameters.",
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

    template_dir = Path(args.template_dir)
    workflow = _load_workflow_dir(args.flow_dir)
    flow_paths = _flow_paths_from_args(args, workflow)
    flow_order = _flow_order_from_workflow(workflow)
    param_overrides = {
        **_workflow_params(workflow),
        **_parse_param_overrides(args.param),
    }
    run_count = _run_count(args.run_count, param_overrides)
    room_flow_config = _read_flow_config(flow_paths["room"])
    game_flow_config = _read_flow_config(flow_paths["game"])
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

    for round_index in range(1, run_count + 1):
        print(f"[chain] round {round_index}/{run_count} start")
        password = args.password or _random_password(args.password_length)
        automation = _ensure_room_ready(
            automation,
            room_flow_path=flow_paths["room"],
            game_flow_path=flow_paths["game"],
            template_dir=template_dir,
            room_flow_config=room_flow_config,
            game_flow_config=game_flow_config,
            password=password,
            branch_timeout=args.branch_timeout,
            room_retry_count=args.room_retry_count,
            map_download_wait=args.map_download_wait,
            room_debug_dir=Path(args.room_debug_dir),
            game_debug_dir=Path(args.game_debug_dir),
        )

        runtime = _FlowRuntime()
        for flow_key in flow_order:
            if flow_key == "room":
                continue
            if flow_key not in flow_paths:
                raise KeyError(f"Unknown workflow flow id: {flow_key}")
            print(f"[chain] round {round_index}/{run_count}: {flow_key}")
            automation = _run_action_flow(
                automation,
                flow_paths[flow_key],
                template_dir,
                debug_dir=Path(args.game_debug_dir) / f"round_{round_index}" / flow_key,
                param_overrides=param_overrides if flow_key != "attribute" else {},
                initial_window_context=_initial_window_context(flow_key),
                runtime=runtime,
            )
        print(f"[chain] round {round_index}/{run_count} done")
    print("[chain] all rounds done")


def _ensure_room_ready(
    automation: ImageAutomation,
    *,
    room_flow_path: Path,
    game_flow_path: Path,
    template_dir: Path,
    room_flow_config: dict[str, str],
    game_flow_config: dict[str, str],
    password: str,
    branch_timeout: float,
    room_retry_count: int,
    map_download_wait: float,
    room_debug_dir: Path,
    game_debug_dir: Path,
) -> ImageAutomation:
    if _start_game_visible(
        automation,
        game_flow_path,
        template_dir,
        debug_dir=game_debug_dir,
        flow_config=game_flow_config,
    ):
        print("[chain] start game button is visible, skip room creation")
        return automation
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
    flow_paths = dict(DEFAULT_FLOW_PATHS)
    workflow_dir = workflow.get("_workflow_dir")
    raw_flows = workflow.get("flows", {})
    if isinstance(raw_flows, dict):
        for name, raw_path in raw_flows.items():
            if raw_path is None:
                continue
            flow_paths[str(name)] = _resolve_workflow_file(str(raw_path), workflow_dir)
    cli_overrides = {
        "room": args.room_flow,
        "game": args.game_flow,
        "attribute": args.attribute_flow,
        "invasion": args.invasion_flow,
        "save": args.save_flow,
    }
    for name, raw_path in cli_overrides.items():
        if raw_path:
            flow_paths[name] = Path(raw_path)
    return flow_paths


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
    return list(DEFAULT_FLOW_ORDER)


def _workflow_params(workflow: dict) -> dict[str, str]:
    raw_params = workflow.get("params", {})
    params = {}
    if isinstance(raw_params, dict):
        params = {str(name): str(value) for name, value in raw_params.items() if value is not None}
    raw_workflow = workflow.get("workflow", {})
    if isinstance(raw_workflow, dict) and raw_workflow.get("run_count") is not None:
        params.setdefault("run_count", str(raw_workflow["run_count"]))
    return params


def _initial_window_context(flow_key: str) -> dict[str, str]:
    if flow_key == "game":
        return {}
    return {"pname": "War3.exe", "window_role": "current"}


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
) -> str:
    attempts = max(1, retry_count)
    last_error: RuntimeError | None = None
    for attempt in range(1, attempts + 1):
        _close_war3_before_room_creation()
        _switch_to_room_window(automation, room_flow_config)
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
            if attempt >= attempts or not _looks_like_map_download_wait(exc):
                raise
            print(
                "[chain] room password input was not ready; "
                f"wait {retry_wait_s:g}s and retry room creation. error={exc}"
            )
            time.sleep(max(0.0, retry_wait_s))
    if last_error is not None:
        raise last_error
    raise RuntimeError("Room creation failed without an error.")


def _close_war3_before_room_creation() -> None:
    if not _process_exists_by_name("War3.exe"):
        return
    print("[chain] War3.exe exists before room creation, force closing")
    if not _kill_process_by_name("War3.exe"):
        raise RuntimeError("Failed to close War3.exe before room creation.")


def _switch_to_room_window(
    automation: ImageAutomation,
    room_flow_config: dict[str, str],
) -> None:
    process_name = room_flow_config.get("pname", "Platform.exe")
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


def _looks_like_map_download_wait(exc: RuntimeError) -> bool:
    text = str(exc)
    return any(
        token in text
        for token in (
            "direct_password_box",
            "room_password_box",
            "Neither 2a password dialog nor 2b existing-room prompt",
        )
    )


def _start_game_visible(
    automation: ImageAutomation,
    flow_path: str | Path,
    template_dir: Path,
    *,
    debug_dir: Path,
    flow_config: dict[str, str],
) -> bool:
    process_name = flow_config.get("pname", "Platform.exe")
    window_role = flow_config.get("window_role", "child")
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
        print(f"[chain] start game window not available: {exc}")
        return False
    if hwnd is not None and hwnd != automation.hwnd:
        automation.hwnd = hwnd
        automation.activate()
        print(f"[chain] start game check window=0x{hwnd:X} role={window_role}")

    start_step = _load_start_game_step(flow_path, template_dir)
    result = automation.find(start_step.target)
    preview_path = automation.save_preview(result, debug_dir / "start_game_probe.png")
    print(
        "start_game probe: "
        f"found={result.found}, confidence={result.match.confidence:.3f}, "
        f"center={result.screen_center}, preview={preview_path}"
    )
    return bool(result.found)


def _load_start_game_step(flow_path: str | Path, template_dir: Path):
    flow_file = Path(flow_path)
    data = tomllib.loads(flow_file.read_text(encoding="utf-8"))
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, dict) or not isinstance(raw_steps.get("start_game"), dict):
        raise ValueError(f"Flow TOML is missing [steps.start_game]: {flow_file}")
    raw_config = raw_steps["start_game"]
    template = str(raw_config.get("template") or "").strip()
    if not template:
        raise ValueError(f"Flow TOML is missing template for [steps.start_game]: {flow_file}")
    config = ImageFindStepConfig(
        template=Path(template).name,
        region=str(raw_config.get("region") or ""),
        threshold=float(raw_config.get("threshold", 0.85)),
        loop_count=int(raw_config.get("loop_count", raw_config.get("retry_count", 1))),
        interval_ms=int(raw_config.get("interval_ms", raw_config.get("retry_interval_ms", 100))),
        min_scale=float(raw_config.get("min_scale", 0.75)),
        max_scale=float(raw_config.get("max_scale", 1.35)),
        scale_step=float(raw_config.get("scale_step", 0.03)),
        match_mode=str(raw_config.get("match_mode", "gray")),
    )
    return AutomationStep(
        id="start_game",
        target=template_target_from_step(config, template_dir=template_dir, name="start_game"),
        action="click",
    )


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
    runner = StepRunner(automation, list(steps.values()), debug_dir=debug_dir)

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
