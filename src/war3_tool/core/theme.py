from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from importlib import resources
from string import Template

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication


class ThemeMode(StrEnum):
    LIGHT = "light"
    DARK = "dark"


@dataclass(frozen=True, slots=True)
class ThemePalette:
    window_bg: str
    content_bg: str
    panel_bg: str
    sidebar_bg: str
    sidebar_title: str
    sidebar_text: str
    sidebar_muted: str
    text: str
    muted_text: str
    border: str
    primary: str
    primary_hover: str
    primary_text: str
    input_bg: str
    nav_hover: str
    nav_selected: str
    nav_selected_text: str
    focus: str


PALETTES: dict[ThemeMode, ThemePalette] = {
    ThemeMode.LIGHT: ThemePalette(
        window_bg="#f4f6f8",
        content_bg="#f4f6f8",
        panel_bg="#ffffff",
        sidebar_bg="#151922",
        sidebar_title="#ffffff",
        sidebar_text="#d7dde5",
        sidebar_muted="#9aa6b2",
        text="#1e293b",
        muted_text="#475569",
        border="#d8dee8",
        primary="#3b82f6",
        primary_hover="#2563eb",
        primary_text="#ffffff",
        input_bg="#ffffff",
        nav_hover="#232a36",
        nav_selected="#3b82f6",
        nav_selected_text="#ffffff",
        focus="#f97316",
    ),
    ThemeMode.DARK: ThemePalette(
        window_bg="#0f172a",
        content_bg="#0f172a",
        panel_bg="#111c31",
        sidebar_bg="#080d18",
        sidebar_title="#ffffff",
        sidebar_text="#dbe7f5",
        sidebar_muted="#8ea0b8",
        text="#e5edf7",
        muted_text="#aab7ca",
        border="#263348",
        primary="#60a5fa",
        primary_hover="#3b82f6",
        primary_text="#07111f",
        input_bg="#0b1323",
        nav_hover="#172238",
        nav_selected="#60a5fa",
        nav_selected_text="#07111f",
        focus="#fb923c",
    ),
}


class ThemeManager:
    def __init__(self, app: QApplication) -> None:
        self._app = app
        self._settings = QSettings("war3_tool", "War3 Tool")
        self._mode = self._load_mode()

    @property
    def mode(self) -> ThemeMode:
        return self._mode

    def apply(self) -> None:
        self._app.setProperty("theme", self._mode.value)
        self._app.setStyleSheet(build_stylesheet(self._mode))

    def set_mode(self, mode: ThemeMode) -> None:
        self._mode = mode
        self._settings.setValue("theme/mode", mode.value)
        self.apply()

    def toggle_dark(self, enabled: bool) -> None:
        self.set_mode(ThemeMode.DARK if enabled else ThemeMode.LIGHT)

    def _load_mode(self) -> ThemeMode:
        saved_mode = self._settings.value("theme/mode", ThemeMode.DARK.value)
        try:
            return ThemeMode(str(saved_mode))
        except ValueError:
            return ThemeMode.DARK


def build_stylesheet(mode: ThemeMode) -> str:
    style_template = resources.files("war3_tool.resources.styles").joinpath("app.qss")
    template = Template(style_template.read_text(encoding="utf-8"))
    palette = PALETTES[mode]
    return template.safe_substitute(
        {field: getattr(palette, field) for field in palette.__dataclass_fields__}
    )
