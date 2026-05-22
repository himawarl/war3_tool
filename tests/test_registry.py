from collections.abc import Callable

from PySide6.QtWidgets import QWidget

from war3_tool.core.registry import discover_tools, sort_tools
from war3_tool.core.tool import ToolManifest, ToolSpec


def _dummy_panel() -> QWidget:
    return QWidget()


def test_discover_tools_skips_hidden_example_tool() -> None:
    tools = discover_tools()

    assert all(tool.manifest.id != "example" for tool in tools)


def test_sort_tools_uses_order_then_title() -> None:
    panel_factory: Callable[[], QWidget] = _dummy_panel
    first = ToolSpec(ToolManifest("b", "Beta", "", order=20), panel_factory)
    second = ToolSpec(ToolManifest("a", "Alpha", "", order=10), panel_factory)

    assert [tool.manifest.id for tool in sort_tools([first, second])] == ["a", "b"]
