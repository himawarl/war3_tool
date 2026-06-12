from __future__ import annotations

import base64
import math
import re
import shutil
import struct
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from war3_tool.tools.w3x_analyzer.analyzer import (
    MPQ,
    MPQ_FILE_COMPRESS,
    MPQ_FILE_ENCRYPTED,
    MPQ_FILE_EXISTS,
    MPQ_FILE_IMPLODE,
    MPQ_FILE_SINGLE_UNIT,
)
from war3_tool.tools.w3x_analyzer.lua_blocks import looks_like_encoded_lua
from war3_tool.tools.w3x_analyzer.lua_bytecode import OPCODES_54
from war3_tool.tools.w3x_analyzer.service import MAP_SUFFIXES, normalize_map_paths

DEFAULT_OUTPUT_ROOT = Path.cwd() / "asserts" / "map_editor"
DEFAULT_UNLOCK_LEVEL = 99
DEFAULT_MALL_ITEM_COUNT = 999

WAR3_SCRIPT_NAMES = (
    "war3map.j",
    "scripts\\war3map.j",
    "war3map.lua",
    "scripts\\war3map.lua",
)


@dataclass(frozen=True, slots=True)
class PatchOptions:
    unlock_mall: bool = True
    unlock_map_level: bool = True
    unlock_platform: bool = True
    map_level: int = DEFAULT_UNLOCK_LEVEL
    mall_item_count: int = DEFAULT_MALL_ITEM_COUNT


@dataclass(slots=True)
class PatchChange:
    kind: str
    target: str
    detail: str


@dataclass(slots=True)
class PatchSummary:
    source_path: Path
    output_path: Path | None
    changes: list[PatchChange] = field(default_factory=list)
    scanned_lua_blocks: int = 0
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.error is None

    @property
    def changed(self) -> bool:
        return bool(self.changes)


LogCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int, PatchSummary | None], None]


class LuaPatchError(ValueError):
    pass


class LuaPatchReader:
    def __init__(self, data: bytearray, options: PatchOptions) -> None:
        self.data = data
        self.options = options
        self.pos = 0
        self.size_instruction = 4
        self.size_integer = 8
        self.size_number = 8
        self.changes: list[PatchChange] = []

    def read(self, count: int) -> bytes:
        if self.pos + count > len(self.data):
            raise LuaPatchError("unexpected end of Lua chunk")
        value = bytes(self.data[self.pos : self.pos + count])
        self.pos += count
        return value

    def u8(self) -> int:
        return self.read(1)[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.read(4))[0]

    def lua_int(self) -> int:
        fmt = "<q" if self.size_integer == 8 else "<i"
        return struct.unpack(fmt, self.read(self.size_integer))[0]

    def lua_number(self) -> float:
        fmt = "<d" if self.size_number == 8 else "<f"
        return struct.unpack(fmt, self.read(self.size_number))[0]

    def varuint(self) -> int:
        value = 0
        while True:
            byte = self.u8()
            value = (value << 7) | (byte & 0x7F)
            if byte & 0x80:
                return value

    def lua_string(self) -> str | None:
        size = self.varuint()
        if size == 0:
            return None
        raw = self.read(size - 1)
        return raw.decode("utf-8", errors="replace")

    def parse_chunk(self) -> list[PatchChange]:
        if self.read(4) != b"\x1bLua":
            raise LuaPatchError("not a Lua chunk")
        version = self.u8()
        if version != 0x54:
            raise LuaPatchError(f"unsupported Lua version 0x{version:02X}")
        self.u8()
        self.read(6)
        self.size_instruction = self.u8()
        self.size_integer = self.u8()
        self.size_number = self.u8()
        if self.size_instruction != 4:
            raise LuaPatchError("unsupported Lua instruction width")
        self.lua_int()
        self.lua_number()
        self.u8()
        self.parse_proto("main", None)
        if self.pos != len(self.data):
            raise LuaPatchError("Lua chunk has trailing bytes")
        return self.changes

    def parse_proto(self, path: str, parent_source: str | None) -> None:
        source = self.lua_string() or parent_source
        linedefined = self.varuint()
        lastlinedefined = self.varuint()
        numparams = self.u8()
        self.u8()
        self.u8()

        code_count = self.varuint()
        code_offset = self.pos
        code = [self.u32() for _ in range(code_count)]

        constants_count = self.varuint()
        constants = [self.read_constant() for _ in range(constants_count)]

        upvalues_count = self.varuint()
        self.read(upvalues_count * 3)

        proto_count = self.varuint()
        for index in range(proto_count):
            self.parse_proto(f"{path}.{index}", source)

        self.skip_debug()
        self.patch_proto(
            path=path,
            source=source,
            linedefined=linedefined,
            lastlinedefined=lastlinedefined,
            numparams=numparams,
            code_count=code_count,
            code_offset=code_offset,
            code=code,
            constants=constants,
        )

    def read_constant(self) -> object:
        tag = self.u8()
        if tag == 0:
            return None
        if tag == 1:
            return False
        if tag == 0x11:
            return True
        if tag == 3:
            return self.lua_int()
        if tag == 0x13:
            return self.lua_number()
        if tag in (4, 0x14):
            return self.lua_string()
        raise LuaPatchError(f"unsupported constant tag 0x{tag:02X}")

    def skip_debug(self) -> None:
        lineinfo_count = self.varuint()
        self.read(lineinfo_count)
        abslineinfo_count = self.varuint()
        for _ in range(abslineinfo_count):
            self.varuint()
            self.varuint()
        locvars_count = self.varuint()
        for _ in range(locvars_count):
            self.lua_string()
            self.varuint()
            self.varuint()
        upvalue_names_count = self.varuint()
        for _ in range(upvalue_names_count):
            self.lua_string()

    def patch_proto(
        self,
        *,
        path: str,
        source: str | None,
        linedefined: int,
        lastlinedefined: int,
        numparams: int,
        code_count: int,
        code_offset: int,
        code: list[int],
        constants: list[object],
    ) -> None:
        constant_set = {value for value in constants if isinstance(value, str)}
        target = f"{path}:{linedefined}-{lastlinedefined}"

        if self.options.unlock_platform and is_platform_detector_proto(
            numparams=numparams,
            code_count=code_count,
            code=code,
            constants=constants,
        ):
            self.patch_return_bool(code_offset, True)
            self.changes.append(PatchChange("lua_platform_detector", target, "平台检测恒为 true"))
            return

        if self.options.unlock_platform and is_platform_failure_proto(
            constant_set=constant_set,
            code_count=code_count,
        ):
            self.patch_return0(code_offset)
            self.changes.append(
                PatchChange("lua_platform_failure_noop", target, "平台失败退出回调已禁用")
            )
            return

        if code_count < 2 or "_handle" not in constants:
            return

        if (
            self.options.unlock_map_level
            and numparams == 1
            and "DzAPI_Map_GetMapLevel" in constant_set
        ):
            self.patch_return_int(code_offset, self.options.map_level)
            self.changes.append(
                PatchChange("lua_map_level", target, f"返回地图等级 {self.options.map_level}")
            )
            return

        if self.options.unlock_mall and numparams == 2 and (
            {"DzAPI_Map_HasMallItem", "RPGBillingHasStatus"} & constant_set
        ):
            self.patch_return_bool(code_offset, True)
            self.changes.append(PatchChange("lua_mall_has_item", target, "商城道具判断恒为 true"))
            return

        if self.options.unlock_mall and numparams == 2 and (
            {"DzAPI_Map_GetMallItemCount", "RPGBillingGetItem"} & constant_set
        ):
            self.patch_return_int(code_offset, self.options.mall_item_count)
            self.changes.append(
                PatchChange(
                    "lua_mall_item_count",
                    target,
                    f"商城道具数量返回 {self.options.mall_item_count}",
                )
            )
            return

        if self.options.unlock_mall and numparams == 3 and (
            {"DzAPI_Map_ConsumeMallItem", "EXNetUseItem"} & constant_set
        ):
            self.patch_return_bool(code_offset, True)
            self.changes.append(PatchChange("lua_mall_consume", target, "商城道具消耗恒为 true"))

    def patch_return_int(self, code_offset: int, value: int) -> None:
        self.write_instruction(code_offset, encode_i_as_bx("LOADI", 1, value))
        self.write_instruction(code_offset + 4, encode_i_abc("RETURN1", 1, 2, 0))

    def patch_return_bool(self, code_offset: int, value: bool) -> None:
        op = "LOADTRUE" if value else "LOADFALSE"
        self.write_instruction(code_offset, encode_i_abc(op, 1, 0, 0))
        self.write_instruction(code_offset + 4, encode_i_abc("RETURN1", 1, 2, 0))

    def patch_return0(self, code_offset: int) -> None:
        self.write_instruction(code_offset, encode_i_abc("RETURN0", 0, 1, 0))

    def write_instruction(self, offset: int, raw: int) -> None:
        self.data[offset : offset + 4] = struct.pack("<I", raw)


def is_platform_detector_proto(
    *,
    numparams: int,
    code_count: int,
    code: list[int],
    constants: list[object],
) -> bool:
    return (
        numparams == 1
        and code_count == 8
        and not constants
        and [OPCODES_54[raw & 0x7F] for raw in code]
        == ["GETUPVAL", "GETTABLE", "EQI", "JMP", "LFALSESKIP", "LOADTRUE", "RETURN1", "RETURN0"]
    )


def is_platform_failure_proto(*, constant_set: set[str], code_count: int) -> bool:
    return (
        code_count >= 8
        and {"[MlsError]启动失败:", "RemoveProcess"} & constant_set
        and (
            "存档读取失败！！！！！！" in constant_set
            or "本局存档读取失败啦\n请重新开始游戏\n二十秒后自动退出" in constant_set
            or "RemoveProcess" in constant_set
        )
    )


def encode_i_abc(op_name: str, a: int, b: int = 0, c: int = 0, k: int = 0) -> int:
    op = OPCODES_54.index(op_name)
    return op | (a << 7) | (k << 15) | (b << 16) | (c << 24)


def encode_i_as_bx(op_name: str, a: int, sbx: int) -> int:
    if not -65535 <= sbx <= 65535:
        raise ValueError(f"Lua integer immediate is out of range: {sbx}")
    op = OPCODES_54.index(op_name)
    return op | (a << 7) | ((sbx + 65535) << 15)


def patch_lua_chunk(data: bytes, options: PatchOptions) -> tuple[bytes, list[PatchChange]]:
    mutable = bytearray(data)
    reader = LuaPatchReader(mutable, options)
    changes = reader.parse_chunk()
    return bytes(mutable), changes


def patch_encoded_lua_payload(
    payload: bytes,
    options: PatchOptions,
) -> tuple[bytes, list[PatchChange]]:
    if not looks_like_encoded_lua(payload):
        return payload, []
    chunk = base64.b64decode(payload, validate=False)
    patched_chunk, changes = patch_lua_chunk(chunk, options)
    if not changes:
        return payload, []
    patched_payload = base64.b64encode(patched_chunk)
    if len(patched_payload) != len(payload):
        raise LuaPatchError("patched Base64 Lua payload changed size")
    return patched_payload, changes


def patch_jass_script(text: str, options: PatchOptions) -> tuple[str, list[PatchChange]]:
    changes: list[PatchChange] = []
    patched = text

    if options.unlock_platform:
        patched, platform_changes = patch_jass_boolean_returns(
            patched,
            {
                "DzAPI_Map_IsRPGLobby": True,
                "DzAPI_Map_IsRPGQuickMatch": True,
                "DzAPI_Map_IsMapTest": True,
                "DzAPI_Map_IsPlatformVIP": True,
                "DzAPI_Map_IsRedVIP": True,
                "DzAPI_Map_IsBlueVIP": True,
            },
        )
        changes.extend(platform_changes)

    if options.unlock_mall:
        patched, count = re.subn(
            r"(function\s+DzAPI_Map_GetMallItemCount\s+takes\s+player\s+whichPlayer,\s*string\s+key\s+returns\s+integer\s*)"
            r"(return\s+RequestExtraIntegerData\(41,whichPlayer,key,null,false,0,0,0\))",
            lambda match: match.group(1)
            + _same_length_return(match.group(2), f"return {options.mall_item_count}"),
            patched,
        )
        if count:
            changes.append(
                PatchChange(
                    "jass_mall_item_count",
                    "war3map.j",
                    f"商城道具数量返回 {options.mall_item_count}",
                )
            )

        patched, count = re.subn(
            r"(function\s+DzAPI_Map_ConsumeMallItem\s+takes\s+player\s+whichPlayer,\s*string\s+key,\s*integer\s+count\s+returns\s+boolean\s*)"
            r"(return\s+RequestExtraBooleanData\(42,whichPlayer,key,null,false,count,0,0\))",
            lambda match: match.group(1) + _same_length_return(match.group(2), "return true"),
            patched,
        )
        if count:
            changes.append(PatchChange("jass_mall_consume", "war3map.j", "商城道具消耗恒为 true"))

    return patched, changes


def patch_jass_boolean_returns(
    text: str,
    replacements: dict[str, bool],
) -> tuple[str, list[PatchChange]]:
    changes: list[PatchChange] = []
    patched = text
    for function_name, value in replacements.items():
        replacement = "return true" if value else "return false"
        pattern = (
            rf"(function\s+{re.escape(function_name)}\s+takes\b[^\r\n]*"
            rf"\s+returns\s+boolean\s*)"
            rf"(return\s+RequestExtraBooleanData\([^\r\n]*\))"
        )
        patched, count = re.subn(
            pattern,
            lambda match, replacement=replacement: match.group(1)
            + _same_length_return(match.group(2), replacement),
            patched,
        )
        if count:
            changes.append(
                PatchChange("jass_platform_boolean", "war3map.j", f"{function_name} 恒为 {value}")
            )
    return patched, changes


def _same_length_return(original: str, replacement: str) -> str:
    if len(replacement) > len(original):
        raise ValueError("replacement is longer than the original JASS return")
    return replacement + (" " * (len(original) - len(replacement)))


def patch_map(
    map_path: str | Path,
    output_root: str | Path | None = None,
    options: PatchOptions | None = None,
) -> PatchSummary:
    options = options or PatchOptions()
    source_path = Path(map_path).expanduser().resolve()
    if not source_path.is_file() or source_path.suffix.lower() not in MAP_SUFFIXES:
        raise FileNotFoundError(f"地图文件不存在或格式不支持: {source_path}")

    output_root_path = Path(output_root or DEFAULT_OUTPUT_ROOT).expanduser().resolve()
    output_root_path.mkdir(parents=True, exist_ok=True)
    output_path = unique_output_path(output_root_path, source_path)
    shutil.copy2(source_path, output_path)

    mpq = MPQ(str(output_path))
    archive_data = bytearray(mpq.data)
    summary = PatchSummary(source_path=source_path, output_path=output_path)

    for block_index, (_, _, file_size, flags) in enumerate(mpq.block_table):
        if not should_scan_block(file_size, flags):
            continue
        try:
            payload = mpq.read_block(block_index)
        except Exception:
            continue
        if payload is None or not looks_like_encoded_lua(payload):
            continue
        summary.scanned_lua_blocks += 1
        try:
            patched_payload, changes = patch_encoded_lua_payload(payload, options)
        except LuaPatchError:
            continue
        if not changes:
            continue
        try:
            write_payload_in_place(mpq, archive_data, block_index, patched_payload)
        except ValueError:
            continue
        summary.changes.extend(
            PatchChange(change.kind, f"block_{block_index:05d} {change.target}", change.detail)
            for change in changes
        )

    # Re-open after binary Lua patches so named-file reads see the copied map state.
    write_binary_file(output_path, archive_data)
    mpq = MPQ(str(output_path))
    archive_data = bytearray(mpq.data)

    for script_name in WAR3_SCRIPT_NAMES:
        block_index = mpq.find_block_index(script_name)
        payload = mpq.read_block(block_index, script_name)
        if payload is None:
            continue
        text = payload.decode("utf-8", errors="replace")
        patched_text, changes = patch_jass_script(text, options)
        if not changes or patched_text == text:
            continue
        patched_payload = patched_text.encode("utf-8")
        if len(patched_payload) != len(payload):
            # The JASS patterns above intentionally keep replacements shorter or equal,
            # but UTF-8 replacement can still change size when the source is malformed.
            continue
        try:
            write_payload_in_place(mpq, archive_data, block_index, patched_payload)
        except ValueError:
            continue
        summary.changes.extend(
            PatchChange(change.kind, script_name, change.detail)
            for change in changes
        )

    write_binary_file(output_path, archive_data)
    return summary


def run_batch(
    map_paths: Iterable[str | Path],
    output_root: str | Path | None = None,
    options: PatchOptions | None = None,
    on_log: LogCallback | None = None,
    on_progress: ProgressCallback | None = None,
) -> list[PatchSummary]:
    maps = normalize_map_paths(map_paths)
    results: list[PatchSummary] = []
    total = len(maps)

    for index, map_path in enumerate(maps, start=1):
        if on_log is not None:
            on_log(f"开始改图: {map_path}")
        try:
            summary = patch_map(map_path, output_root=output_root, options=options)
            if on_log is not None:
                on_log(format_summary(summary))
        except Exception as exc:  # noqa: BLE001 - one bad map should not stop the batch.
            summary = PatchSummary(Path(map_path), None, error=str(exc))
            if on_log is not None:
                on_log(format_summary(summary))
        results.append(summary)
        if on_progress is not None:
            on_progress(index, total, summary)

    return results


def should_scan_block(file_size: int, flags: int, max_size: int = 4_000_000) -> bool:
    if not file_size or file_size > max_size:
        return False
    if not flags & MPQ_FILE_EXISTS:
        return False
    return not flags & MPQ_FILE_ENCRYPTED


def write_binary_file(
    path: str | Path,
    data: bytes | bytearray,
    chunk_size: int = 16 * 1024 * 1024,
) -> None:
    path = Path(path)
    mode = "r+b" if path.exists() else "w+b"
    with path.open(mode) as handle:
        handle.seek(0)
        view = memoryview(data)
        for offset in range(0, len(view), chunk_size):
            handle.write(view[offset : offset + chunk_size])
        handle.truncate()


def write_payload_in_place(
    mpq: MPQ,
    archive_data: bytearray,
    block_index: int,
    payload: bytes,
) -> None:
    file_pos, comp_size, file_size, flags = mpq.block_table[block_index]
    if len(payload) != file_size:
        raise ValueError("patched payload must keep the original file size")
    if flags & MPQ_FILE_ENCRYPTED:
        raise ValueError("encrypted MPQ blocks are not supported")

    if flags & MPQ_FILE_SINGLE_UNIT:
        block_data = build_single_unit_block(payload, flags, comp_size)
    elif flags & (MPQ_FILE_COMPRESS | MPQ_FILE_IMPLODE):
        block_data = build_sector_block(payload, mpq.block_size, comp_size)
    else:
        block_data = payload
        if len(block_data) > comp_size:
            raise ValueError("uncompressed payload exceeds allocated MPQ block")
        block_data = block_data.ljust(comp_size, b"\0")

    start = mpq.header_offset + file_pos
    archive_data[start : start + comp_size] = block_data


def build_single_unit_block(payload: bytes, flags: int, allocated_size: int) -> bytes:
    if flags & MPQ_FILE_IMPLODE and not flags & MPQ_FILE_COMPRESS:
        raise ValueError("PKWARE implode MPQ blocks are not writable")
    if flags & MPQ_FILE_COMPRESS:
        compressed = zlib_compress_best(payload)
        block_data = compressed if len(compressed) < len(payload) else payload
    else:
        block_data = payload
    if len(block_data) > allocated_size:
        raise ValueError("patched MPQ block is larger than the original allocation")
    return block_data.ljust(allocated_size, b"\0")


def build_sector_block(payload: bytes, block_size: int, allocated_size: int) -> bytes:
    sector_count = math.ceil(len(payload) / block_size)
    table_len = (sector_count + 1) * 4
    offsets = [table_len]
    sectors = bytearray()

    for index in range(sector_count):
        sector = payload[index * block_size : (index + 1) * block_size]
        compressed = zlib_compress_best(sector)
        encoded = compressed if len(compressed) < len(sector) else sector
        sectors.extend(encoded)
        offsets.append(table_len + len(sectors))

    block_data = struct.pack("<" + "I" * len(offsets), *offsets) + bytes(sectors)
    if len(block_data) > allocated_size:
        raise ValueError("patched MPQ block is larger than the original allocation")
    return block_data.ljust(allocated_size, b"\0")


def zlib_compress_best(payload: bytes) -> bytes:
    return min((b"\x02" + zlib.compress(payload, level=level) for level in range(1, 10)), key=len)


def unique_output_path(output_root: Path, source_path: Path) -> Path:
    base = output_root / f"{source_path.stem}_patched{source_path.suffix}"
    if not base.exists():
        return base
    for index in range(2, 1000):
        candidate = output_root / f"{source_path.stem}_patched_{index}{source_path.suffix}"
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"无法生成输出文件名: {output_root}")


def format_summary(summary: PatchSummary) -> str:
    if summary.error:
        return f"失败: {summary.source_path}\n{summary.error}"
    assert summary.output_path is not None
    if not summary.changes:
        return (
            f"完成但未命中可改模式: {summary.source_path.name}\n"
            f"输出: {summary.output_path}\n"
            f"已扫描 Lua 字节码块: {summary.scanned_lua_blocks}"
        )
    lines = [
        f"完成: {summary.source_path.name}",
        f"输出: {summary.output_path}",
        f"已扫描 Lua 字节码块: {summary.scanned_lua_blocks}",
        "改动:",
    ]
    lines.extend(f"- {change.target}: {change.detail}" for change in summary.changes)
    return "\n".join(lines)
