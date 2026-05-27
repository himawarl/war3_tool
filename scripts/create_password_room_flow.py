from __future__ import annotations

import argparse
import random
import string
import sys
import time
from pathlib import Path

from war3_tool.automation import ImageAutomation, step_from_toml
from war3_tool.tools.image_finder.service import ensure_template_image_dir

STEP_DIR = Path("asserts/image_steps")
DEFAULT_STEPS = {
    "open_create_room": STEP_DIR / "创建房间_详情_1.toml",
    "direct_password_box": STEP_DIR / "输入房间密码_2a_1.toml",
    "direct_confirm": STEP_DIR / "创建密码房间_2a.toml",
    "already_in_room_confirm": STEP_DIR / "已有房间_确定_2b.toml",
    "room_password_box": STEP_DIR / "房间内输入密码_2b_1.toml",
}
BLUE = "\033[94m"
RESET = "\033[0m"


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Create or update a Warcraft room password.")
    parser.add_argument("--hwnd", required=True, help="Target window handle, decimal or 0x hex.")
    parser.add_argument(
        "--template-dir",
        default=str(ensure_template_image_dir()),
        help="Directory containing template images referenced by step TOML files.",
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
        default="asserts/debug_previews/create_password_room",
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
    template_dir = Path(args.template_dir)

    steps = {
        key: step_from_toml(path, template_dir=template_dir, action="click", step_id=key)
        for key, path in DEFAULT_STEPS.items()
    }
    direct_probe = step_from_toml(
        DEFAULT_STEPS["direct_password_box"],
        template_dir=template_dir,
        action="find",
        step_id="direct_password_box",
    )
    existing_probe = step_from_toml(
        DEFAULT_STEPS["already_in_room_confirm"],
        template_dir=template_dir,
        action="find",
        step_id="already_in_room_confirm",
    )

    print(f"password={password}")
    _click_step(automation, steps["open_create_room"], debug_dir)

    branch = _wait_for_branch(
        automation,
        direct_probe,
        existing_probe,
        debug_dir,
        timeout=args.branch_timeout,
    )

    if branch == "2a":
        print("branch=2a direct password dialog")
        if args.dry_branch:
            return
        _click_step(automation, steps["direct_password_box"], debug_dir)
        _type_password(automation, password, "direct_password_input")
        _click_step(automation, steps["direct_confirm"], debug_dir)
        print("done=2a")
        return

    if branch == "2b":
        print("branch=2b already in room")
        if args.dry_branch:
            return
        _click_until_gone(
            automation,
            steps["already_in_room_confirm"],
            debug_dir,
            timeout=args.branch_timeout,
        )
        _click_step(automation, steps["room_password_box"], debug_dir)
        _type_password(automation, password, "room_password_input")
        print("done=2b")
        return

    raise RuntimeError("Neither 2a password dialog nor 2b existing-room prompt was found.")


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


def _type_password(automation: ImageAutomation, password: str, step_id: str) -> None:
    print(f"[step] type {step_id}")
    started_at = time.perf_counter()
    automation.type_text(password)
    automation.press_key("enter")
    _print_elapsed(step_id, started_at)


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
