from __future__ import annotations

import argparse
import sys
from pathlib import Path

from war3_tool.automation import (
    FindOptions,
    ImageAutomation,
    SearchRegion,
    SourceFrame,
    TemplateTarget,
    template_target_from_step,
)
from war3_tool.tools.image_finder.service import (
    ensure_template_image_dir,
    load_image_find_step,
    read_image,
)


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Find or click an image in a window/client area.")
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
    parser.add_argument("--step", help="Image step TOML saved from the image finder tool.")
    parser.add_argument("--template", help="Template image path.")
    parser.add_argument(
        "--template-dir",
        default=str(ensure_template_image_dir()),
        help="Template directory used with --step.",
    )
    parser.add_argument("--name", default="target", help="Step/template name for logs.")
    parser.add_argument(
        "--region",
        default="0,0,100,100",
        help="Percent region in current source image: x,y,width,height.",
    )
    parser.add_argument("--threshold", type=float, default=0.85)
    parser.add_argument("--timeout", type=float, default=3.0)
    parser.add_argument("--interval", type=float, default=0.1)
    parser.add_argument("--min-scale", type=float, default=1.0)
    parser.add_argument("--max-scale", type=float, default=1.0)
    parser.add_argument("--scale-step", type=float, default=0.05)
    parser.add_argument("--preview", default="asserts/debug_previews/last_find.png")
    parser.add_argument("--click", action="store_true", help="Click the match center when found.")
    args = parser.parse_args()

    hwnd = int(args.hwnd, 0) if args.hwnd else None
    client = ImageAutomation(
        hwnd=hwnd,
        background_click=args.background_click,
        activate_on_start=hwnd is not None and not args.source_image,
        source_provider=_offline_source_provider(args.source_image, args.source_region),
    )
    if args.step:
        target = template_target_from_step(
            load_image_find_step(args.step),
            template_dir=args.template_dir,
            name=args.name,
        )
    else:
        if not args.template:
            parser.error("--template is required when --step is not provided")
        region = _parse_percent_region(args.region)
        target = TemplateTarget(
            name=args.name,
            image_path=Path(args.template),
            region=region,
            options=FindOptions(
                threshold=args.threshold,
                timeout_s=args.timeout,
                interval_s=args.interval,
                min_scale=args.min_scale,
                max_scale=args.max_scale,
                scale_step=args.scale_step,
            ),
        )
    result = client.click(target) if args.click else client.wait(target)
    preview_path = client.save_preview(result, args.preview)
    center = result.screen_center
    status = "found" if result.found else "not_found"
    print(
        f"{status}: {target.name}, confidence={result.match.confidence:.3f}, "
        f"scale={result.match.scale:.2f}, center={center}, preview={preview_path}"
    )


def _parse_percent_region(value: str) -> SearchRegion:
    parts = [float(part.strip()) for part in value.split(",") if part.strip()]
    if len(parts) != 4:
        raise ValueError("--region must be x,y,width,height")
    return SearchRegion.percent(parts[0], parts[1], parts[2], parts[3])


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


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    main()
