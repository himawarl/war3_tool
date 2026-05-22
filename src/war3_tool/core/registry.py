from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterable

from war3_tool.core.tool import ToolManifest, ToolSpec


def discover_tools(package_name: str = "war3_tool.tools") -> list[ToolSpec]:
    package = importlib.import_module(package_name)
    specs: list[ToolSpec] = []

    for module_info in pkgutil.iter_modules(package.__path__, f"{package.__name__}."):
        if not module_info.ispkg:
            continue

        manifest_module = importlib.import_module(f"{module_info.name}.manifest")
        panel_module = importlib.import_module(f"{module_info.name}.panel")

        manifest = getattr(manifest_module, "manifest", None)
        create_panel = getattr(panel_module, "create_panel", None)
        if not isinstance(manifest, ToolManifest) or create_panel is None or manifest.hidden:
            continue

        specs.append(ToolSpec(manifest=manifest, create_panel=create_panel))

    return sort_tools(specs)


def sort_tools(tools: Iterable[ToolSpec]) -> list[ToolSpec]:
    return sorted(tools, key=lambda tool: (tool.manifest.order, tool.manifest.title.lower()))
