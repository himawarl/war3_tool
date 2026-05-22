from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtWidgets import QWidget


@dataclass(frozen=True, slots=True)
class ToolManifest:
    id: str
    title: str
    description: str
    category: str = "General"
    order: int = 100
    hidden: bool = False


@dataclass(frozen=True, slots=True)
class ToolSpec:
    manifest: ToolManifest
    create_panel: Callable[[], QWidget]
