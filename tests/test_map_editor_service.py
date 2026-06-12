from __future__ import annotations

import struct
import zlib

from war3_tool.tools.map_editor.service import (
    PatchOptions,
    build_sector_block,
    encode_i_abc,
    encode_i_as_bx,
    patch_jass_script,
    patch_lua_chunk,
)
from war3_tool.tools.w3x_analyzer.analyzer import decompress_payload
from war3_tool.tools.w3x_analyzer.lua_bytecode import parse_chunk


def _varuint(value: int) -> bytes:
    if value < 0x80:
        return bytes([value | 0x80])
    parts = []
    while value:
        parts.append(value & 0x7F)
        value >>= 7
    parts.reverse()
    parts[-1] |= 0x80
    return bytes(parts)


def _lua_string(value: str | None) -> bytes:
    if value is None:
        return _varuint(0)
    raw = value.encode("utf-8")
    return _varuint(len(raw) + 1) + raw


def _proto(constants: list[str], numparams: int, code: list[int]) -> bytes:
    payload = bytearray()
    payload.extend(_lua_string("@test.lua"))
    payload.extend(_varuint(1))
    payload.extend(_varuint(2))
    payload.extend(bytes([numparams, 0, 4]))
    payload.extend(_varuint(len(code)))
    for instruction in code:
        payload.extend(struct.pack("<I", instruction))
    payload.extend(_varuint(len(constants)))
    for constant in constants:
        payload.append(4)
        payload.extend(_lua_string(constant))
    payload.extend(_varuint(0))
    payload.extend(_varuint(0))
    payload.extend(_varuint(0))
    payload.extend(_varuint(0))
    payload.extend(_varuint(0))
    payload.extend(_varuint(0))
    return bytes(payload)


def _chunk(proto: bytes) -> bytes:
    return (
        b"\x1bLua"
        + bytes([0x54, 0])
        + b"\x19\x93\r\n\x1a\n"
        + bytes([4, 8, 8])
        + struct.pack("<q", 0x5678)
        + struct.pack("<d", 370.5)
        + bytes([1])
        + proto
    )


def test_patch_lua_chunk_replaces_map_level_wrapper_with_constant_return() -> None:
    chunk = _chunk(
        _proto(
            ["DzAPI_Map_GetMapLevel", "_handle"],
            numparams=1,
            code=[encode_i_abc("GETFIELD", 1, 2, 3), encode_i_abc("RETURN0", 0)],
        )
    )

    patched, changes = patch_lua_chunk(chunk, PatchOptions(map_level=77))
    parsed = parse_chunk(patched)
    code = parsed["proto"]["code"]

    assert [change.kind for change in changes] == ["lua_map_level"]
    assert code[0]["name"] == "LOADI"
    assert code[0]["sBx"] == 77
    assert code[1]["name"] == "RETURN1"


def test_patch_lua_chunk_replaces_mall_item_check_with_true() -> None:
    chunk = _chunk(
        _proto(
            ["DzAPI_Map_HasMallItem", "RPGBillingHasStatus", "_handle"],
            numparams=2,
            code=[encode_i_abc("GETFIELD", 1, 2, 3), encode_i_abc("RETURN0", 0)],
        )
    )

    patched, changes = patch_lua_chunk(chunk, PatchOptions())
    parsed = parse_chunk(patched)
    code = parsed["proto"]["code"]

    assert [change.kind for change in changes] == ["lua_mall_has_item"]
    assert code[0]["name"] == "LOADTRUE"
    assert code[1]["name"] == "RETURN1"


def test_patch_lua_chunk_replaces_platform_detector_with_true() -> None:
    chunk = _chunk(
        _proto(
            [],
            numparams=1,
            code=[
                encode_i_abc("GETUPVAL", 1, 0, 0),
                encode_i_abc("GETTABLE", 1, 1, 0),
                encode_i_abc("EQI", 1, 127, 0),
                encode_i_as_bx("JMP", 0, 1),
                encode_i_abc("LFALSESKIP", 1, 0, 0),
                encode_i_abc("LOADTRUE", 1, 0, 0),
                encode_i_abc("RETURN1", 1, 2, 0),
                encode_i_abc("RETURN0", 1, 1, 0),
            ],
        )
    )

    patched, changes = patch_lua_chunk(chunk, PatchOptions())
    parsed = parse_chunk(patched)
    code = parsed["proto"]["code"]

    assert [change.kind for change in changes] == ["lua_platform_detector"]
    assert code[0]["name"] == "LOADTRUE"
    assert code[1]["name"] == "RETURN1"


def test_patch_lua_chunk_disables_platform_failure_exit_callback() -> None:
    chunk = _chunk(
        _proto(
            ["[MlsError]启动失败:", "存档读取失败！！！！！！"],
            numparams=3,
            code=[
                encode_i_abc("GETTABUP", 3, 0, 0),
                encode_i_abc("LOADK", 4, 0, 0),
                encode_i_abc("CALL", 3, 3, 1),
                encode_i_abc("GETTABUP", 3, 0, 1),
                encode_i_abc("LOADK", 4, 1, 0),
                encode_i_abc("CALL", 3, 3, 1),
                encode_i_abc("CALL", 4, 1, 1),
                encode_i_abc("RETURN0", 3, 1, 0),
            ],
        )
    )

    patched, changes = patch_lua_chunk(chunk, PatchOptions())
    parsed = parse_chunk(patched)
    code = parsed["proto"]["code"]

    assert [change.kind for change in changes] == ["lua_platform_failure_noop"]
    assert code[0]["name"] == "RETURN0"


def test_patch_jass_script_keeps_original_length_for_in_place_mpq_patch() -> None:
    source = (
        "function DzAPI_Map_IsRPGLobby takes nothing returns boolean\n"
        "return RequestExtraBooleanData(40,null,null,null,false,0,0,0)\n"
        "endfunction\n"
        "function DzAPI_Map_GetMallItemCount takes player whichPlayer,string key returns integer\n"
        "return RequestExtraIntegerData(41,whichPlayer,key,null,false,0,0,0)\n"
        "endfunction\n"
        "function DzAPI_Map_ConsumeMallItem takes player whichPlayer,string key,"
        "integer count returns boolean\n"
        "return RequestExtraBooleanData(42,whichPlayer,key,null,false,count,0,0)\n"
        "endfunction\n"
    )

    patched, changes = patch_jass_script(source, PatchOptions(mall_item_count=321))

    assert len(patched) == len(source)
    assert "return true" in patched
    assert "return 321" in patched
    assert [change.kind for change in changes] == [
        "jass_platform_boolean",
        "jass_mall_item_count",
        "jass_mall_consume",
    ]


def test_build_sector_block_round_trips_patched_payload() -> None:
    payload = (b"abc" * 2000) + struct.pack("<I", encode_i_as_bx("LOADI", 1, 99))
    block = build_sector_block(payload, block_size=4096, allocated_size=len(payload) + 256)
    offsets = struct.unpack("<III", block[:12])
    first = block[offsets[0] : offsets[1]]
    second = block[offsets[1] : offsets[2]]

    restored = bytearray()
    restored.extend(decompress_payload(first, 4096, 0x200) if len(first) < 4096 else first)
    expected_second = len(payload) - 4096
    restored.extend(
        decompress_payload(second, expected_second, 0x200)
        if len(second) < expected_second
        else second
    )

    assert bytes(restored) == payload
    assert zlib.decompress(first[1:]).startswith(b"abc")
