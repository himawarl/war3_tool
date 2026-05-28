from __future__ import annotations

import argparse
import random
import string
import sys
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

from war3_tool.automation import AutomationStep, ImageAutomation, template_target_from_step
from war3_tool.tools.image_finder.service import (
    ImageFindStepConfig,
    resolve_template_image_dir,
    runtime_base_dir,
)

DEFAULT_KEY_DELAY_MS = 50
BLUE = "\033[94m"
RESET = "\033[0m"


@dataclass(frozen=True, slots=True)
class RoomFlowSteps:
    open_step: str
    direct_probe_step: str
    direct_input_step: str
    direct_confirm_step: str
    existing_probe_step: str
    existing_confirm_step: str
    room_input_step: str
    direct_key_sequence: str
    room_key_sequence: str

    def step_ids(self) -> set[str]:
        return {
            self.open_step,
            self.direct_probe_step,
            self.direct_input_step,
            self.direct_confirm_step,
            self.existing_probe_step,
            self.existing_confirm_step,
            self.room_input_step,
        }


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Create or update a Warcraft room password.")
    parser.add_argument("--hwnd", required=True, help="Target window handle, decimal or 0x hex.")
    parser.add_argument(
        "--template-dir",
        help="Directory containing template images referenced by step TOML files.",
    )
    parser.add_argument(
        "--flow",
        required=True,
        help="Room creation TOML file containing all image steps.",
    )
    parser.add_argument("--password", help="Password to type. Random by default.")
    parser.add_argument("--password-length", type=int, default=6)
    parser.add_argument(
        "--background-click",
        action="store_true",
        help="Use WM mouse/char messages instead of moving the real mouse.",
    )
    parser.add_argument(
        "--debug-dir",
        default=str(runtime_base_dir() / "asserts" / "debug_previews" / "create_password_room"),
        help="Directory for per-step match previews.",
    )
    parser.add_argument(
        "--branch-timeout",
        type=float,
        default=1.2,
        help="Seconds to wait when deciding whether 2a or 2b is visible.",
    )
    parser.add_argument(
        "--dry-branch",
        action="store_true",
        help="Only click step 1 and report which branch is visible.",
    )
    args = parser.parse_args()

    hwnd = int(args.hwnd, 0)
    password = args.password or _random_password(args.password_length)
    automation = ImageAutomation(
        hwnd=hwnd,
        background_click=args.background_click,
        activate_on_start=True,
    )
    debug_dir = Path(args.debug_dir)
    template_dir = resolve_template_image_dir(
        args.template_dir,
        workflow_dir=Path(args.flow).parent,
    )

    run_create_password_room(
        automation,
        flow_path=args.flow,
        template_dir=template_dir,
        debug_dir=debug_dir,
        password=password,
        branch_timeout=args.branch_timeout,
        dry_branch=args.dry_branch,
    )


def run_create_password_room(
    automation: ImageAutomation,
    *,
    flow_path: str | Path,
    template_dir: str | Path | None = None,
    debug_dir: str | Path | None = None,
    password: str,
    branch_timeout: float = 1.2,
    dry_branch: bool = False,
) -> str:
    template_dir = resolve_template_image_dir(template_dir, workflow_dir=Path(flow_path).parent)
    debug_dir = (
        Path(debug_dir)
        if debug_dir is not None
        else runtime_base_dir() / "asserts" / "debug_previews" / "create_password_room"
    )

    steps, key_sequences, flow_steps = _load_flow(flow_path, template_dir)
    direct_probe = steps[flow_steps.direct_probe_step]
    existing_probe = steps[flow_steps.existing_probe_step]

    print(f"password={password}")
    _click_step(automation, steps[flow_steps.open_step], debug_dir)

    branch = _wait_for_branch(
        automation,
        direct_probe,
        existing_probe,
        debug_dir,
        timeout=branch_timeout,
    )

    if branch == "2a":
        print("branch=2a direct password dialog")
        if dry_branch:
            return "2a"
        _click_step(automation, steps[flow_steps.direct_input_step], debug_dir)
        _run_key_sequence(
            automation,
            flow_steps.direct_key_sequence,
            key_sequences.get(flow_steps.direct_key_sequence, []),
            password=password,
            steps=steps,
            debug_dir=debug_dir,
        )
        _click_step(automation, steps[flow_steps.direct_confirm_step], debug_dir)
        print("done=2a")
        return "2a"

    if branch == "2b":
        print("branch=2b already in room")
        if dry_branch:
            return "2b"
        _click_until_gone(
            automation,
            steps[flow_steps.existing_confirm_step],
            debug_dir,
            timeout=branch_timeout,
        )
        _click_step(automation, steps[flow_steps.room_input_step], debug_dir)
        _run_key_sequence(
            automation,
            flow_steps.room_key_sequence,
            key_sequences.get(flow_steps.room_key_sequence, []),
            password=password,
            steps=steps,
            debug_dir=debug_dir,
        )
        print("done=2b")
        return "2b"

    raise RuntimeError("No configured room branch was found.")


def _click_step(automation: ImageAutomation, step, debug_dir: Path) -> None:
    print(f"[step] click {step.id}")
    started_at = time.perf_counter()
    result = automation.click(step.target, button=step.button)
    preview_path = automation.save_preview(result, debug_dir / f"{step.id}.png")
    print(
        f"{step.id}: confidence={result.match.confidence:.3f}, "
        f"center={result.screen_center}, preview={preview_path}"
    )
    _print_elapsed(step.id, started_at)


def _load_flow(
    path: str | Path,
    template_dir: Path,
) -> tuple[dict[str, AutomationStep], dict[str, list[dict]], RoomFlowSteps]:
    flow_path = Path(path)
    data = tomllib.loads(flow_path.read_text(encoding="utf-8"))
    flow_steps = _load_room_flow_steps(data, flow_path)
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, dict):
        raise ValueError(f"Flow TOML is missing [steps]: {flow_path}")

    steps: dict[str, AutomationStep] = {}
    for key in sorted(flow_steps.step_ids()):
        raw_config = raw_steps.get(key)
        if not isinstance(raw_config, dict):
            raise ValueError(f"Flow TOML is missing [steps.{key}]: {flow_path}")
        config = _step_config_from_mapping(raw_config, flow_path, key)
        steps[key] = AutomationStep(
            id=key,
            target=template_target_from_step(config, template_dir=template_dir, name=key),
            action="click",
        )
    return steps, _load_key_sequences(data), flow_steps


def _load_room_flow_steps(data: dict, flow_path: Path) -> RoomFlowSteps:
    raw_flow = data.get("flow")
    if not isinstance(raw_flow, dict):
        raise ValueError(f"Flow TOML is missing [flow]: {flow_path}")
    return RoomFlowSteps(
        open_step=_required_flow_text(raw_flow, "open_step", flow_path),
        direct_probe_step=_required_flow_text(raw_flow, "direct_probe_step", flow_path),
        direct_input_step=_required_flow_text(raw_flow, "direct_input_step", flow_path),
        direct_confirm_step=_required_flow_text(raw_flow, "direct_confirm_step", flow_path),
        existing_probe_step=_required_flow_text(raw_flow, "existing_probe_step", flow_path),
        existing_confirm_step=_required_flow_text(raw_flow, "existing_confirm_step", flow_path),
        room_input_step=_required_flow_text(raw_flow, "room_input_step", flow_path),
        direct_key_sequence=_required_flow_text(raw_flow, "direct_key_sequence", flow_path),
        room_key_sequence=_required_flow_text(raw_flow, "room_key_sequence", flow_path),
    )


def _required_flow_text(raw_flow: dict, key: str, flow_path: Path) -> str:
    value = str(raw_flow.get(key) or "").strip()
    if not value:
        raise ValueError(f"Flow TOML is missing [flow].{key}: {flow_path}")
    return value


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
    ):
        value = data.get(field)
        if value is None and field in aliases:
            value = data.get(aliases[field])
        if value is not None:
            kwargs[field] = caster(value)
    return ImageFindStepConfig(**kwargs)


def _load_key_sequences(data: dict) -> dict[str, list[dict]]:
    raw_sequences = data.get("key_sequences", {})
    if not isinstance(raw_sequences, dict):
        return {}

    sequences: dict[str, list[dict]] = {}
    for name, sequence in raw_sequences.items():
        if not isinstance(sequence, dict):
            continue
        delay_ms = int(sequence.get("delay_ms", DEFAULT_KEY_DELAY_MS))
        actions = sequence.get("actions", [])
        if not isinstance(actions, list):
            continue
        normalized_actions: list[dict] = []
        for action in actions:
            if not isinstance(action, dict):
                continue
            normalized = dict(action)
            normalized.setdefault("delay_ms", delay_ms)
            normalized_actions.append(normalized)
        sequences[str(name)] = normalized_actions
    return sequences


def _click_until_gone(
    automation: ImageAutomation,
    step,
    debug_dir: Path,
    *,
    timeout: float,
    retries: int = 3,
) -> None:
    for attempt in range(1, retries + 1):
        print(f"[step] click {step.id} attempt {attempt}/{retries}")
        _click_step(automation, step, debug_dir)
        time.sleep(0.35)
        still_visible = _probe_step(
            automation,
            step,
            debug_dir,
            timeout=timeout,
        )
        if still_visible is None:
            print(f"{step.id}: gone after click")
            return
        print(
            f"{step.id}: still visible after click, "
            f"confidence={still_visible.match.confidence:.3f}"
        )
    raise RuntimeError(f"{step.id} did not disappear after {retries} clicks.")


def _probe_step(automation: ImageAutomation, step, debug_dir: Path, *, timeout: float):
    print(f"[step] probe {step.id}")
    started_at = time.perf_counter()
    result = automation.wait(_target_with_timeout(step.target, timeout))
    _log_probe_result(automation, step.id, result, debug_dir, started_at)
    return result if result.found else None


def _wait_for_branch(
    automation: ImageAutomation,
    direct_step,
    existing_step,
    debug_dir: Path,
    *,
    timeout: float,
) -> str | None:
    print("[branch] wait for 2a/2b")
    started_at = time.perf_counter()
    deadline = started_at + max(0.0, timeout)
    attempt = 1
    while True:
        print(f"[branch] scan attempt {attempt}: 2a -> 2b")
        direct = _probe_step_once(automation, direct_step, debug_dir)
        if direct is not None:
            _print_elapsed("branch_decision", started_at)
            return "2a"

        existing = _probe_step_once(automation, existing_step, debug_dir)
        if existing is not None:
            _print_elapsed("branch_decision", started_at)
            return "2b"

        now = time.perf_counter()
        if now >= deadline:
            _print_elapsed("branch_decision", started_at)
            return None
        time.sleep(min(0.05, max(0.0, deadline - now)))
        attempt += 1


def _probe_step_once(automation: ImageAutomation, step, debug_dir: Path):
    print(f"[step] probe-once {step.id}")
    started_at = time.perf_counter()
    result = automation.find(step.target)
    _log_probe_result(automation, step.id, result, debug_dir, started_at)
    return result if result.found else None


def _log_probe_result(
    automation: ImageAutomation,
    step_id: str,
    result,
    debug_dir: Path,
    started_at: float,
) -> None:
    preview_path = automation.save_preview(result, debug_dir / f"{step_id}.png")
    status = "found" if result.found else "not_found"
    print(
        f"{step_id}: {status}, confidence={result.match.confidence:.3f}, "
        f"center={result.screen_center}, preview={preview_path}"
    )
    _print_elapsed(step_id, started_at)


def _target_with_timeout(target, timeout: float):
    return type(target)(
        name=target.name,
        image_path=target.image_path,
        region=target.region,
        options=type(target.options)(
            threshold=target.options.threshold,
            min_scale=target.options.min_scale,
            max_scale=target.options.max_scale,
            scale_step=target.options.scale_step,
            timeout_s=timeout,
            interval_s=target.options.interval_s,
        ),
    )


def _run_key_sequence(
    automation: ImageAutomation,
    sequence_name: str,
    actions: list[dict],
    *,
    password: str,
    steps: dict[str, AutomationStep],
    debug_dir: Path,
) -> None:
    if not actions:
        actions = [
            {"type": "text", "value": "{password}", "delay_ms": DEFAULT_KEY_DELAY_MS},
            {"type": "key", "key": "enter", "delay_ms": DEFAULT_KEY_DELAY_MS},
        ]
    print(f"[keys] start {sequence_name}")
    started_at = time.perf_counter()
    for index, action in enumerate(actions, start=1):
        _run_key_action(
            automation,
            sequence_name,
            index,
            action,
            password=password,
            steps=steps,
            debug_dir=debug_dir,
        )
    _print_elapsed(sequence_name, started_at)


def _run_key_action(
    automation: ImageAutomation,
    sequence_name: str,
    index: int,
    action: dict,
    *,
    password: str,
    steps: dict[str, AutomationStep],
    debug_dir: Path,
) -> None:
    action_type = str(action.get("type") or action.get("action") or "key").strip().lower()
    delay_ms = int(action.get("delay_ms", DEFAULT_KEY_DELAY_MS))
    label = f"{sequence_name}.{index}"
    if action_type == "text":
        value = _render_action_value(str(action.get("value") or ""), password=password)
        print(f"[keys] {label}: text len={len(value)}")
        automation.type_text(value)
    elif action_type == "combo":
        keys = action.get("keys") or action.get("key") or []
        if isinstance(keys, str):
            keys = [part.strip() for part in keys.split("+") if part.strip()]
        print(f"[keys] {label}: combo {'+'.join(keys)}")
        automation.press_combo(keys)
    elif action_type in {"click_step", "click_image", "image"}:
        step_name = str(action.get("step") or "").strip()
        if step_name not in steps:
            raise KeyError(f"Unknown click_step in {sequence_name}: {step_name}")
        print(f"[keys] {label}: click_step {step_name}")
        _click_step(automation, steps[step_name], debug_dir)
    else:
        key = str(action.get("key") or action.get("value") or "").strip()
        if not key:
            raise ValueError(f"Missing key for {sequence_name}.{index}")
        print(f"[keys] {label}: key {key}")
        automation.press_key(key)
    if delay_ms > 0:
        time.sleep(delay_ms / 1000)


def _render_action_value(value: str, *, password: str) -> str:
    return value.replace("{password}", password)


def _random_password(length: int) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(random.choice(alphabet) for _ in range(max(1, length)))


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _print_elapsed(step_id: str, started_at: float) -> None:
    elapsed_ms = (time.perf_counter() - started_at) * 1000
    print(f"{BLUE}{step_id}: elapsed={elapsed_ms:.1f} ms{RESET}")


if __name__ == "__main__":
    main()
