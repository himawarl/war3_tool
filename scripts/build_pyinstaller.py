from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SPEC_FILE = PROJECT_ROOT / "packaging" / "pyinstaller" / "war3_tool.spec"
TOOLS_DIR = PROJECT_ROOT / "src" / "war3_tool" / "tools"
DIST_DIR = PROJECT_ROOT / "dist"
KPRUN_DIST_DIR = Path("F:/kprun")
WORK_DIR = PROJECT_ROOT / "build" / "pyinstaller"


def discover_tool_ids() -> list[str]:
    return sorted(
        path.name
        for path in TOOLS_DIR.iterdir()
        if path.is_dir() and (path / "__init__.py").is_file()
    )


def normalize_tool_ids(values: list[str] | None) -> list[str]:
    if not values:
        return []

    tool_ids: list[str] = []
    seen: set[str] = set()
    for value in values:
        for item in value.split(","):
            tool_id = item.strip()
            if tool_id and tool_id not in seen:
                tool_ids.append(tool_id)
                seen.add(tool_id)
    return tool_ids


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the War3 Tool desktop app with PyInstaller onefile mode.",
    )
    parser.add_argument(
        "--tool",
        action="append",
        dest="tools",
        metavar="TOOL_ID",
        help="Only package the selected tool ID. Can be repeated or comma-separated.",
    )
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="List available tool IDs and exit.",
    )
    parser.add_argument(
        "--name",
        help="Executable base name. Defaults to war3-tool, or war3-tool-TOOL_ID for one tool.",
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="Build with a visible console window for debugging startup failures.",
    )
    parser.add_argument(
        "--skip-clean",
        action="store_true",
        help="Do not ask PyInstaller to clean its temporary cache before building.",
    )
    parser.add_argument(
        "--kprun",
        action="store_true",
        help=f"Shortcut for --dist-dir {KPRUN_DIST_DIR}.",
    )
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=DIST_DIR,
        help=f"Output directory for the executable. Default: {DIST_DIR}",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=WORK_DIR,
        help=f"PyInstaller work directory. Default: {WORK_DIR}",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.kprun:
        args.dist_dir = KPRUN_DIST_DIR

    available_tool_ids = discover_tool_ids()
    selected_tool_ids = normalize_tool_ids(args.tools)

    if args.list_tools:
        print("Available tools:")
        for tool_id in available_tool_ids:
            print(f"  {tool_id}")
        return 0

    unknown_tool_ids = sorted(set(selected_tool_ids) - set(available_tool_ids))
    if unknown_tool_ids:
        print(f"Unknown tool ID(s): {', '.join(unknown_tool_ids)}", file=sys.stderr)
        print(f"Available tool ID(s): {', '.join(available_tool_ids)}", file=sys.stderr)
        return 2

    exe_name = args.name
    if not exe_name:
        exe_name = (
            f"war3-tool-{selected_tool_ids[0]}" if len(selected_tool_ids) == 1 else "war3-tool"
        )

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--distpath",
        str(args.dist_dir),
        "--workpath",
        str(args.work_dir),
    ]
    if not args.skip_clean:
        command.append("--clean")
    command.append(str(SPEC_FILE))

    environment = os.environ.copy()
    if selected_tool_ids:
        environment["WAR3_TOOL_PACKAGE_TOOLS"] = ",".join(selected_tool_ids)
    environment["WAR3_TOOL_EXE_NAME"] = exe_name
    if args.console:
        environment["WAR3_TOOL_CONSOLE"] = "1"

    print("Building onefile executable with PyInstaller...")
    if selected_tool_ids:
        print("Selected tools:", ", ".join(selected_tool_ids))
    else:
        print("Selected tools: all")
    print("Temporary extraction directory: PyInstaller default user temp directory")
    print("Command:", " ".join(command))

    completed = subprocess.run(command, cwd=PROJECT_ROOT, env=environment, check=False)
    if completed.returncode != 0:
        return completed.returncode

    print(f"Build complete: {args.dist_dir / f'{exe_name}.exe'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
