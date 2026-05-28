from __future__ import annotations

# ruff: noqa: E402,I001

import argparse
import random
import string
import sys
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
    _int_or_default,
    _parse_param_overrides,
    _resolve_hwnd,
    _run_flow_actions,
    _flow_rules,
    _window_size_filters_from_mapping,
)  # noqa: E402
from war3_tool.automation import ImageAutomation, StepRunner  # noqa: E402
from war3_tool.tools.image_finder.service import ensure_template_image_dir  # noqa: E402

DEFAULT_GAME_FLOW = Path("asserts/image_steps/kk_war3_游戏开始.toml")
DEFAULT_ATTRIBUTE_FLOW = Path("asserts/image_steps/kk_war3_修改属性_10_1.toml")
DEFAULT_INVASION_FLOW = Path("asserts/image_steps/kk_war3_异界入侵_11_1.toml")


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
        "--room-flow",
        default=str(DEFAULT_ROOM_FLOW),
        help="Room creation TOML flow.",
    )
    parser.add_argument(
        "--game-flow",
        default=str(DEFAULT_GAME_FLOW),
        help="Game start TOML flow.",
    )
    parser.add_argument(
        "--attribute-flow",
        default=str(DEFAULT_ATTRIBUTE_FLOW),
        help="Attribute modification TOML flow, run after game start.",
    )
    parser.add_argument(
        "--invasion-flow",
        default=str(DEFAULT_INVASION_FLOW),
        help="Invasion TOML flow, run after attribute modification.",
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
    args = parser.parse_args()

    template_dir = Path(args.template_dir)
    room_flow_config = _read_flow_config(args.room_flow)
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

    password = args.password or _random_password(args.password_length)
    automation = ImageAutomation(
        hwnd=hwnd,
        background_click=args.background_click,
        activate_on_start=True,
    )
    print("[chain] create room")
    branch = run_create_password_room(
        automation,
        flow_path=args.room_flow,
        template_dir=template_dir,
        debug_dir=args.room_debug_dir,
        password=password,
        branch_timeout=args.branch_timeout,
    )
    print(f"[chain] room ready via branch={branch}")

    runtime = _FlowRuntime()

    print("[chain] start game")
    automation = _run_action_flow(
        automation,
        args.game_flow,
        template_dir,
        debug_dir=Path(args.game_debug_dir),
        param_overrides=_parse_param_overrides(args.param),
        initial_window_context={},
        runtime=runtime,
    )

    print("[chain] modify attributes")
    automation = _run_action_flow(
        automation,
        args.attribute_flow,
        template_dir,
        debug_dir=Path(args.game_debug_dir) / "attributes",
        param_overrides={},
        initial_window_context={"pname": "War3.exe", "window_role": "current"},
        runtime=runtime,
    )

    print("[chain] invasion")
    automation = _run_action_flow(
        automation,
        args.invasion_flow,
        template_dir,
        debug_dir=Path(args.game_debug_dir) / "invasion",
        param_overrides=_parse_param_overrides(args.param),
        initial_window_context={"pname": "War3.exe", "window_role": "current"},
        runtime=runtime,
    )
    print("[chain] done")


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
