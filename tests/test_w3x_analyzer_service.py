import shutil
import uuid
from pathlib import Path

import pytest

from war3_tool.tools.w3x_analyzer.analyzer import MPQ, MPQ_FILE_EXISTS
from war3_tool.tools.w3x_analyzer.service import discover_maps, normalize_map_paths


@pytest.fixture
def workspace_tmp_path() -> Path:
    path = Path.cwd() / ".pytest-tmp" / f"w3x-{uuid.uuid4().hex}"
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_normalize_map_paths_keeps_map_files_and_dedupes(workspace_tmp_path: Path) -> None:
    map_path = workspace_tmp_path / "Demo.w3x"
    ignored_path = workspace_tmp_path / "notes.txt"
    map_path.write_bytes(b"")
    ignored_path.write_text("not a map", encoding="utf-8")

    result = normalize_map_paths([map_path, map_path, ignored_path])

    assert result == [map_path.resolve()]


def test_discover_maps_recurses_for_w3x_and_w3m(workspace_tmp_path: Path) -> None:
    nested = workspace_tmp_path / "nested"
    nested.mkdir()
    first = workspace_tmp_path / "a.w3x"
    second = nested / "b.w3m"
    ignored = nested / "c.txt"
    first.write_bytes(b"")
    second.write_bytes(b"")
    ignored.write_text("ignored", encoding="utf-8")

    result = discover_maps(workspace_tmp_path)

    assert result == [first.resolve(), second.resolve()]


def test_mpq_table_offset_supports_32_bit_wrapped_negative_offsets() -> None:
    mpq = MPQ.__new__(MPQ)
    mpq.header_offset = 2560
    mpq.data = b"\0" * 4096

    assert mpq._table_offset(0xFFFFFBA0) == 1440


def test_mpq_read_block_reads_small_uncompressed_file_without_sector_table() -> None:
    mpq = MPQ.__new__(MPQ)
    mpq.header_offset = 0
    mpq.block_size = 4096
    mpq.data = b"abc"
    mpq.block_table = [(0, 1, 1, MPQ_FILE_EXISTS)]

    assert mpq.read_block(0) == b"a"
