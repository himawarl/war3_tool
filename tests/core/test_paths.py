from pathlib import Path

from war3_tool.core import paths
from war3_tool.core.paths import ensure_data_dir


class _Config:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir


def test_ensure_data_dir_returns_existing_path(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(paths, "config", _Config(tmp_path / "data"))

    data_dir = ensure_data_dir()

    assert isinstance(data_dir, Path)
    assert data_dir.exists()
