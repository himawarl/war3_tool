from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from war3_tool.tools.w3x_analyzer.analyzer import analyze_w3x, discover_w3x_files

DEFAULT_OUTPUT_ROOT = Path.cwd() / "asserts" / "w3x"
MAP_SUFFIXES = {".w3x", ".w3m"}
EXPORT_OUTPUTS = ("json", "csv", "extract")


@dataclass(frozen=True, slots=True)
class AnalysisSummary:
    map_path: Path
    output_dir: Path | None
    map_name: str | None
    export_modes: tuple[str, ...]
    slk_item_count: int
    custom_item_count: int
    mall_item_count: int
    mall_item_unsupported_count: int
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.error is None


ProgressCallback = Callable[[int, int, AnalysisSummary | None], None]
LogCallback = Callable[[str], None]


def normalize_map_paths(paths: Iterable[str | Path]) -> list[Path]:
    normalized: list[Path] = []
    seen: set[str] = set()

    for raw_path in paths:
        path = Path(raw_path).expanduser().resolve()
        key = str(path).lower()
        if key in seen or not path.is_file() or path.suffix.lower() not in MAP_SUFFIXES:
            continue
        normalized.append(path)
        seen.add(key)

    return normalized


def discover_maps(folder: str | Path) -> list[Path]:
    return normalize_map_paths(discover_w3x_files(folder))


def run_batch(
    map_paths: Iterable[str | Path],
    output_root: str | Path | None = None,
    export_modes: Iterable[str] = ("all",),
    extract_all_blocks: bool = False,
    on_log: LogCallback | None = None,
    on_progress: ProgressCallback | None = None,
) -> list[AnalysisSummary]:
    maps = normalize_map_paths(map_paths)
    output_root_path = Path(output_root or DEFAULT_OUTPUT_ROOT).expanduser().resolve()
    selected_modes = tuple(export_modes) or ("all",)
    extract_known = "all" in selected_modes or "extract" in selected_modes
    results: list[AnalysisSummary] = []
    total = len(maps)

    for index, map_path in enumerate(maps, start=1):
        if on_log is not None:
            on_log(f"开始解析：{map_path}")

        try:
            raw_summary = analyze_w3x(
                map_path,
                output_root=output_root_path,
                extract_known=extract_known,
                all_blocks=extract_all_blocks and extract_known,
                export_mode=selected_modes,
            )
            summary = AnalysisSummary(
                map_path=map_path,
                output_dir=Path(raw_summary["output_dir"]),
                map_name=raw_summary.get("map_name"),
                export_modes=tuple(raw_summary.get("export_modes") or ()),
                slk_item_count=int(raw_summary["slk_item_count"]),
                custom_item_count=int(raw_summary["custom_item_count"]),
                mall_item_count=int(raw_summary.get("mall_item_count", 0)),
                mall_item_unsupported_count=int(raw_summary.get("mall_item_unsupported_count", 0)),
            )
            if on_log is not None:
                on_log(format_success(summary))
        except Exception as exc:  # noqa: BLE001 - surface per-map failures in the batch UI.
            summary = AnalysisSummary(
                map_path=map_path,
                output_dir=None,
                map_name=None,
                export_modes=selected_modes,
                slk_item_count=0,
                custom_item_count=0,
                mall_item_count=0,
                mall_item_unsupported_count=0,
                error=str(exc),
            )
            if on_log is not None:
                on_log(format_failure(summary))

        results.append(summary)
        if on_progress is not None:
            on_progress(index, total, summary)

    return results


def format_success(summary: AnalysisSummary) -> str:
    outputs = ", ".join(summary.export_modes) if summary.export_modes else "无"
    item_line = (
        f"物品：SLK {summary.slk_item_count} 个，"
        f"自定义 {summary.custom_item_count} 个，商城 {summary.mall_item_count} 个"
    )
    if summary.mall_item_unsupported_count:
        item_line += f"，未解析商城来源 {summary.mall_item_unsupported_count} 个"
    return f"完成：{summary.output_dir}\n导出：{outputs}\n{item_line}"


def format_failure(summary: AnalysisSummary) -> str:
    return f"失败：{summary.map_path}\n{summary.error}"
