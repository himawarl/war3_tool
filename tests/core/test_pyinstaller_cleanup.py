from pathlib import Path

from war3_tool.core.pyinstaller_cleanup import (
    MARKER_FILENAME,
    cleanup_stale_extraction_dirs,
    is_stale_war3_extraction_dir,
)


def test_cleanup_stale_extraction_dirs_removes_marked_dirs(tmp_path: Path) -> None:
    current = tmp_path / "_MEIcurrent"
    stale = tmp_path / "_MEIstale"
    current.mkdir()
    stale.mkdir()
    (stale / MARKER_FILENAME).write_text("pid=1\n", encoding="utf-8")

    removed = cleanup_stale_extraction_dirs(tmp_path, current_dir=current)

    assert removed == [stale]
    assert current.exists()
    assert not stale.exists()


def test_cleanup_stale_extraction_dirs_skips_running_marked_dirs(
    tmp_path: Path,
    monkeypatch,
) -> None:
    running = tmp_path / "_MEIrunning"
    running.mkdir()
    (running / MARKER_FILENAME).write_text("pid=123\n", encoding="utf-8")
    monkeypatch.setattr(
        "war3_tool.core.pyinstaller_cleanup._process_is_running",
        lambda pid: pid == 123,
    )

    removed = cleanup_stale_extraction_dirs(tmp_path)

    assert removed == []
    assert running.exists()


def test_cleanup_stale_extraction_dirs_removes_legacy_war3_resource_dirs(
    tmp_path: Path,
) -> None:
    stale = tmp_path / "_MEIlegacy"
    resources = stale / "war3_tool" / "resources"
    resources.mkdir(parents=True)

    removed = cleanup_stale_extraction_dirs(tmp_path)

    assert removed == [stale]
    assert not stale.exists()


def test_cleanup_stale_extraction_dirs_skips_unmarked_pyinstaller_dirs(
    tmp_path: Path,
) -> None:
    unrelated = tmp_path / "_MEIother"
    unrelated.mkdir()

    removed = cleanup_stale_extraction_dirs(tmp_path)

    assert removed == []
    assert unrelated.exists()


def test_is_stale_war3_extraction_dir_skips_current_dir(tmp_path: Path) -> None:
    current = tmp_path / "_MEIcurrent"
    current.mkdir()
    (current / MARKER_FILENAME).write_text("pid=1\n", encoding="utf-8")

    assert not is_stale_war3_extraction_dir(
        current,
        tmp_path.resolve(),
        current.resolve(),
    )
