# Agent Instructions

## Encoding
- Edit and create files and write code  as UTF-8.

## Package Manager
- Use `uv`.
- Install dev environment: `uv sync --extra dev`
- Run app: `uv run war3-tool`
- Run module entry: `uv run python -m war3_tool`

## File-Scoped Commands
| Task | Command |
|------|---------|
| Test file | `uv run pytest tests/test_registry.py` |
| Test all | `uv run pytest` |
| Lint file | `uv run ruff check path/to/file.py` |
| Format file | `uv run ruff format path/to/file.py` |

## Project Structure
- Main package: `src/war3_tool/`
- App entry: `src/war3_tool/app.py`
- CLI/module entry: `src/war3_tool/__main__.py`
- Core logic: `src/war3_tool/core/`
- Main UI: `src/war3_tool/ui/`
- Tool modules: `src/war3_tool/tools/<tool_id>/`
- Shared resources: `src/war3_tool/resources/`
- Tests: `tests/`
- Structure notes: `docs/PROJECT_STRUCTURE.md`

## Tool Modules
- Each tool lives in `src/war3_tool/tools/<tool_id>/`.
- Minimum files:
  - `__init__.py`
  - `manifest.py`
  - `panel.py`
- `manifest.py` declares tool metadata.
- `panel.py` exposes `create_panel() -> QWidget`.
- Put parsing, conversion, and business logic in `service.py` instead of UI code.
- Add tests under `tests/` for non-trivial tool logic.

## UI Conventions
- Use PySide6.
- Keep global styling in `src/war3_tool/resources/styles/app.qss`.
- Prefer theme tokens/helpers from `src/war3_tool/core/theme.py`.
- Do not hardcode large color/style blocks inside individual tool panels.

## Registry Conventions
- Tools are discovered through `war3_tool.core.registry`.
- Preserve manifest ordering behavior: sort by `order`, then title.
- Keep tool IDs stable once introduced.

## Commit Attribution
AI commits MUST include:

```text
Co-Authored-By: (the agent model's name and attribution byline)
