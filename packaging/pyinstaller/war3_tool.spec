# -*- mode: python ; coding: utf-8 -*-

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules


project_root = Path(SPECPATH).parents[1]
src_dir = project_root / "src"
icon_path = src_dir / "war3_tool" / "resources" / "icons" / "app.ico"
tools_dir = src_dir / "war3_tool" / "tools"
exe_name = os.environ.get("WAR3_TOOL_EXE_NAME", "war3-tool")
console = os.environ.get("WAR3_TOOL_CONSOLE") == "1"

if str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))

available_tool_ids = sorted(
    path.name
    for path in tools_dir.iterdir()
    if path.is_dir() and (path / "__init__.py").is_file()
)
requested_tool_ids = [
    tool_id.strip()
    for tool_id in os.environ.get("WAR3_TOOL_PACKAGE_TOOLS", "").split(",")
    if tool_id.strip()
]
selected_tool_ids = requested_tool_ids or available_tool_ids

tool_hiddenimports = []
for tool_id in selected_tool_ids:
    tool_hiddenimports += collect_submodules(f"war3_tool.tools.{tool_id}")
tool_hiddenimports.append("war3_tool.core.pyinstaller_cleanup")

excluded_tool_imports = [
    f"war3_tool.tools.{tool_id}"
    for tool_id in available_tool_ids
    if tool_id not in selected_tool_ids
]


a = Analysis(
    [str(src_dir / "war3_tool" / "__main__.py")],
    pathex=[str(project_root), str(src_dir)],
    binaries=[],
    datas=[
        (str(src_dir / "war3_tool" / "resources"), "war3_tool/resources"),
    ],
    hiddenimports=tool_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(Path(SPECPATH) / "runtime_cleanup.py")],
    excludes=excluded_tool_imports,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=exe_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    # Keep PyInstaller's onefile extraction directory at its default.
    # On Windows this resolves under the current user's temp directory.
    runtime_tmpdir=None,
    console=console,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
    icon=str(icon_path),
)
