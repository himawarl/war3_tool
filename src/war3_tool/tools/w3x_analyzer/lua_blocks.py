# ruff: noqa: E501, I001, N801, N802, N803, N806
import argparse
import base64
import json
import re
from pathlib import Path

from .analyzer import MPQ


DEFAULT_KEYWORDS = [
    "技能吞噬丹",
    "随机吞噬丹",
    "EatSkill",
    "addItem",
    "store_item",
    "_stack",
    "_use_cost_stack",
    "_use_finish_remove",
    "on_shot",
]


def extract_strings(blob, min_length=3):
    strings = []
    seen = set()
    for match in re.finditer(rb"[\x20-\x7e\x80-\xff]{" + str(min_length).encode("ascii") + rb",}", blob):
        text = match.group(0).decode("utf-8", errors="ignore").strip()
        if len(text) < min_length or text in seen:
            continue
        seen.add(text)
        strings.append(text)
    return strings


def looks_like_encoded_lua(raw):
    if not raw or not raw.startswith(b"G0x1YVQ"):
        return False
    try:
        decoded = base64.b64decode(raw, validate=False)
    except Exception:
        return False
    return decoded.startswith(b"\x1bLua")


def decode_lua_block(raw):
    decoded = base64.b64decode(raw, validate=False)
    if not decoded.startswith(b"\x1bLua"):
        raise ValueError("decoded payload is not Lua bytecode")
    return decoded


def scan_lua_blocks(map_path, out_dir, keywords=None, blocks=None, max_size=2_000_000):
    keywords = keywords or DEFAULT_KEYWORDS
    keyword_bytes = {keyword: keyword.encode("utf-8") for keyword in keywords}
    wanted_blocks = {int(block) for block in blocks} if blocks else None

    mpq = MPQ(str(map_path))
    out_dir = Path(out_dir)
    b64_dir = out_dir / "b64"
    luac_dir = out_dir / "luac"
    strings_dir = out_dir / "strings"
    for path in (b64_dir, luac_dir, strings_dir):
        path.mkdir(parents=True, exist_ok=True)

    entries = []
    for block_index, (file_pos, comp_size, file_size, flags) in enumerate(mpq.block_table):
        if wanted_blocks is not None and block_index not in wanted_blocks:
            continue
        if not file_size or file_size > max_size:
            continue
        try:
            raw = mpq.read_block(block_index)
        except Exception as exc:
            if wanted_blocks is not None:
                entries.append({
                    "block": block_index,
                    "status": "error",
                    "error": str(exc),
                })
            continue
        if not looks_like_encoded_lua(raw):
            continue

        decoded = decode_lua_block(raw)
        strings = extract_strings(decoded)
        hits = [
            keyword
            for keyword, needle in keyword_bytes.items()
            if needle in decoded
        ]
        stem = f"block_{block_index:05d}"
        (b64_dir / f"{stem}.b64").write_bytes(raw)
        (luac_dir / f"{stem}.luac").write_bytes(decoded)
        (strings_dir / f"{stem}.strings.txt").write_text(
            "\n".join(strings) + ("\n" if strings else ""),
            encoding="utf-8",
        )
        entries.append({
            "block": block_index,
            "file_pos": file_pos,
            "compressed_size": comp_size,
            "file_size": file_size,
            "flags": f"0x{flags:08X}",
            "encoded_size": len(raw),
            "decoded_size": len(decoded),
            "strings": len(strings),
            "hits": hits,
            "b64": str(b64_dir / f"{stem}.b64"),
            "luac": str(luac_dir / f"{stem}.luac"),
            "strings_path": str(strings_dir / f"{stem}.strings.txt"),
        })

    summary = {
        "map": str(map_path),
        "out_dir": str(out_dir),
        "keywords": keywords,
        "count": len(entries),
        "hit_count": sum(1 for entry in entries if entry.get("hits")),
        "entries": entries,
    }
    (out_dir / "lua_blocks.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description="Extract Base64-wrapped Lua bytecode blocks from a W3X MPQ.")
    parser.add_argument("map", help="Path to .w3x/.w3m")
    parser.add_argument("--out-dir", help="Output directory")
    parser.add_argument("--keyword", action="append", help="UTF-8 keyword to mark in lua_blocks.json")
    parser.add_argument("--block", action="append", type=int, help="Only export this block index; can repeat")
    parser.add_argument("--max-size", type=int, default=2_000_000, help="Skip blocks larger than this many bytes")
    args = parser.parse_args()

    map_path = Path(args.map)
    out_dir = Path(args.out_dir) if args.out_dir else Path("asserts") / "w3x" / map_path.stem / "lua_blocks"
    summary = scan_lua_blocks(
        map_path,
        out_dir,
        keywords=args.keyword or DEFAULT_KEYWORDS,
        blocks=args.block,
        max_size=args.max_size,
    )
    print(json.dumps({
        "out_dir": summary["out_dir"],
        "count": summary["count"],
        "hit_count": summary["hit_count"],
        "hits": [
            {"block": entry["block"], "hits": entry["hits"], "strings_path": entry["strings_path"]}
            for entry in summary["entries"]
            if entry.get("hits")
        ],
    }, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
