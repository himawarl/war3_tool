# ruff: noqa: E501, I001, N801, N802, N803, N806
import argparse
import base64
import bz2
import csv
import collections
import json
import os
import re
import shutil
import string
import struct
import sys
import zlib
from pathlib import Path

from war3_tool.tools.w3x_analyzer.lua_bytecode import (
    annotate_instruction,
    flatten_protos,
    parse_chunk,
)


MASK32 = 0xFFFFFFFF
PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = (
    Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else PACKAGE_DIR.parent
)
DEFAULT_OUTPUT_ROOT = PROJECT_DIR / "asserts" / "w3x"
EXPORT_MODES = ("all", "json", "csv", "extract")
EXPORT_OUTPUTS = ("json", "csv", "extract")
EXPORT_MODE_ALIASES = {
    "all": "all",
    "全部": "all",
    "json": "json",
    "csv": "csv",
    "extract": "extract",
    "unpack": "extract",
    "地图解压": "extract",
    "map_extract": "extract",
}
MPQ_FILE_IMPLODE = 0x00000100
MPQ_FILE_COMPRESS = 0x00000200
MPQ_FILE_ENCRYPTED = 0x00010000
MPQ_FILE_FIX_KEY = 0x00020000
MPQ_FILE_SINGLE_UNIT = 0x01000000
MPQ_FILE_EXISTS = 0x80000000
J2B_MAGIC = b"2SAJ"
MALL_KEY_PREFIXES = ("平台商城-时间-", "平台商城-次数-")
MALL_ITEM_FUNCTIONS = {
    "platformHasItem",
    "platformGetItem",
    "platformConsumeItem",
    "DzAPI_Map_HasMallItem",
    "DzAPI_Map_GetMallItemCount",
    "DzAPI_Map_ConsumeMallItem",
    "RPGBillingHasItem",
    "RPGBillingGetItem",
    "EXNetUseItem",
}
MALL_ID_RE = re.compile(r"^(?:UB|UR|SSR|SR|TG|VIPB|Item_)[A-Za-z0-9_:-]+$")
COMMON_CODE_NAMES = {
    "",
    "Game",
    "Score",
    "ScoreTable",
    "ScoreUI",
    "ac",
    "common",
    "event",
    "json",
    "kvLoad",
    "kvSave",
    "number",
    "object",
    "player",
    "require",
    "self",
    "table",
    "war3",
}


COMMON_WAR3_FILES = [
    "(attributes)",
    "(listfile)",
    "war3map.a",
    "war3map.blp",
    "war3map.bin",
    "war3map.doo",
    "war3map.imp",
    "war3map.j",
    "war3map.lua",
    "war3map.mmp",
    "war3map.mp3",
    "war3map.mdl",
    "war3map.mdx",
    "war3mapMisc.txt",
    "war3mapPreview.tga",
    "war3mapImported\\war3mapMap.blp",
    "war3mapMap.blp",
    "war3mapMap.tga",
    "war3mapMapExtra.blp",
    "war3mapPath.tga",
    "war3map.shd",
    "war3map.w3a",
    "war3map.w3b",
    "war3map.w3c",
    "war3map.w3d",
    "war3map.w3e",
    "war3map.w3h",
    "war3map.w3i",
    "war3map.w3q",
    "war3map.w3r",
    "war3map.w3s",
    "war3map.w3t",
    "war3map.w3u",
    "war3map.w3x",
    "war3map.w3z",
    "war3map.wct",
    "war3map.wpm",
    "war3map.wtg",
    "war3map.wts",
    "war3mapExtra.txt",
    "scripts\\war3map.j",
    "scripts\\war3map.lua",
    "Units\\AbilityBuffData.slk",
    "Units\\AbilityData.slk",
    "Units\\AbilityFunc.txt",
    "Units\\AbilityMetaData.slk",
    "Units\\AbilitySkin.txt",
    "Units\\AbilityStrings.txt",
    "Units\\CampaignAbilityFunc.txt",
    "Units\\CampaignAbilityStrings.txt",
    "Units\\CampaignItemData.slk",
    "Units\\CampaignItemFunc.txt",
    "Units\\CampaignItemStrings.txt",
    "Units\\DestructableData.slk",
    "Units\\DestructableSkin.txt",
    "Units\\DestructableStrings.txt",
    "Units\\DoodadData.slk",
    "Units\\DoodadMetaData.slk",
    "Units\\DoodadSkin.txt",
    "Units\\DoodadStrings.txt",
    "Units\\ItemData.slk",
    "Units\\ItemFunc.txt",
    "Units\\ItemStrings.txt",
    "Units\\UnitAbilities.slk",
    "Units\\UnitBalance.slk",
    "Units\\UnitData.slk",
    "Units\\UnitMetaData.slk",
    "Units\\UnitUI.slk",
    "Units\\UnitWeapons.slk",
    "Units\\UnitSkin.txt",
    "Units\\UnitStrings.txt",
    "Units\\UpgradeData.slk",
    "Units\\UpgradeFunc.txt",
    "Units\\UpgradeMetaData.slk",
    "Units\\UpgradeStrings.txt",
]


def normalize_export_modes(modes):
    if modes is None:
        raw_modes = ["all"]
    elif isinstance(modes, str):
        raw_modes = re.split(r"[,;|\s]+", modes)
    else:
        raw_modes = []
        for mode in modes:
            raw_modes.extend(re.split(r"[,;|\s]+", str(mode)))

    normalized = set()
    for raw_mode in raw_modes:
        value = str(raw_mode or "").strip().lower()
        if not value:
            continue
        mode = EXPORT_MODE_ALIASES.get(value)
        if mode is None:
            raise ValueError(f"unsupported export mode: {raw_mode}")
        if mode == "all":
            normalized.update(EXPORT_OUTPUTS)
        else:
            normalized.add(mode)
    return normalized or set(EXPORT_OUTPUTS)


def normalize_export_mode(mode):
    modes = normalize_export_modes(mode)
    return (
        "all"
        if modes == set(EXPORT_OUTPUTS)
        else ",".join(item for item in EXPORT_OUTPUTS if item in modes)
    )


def build_crypt_table():
    seed = 0x00100001
    table = [0] * 0x500
    for index1 in range(0x100):
        for index2 in range(index1, 0x500, 0x100):
            seed = (seed * 125 + 3) % 0x2AAAAB
            temp1 = (seed & 0xFFFF) << 16
            seed = (seed * 125 + 3) % 0x2AAAAB
            temp2 = seed & 0xFFFF
            table[index2] = (temp1 | temp2) & MASK32
    return table


CRYPT_TABLE = build_crypt_table()


MAXBITS = 13


class BlastError(Exception):
    pass


class BitReader:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.bitbuf = 0
        self.bitcnt = 0

    def bits(self, need):
        val = self.bitbuf
        while self.bitcnt < need:
            if self.pos >= len(self.data):
                raise BlastError("out of input")
            val |= self.data[self.pos] << self.bitcnt
            self.pos += 1
            self.bitcnt += 8
        self.bitbuf = val >> need
        self.bitcnt -= need
        return val & ((1 << need) - 1)


class Huffman:
    def __init__(self, rep):
        lengths = []
        for item in rep:
            repeat = (item >> 4) + 1
            bit_len = item & 15
            lengths.extend([bit_len] * repeat)

        self.count = [0] * (MAXBITS + 1)
        for bit_len in lengths:
            self.count[bit_len] += 1
        if self.count[0] == len(lengths):
            self.symbol = []
            return

        left = 1
        for bit_len in range(1, MAXBITS + 1):
            left <<= 1
            left -= self.count[bit_len]
            if left < 0:
                raise BlastError("oversubscribed Huffman table")

        offsets = [0] * (MAXBITS + 1)
        for bit_len in range(1, MAXBITS):
            offsets[bit_len + 1] = offsets[bit_len] + self.count[bit_len]

        self.symbol = [0] * (len(lengths) - self.count[0])
        for symbol, bit_len in enumerate(lengths):
            if bit_len:
                self.symbol[offsets[bit_len]] = symbol
                offsets[bit_len] += 1

    def decode(self, reader):
        bitbuf = reader.bitbuf
        left = reader.bitcnt
        code = 0
        first = 0
        index = 0
        bit_len = 1
        while True:
            while left:
                code |= (bitbuf & 1) ^ 1
                bitbuf >>= 1
                count = self.count[bit_len]
                if code < first + count:
                    reader.bitbuf = bitbuf
                    reader.bitcnt = (reader.bitcnt - bit_len) & 7
                    return self.symbol[index + (code - first)]
                index += count
                first = (first + count) << 1
                code <<= 1
                bit_len += 1
                left -= 1
            left = (MAXBITS + 1) - bit_len
            if left == 0:
                break
            if reader.pos >= len(reader.data):
                raise BlastError("out of input")
            bitbuf = reader.data[reader.pos]
            reader.pos += 1
            if left > 8:
                left = 8
        raise BlastError("invalid Huffman code")


# PKWARE DCL "explode" decoder. The tables are a direct Python translation of
# zlib's public-domain contrib/blast decoder by Mark Adler.
LITCODE = Huffman(
    [
        11,
        124,
        8,
        7,
        28,
        7,
        188,
        13,
        76,
        4,
        10,
        8,
        12,
        10,
        12,
        10,
        8,
        23,
        8,
        9,
        7,
        6,
        7,
        8,
        7,
        6,
        55,
        8,
        23,
        24,
        12,
        11,
        7,
        9,
        11,
        12,
        6,
        7,
        22,
        5,
        7,
        24,
        6,
        11,
        9,
        6,
        7,
        22,
        7,
        11,
        38,
        7,
        9,
        8,
        25,
        11,
        8,
        11,
        9,
        12,
        8,
        12,
        5,
        38,
        5,
        38,
        5,
        11,
        7,
        5,
        6,
        21,
        6,
        10,
        53,
        8,
        7,
        24,
        10,
        27,
        44,
        253,
        253,
        253,
        252,
        252,
        252,
        13,
        12,
        45,
        12,
        45,
        12,
        61,
        12,
        45,
        44,
        173,
    ]
)
LENCODE = Huffman([2, 35, 36, 53, 38, 23])
DISTCODE = Huffman([2, 20, 53, 230, 247, 151, 248])
LEN_BASE = [3, 2, 4, 5, 6, 7, 8, 9, 10, 12, 16, 24, 40, 72, 136, 264]
LEN_EXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8]


def blast_decompress(data):
    reader = BitReader(data)
    lit = reader.bits(8)
    if lit > 1:
        raise BlastError("invalid literal coding flag")
    dict_bits = reader.bits(8)
    if dict_bits < 4 or dict_bits > 6:
        raise BlastError("invalid dictionary size")

    out = bytearray()
    while True:
        if reader.bits(1):
            symbol = LENCODE.decode(reader)
            length = LEN_BASE[symbol] + reader.bits(LEN_EXTRA[symbol])
            if length == 519:
                break
            distance_bits = 2 if length == 2 else dict_bits
            distance = (DISTCODE.decode(reader) << distance_bits) + reader.bits(distance_bits) + 1
            if distance > len(out):
                raise BlastError("distance too far back")
            for _ in range(length):
                out.append(out[-distance])
        else:
            symbol = LITCODE.decode(reader) if lit else reader.bits(8)
            out.append(symbol)
    return bytes(out)


def mpq_hash(name, hash_type):
    seed1 = 0x7FED7FED
    seed2 = 0xEEEEEEEE
    for ch in name.upper():
        c = ord(ch)
        seed1 = (CRYPT_TABLE[hash_type + c] ^ (seed1 + seed2)) & MASK32
        seed2 = (c + seed1 + seed2 + ((seed2 << 5) & MASK32) + 3) & MASK32
    return seed1


def decrypt_table(data, key_name):
    return decrypt_dwords(data, mpq_hash(key_name, 0x300))


def decrypt_dwords(data, seed1):
    seed2 = 0xEEEEEEEE
    out = bytearray()
    whole = len(data) // 4 * 4
    for (value,) in struct.iter_unpack("<I", data[:whole]):
        seed2 = (seed2 + CRYPT_TABLE[0x400 + (seed1 & 0xFF)]) & MASK32
        plain = (value ^ ((seed1 + seed2) & MASK32)) & MASK32
        seed1 = ((((~seed1 << 21) & MASK32) + 0x11111111) | (seed1 >> 11)) & MASK32
        seed2 = (plain + seed2 + ((seed2 << 5) & MASK32) + 3) & MASK32
        out += struct.pack("<I", plain)
    out += data[whole:]
    return bytes(out)


def decompress_payload(data, expected_size, compression_flags=0):
    if len(data) == expected_size:
        return data
    if not data:
        return data
    if compression_flags & MPQ_FILE_IMPLODE and not compression_flags & MPQ_FILE_COMPRESS:
        return blast_decompress(data)
    mask = data[0]
    payload = data[1:]
    # Warcraft III maps normally use zlib/deflate. bzip2 is included for
    # completeness because later MPQs can use it too.
    if mask & 0x02:
        return zlib.decompress(payload)
    if mask & 0x08:
        return blast_decompress(payload)
    if mask & 0x10:
        return bz2.decompress(payload)
    try:
        return zlib.decompress(data)
    except zlib.error:
        return data


class MPQ:
    HASH_ENTRY = struct.Struct("<IIHHI")
    BLOCK_ENTRY = struct.Struct("<IIII")

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        self.header_offset = self.data.find(b"MPQ\x1a")
        if self.header_offset < 0:
            raise ValueError("MPQ header not found")
        self._parse_header()
        self._parse_tables()

    def _parse_header(self):
        base = self.header_offset
        fields = struct.unpack_from("<4sIIHHIIII", self.data, base)
        (
            magic,
            header_size,
            archive_size,
            version,
            block_shift,
            hash_pos,
            block_pos,
            hash_count,
            block_count,
        ) = fields
        self.header_size = header_size
        self.archive_size = archive_size
        self.version = version
        self.block_size = 512 << block_shift
        self.hash_pos = hash_pos
        self.block_pos = block_pos
        self.hash_count = hash_count
        self.block_count = block_count

    def _parse_tables(self):
        h_off = self._table_offset(self.hash_pos)
        h_size = self.hash_count * self.HASH_ENTRY.size
        b_off = self._table_offset(self.block_pos)
        b_size = self.block_count * self.BLOCK_ENTRY.size
        if h_off + h_size > len(self.data):
            raise ValueError("MPQ hash table outside archive")
        if b_off + b_size > len(self.data):
            raise ValueError("MPQ block table outside archive")
        h_data = decrypt_table(self.data[h_off : h_off + h_size], "(hash table)")
        b_data = decrypt_table(self.data[b_off : b_off + b_size], "(block table)")
        self.hash_table = [
            self.HASH_ENTRY.unpack_from(h_data, i * self.HASH_ENTRY.size)
            for i in range(self.hash_count)
        ]
        self.block_table = [
            self.BLOCK_ENTRY.unpack_from(b_data, i * self.BLOCK_ENTRY.size)
            for i in range(self.block_count)
        ]

    def _table_offset(self, table_pos):
        offset = self.header_offset + table_pos
        if offset >= len(self.data):
            offset = (self.header_offset + table_pos) & MASK32
        return offset

    def find_block_index(self, name):
        h_a = mpq_hash(name, 0x100)
        h_b = mpq_hash(name, 0x200)
        start = mpq_hash(name, 0) & (self.hash_count - 1)
        for i in range(self.hash_count):
            idx = (start + i) & (self.hash_count - 1)
            name1, name2, locale, platform, block_index = self.hash_table[idx]
            if block_index == 0xFFFFFFFF:
                return None
            if block_index != 0xFFFFFFFE and name1 == h_a and name2 == h_b:
                return block_index
        return None

    def read_block(self, block_index, name=None):
        if block_index is None or block_index >= len(self.block_table):
            return None
        file_pos, comp_size, file_size, flags = self.block_table[block_index]
        if not flags & MPQ_FILE_EXISTS:
            return None
        raw = self.data[self.header_offset + file_pos : self.header_offset + file_pos + comp_size]
        encrypted = bool(flags & MPQ_FILE_ENCRYPTED)
        single_unit = bool(flags & MPQ_FILE_SINGLE_UNIT)
        compressed = bool(flags & (MPQ_FILE_COMPRESS | MPQ_FILE_IMPLODE))
        key = None
        if encrypted:
            if not name:
                raise ValueError("encrypted file needs a filename to derive the MPQ key")
            key = mpq_hash(os.path.basename(name), 0x300)
            if flags & MPQ_FILE_FIX_KEY:
                key = ((key + file_pos) ^ file_size) & MASK32

        if single_unit:
            if encrypted:
                raw = decrypt_dwords(raw, key)
            if compressed:
                return decompress_payload(raw, file_size, flags)
            return raw[:file_size]

        if not compressed:
            if encrypted:
                raw = decrypt_dwords(raw, key)
            return raw[:file_size]

        sector_count = (file_size + self.block_size - 1) // self.block_size
        if sector_count == 0:
            return b""
        table_len = (sector_count + 1) * 4
        offsets_blob = raw[:table_len]
        if len(offsets_blob) < table_len:
            return None
        if encrypted:
            offsets_blob = decrypt_dwords(offsets_blob, (key - 1) & MASK32)
        offsets = list(struct.unpack("<" + "I" * (sector_count + 1), offsets_blob))
        out = bytearray()
        for i in range(sector_count):
            start, end = offsets[i], offsets[i + 1]
            sector = raw[start:end]
            if encrypted:
                sector = decrypt_dwords(sector, (key + i) & MASK32)
            expected = min(self.block_size, file_size - len(out))
            if compressed and len(sector) < expected:
                sector = decompress_payload(sector, expected, flags)
            out += sector[:expected]
        return bytes(out[:file_size])

    def read_file(self, name):
        block_index = self.find_block_index(name)
        return self.read_block(block_index, name)

    def known_name_map(self, names):
        result = {}
        for name in names:
            block_index = self.find_block_index(name)
            if block_index is not None and block_index < len(self.block_table):
                result.setdefault(block_index, name)
        return result


def fourcc_from_int(value):
    return struct.pack("<I", value).decode("latin1")


def is_probable_item_id(s):
    if len(s) != 4:
        return False
    # Warcraft rawcodes are four printable bytes. This intentionally keeps
    # punctuation because protected maps sometimes use odd custom ids.
    return all(32 <= ord(c) <= 126 for c in s)


def parse_w3_object_ids(blob, extended_mod_header=False):
    if not blob:
        return []
    pos = 0
    (version,) = struct.unpack_from("<I", blob, pos)
    pos += 4
    ids = []
    for table_name in ("original", "custom"):
        if pos + 4 > len(blob):
            break
        (count,) = struct.unpack_from("<I", blob, pos)
        pos += 4
        for _ in range(count):
            if pos + 12 > len(blob):
                return ids
            old_id = blob[pos : pos + 4].decode("latin1")
            new_id = blob[pos + 4 : pos + 8].decode("latin1")
            (mod_count,) = struct.unpack_from("<I", blob, pos + 8)
            pos += 12
            item = {
                "table": table_name,
                "old": old_id,
                "new": new_id,
                "mods": mod_count,
                "modifications": [],
            }
            ids.append(item)
            for _ in range(mod_count):
                if pos + 12 > len(blob):
                    return ids
                mod_id = blob[pos : pos + 4].decode("latin1")
                if extended_mod_header:
                    var_type, level, data_ptr = struct.unpack_from("<III", blob, pos + 4)
                    pos += 16
                else:
                    (var_type,) = struct.unpack_from("<I", blob, pos + 4)
                    pos += 8
                if var_type == 0:  # int
                    (value,) = struct.unpack_from("<i", blob, pos)
                    pos += 4
                elif var_type == 1:  # real
                    (value,) = struct.unpack_from("<f", blob, pos)
                    pos += 4
                elif var_type == 2:  # unreal
                    (value,) = struct.unpack_from("<f", blob, pos)
                    pos += 4
                elif var_type == 3:  # string
                    end = blob.find(b"\x00", pos)
                    if end < 0:
                        return ids
                    value = blob[pos:end].decode("utf-8", errors="replace")
                    pos = end + 1
                else:
                    return ids
                end_raw = blob[pos : pos + 4].decode("latin1", errors="replace")
                pos += 4  # end rawcode
                item["modifications"].append(
                    {"field": mod_id, "type": var_type, "value": value, "end": end_raw}
                )
    return ids


def extract_jass_item_refs(blob):
    if not blob:
        return collections.Counter()
    text = blob.decode("utf-8", errors="ignore")
    counter = collections.Counter()
    patterns = [
        r"CreateItem\s*\(\s*'([^']{4})'",
        r"CreateItemLoc\s*\(\s*'([^']{4})'",
        r"UnitAddItemById\s*\([^,]+,\s*'([^']{4})'",
        r"UnitAddItemToSlotById\s*\([^,]+,\s*'([^']{4})'",
        r"GetItemTypeId\s*\([^)]*\)\s*==\s*'([^']{4})'",
    ]
    for pat in patterns:
        for m in re.finditer(pat, text):
            code = m.group(1)
            if is_probable_item_id(code):
                counter[code] += 1
    return counter


def extract_all_fourccs(blob):
    if not blob:
        return collections.Counter()
    text = blob.decode("utf-8", errors="ignore")
    return collections.Counter(
        code for code in re.findall(r"'([^']{4})'", text) if is_probable_item_id(code)
    )


def parse_listfile(blob):
    if not blob:
        return []
    text = blob.decode("utf-8", errors="ignore")
    names = []
    seen = set()
    for line in text.splitlines():
        name = line.strip().strip("\ufeff")
        if not name or name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def load_name_hints(paths):
    names = []
    for path in paths or []:
        with open(path, encoding="utf-8", errors="ignore") as f:
            names.extend(line.strip() for line in f if line.strip())
    return names


def safe_archive_path(name):
    parts = []
    for part in re.split(r"[\\/]+", name):
        if not part or part in (".", ".."):
            continue
        cleaned = "".join(
            ch if ch in string.printable and ch not in '<>:"|?*' else "_" for ch in part
        )
        parts.append(cleaned)
    return os.path.join(*parts) if parts else None


def looks_like_text(blob):
    if not blob:
        return False
    sample = blob[:4096]
    if b"\x00" in sample:
        return False
    printable = sum(1 for b in sample if b in b"\r\n\t" or 32 <= b <= 126 or b >= 0x80)
    return printable / len(sample) > 0.9


def infer_extension(blob):
    if blob.startswith(b"ID;PWXL"):
        return ".slk"
    if blob.startswith(b"MDLX"):
        return ".mdx"
    if blob.startswith(b"BLP1") or blob.startswith(b"BLP2"):
        return ".blp"
    if blob.startswith(J2B_MAGIC):
        return ".j2b"
    if blob.startswith(b"HM3W"):
        return ".w3e"
    if blob.startswith(b"MPQ\x1a"):
        return ".mpq"
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if blob.startswith(b"JASS") or b"function " in blob[:4096]:
        return ".j"
    if looks_like_text(blob):
        return ".txt"
    return ".bin"


def split_sylk_fields(line):
    fields = []
    current = []
    in_quote = False
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == '"':
            if in_quote and i + 1 < len(line) and line[i + 1] == '"':
                current.append('"')
                i += 2
                continue
            in_quote = not in_quote
            current.append(ch)
        elif ch == ";" and not in_quote:
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    fields.append("".join(current))
    return fields


def parse_sylk_value(raw):
    if raw.startswith('"') and raw.endswith('"'):
        return raw[1:-1].replace('""', '"')
    try:
        if "." in raw:
            return float(raw)
        return int(raw)
    except ValueError:
        return raw


def parse_slk(blob):
    if not blob:
        return []
    text = blob.decode("utf-8", errors="replace")
    rows = collections.defaultdict(dict)
    current_x = 1
    current_y = 1
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("C;"):
            continue
        value_marker = None
        fields = split_sylk_fields(line)
        for field in fields[1:]:
            if field.startswith("X"):
                current_x = int(field[1:])
            elif field.startswith("Y"):
                current_y = int(field[1:])
            elif field.startswith("K"):
                value_marker = field[1:]
        if value_marker is not None:
            rows[current_y][current_x] = parse_sylk_value(value_marker)

    if not rows:
        return []
    header_row_index = min(rows)
    headers = rows[header_row_index]
    result = []
    for row_index in sorted(k for k in rows if k != header_row_index):
        row = rows[row_index]
        record = {}
        for col, header in headers.items():
            if col in row:
                record[str(header)] = row[col]
        if record:
            result.append(record)
    return result


def parse_slk_ids(blob, id_column):
    return [
        str(row[id_column]) for row in parse_slk(blob) if id_column in row and str(row[id_column])
    ]


def parse_object_strings(blob):
    if not blob:
        return {}
    text = blob.decode("utf-8", errors="replace")
    result = {}
    current_id = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            current_id = line[1:-1]
            result.setdefault(current_id, {})
            continue
        if current_id is None or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[current_id][key] = value
    return result


def clean_war3_text(value):
    if value is None:
        return None
    value = re.sub(r"\|c[0-9a-fA-F]{8}", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\|r", "", value, flags=re.IGNORECASE)
    value = value.replace("|n", "\n")
    return value.strip()


def read_c_string(blob, offset):
    if offset >= len(blob):
        return None, offset
    end = blob.find(b"\x00", offset)
    if end < 0:
        return None, offset
    text = blob[offset:end].decode("utf-8", errors="replace")
    return text, end + 1


def parse_w3i_map_name(blob):
    if not blob:
        return None
    # W3I usually starts with three uint32 fields, followed by map name,
    # author, description, and recommended players strings. Some older files
    # differ, so try a few sane offsets and accept only plausible text.
    for offset in (12, 8, 4):
        strings = []
        pos = offset
        for _ in range(4):
            text, pos = read_c_string(blob, pos)
            if text is None:
                break
            strings.append(text)
        if not strings:
            continue
        name = clean_war3_text(strings[0])
        if is_plausible_map_name(name):
            return name
    return None


def is_plausible_map_name(name):
    if not name:
        return False
    if len(name) > 120:
        return False
    control_count = sum(1 for ch in name if ord(ch) < 32 and ch not in "\r\n\t")
    return control_count == 0


def safe_output_folder_name(name, fallback):
    value = clean_war3_text(name) or fallback
    value = value.replace("\r", " ").replace("\n", " ").strip()
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return value or fallback


def merge_item_names(item_rows, string_rows):
    items = []
    for row in item_rows:
        item_id = str(row.get("itemID", ""))
        if not item_id:
            continue
        strings = string_rows.get(item_id, {})
        name = strings.get("Name") or strings.get("Tip") or row.get("Name") or ""
        items.append(
            {
                "id": item_id,
                "name": name,
                "clean_name": clean_war3_text(name),
                "tip": strings.get("Tip", ""),
                "description": strings.get("Description", ""),
                "ubertip": strings.get("Ubertip", ""),
                "class": row.get("class", ""),
                "level": row.get("Level", ""),
                "goldcost": row.get("goldcost", ""),
                "lumbercost": row.get("lumbercost", ""),
                "file": row.get("file", ""),
                "abilList": row.get("abilList", ""),
            }
        )
    return items


def add_names_to_custom_items(custom_items, slk_items):
    by_id = {item["id"]: item for item in slk_items}
    for item in custom_items:
        item_id = item.get("new")
        if not item_id or item_id == "\x00\x00\x00\x00":
            item_id = item.get("old")
        info = by_id.get(item_id, {})
        item["id"] = item_id
        item["name"] = info.get("name", "")
        item["clean_name"] = info.get("clean_name", "")
    return custom_items


def looks_like_encoded_lua(raw):
    if not raw or not raw.startswith(b"G0x1YVQ"):
        return False
    try:
        decoded = base64.b64decode(raw, validate=False)
    except Exception:
        return False
    return decoded.startswith(b"\x1bLua")


def decode_encoded_lua(raw):
    return base64.b64decode(raw, validate=False)


def extract_binary_strings(blob, min_length=3):
    strings = []
    seen = set()
    for match in re.finditer(
        rb"[\x20-\x7e\x80-\xff]{" + str(min_length).encode("ascii") + rb",}", blob
    ):
        text = match.group(0).decode("utf-8", errors="ignore").strip()
        if len(text) < min_length or text in seen:
            continue
        seen.add(text)
        strings.append(text)
    return strings


def mall_item_id_from_key(value):
    text = str(value or "").strip()
    for prefix in MALL_KEY_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix) :].strip(), "time" if "时间" in prefix else "count"
    return text, ""


def is_mall_item_id(value):
    item_id, _kind = mall_item_id_from_key(value)
    if not item_id or len(item_id) > 64:
        return False
    return bool(MALL_ID_RE.match(item_id))


def clean_mall_item_name(value):
    name = clean_war3_text(value)
    if not name:
        return ""
    name = name.replace("\r", " ").replace("\n", " ").strip()
    name = re.sub(r"\s+", " ", name)
    return name


def is_probable_mall_item_name(value):
    name = clean_mall_item_name(value)
    if not name:
        return False
    if name in COMMON_CODE_NAMES or is_mall_item_id(name):
        return False
    if len(name) > 120:
        return False
    if name.startswith(("@", "<")):
        return False
    if "\\" in name or "/" in name or name.lower().endswith((".blp", ".mdx", ".mdl", ".lua")):
        return False
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return False
    return True


def collect_proto_lookup(chunk):
    return {path: proto for path, proto in flatten_protos(chunk["proto"])}


def proto_constants_text(proto):
    return [
        str(item["value"]) for item in proto.get("constants", []) if item.get("value") is not None
    ]


def infer_proto_item_name(path, proto_lookup):
    if "." not in path:
        return ""
    parent_path, raw_index = path.rsplit(".", 1)
    if not raw_index.isdigit():
        return ""
    parent = proto_lookup.get(parent_path)
    if parent is None:
        return ""
    index = int(raw_index)
    parent_constants = proto_constants_text(parent)
    candidates = []
    if index < len(parent_constants):
        candidates.append(parent_constants[index])
    if index == 0 and parent_constants:
        candidates.append(parent_constants[0])
    for candidate in candidates:
        if is_probable_mall_item_name(candidate):
            return clean_mall_item_name(candidate)
    return ""


def append_mall_item(rows, seen, item_id, name="", kind="", source="", block=""):
    item_id, prefix_kind = mall_item_id_from_key(item_id)
    if not is_mall_item_id(item_id):
        return
    clean_name = clean_mall_item_name(name)
    key = (item_id, clean_name, kind or prefix_kind, source, str(block))
    if key in seen:
        return
    seen.add(key)
    rows.append(
        {
            "id": item_id,
            "name": clean_name,
            "clean_name": clean_name,
            "kind": kind or prefix_kind,
            "source": source,
            "block": str(block),
        }
    )


def extract_mall_items_from_text(text, rows, seen, source="", block=""):
    for match in re.finditer(r"平台商城-(时间|次数)-([A-Za-z0-9_:-]+)", text):
        kind = "time" if match.group(1) == "时间" else "count"
        append_mall_item(rows, seen, match.group(2), kind=kind, source=source, block=block)

    functions = "|".join(
        re.escape(item) for item in sorted(MALL_ITEM_FUNCTIONS, key=len, reverse=True)
    )
    call_pattern = re.compile(rf"(?:{functions})[^\r\n;]*?['\"]([^'\"]+)['\"]")
    for match in call_pattern.finditer(text):
        append_mall_item(rows, seen, match.group(1), kind="script_call", source=source, block=block)


def extract_mall_items_from_lua_bytecode(decoded, rows, seen, source="", block=""):
    try:
        chunk = parse_chunk(decoded)
    except Exception:
        for text in extract_binary_strings(decoded):
            item_id, kind = mall_item_id_from_key(text)
            if kind:
                append_mall_item(rows, seen, item_id, kind=kind, source=source, block=block)
        return

    proto_lookup = collect_proto_lookup(chunk)
    for path, proto in proto_lookup.items():
        inferred_name = infer_proto_item_name(path, proto_lookup)
        constants = proto.get("constants", [])
        constant_values = [item.get("value") for item in constants]
        for value in constant_values:
            item_id, kind = mall_item_id_from_key(value)
            if kind:
                append_mall_item(rows, seen, item_id, inferred_name, kind, source, block)

        code = [annotate_instruction(ins, constants) for ins in proto.get("code", [])]
        for index, ins in enumerate(code):
            function_name = ins.get("comment") or ""
            if function_name not in MALL_ITEM_FUNCTIONS:
                continue
            for next_ins in code[index + 1 : index + 6]:
                candidate = next_ins.get("comment") or ""
                if is_mall_item_id(candidate):
                    append_mall_item(
                        rows, seen, candidate, inferred_name, function_name, source, block
                    )
                    break


def blob_has_mall_needles(blob):
    lower = blob.lower()
    return (
        b"mallitem" in lower
        or b"platformhasitem" in lower
        or b"platformgetitem" in lower
        or b"rpgbilling" in lower
        or "平台商城".encode() in blob
    )


def is_j2b_script(blob):
    return bool(blob and blob.startswith(J2B_MAGIC))


def detect_unsupported_mall_sources(mpq, known_files, extracted, max_block_size=20_000_000):
    sources = []
    seen_sources = set()
    seen_fingerprints = set()

    def append_source(source, blob, block=""):
        fingerprint = (len(blob), blob[:32])
        if fingerprint in seen_fingerprints:
            return
        key = (source, str(block))
        if key in seen_sources:
            return
        seen_sources.add(key)
        seen_fingerprints.add(fingerprint)
        sources.append(
            {
                "source": source,
                "block": str(block),
                "format": "j2b",
                "size": len(blob),
                "reason": "2SAJ encrypted script is not currently decoded; mall item ids may be inside it.",
            }
        )

    for name in known_files:
        blob = extracted.get(name)
        if is_j2b_script(blob):
            append_source(name, blob)

    if mpq is not None:
        for block_index, (_file_pos, _comp_size, file_size, _flags) in enumerate(mpq.block_table):
            if not file_size or file_size > max_block_size:
                continue
            try:
                blob = mpq.read_block(block_index)
            except Exception:
                continue
            if is_j2b_script(blob):
                append_source(f"block_{block_index:05d}", blob, block=block_index)

    sources.sort(key=lambda item: (item["source"], item["block"]))
    return sources


def extract_mall_items(mpq, known_files, extracted, max_block_size=20_000_000):
    rows = []
    seen = set()
    for name in known_files:
        blob = extracted.get(name)
        if not blob:
            continue
        if blob_has_mall_needles(blob):
            text = blob.decode("utf-8", errors="ignore")
            extract_mall_items_from_text(text, rows, seen, source=name)
        if looks_like_encoded_lua(blob):
            extract_mall_items_from_lua_bytecode(decode_encoded_lua(blob), rows, seen, source=name)

    for block_index, (_file_pos, _comp_size, file_size, _flags) in enumerate(mpq.block_table):
        if not file_size or file_size > max_block_size:
            continue
        try:
            blob = mpq.read_block(block_index)
        except Exception:
            continue
        if not blob:
            continue
        source = f"block_{block_index:05d}"
        if looks_like_encoded_lua(blob):
            extract_mall_items_from_lua_bytecode(
                decode_encoded_lua(blob), rows, seen, source=source, block=block_index
            )
            continue
        if blob_has_mall_needles(blob):
            text = blob.decode("utf-8", errors="ignore")
            extract_mall_items_from_text(text, rows, seen, source=source, block=block_index)

    rows.sort(
        key=lambda item: (item["id"], item["name"], item["kind"], item["source"], item["block"])
    )
    return rows


def collect_known_names(mpq, extra_names=None):
    names = list(COMMON_WAR3_FILES)
    names.extend(extra_names or [])
    names.extend(parse_listfile(mpq.read_file("(listfile)")))
    deduped = []
    seen = set()
    for name in names:
        if name and name not in seen:
            seen.add(name)
            deduped.append(name)
    return deduped


def extract_archive(mpq, out_dir, names=None, all_blocks=False, limit=None):
    os.makedirs(out_dir, exist_ok=True)
    known_by_block = mpq.known_name_map(names or [])
    if all_blocks:
        block_indices = list(range(len(mpq.block_table)))
    else:
        block_indices = sorted(known_by_block)
    if limit is not None:
        block_indices = block_indices[:limit]

    used_paths = collections.Counter()
    manifest = []
    for block_index in block_indices:
        file_pos, comp_size, file_size, flags = mpq.block_table[block_index]
        name = known_by_block.get(block_index)
        entry = {
            "block": block_index,
            "name": name,
            "file_pos": file_pos,
            "compressed_size": comp_size,
            "file_size": file_size,
            "flags": f"0x{flags:08X}",
            "status": "pending",
        }
        try:
            data = mpq.read_block(block_index, name)
            if data is None:
                entry["status"] = "missing"
                manifest.append(entry)
                continue
            if name:
                rel_path = safe_archive_path(name)
            else:
                rel_path = f"block_{block_index:05d}{infer_extension(data)}"
            used_paths[rel_path] += 1
            if used_paths[rel_path] > 1:
                root, ext = os.path.splitext(rel_path)
                rel_path = f"{root}_{used_paths[rel_path]}{ext}"
            out_path = os.path.join(out_dir, rel_path)
            os.makedirs(os.path.dirname(out_path) or out_dir, exist_ok=True)
            with open(out_path, "wb") as f:
                f.write(data)
            entry["status"] = "extracted"
            entry["path"] = rel_path
            entry["extracted_size"] = len(data)
        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)
        manifest.append(entry)

    manifest_path = os.path.join(out_dir, "_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return manifest


def output_dir_for_map(out_root, map_path, folder_name=None):
    out_root = Path(out_root)
    stem = safe_output_folder_name(folder_name, Path(map_path).stem)
    return out_root / stem


def reset_output_dir(output_root, output_dir):
    output_root = Path(output_root)
    output_dir = Path(output_dir)
    root_resolved = output_root.resolve()
    target_resolved = output_dir.resolve()
    if target_resolved == root_resolved or root_resolved not in target_resolved.parents:
        raise ValueError(f"refusing to clear output directory outside root: {output_dir}")
    if output_dir.exists():
        if output_dir.is_dir():
            shutil.rmtree(output_dir)
        else:
            output_dir.unlink()
    output_dir.mkdir(parents=True, exist_ok=True)


def write_csv(path, rows, fieldnames):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def discover_w3x_files(folder):
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise FileNotFoundError(f"folder not found: {folder}")
    return sorted(
        [
            path
            for path in folder.rglob("*")
            if path.is_file() and path.suffix.lower() in (".w3x", ".w3m")
        ],
        key=lambda path: str(path).lower(),
    )


def analyze_many(
    map_paths,
    output_root=None,
    extract_known=True,
    all_blocks=False,
    extra_name_files=None,
    limit=None,
    export_mode="all",
):
    summaries = []
    for map_path in map_paths:
        try:
            summaries.append(
                analyze_w3x(
                    map_path,
                    output_root=output_root,
                    extract_known=extract_known,
                    all_blocks=all_blocks,
                    extra_name_files=extra_name_files,
                    limit=limit,
                    export_mode=export_mode,
                )
            )
        except Exception as exc:
            summaries.append(
                {
                    "map": str(map_path),
                    "error": str(exc),
                }
            )
    return summaries


def build_analysis(map_path, extra_name_files=None):
    mpq = MPQ(str(map_path))
    known_files = collect_known_names(mpq, load_name_hints(extra_name_files or []))
    extracted = {name: mpq.read_file(name) for name in known_files}
    item_rows = parse_slk(extracted.get("Units\\ItemData.slk"))
    item_strings = parse_object_strings(extracted.get("Units\\ItemStrings.txt"))
    slk_items = merge_item_names(item_rows, item_strings)
    custom_items = add_names_to_custom_items(
        parse_w3_object_ids(extracted.get("war3map.w3t")), slk_items
    )
    mall_items = extract_mall_items(mpq, known_files, extracted)
    unsupported_mall_sources = detect_unsupported_mall_sources(mpq, known_files, extracted)
    map_name = parse_w3i_map_name(extracted.get("war3map.w3i"))

    return (
        mpq,
        known_files,
        {
            "map": str(map_path),
            "map_name": map_name,
            "mpq": {
                "header_offset": mpq.header_offset,
                "version": mpq.version,
                "block_size": mpq.block_size,
                "hash_entries": mpq.hash_count,
                "block_entries": mpq.block_count,
            },
            "files": {k: (len(v) if v is not None else None) for k, v in extracted.items()},
            "custom_items": custom_items,
            "mall_items": {
                "items": mall_items,
                "ids": sorted({item["id"] for item in mall_items}),
                "unsupported_sources": unsupported_mall_sources,
            },
            "slk_items": {
                "source": "Units\\ItemData.slk",
                "strings_source": "Units\\ItemStrings.txt",
                "items": slk_items,
                "ids": [item["id"] for item in slk_items],
            },
            "jass_item_ref_counts": extract_jass_item_refs(
                extracted.get("war3map.j") or extracted.get("scripts\\war3map.j")
            ),
            "jass_all_fourcc_counts": extract_all_fourccs(
                extracted.get("war3map.j") or extracted.get("scripts\\war3map.j")
            ),
        },
    )


def analyze_w3x(
    map_path,
    output_root=None,
    extract_known=True,
    all_blocks=False,
    extra_name_files=None,
    limit=None,
    export_mode="all",
):
    export_modes = normalize_export_modes(export_mode)
    export_mode_label = normalize_export_mode(export_mode)
    output_root = Path(output_root or DEFAULT_OUTPUT_ROOT)

    mpq, known_files, result = build_analysis(map_path, extra_name_files)
    output_dir = output_dir_for_map(output_root, map_path, result.get("map_name"))
    reset_output_dir(output_root, output_dir)
    result["output_dir"] = str(output_dir)

    write_json = "json" in export_modes
    write_csv_files = "csv" in export_modes
    write_extract = "extract" in export_modes and (extract_known or all_blocks)

    if write_extract:
        extracted_dir = output_dir / ("extracted_all" if all_blocks else "extracted_known")
        manifest = extract_archive(
            mpq,
            str(extracted_dir),
            names=known_files,
            all_blocks=all_blocks,
            limit=limit,
        )
        result["extract"] = {
            "dir": str(extracted_dir),
            "all_blocks": all_blocks,
            "count": len(manifest),
            "extracted": sum(1 for item in manifest if item["status"] == "extracted"),
            "errors": sum(1 for item in manifest if item["status"] == "error"),
            "manifest": str(extracted_dir / "_manifest.json"),
        }

    analysis_path = None
    if write_json:
        analysis_path = output_dir / "analysis.json"
        with analysis_path.open("w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)

    item_fields = [
        "id",
        "clean_name",
        "name",
        "class",
        "level",
        "goldcost",
        "lumbercost",
        "file",
        "abilList",
    ]
    item_csv_path = output_dir / "item_names.csv"
    custom_item_csv_path = output_dir / "custom_items.csv"
    mall_item_csv_path = output_dir / "mall_items.csv"
    if write_csv_files:
        write_csv(item_csv_path, result["slk_items"]["items"], item_fields)

        custom_rows = [
            {
                "id": item.get("id", ""),
                "clean_name": item.get("clean_name", ""),
                "name": item.get("name", ""),
                "old": item.get("old", ""),
                "new": item.get("new", ""),
                "mods": item.get("mods", ""),
            }
            for item in result["custom_items"]
        ]
        write_csv(
            custom_item_csv_path, custom_rows, ["id", "clean_name", "name", "old", "new", "mods"]
        )
        if result["mall_items"]["items"]:
            write_csv(
                mall_item_csv_path,
                result["mall_items"]["items"],
                ["id", "name", "clean_name", "kind", "source", "block"],
            )

    return {
        "map": str(map_path),
        "map_name": result.get("map_name"),
        "output_dir": str(output_dir),
        "export_mode": export_mode_label,
        "export_modes": [item for item in EXPORT_OUTPUTS if item in export_modes],
        "analysis": str(analysis_path) if analysis_path else None,
        "item_csv": str(item_csv_path) if write_csv_files else None,
        "custom_item_csv": str(custom_item_csv_path) if write_csv_files else None,
        "mall_item_csv": str(mall_item_csv_path)
        if write_csv_files and result["mall_items"]["items"]
        else None,
        "custom_item_count": len(result["custom_items"]),
        "mall_item_count": len(result["mall_items"]["items"]),
        "mall_item_unsupported_count": len(result["mall_items"]["unsupported_sources"]),
        "slk_item_count": len(result["slk_items"]["items"]),
        "extract": result.get("extract"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("map", nargs="?")
    ap.add_argument("--folder", help="Recursively analyze all .w3x/.w3m files in this folder")
    ap.add_argument("--json", dest="json_path")
    ap.add_argument("--extract-dir", help="Directory to write decompressed MPQ files")
    ap.add_argument(
        "--all-blocks",
        action="store_true",
        help="Extract every readable block, using block_XXXXX names when filenames are unknown",
    )
    ap.add_argument(
        "--names",
        action="append",
        default=[],
        help="UTF-8 text file with extra archive filenames, one per line",
    )
    ap.add_argument("--limit", type=int, help="Limit extracted blocks; useful for testing")
    ap.add_argument(
        "--output-root",
        default=str(DEFAULT_OUTPUT_ROOT),
        help="Directory for generated analysis data",
    )
    ap.add_argument(
        "--desktop-output",
        action="store_true",
        help="Write analysis.json and CSV files under output-root/map-name",
    )
    ap.add_argument(
        "--export-mode",
        default="all",
        help="Desktop output modes: all, json, csv, extract, or comma-separated combinations",
    )
    args = ap.parse_args()
    if args.desktop_output:
        map_paths = discover_w3x_files(args.folder) if args.folder else [args.map]
        if not map_paths or not map_paths[0]:
            raise SystemExit("map path or --folder is required")
        desktop_export_modes = normalize_export_modes(args.export_mode)
        desktop_extract_known = "extract" in desktop_export_modes or bool(args.extract_dir)
        summaries = analyze_many(
            map_paths,
            output_root=args.output_root,
            extract_known=desktop_extract_known,
            all_blocks=args.all_blocks,
            extra_name_files=args.names,
            limit=args.limit,
            export_mode=args.export_mode,
        )
        print(
            json.dumps(
                summaries[0] if len(summaries) == 1 else summaries, ensure_ascii=False, indent=2
            )
        )
        return

    if not args.map:
        raise SystemExit("map path is required unless --desktop-output --folder is used")
    mpq = MPQ(args.map)
    known_files = collect_known_names(mpq, load_name_hints(args.names))
    extracted = {name: mpq.read_file(name) for name in known_files}
    item_rows = parse_slk(extracted.get("Units\\ItemData.slk"))
    item_strings = parse_object_strings(extracted.get("Units\\ItemStrings.txt"))
    slk_items = merge_item_names(item_rows, item_strings)
    custom_items = add_names_to_custom_items(
        parse_w3_object_ids(extracted.get("war3map.w3t")), slk_items
    )
    mall_items = extract_mall_items(mpq, known_files, extracted)
    unsupported_mall_sources = detect_unsupported_mall_sources(mpq, known_files, extracted)

    result = {
        "map": args.map,
        "mpq": {
            "header_offset": mpq.header_offset,
            "version": mpq.version,
            "block_size": mpq.block_size,
            "hash_entries": mpq.hash_count,
            "block_entries": mpq.block_count,
        },
        "files": {k: (len(v) if v is not None else None) for k, v in extracted.items()},
        "custom_items": custom_items,
        "mall_items": {
            "items": mall_items,
            "ids": sorted({item["id"] for item in mall_items}),
            "unsupported_sources": unsupported_mall_sources,
        },
        "slk_items": {
            "source": "Units\\ItemData.slk",
            "strings_source": "Units\\ItemStrings.txt",
            "items": slk_items,
            "ids": [item["id"] for item in slk_items],
        },
        "jass_item_ref_counts": extract_jass_item_refs(
            extracted.get("war3map.j") or extracted.get("scripts\\war3map.j")
        ),
        "jass_all_fourcc_counts": extract_all_fourccs(
            extracted.get("war3map.j") or extracted.get("scripts\\war3map.j")
        ),
    }
    if args.extract_dir:
        manifest = extract_archive(
            mpq,
            args.extract_dir,
            names=known_files,
            all_blocks=args.all_blocks,
            limit=args.limit,
        )
        result["extract"] = {
            "dir": args.extract_dir,
            "all_blocks": args.all_blocks,
            "count": len(manifest),
            "extracted": sum(1 for item in manifest if item["status"] == "extracted"),
            "errors": sum(1 for item in manifest if item["status"] == "error"),
            "manifest": os.path.join(args.extract_dir, "_manifest.json"),
        }
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        summary = {
            "mpq": result["mpq"],
            "files": result["files"],
            "custom_item_count": len(result["custom_items"]),
            "mall_item_count": len(result["mall_items"]["items"]),
            "mall_item_unsupported_count": len(result["mall_items"]["unsupported_sources"]),
            "slk_item_count": len(result["slk_items"]["ids"]),
            "jass_item_ref_count": len(result["jass_item_ref_counts"]),
            "jass_all_fourcc_count": len(result["jass_all_fourcc_counts"]),
            "json": args.json_path,
        }
        if "extract" in result:
            summary["extract"] = result["extract"]
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
