# -*- mode: python ; coding: utf-8 -*-

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules


project_root = Path(SPECPATH).parents[1]
src_dir = project_root / "src"
scripts_dir = project_root / "scripts"
icon_path = src_dir / "war3_tool" / "resources" / "icons" / "app.ico"
exe_name = os.environ.get("WAR3_RUNNER_EXE_NAME", "war3-tool-runner")
console = os.environ.get("WAR3_RUNNER_CONSOLE", "1") != "0"
uac_admin = os.environ.get("WAR3_RUNNER_UAC_ADMIN", "1") != "0"

if str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

hiddenimports = [
    "war3_tool.core.pyinstaller_cleanup",
    "scripts.create_password_room_flow",
    "scripts.image_step_runner",
    *collect_submodules("pynput"),
]

excluded_imports = [
    "NodeGraphQt",
    "PySide6",
    "war3_tool.app",
    "war3_tool.ui",
]


a = Analysis(
    [str(scripts_dir / "create_room_then_start_game.py")],
    pathex=[str(project_root), str(src_dir)],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(Path(SPECPATH) / "runtime_cleanup.py")],
    excludes=excluded_imports,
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
    runtime_tmpdir=None,
    console=console,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=uac_admin,
    icon=str(icon_path) if icon_path.exists() else None,
)
