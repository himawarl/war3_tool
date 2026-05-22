# ruff: noqa: E501, I001, N801, N802, N803, N806
import argparse
import json
import struct
from pathlib import Path


OPCODES_54 = [
    "MOVE", "LOADI", "LOADF", "LOADK", "LOADKX", "LOADFALSE", "LFALSESKIP",
    "LOADTRUE", "LOADNIL", "GETUPVAL", "SETUPVAL", "GETTABUP", "GETTABLE",
    "GETI", "GETFIELD", "SETTABUP", "SETTABLE", "SETI", "SETFIELD",
    "NEWTABLE", "SELF", "ADDI", "ADDK", "SUBK", "MULK", "MODK", "POWK",
    "DIVK", "IDIVK", "BANDK", "BORK", "BXORK", "SHRI", "SHLI", "ADD",
    "SUB", "MUL", "MOD", "POW", "DIV", "IDIV", "BAND", "BOR", "BXOR",
    "SHL", "SHR", "MMBIN", "MMBINI", "MMBINK", "UNM", "BNOT", "NOT",
    "LEN", "CONCAT", "CLOSE", "TBC", "JMP", "EQ", "LT", "LE", "EQK",
    "EQI", "LTI", "LEI", "GTI", "GEI", "TEST", "TESTSET", "CALL",
    "TAILCALL", "RETURN", "RETURN0", "RETURN1", "FORLOOP", "FORPREP",
    "TFORPREP", "TFORCALL", "TFORLOOP", "SETLIST", "CLOSURE", "VARARG",
    "VARARGPREP", "EXTRAARG",
]


class BytecodeError(Exception):
    pass


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.size_instruction = 4
        self.size_integer = 8
        self.size_number = 8

    def read(self, count):
        if self.pos + count > len(self.data):
            raise BytecodeError("unexpected end of chunk")
        value = self.data[self.pos:self.pos + count]
        self.pos += count
        return value

    def u8(self):
        return self.read(1)[0]

    def u32(self):
        return struct.unpack("<I", self.read(4))[0]

    def lua_int(self):
        fmt = "<q" if self.size_integer == 8 else "<i"
        return struct.unpack(fmt, self.read(self.size_integer))[0]

    def lua_number(self):
        fmt = "<d" if self.size_number == 8 else "<f"
        return struct.unpack(fmt, self.read(self.size_number))[0]

    def varuint(self):
        value = 0
        while True:
            byte = self.u8()
            value = (value << 7) | (byte & 0x7F)
            if byte & 0x80:
                return value

    def lua_string(self):
        size = self.varuint()
        if size == 0:
            return None
        raw = self.read(size - 1)
        return raw.decode("utf-8", errors="replace")


def decode_instruction(raw):
    op = raw & 0x7F
    a = (raw >> 7) & 0xFF
    k = (raw >> 15) & 0x01
    b = (raw >> 16) & 0xFF
    c = (raw >> 24) & 0xFF
    bx = (raw >> 15) & 0x1FFFF
    ax = (raw >> 7) & 0x1FFFFFF
    return {
        "raw": f"0x{raw:08X}",
        "op": op,
        "name": OPCODES_54[op] if op < len(OPCODES_54) else f"OP_{op}",
        "A": a,
        "B": b,
        "C": c,
        "k": k,
        "Bx": bx,
        "sBx": bx - 0xFFFF,
        "Ax": ax,
    }


def const_value(reader, tag):
    if tag == 0:
        return None
    if tag == 1:
        return False
    if tag == 0x11:
        return True
    if tag == 3:
        return reader.lua_int()
    if tag == 0x13:
        return reader.lua_number()
    if tag in (4, 0x14):
        return reader.lua_string()
    raise BytecodeError(f"unsupported constant tag 0x{tag:02X} at {reader.pos}")


def parse_proto(reader, parent_source=None, depth=0):
    source = reader.lua_string() or parent_source
    linedefined = reader.varuint()
    lastlinedefined = reader.varuint()
    numparams = reader.u8()
    is_vararg = reader.u8()
    maxstacksize = reader.u8()

    code_count = reader.varuint()
    code = [decode_instruction(reader.u32()) for _ in range(code_count)]

    constants_count = reader.varuint()
    constants = []
    for index in range(constants_count):
        tag = reader.u8()
        constants.append({
            "index": index,
            "tag": f"0x{tag:02X}",
            "value": const_value(reader, tag),
        })

    upvalues_count = reader.varuint()
    upvalues = []
    for index in range(upvalues_count):
        upvalues.append({
            "index": index,
            "instack": reader.u8(),
            "idx": reader.u8(),
            "kind": reader.u8(),
        })

    proto_count = reader.varuint()
    protos = [parse_proto(reader, source, depth + 1) for _ in range(proto_count)]

    # Debug info. Keep it compact but consume the full payload.
    lineinfo_count = reader.varuint()
    reader.read(lineinfo_count)

    abslineinfo_count = reader.varuint()
    abslineinfo = []
    for _ in range(abslineinfo_count):
        abslineinfo.append({
            "pc": reader.varuint(),
            "line": reader.varuint(),
        })

    locvars_count = reader.varuint()
    locvars = []
    for index in range(locvars_count):
        locvars.append({
            "index": index,
            "name": reader.lua_string(),
            "startpc": reader.varuint(),
            "endpc": reader.varuint(),
        })

    upvalue_names_count = reader.varuint()
    upvalue_names = [reader.lua_string() for _ in range(upvalue_names_count)]

    return {
        "source": source,
        "linedefined": linedefined,
        "lastlinedefined": lastlinedefined,
        "numparams": numparams,
        "is_vararg": is_vararg,
        "maxstacksize": maxstacksize,
        "code": code,
        "constants": constants,
        "upvalues": upvalues,
        "protos": protos,
        "debug": {
            "abslineinfo": abslineinfo,
            "locvars": locvars,
            "upvalue_names": upvalue_names,
        },
    }


def parse_chunk(data):
    reader = Reader(data)
    if reader.read(4) != b"\x1bLua":
        raise BytecodeError("not a Lua chunk")
    version = reader.u8()
    fmt = reader.u8()
    luac_data = reader.read(6)
    if luac_data != b"\x19\x93\r\n\x1a\n":
        raise BytecodeError("invalid Lua chunk header")
    reader.size_instruction = reader.u8()
    reader.size_integer = reader.u8()
    reader.size_number = reader.u8()
    luac_int = reader.lua_int()
    luac_num = reader.lua_number()
    upvalues = reader.u8()
    proto = parse_proto(reader)
    return {
        "version": f"0x{version:02X}",
        "format": fmt,
        "sizes": {
            "instruction": reader.size_instruction,
            "integer": reader.size_integer,
            "number": reader.size_number,
        },
        "luac_int": luac_int,
        "luac_num": luac_num,
        "main_upvalues": upvalues,
        "proto": proto,
        "trailing_bytes": len(reader.data) - reader.pos,
    }


def flatten_protos(proto, path="main"):
    yield path, proto
    for index, child in enumerate(proto.get("protos", [])):
        yield from flatten_protos(child, f"{path}.{index}")


def constant_text(value):
    if value is None:
        return "nil"
    if isinstance(value, str):
        return value
    return str(value)


def annotate_instruction(ins, constants):
    name = ins["name"]
    comment = ""
    if name in ("LOADK",):
        comment = constant_text(constants[ins["Bx"]]["value"]) if ins["Bx"] < len(constants) else ""
    elif name in ("GETTABUP", "GETFIELD", "SETTABUP", "SETFIELD", "SELF", "ADDK", "SUBK", "MULK", "MODK", "POWK", "DIVK", "IDIVK", "BANDK", "BORK", "BXORK", "MMBINK", "EQK"):
        idx = ins["C"]
        comment = constant_text(constants[idx]["value"]) if idx < len(constants) else ""
    elif name in ("CLOSURE",):
        comment = f"proto[{ins['Bx']}]"
    return {
        **ins,
        "comment": comment,
    }


def focused_report(chunk, keywords=None, context=8):
    keywords = keywords or []
    rows = []
    for path, proto in flatten_protos(chunk["proto"]):
        constants = proto["constants"]
        constants_text = [constant_text(item["value"]) for item in constants]
        hit_constants = [
            {"index": i, "value": value}
            for i, value in enumerate(constants_text)
            if any(keyword in value for keyword in keywords)
        ]
        hit_pcs = []
        code = [annotate_instruction(ins, constants) for ins in proto["code"]]
        for pc, ins in enumerate(code, start=1):
            text = f"{ins['name']} {ins['comment']}"
            if any(keyword in text for keyword in keywords):
                hit_pcs.append(pc)
        if hit_constants or hit_pcs:
            windows = []
            seen = set()
            for pc in hit_pcs:
                start = max(1, pc - context)
                end = min(len(code), pc + context)
                key = (start, end)
                if key in seen:
                    continue
                seen.add(key)
                windows.append({
                    "start_pc": start,
                    "end_pc": end,
                    "instructions": [
                        {
                            "pc": i,
                            "name": code[i - 1]["name"],
                            "A": code[i - 1]["A"],
                            "B": code[i - 1]["B"],
                            "C": code[i - 1]["C"],
                            "k": code[i - 1]["k"],
                            "Bx": code[i - 1]["Bx"],
                            "comment": code[i - 1]["comment"],
                        }
                        for i in range(start, end + 1)
                    ],
                })
            rows.append({
                "path": path,
                "source": proto["source"],
                "linedefined": proto["linedefined"],
                "lastlinedefined": proto["lastlinedefined"],
                "numparams": proto["numparams"],
                "maxstacksize": proto["maxstacksize"],
                "code_count": len(proto["code"]),
                "constant_count": len(constants),
                "proto_count": len(proto["protos"]),
                "hit_constants": hit_constants,
                "windows": windows,
            })
    return rows


def main():
    parser = argparse.ArgumentParser(description="Inspect Lua 5.4 bytecode emitted by syntax_w3x.lua_blocks.")
    parser.add_argument("luac", help="Path to .luac chunk")
    parser.add_argument("--json", dest="json_path", help="Write full parsed chunk JSON")
    parser.add_argument("--report", help="Write focused keyword report JSON")
    parser.add_argument("--keyword", action="append", default=[], help="Keyword for focused report")
    parser.add_argument("--context", type=int, default=8)
    args = parser.parse_args()

    chunk = parse_chunk(Path(args.luac).read_bytes())
    if args.json_path:
        Path(args.json_path).write_text(json.dumps(chunk, ensure_ascii=False, indent=2), encoding="utf-8")
    report = focused_report(chunk, args.keyword, args.context) if args.keyword else []
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "version": chunk["version"],
        "trailing_bytes": chunk["trailing_bytes"],
        "proto_hits": len(report),
        "report": args.report,
        "json": args.json_path,
    }, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
