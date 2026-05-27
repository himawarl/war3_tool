from __future__ import annotations

import argparse
import sys
from pathlib import Path

from war3_tool.automation import ImageAutomation, SourceFrame, StepRunner, step_from_toml
from war3_tool.tools.image_finder.service import ensure_template_image_dir, read_image


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Run image automation steps one by one.")
    parser.add_argument("--hwnd", help="Target window handle, supports decimal or 0x hex.")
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
        required=True,
        help="Step TOML path. Repeat this option to build an ordered flow.",
    )
    parser.add_argument(
        "--action",
        action="append",
        help="Action for each --step: find, click, or move. Defaults to find.",
    )
    parser.add_argument("--run-step", help="Only run this step id/name. This is the default mode.")
    parser.add_argument("--all", action="store_true", help="Run the full ordered flow.")
    args = parser.parse_args()

    actions = args.action or []
    steps = [
        step_from_toml(
            step_path,
            template_dir=args.template_dir,
            action=actions[index] if index < len(actions) else "find",
        )
        for index, step_path in enumerate(args.step)
    ]
    hwnd = int(args.hwnd, 0) if args.hwnd else None
    source_provider = _offline_source_provider(args.source_image, args.source_region)
    runner = StepRunner(
        ImageAutomation(
            hwnd=hwnd,
            background_click=args.background_click,
            activate_on_start=hwnd is not None and source_provider is None,
            source_provider=source_provider,
        ),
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


def _parse_rect(value: str) -> tuple[int, int, int, int]:
    parts = [int(part.strip()) for part in value.split(",") if part.strip()]
    if len(parts) != 4:
        raise ValueError("region must be x,y,width,height")
    return (parts[0], parts[1], max(1, parts[2]), max(1, parts[3]))


if __name__ == "__main__":
    main()
