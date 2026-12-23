#!/usr/bin/env python3
"""Generate per-instruction exact-mode C code for one NROM game (or any mapper-0 .nes file).

    python tools/gen_insn.py --game "Mappy" [--out DIR] [--gen DIR] [--seeds FILE]
    python tools/gen_insn.py --rom file.nes --name slug [--gen DIR] [--seeds FILE]

Writes <gen>/<slug>/nrt_game_code.c   one function per instruction, a PRG-offset table and the nrt_code_module
                    nrt_game_data.c   the PRG/CHR images and cart descriptor, so a linked executable needs no ROM file
                    codegen_report.json

How it works. Every instruction the code map finds becomes a C function that executes exactly what the
interpreter's Cpu::step() executes for that opcode, with opcode, operands, addressing mode and cycle counts as
constants. The function bodies are not rewritten by hand: the operand fetch, the operation and the store of each
instruction are cut out of runtime/src/nrt_cpu.cpp (the interpreter) and pasted into the function, so the two
cannot drift apart; the C compiler folds the constants. The runtime dispatches by the PC it actually has, so the
code map only decides coverage: an address without a function runs in the interpreter. Correctness is checked
against FCEUX and the nestest log, not against the interpreter.

Code map = recursive descent from the vectors (and ld65 code labels, CDL runs, extra seed files when available).
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import analyze                    # noqa: E402
import split_rules                # noqa: E402
from opcodes import OPCODES       # noqa: E402

GENERATOR = "gen_insn.py 1"
CPU_SRC = os.path.join(ROOT, "runtime", "src", "nrt_cpu.cpp")


# ---------------------------------------------------------------- the interpreter as the source of semantics

def read_interpreter():
    return open(CPU_SRC, encoding="utf-8").read()


def parse_switch(text, start):
    """Cases of the switch whose opening brace is the first '{' at or after `start`.
    Returns {label: body text}; labels that fall through to the next share its body."""
    i = text.index("{", start)
    depth, pos = 0, i
    cases, labels, body_start = {}, [], None
    pending = []
    j = i
    token = re.compile(r"\bcase\s+(\w+)\s*:|\bdefault\s*:|[{}]")
    for m in token.finditer(text, i):
        t = m.group(0)
        if t == "{":
            depth += 1
        elif t == "}":
            depth -= 1
            if depth == 0:
                if pending:
                    body = text[body_start:m.start()]
                    for lab in pending:
                        cases[lab] = body
                return cases
        elif depth == 1:
            label = m.group(1) if m.group(1) else "default"
            if pending and text[body_start:m.start()].strip() == "":
                pending.append(label)           # grouped labels
            else:
                if pending:
                    body = text[body_start:m.start()]
                    for lab in pending:
                        cases[lab] = body
                pending = [label]
            body_start = m.end()
    raise ValueError("unterminated switch")


class Interpreter:
    def __init__(self):
        s = read_interpreter()
        self.src = s
        self.defs = s[s.index("#define UNK 0"):s.index("struct opcode")]
        self.branch_defs = "\n".join(l for l in s.splitlines() if l.startswith("#define BRANCH_"))
        self.macros = self._macros(s)
        table_text = s[s.index("opcode_items[256]"):]
        table_text = table_text[:table_text.index("\n};")]
        self.table = [(m[0], int(m[1]), m[2], int(m[3]), int(m[4])) for m in
                      re.findall(r"\{ (\w+), (\d+), (\w+), (\d+), (\d+) \}", table_text)]
        assert len(self.table) == 256, len(self.table)
        step = s[s.index("bool Cpu::step()"):]
        # operand fetch
        p0 = step.index("\tswitch (addressing_mode)\n\t{\n\tcase ADDR_NONE:")
        self.fetch = parse_switch(step, p0)
        # statements between the end of the fetch switch and the operation switch
        o0 = step.index("\tswitch (instruction)\n\t{\n\tcase ADC:")
        self.ops = parse_switch(step, o0)
        fetch_end = self._switch_end(step, p0)
        self.between = step[fetch_end:step.index("\t// Operation")]
        s0 = step.index("\tif (store)\n\t{\n\t\tswitch (addressing_mode)")
        self.store = parse_switch(step, step.index("switch (addressing_mode)", s0))
        # statements after the store block: bus fixups and the cycle count
        tail0 = step.index("\t// What is left on the data bus after the instruction")
        tail1 = step.index("\tpending_instruction_cycles = 0;", tail0) + len("\tpending_instruction_cycles = 0;")
        self.tail = step[tail0:tail1]
        # declarations of the flags computed from the instruction
        d0 = step.index("\tbool store_only =")
        d1 = step.index("\tunsigned char rmw_orig = 0;")
        flags = step[d0:d1]
        so = flags[:flags.index("const bool rmw")]
        rm = flags[flags.index("const bool rmw"):flags.index("const bool write_type")]
        self.store_only = set(re.findall(r"instruction == (\w+)", so))
        self.rmw = set(re.findall(r"instruction == (\w+)", rm))
        assert "!= ADDR_ACCUMULATOR" in rm and "!store_only" in rm

    @staticmethod
    def _macros(s):
        a = s.index("#define VAR_ZERO_PAGE(operand)")
        b = s.index("#define PAGE_CROSSED")
        b = s.index("\n", b)
        return s[a:b]

    @staticmethod
    def _switch_end(text, start):
        i = text.index("{", start)
        depth = 0
        for k in range(i, len(text)):
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
                if depth == 0:
                    return k + 1
        raise ValueError


def strip(text):
    """Comments and blank lines out: the pasted interpreter text is commented there, not in 5000 copies."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    lines = [l.rstrip() for l in text.splitlines()]
    return "\n".join(l for l in lines if l.strip()) + "\n"


def case_text(cases, label):
    body = cases.get(label)
    if body is None:
        return ""
    return "\tdo {\n" + strip(body) + "\t} while (0);\n"


# ---------------------------------------------------------------- code map

class PlainRom:
    """A ROM without assembler metadata. The code map can only resolve CPU addresses that are not banked: all of
    NROM/CNROM, the fixed $C000 bank of UxROM/MMC1, and the current 32 KB bank of AxROM (relative to the code
    that jumps there). Other targets stay unresolved and are found by the executed-PC feedback instead."""

    def __init__(self, path):
        data = open(path, "rb").read()
        assert data[:4] == b"NES\x1a", "not an iNES file"
        self.header = data[:16]
        n = data[4] * 16384
        self.prg = data[16:16 + n]
        self.chr = data[16 + n:16 + n + data[5] * 8192]
        self.mapper = (data[6] >> 4) | (data[7] & 0xF0)
        self.regions = []
        self.cdl = None

    def off_to_cpu(self, off):
        if self.mapper in (4, 5):
            return 0xE000 + off - (len(self.prg) - 8192) if off >= len(self.prg) - 8192 else 0x8000 + off % 8192
        if self.mapper in (1, 2, 91):
            return 0xC000 + off - (len(self.prg) - 16384) if off >= len(self.prg) - 16384 else 0x8000 + off % 16384
        if self.mapper == 7:
            return 0x8000 + off % 32768
        return 0x8000 + off if len(self.prg) == 32768 else 0xC000 + off

    def cpu_to_off(self, addr, near_off):
        if addr < 0x8000:
            return None
        if self.mapper in (4, 5):                      # only the last 8 KB ($E000) is always mapped
            return len(self.prg) - 8192 + addr - 0xE000 if addr >= 0xE000 else None
        if self.mapper in (1, 2, 91):                      # last 16 KB fixed at $C000
            return len(self.prg) - 16384 + addr - 0xC000 if addr >= 0xC000 else None
        if self.mapper == 7:                           # 32 KB banks: stay in the bank of the calling code
            return (near_off // 32768) * 32768 + addr - 0x8000
        return (addr - 0x8000) & (len(self.prg) - 1)

    def vector_seeds(self):
        seeds = set()
        banks = range(len(self.prg) // 32768) if self.mapper == 7 else [None]
        for bank in banks:
            end = len(self.prg) if bank is None else (bank + 1) * 32768
            for k in range(3):
                a = end - 6 + 2 * k
                v = self.prg[a] | (self.prg[a + 1] << 8)
                o = self.cpu_to_off(v, end - 1)
                if o is not None:
                    seeds.add(o)
        return seeds


def load_game(args):
    """(game object, seeds, name, header, chr)"""
    if args.rom:
        g = PlainRom(args.rom)
        return g, g.vector_seeds(), args.name or os.path.splitext(os.path.basename(args.rom))[0], g.header, g.chr
    slug = re.sub(r"[^a-z0-9]+", "_", args.game.lower()).strip("_")
    g = analyze.Game(os.path.join(args.out, slug), args.disasm, args.game)
    rom = open(os.path.join(args.out, slug, "game.nes"), "rb").read()
    seeds = set()
    for r in g.regions:
        if r["name"].startswith("VECTORS") and r["size"] >= 6:
            for k in range(3):
                v = g.prg[r["off"] + 2 * k] | (g.prg[r["off"] + 2 * k + 1] << 8)
                o = g.cpu_to_off(v, r["off"])
                if o is not None:
                    seeds.add(o)
    for name, addr, seg in g.dbg.labels():
        if name.startswith(("sub_", "loc_", "bra_", "vec_")) and seg:
            for r in g.regions:
                if r["name"].startswith(seg) and r["start"] <= addr < r["start"] + r["size"]:
                    seeds.add(r["off"] + addr - r["start"])
                    break
    n = len(g.prg)
    chr_size = rom[5] * 8192
    return g, seeds, slug, rom[:16], rom[16 + n:16 + n + chr_size]


def assembler_instructions(game):
    """PRG offsets of every instruction the assembler emitted (untyped spans that are exactly one legal instruction).
    .byte/.word data is typed and .incbin blobs are larger than an instruction or do not decode to their own size."""
    out = set()
    for off, size, typed in game.dbg.prg_spans(len(game.prg)):
        if typed or size > 3:
            continue
        name, mode, isize, cycles, extra = OPCODES[game.prg[off]]
        if name != "*KIL" and isize == size:
            out.add(off)
    return out


def data_regions(game, prg, kept, mask=None, named=(), lay=None, tags=None):
    """[(prg_offset, cpu_addr or None, c_name, bytes, comment)]: the kept bytes cut into runs at every assembler label (and at
    the ends of `named` index ranges), each run named after the label it starts in (NAME_plus_XX when it begins XX bytes
    after the label). Data labels (tbl_, off_, ofs_, ...) win over code labels (sub_, loc_, bra_). A run that contains
    instruction bytes is a code-byte array: its name starts with codebyte_ and its comment says which instructions the bytes
    belong to and which bits are kept. `mask` zeroes the bits no reader uses."""
    import bisect
    label_at = {}
    if hasattr(game, "dbg"):
        for name, addr, seg in game.dbg.labels():
            for r in game.regions:
                if seg and r["name"].startswith(seg) and r["start"] <= addr < r["start"] + r["size"]:
                    o = r["off"] + addr - r["start"]
                    code = name.startswith(("sub_", "loc_", "bra_", "vec_"))
                    if o not in label_at or (label_at[o][1] and not code):
                        label_at[o] = (name, code)
                    break
    ranges = {s: (e, nm) for s, e, nm in named}
    inside = {o for o in label_at if any(s < o < e for s, e, nm in named)}     # labels inside an index table do not cut it
    cuts = sorted((set(label_at) - inside) | {s for s, e, nm in named} | {e for s, e, nm in named})
    names = sorted((set(label_at) - inside) | set(ranges))

    def governing(i):
        k = bisect.bisect_right(names, i) - 1
        while k >= 0:
            o = names[k]
            if o in ranges and ranges[o][0] <= i:       # past the end of a named range: the label before takes over
                k -= 1
                continue
            return o, (ranges[o][1] if o in ranges else label_at[o][0])
        return None, None

    regions, used, i = [], set(), 0
    while i < len(prg):
        if not kept[i]:
            i += 1
            continue
        k = bisect.bisect_right(cuts, i)
        end = cuts[k] if k < len(cuts) else len(prg)
        j = i
        while j < len(prg) and kept[j] and j < end:
            j += 1
        o, nm = governing(i)
        tag, summary = (tags or {}).get(nm, ("", ""))
        if nm is not None:
            base = re.sub(r"[^A-Za-z0-9_]", "_", nm + ("_" + tag if tag else ""))
            name = base if i == o else "%s_plus_%02X" % (base, i - o)
        else:
            name = "prg_%05X" % i
        masked = bytes((prg[x] & (mask[x] if mask else 0xFF)) for x in range(i, j))
        comment = ""
        if lay is not None:
            code_idx = [x for x in range(i, j) if lay.kind[x] == split_rules.INSTR]
            if code_idx:
                name = "codebyte_" + name
                roles = []
                for x in code_idx[:3]:
                    st = lay.insn_start[x]
                    mn = OPCODES[prg[st]][0]
                    cpu = game.off_to_cpu(st)
                    roles.append("%s of %s at $%04X" % ("opcode" if x == st else "operand", mn, cpu if cpu is not None else st))
                masks = sorted({mask[x] for x in range(i, j)})
                comment = "%d code byte%s also read as data (%s%s); bits kept per byte, mask%s %s" % (
                    len(code_idx), "" if len(code_idx) == 1 else "s", "; ".join(roles), ", ..." if len(code_idx) > 3 else "",
                    "" if len(masks) == 1 else "s", ", ".join("0x%02X" % m for m in masks))
        if summary:
            comment = summary + ("; " + comment if comment else "")
        if name in used:
            name += "_at_%05X" % i
        used.add(name)
        regions.append((i, game.off_to_cpu(i), name, masked, comment))
        i = j
    return regions


def code_map(game, seeds, extra_pcs, use_cdl=True):
    starts, unresolved, computed = analyze.descend(game, seeds)
    sources = {"descent": len(starts)}
    if use_cdl and game.cdl:
        _, _, cdl_starts = analyze.cdl_runs_check(game)
        sources["cdl_only"] = len(cdl_starts - starts)
        starts |= cdl_starts
    if extra_pcs:
        extra = set()
        for pc in extra_pcs:
            if isinstance(pc, tuple):                 # ("p", physical PRG offset)
                extra.add(pc[1])
                continue
            o = game.cpu_to_off(pc, 0) if not game.regions else _cpu_to_off_any(game, pc)
            if o is not None:
                extra.add(o)
        more, _, _ = analyze.descend(game, extra)
        sources["executed_pcs_only"] = len(more - starts)
        starts |= more
    return starts, unresolved, computed, sources


def _cpu_to_off_any(game, addr):
    hits = [r for r in game.regions if r["start"] <= addr < r["start"] + r["size"]]
    return hits[0]["off"] + addr - hits[0]["start"] if len(hits) == 1 else None


# ---------------------------------------------------------------- C generation

def fnv_rom_hash(prg, chr_, mapper=0, with_prg=True):
    """The definition of nrt_rom_hash(): FNV-1a 64 over prg_size, chr_size and mapper (u32 LE), then PRG, then CHR.
    A split cart (nrt_prg_pack) leaves the PRG out: it does not hold the ROM, and the hash then does not depend on
    which bytes a build keeps."""
    h = 14695981039346656037
    for v in (len(prg), len(chr_), mapper):
        for b in range(4):
            h = ((h ^ ((v >> (8 * b)) & 0xFF)) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    for byte in (prg if with_prg else b"") + chr_:
        h = ((h ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h


def gen_function(it, prg, off, sym, banked=False):
    op = prg[off]
    name, size, mode, cycles, extra = it.table[op]
    span = size if name != "SKIL" else 1
    if off + span > len(prg):
        return None
    if banked and (off & 0x1FFF) + span > 0x2000:
        return None      # the operand bytes would come from another 8 KB window, which may hold different code
    last = prg[off + size - 1] if size > 1 else 0
    op8 = prg[off + 1] if size >= 2 else 0
    op16 = (prg[off + 1] | (prg[off + 2] << 8)) if size >= 3 else 0
    apu_cycles = 2 if name == "SKIL" else cycles
    out = []
    out.append("static int %s_i_%04X(nrt_cpu_regs *c)\n{\n" % (sym, off))
    out.append("\tconst int instruction = %s;\n\tconst int instruction_size = %d;\n\tconst int addressing_mode = %s;\n"
               % (name, size, mode))
    out.append("\tint instruction_cycles = %d;\n\tconst int k_base_cycles = %d;\n\tconst int page_crossed_extra_cycles = %d;\n"
               % (cycles, cycles, extra))
    out.append("\tconst unsigned char k_op8 = 0x%02X;\n\tconst unsigned short k_op16 = 0x%04X;\n" % (op8, op16))
    out.append("\tunsigned char fetched_bus = nrt_x_begin(c, 0x%02X, %d);\n" % (op, apu_cycles))
    out.append("\tdata_bus = instruction_size > 1 ? 0x%02X : fetched_bus;\n" % last)
    out.append("\tunsigned char temp = 0;\n\tunsigned short temp_rpc = 0;\n\tunsigned char op8 = 0;\n\tunsigned short op16 = 0;\n")
    store_only = name in it.store_only
    rmw = (not store_only) and name in it.rmw and mode != "ADDR_ACCUMULATOR"
    out.append("\tconst int store_only = %d;\n\tconst int rmw = %d;\n\tconst int write_type = %d;\n"
               % (store_only, rmw, store_only or rmw))
    out.append("\tunsigned char rmw_orig = 0;\n\tint store = 0;\n\tunsigned char temp_out = 0;\n")
    out.append("\tpending_instruction_cycles = (unsigned char)instruction_cycles;\n")
    out.append(case_text(it.fetch, mode))
    out.append(strip(it.between))
    out.append(case_text(it.ops, name))
    out.append("\tif (store) {\n" + case_text(it.store, mode) + "\t}\n" if mode in it.store else "")
    tail = strip(it.tail.replace("opcode_items[opcode].cycles", "k_base_cycles"))
    out.append(tail + "\treturn 1;\n}\n")
    text = "".join(out)
    text = text.replace("OPERAND8", "k_op8").replace("OPERAND16", "k_op16")
    text = text.replace("bool ", "int ").replace("= true", "= 1").replace("= false", "= 0")
    return text


SPECIAL_KEYS = ("_about", "_families", "_font")


def load_overrides(slug):
    """games/<slug>/blocks.json: {label: {"size": N, "meaning": "..."}} for blocks whose real size was decided by hand."""
    path = os.path.join(ROOT, "games", slug, "blocks.json")
    if not os.path.exists(path):
        return {}
    return {k: int(v["size"]) for k, v in json.load(open(path)).items() if k not in SPECIAL_KEYS and "size" in v}


def load_block_tags(slug):
    """{label: (tag, summary)} from games/<slug>/blocks.json: a word that goes into the array name and a one-line comment."""
    path = os.path.join(ROOT, "games", slug, "blocks.json")
    if not os.path.exists(path):
        return {}
    doc = json.load(open(path))
    return {k: (v.get("tag", ""), v.get("summary", "")) for k, v in doc.items() if k not in SPECIAL_KEYS}


def load_font(slug):
    """games/<slug>/blocks.json "_font": tile number -> character for the text in draw lists (read off the game's CHR)."""
    import block_decode
    path = os.path.join(ROOT, "games", slug, "blocks.json")
    return block_decode.make_font(json.load(open(path)).get("_font", {})) if os.path.exists(path) else {}


def chain_label_names(lay, slug):
    """Labels of the families marked "adjacent" in blocks.json: streams that run on from one label into the next."""
    fams = [f for f in load_families(slug) if f.get("adjacent")]
    return set(split_rules.family_tags(lay, fams, load_font(slug))) if fams else set()


def load_families(slug):
    """games/<slug>/blocks.json "_families": groups of pointer tables whose targets share a meaning."""
    path = os.path.join(ROOT, "games", slug, "blocks.json")
    return json.load(open(path)).get("_families", []) if os.path.exists(path) else []


def write_if_changed(path, text):
    """Keeps the file's timestamp when the content is the same, so that builds do not recompile unchanged code."""
    if os.path.exists(path) and open(path, newline="").read() == text:
        return
    open(path, "w", newline="\n").write(text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--game")
    src.add_argument("--rom")
    ap.add_argument("--name")
    ap.add_argument("--out", default=os.path.join(ROOT, "out"))
    ap.add_argument("--disasm", default=os.path.join(ROOT, "deps", "disassembly"))
    ap.add_argument("--gen", default=os.path.join(ROOT, "generated"))
    ap.add_argument("--seeds", help="text file of hex CPU addresses of instructions known to execute (coverage feedback)")
    ap.add_argument("--no-cdl", action="store_true", help="ignore the CDL file (descent only)")
    ap.add_argument("--all-code", action="store_true",
                    help="translate every instruction the assembler emitted, not only the code the descent/CDL/seeds reach "
                         "(implied by --read-set; also used for the full-image build that records read sets)")
    ap.add_argument("--rules", default="1,2,3,4",
                    help="split build: which keep rules apply (1 movie read set, 2 index ranges, 3 referenced data, "
                         "4 bit narrowing of code bytes read as data; tools/split_rules.py)")
    ap.add_argument("--index-mode", choices=("extent", "full"), default="extent",
                    help="rule 2: an indexed read keeps the label's extent narrowed by the index analysis (extent), or 256 bytes (full)")
    ap.add_argument("--inline-max", type=int, default=4,
                    help="split build: data blocks of at most this many bytes that only read sites name become constants in the code "
                         "of those sites instead of data (0 = off)")
    ap.add_argument("--read-set", action="append", default=[], metavar="FILE",
                    help="split build (doc/code_data_split.md): keep only the PRG bytes marked in these read-set files "
                         "(NRT_PRG_READSET output of nrt_test, merged) and translate every assembled instruction; "
                         "the generated data holds no ROM image")
    args = ap.parse_args()

    game, seeds, slug, header, chr_ = load_game(args)
    prg = game.prg
    header_bytes = header
    mapper = (header_bytes[6] >> 4) | (header_bytes[7] & 0xF0)
    battery = (header_bytes[6] >> 1) & 1
    if mapper not in (0, 1, 2, 3, 4, 5, 7, 91):
        sys.exit("mapper %d is not supported yet" % mapper)
    if len(prg) % 16384 or len(prg) > 524288 or len(chr_) % 8192:
        sys.exit("unsupported PRG/CHR size")
    if mapper == 0 and (len(prg) not in (16384, 32768) or len(chr_) != 8192):
        sys.exit("NROM needs 16/32 KB PRG and 8 KB CHR")
    banked = mapper in (1, 2, 4, 5, 7, 91)
    seeds_file = args.seeds
    if not seeds_file:
        default = os.path.join(ROOT, "games", slug, "executed_pcs.txt")
        seeds_file = default if os.path.exists(default) else None
    extra = []
    if seeds_file:
        for l in open(seeds_file):
            if not l.strip() or l.startswith("#"):
                continue
            tok = l.split()[0]
            extra.append(("p", int(tok[2:], 16)) if tok.startswith("p:") else int(tok, 16))
    starts, unresolved, computed, sources = code_map(game, seeds, extra, not args.no_cdl)

    split = bool(args.read_set)
    if split or args.all_code:
        if not hasattr(game, "dbg"):
            print("warning: no assembler debug info for this ROM; only code the descent and the seeds reach is translated")
        else:
            asm = assembler_instructions(game)
            sources["assembler_only"] = len(asm - starts)
            starts |= asm

    it = Interpreter()
    sym = "nrt_" + re.sub(r"[^a-z0-9]+", "_", slug.lower()).strip("_")
    funcs, skipped = {}, []
    for off in sorted(starts):
        text = gen_function(it, prg, off, sym, banked)
        if text is None:
            skipped.append(off)
        else:
            funcs[off] = text

    kept = None
    if split:
        kept = bytearray(len(prg))
        for path in args.read_set:
            data = open(path, "rb").read()
            if len(data) != len(prg):
                sys.exit("%s: read set has %d bytes, the PRG has %d" % (path, len(data), len(prg)))
            for i, b in enumerate(data):
                if b:
                    kept[i] = 1
        for off in skipped:                                   # code the interpreter will have to fetch
            for i in range(off, min(off + 3, len(prg))):
                kept[i] = 1
        rules = {int(x) for x in args.rules.split(",") if x}
        mask = bytearray(b"\xFF" * len(prg))
        named, lay, rule_stats, folds = [], None, {}, {}
        if hasattr(game, "dbg"):
            lay = split_rules.Layout(game, mapper)
        if rules - {1}:
            if not hasattr(game, "dbg"):
                sys.exit("--rules 2-4 need the assembler debug info (--game)")
            lay, kept, mask, named, rule_stats, folds = split_rules.apply(game, mapper, set(funcs), kept, rules, args.index_mode,
                                                                          load_overrides(slug), args.inline_max, chain_label_names(lay, slug))
        # Words that hold the address of translated code are code: the generated functions list them and the runtime writes
        # their bytes, so they are not data arrays.
        cptrs = []
        if lay is not None:
            for lo, (t, word, tname) in sorted(split_rules.code_pointers(lay, set(funcs)).items()):
                if kept[lo] or kept[lo + 1]:
                    cptrs.append((lo, word, t, tname))
                    kept[lo] = kept[lo + 1] = 0
    else:
        image = prg
        cptrs, folds = [], {}
    for site, table in folds.items():     # reads of folded constants: the site's function answers them without the PRG image
        fn = "%s_k_%04X" % (sym, site)
        cases = "".join("\tcase 0x%04X: data_bus = 0x%02X; return 0x%02X;   /* %s */\n" % (a, v, v, nm) for a, (v, nm) in sorted(table.items()))
        funcs[site] = ("static inline uint8_t %s(nrt_cpu_regs *c, uint16_t a)\n{\n\tswitch (a) {\n%s\tdefault: return nrt_x_read(c, a);\n\t}\n}\n\n" % (fn, cases)
                       + funcs[site].replace("mem_read(", fn + "(c, "))
    rom_hash = fnv_rom_hash(prg, chr_, mapper, with_prg=not split)
    vertical = header[6] & 1
    outdir = os.path.join(args.gen, slug)
    os.makedirs(outdir, exist_ok=True)

    code = ["/* Generated by %s from a %d-byte PRG, mapper %d (rom hash %016X). Do not edit. */\n" % (GENERATOR, len(prg), mapper, rom_hash),
            "#include <stdbool.h>\n#include \"nrt_exec.h\"\n" + ("#include \"nrt.h\"\n" if split else "") + "\n"
            "/* instruction ids and addressing modes, taken from the interpreter */\n", it.defs, "\n", it.branch_defs, "\n\n",
            "/* register names and bus helpers: see nrt_gen.h */\n#include \"nrt_gen.h\"\n\n",
            "/* the interpreter's operand and flag macros */\n", it.macros, "\n\n"]
    for off in sorted(funcs):
        code.append(funcs[off] + "\n")
    if len(funcs) > 65535:
        sys.exit("more than 65535 instruction functions: the slot table needs a wider index")
    order = sorted(funcs)
    code.append("static const nrt_insn_fn %s_fns[%d] = {\n" % (sym, max(len(order), 1)))
    code.extend("\t%s_i_%04X,\n" % (sym, off) for off in order)
    code.append("%s};\n\nstatic const uint16_t %s_slot[%d] = {\n" % ("\t0\n" if not order else "", sym, len(prg)))
    code.extend("\t[0x%04X] = %d,\n" % (off, i + 1) for i, off in enumerate(order))
    code.append("};\n\nconst nrt_code_module %s_module = { NRT_CODE_ABI, %d, 0x%016XULL, %s_slot, %s_fns, %d, \"%s\" };\n"
                % (sym, len(prg), rom_hash, sym, sym, len(funcs), GENERATOR))
    if split:
        code.append("\n/* Code pointers: ROM words that hold the address of translated code (jump tables, handler pointers). They are code,\n"
                    " * not data: their bytes are not stored as data arrays, the runtime writes the address when it builds the PRG image. */\n"
                    "const nrt_code_ptr %s_code_ptrs[%d] = {\n" % (sym, max(len(cptrs), 1)))
        for lo, word, t, tname in cptrs:
            gl = lay.label_before(lo)
            near = ("%s +0x%02X" % (lay.labels[gl][0], lo - gl)) if gl is not None else "PRG $%05X" % lo
            code.append("\t{ 0x%05X, 0x%04X, \"%s -> %s\", (const void *)%s_i_%04X },\n" % (lo, word, near, tname, sym, t))
        code.append("" if cptrs else "\t{ 0, 0, 0, 0 },\n")
        code.append("};\n")
    write_if_changed(os.path.join(outdir, "nrt_game_code.c"), "".join(code))

    def arr(name, data):
        rows = []
        for i in range(0, len(data), 16):
            rows.append("\t" + ", ".join("0x%02X" % b for b in data[i:i + 16]) + ",")
        return "static const uint8_t %s[%d] = {\n%s\n};\n" % (name, len(data), "\n".join(rows))
    if not split:
        data_c = ["/* Generated by %s: the game's PRG and CHR images. Local build artefact, never committed. */\n" % GENERATOR,
                  "#include \"nrt.h\"\n\n", arr(sym + "_prg", prg), "\n", arr(sym + "_chr", chr_) if chr_ else "", "\n",
                  "const nrt_cart %s_cart = { %s_prg, %d, %s, %d, %d, %d, %d };\n"
                  % (sym, sym, len(prg), (sym + "_chr") if chr_ else "0", len(chr_), vertical, mapper, battery)]
    else:
        regions = data_regions(game, prg, kept, mask, named, lay, {**split_rules.family_tags(lay, load_families(slug), load_font(slug)), **load_block_tags(slug)} if lay else load_block_tags(slug))
        packed = b"".join(r[3] for r in regions)
        body = []
        for off, cpu, name, data, comment in regions:
            body.append("/* PRG $%05X%s, %d byte%s%s */\n" % (off, "" if cpu is None else " (CPU $%04X)" % cpu, len(data),
                                                             "" if len(data) == 1 else "s", "; " + comment if comment else ""))
            body.append(arr(sym + "_" + ("" if name.startswith("codebyte_") else "d_") + name, data))
        table = "".join("\t{ 0x%05X, %d, %s_%s%s, \"%s\" },\n" % (r[0], len(r[3]), sym, "" if r[2].startswith("codebyte_") else "d_", r[2], r[2]) for r in regions)
        data_c = ["/* Generated by %s: the PRG bytes the game reads (split build, doc/code_data_split.md) and its CHR. */\n" % GENERATOR,
                  "/* Local build artefact, never committed. The code bytes are not here: the generated functions carry them. */\n",
                  "/* One array per run of kept bytes, named after the assembler label it lies in (NAME_plus_XX: XX bytes after the label). */\n",
                  "#include \"nrt.h\"\n\n"] + body + [
                  "\nstatic const nrt_prg_region %s_regions[%d] = {\n%s};\n" % (sym, max(len(regions), 1), table or "\t{ 0, 0, 0, 0 },\n"),
                  "static uint8_t %s_image[%d];\n" % (sym, len(prg)),
                  "extern const nrt_code_ptr %s_code_ptrs[%d];\n" % (sym, max(len(cptrs), 1)),
                  "static const nrt_prg_pack %s_pack = { %s_image, %d, %d, %s_regions, %d, %s_code_ptrs };\n" % (sym, sym, len(prg), len(regions), sym, len(cptrs), sym), "\n",
                  arr(sym + "_chr", chr_) if chr_ else "", "\n",
                  "const nrt_cart %s_cart = { %s_image, %d, %s, %d, %d, %d, %d, &%s_pack };\n"
                  % (sym, sym, len(prg), (sym + "_chr") if chr_ else "0", len(chr_), vertical, mapper, battery, sym)]
    write_if_changed(os.path.join(outdir, "nrt_game_data.c"), "".join(data_c))

    by_name = {}
    for off in funcs:
        n = it.table[prg[off]][0]
        by_name[n] = by_name.get(n, 0) + 1
    report = {"game": slug, "symbol": sym, "mapper": mapper, "generator": GENERATOR, "prg_size": len(prg), "rom_hash": "%016X" % rom_hash,
              "functions": len(funcs), "skipped_end_of_prg": len(skipped), "code_map_sources": sources,
              "unresolved_targets": len(unresolved),
              "split": None if not split else {
                  "kept_bytes": len(packed), "constants": sum(len(t) for t in folds.values()), "code_pointer_bytes": 2 * len(cptrs), "code_pointers": len(cptrs), "regions": len(regions), "prg_bytes": len(prg),
                  "kept_percent": round(100.0 * len(packed) / len(prg), 2), "skipped_instruction_starts": len(skipped),
                  "rules": sorted(rules), "rule_bytes": rule_stats},
              "computed_sites": {"jmp_indirect": sum(1 for x in computed if x[1] == "jmp_indirect"),
                                 "rts_trick": sum(1 for x in computed if x[1] == "rts_trick")},
              "by_mnemonic": dict(sorted(by_name.items()))}
    json.dump(report, open(os.path.join(outdir, "codegen_report.json"), "w"), indent=2)
    print("%s: %d instruction functions (%s), %d skipped -> %s" % (slug, len(funcs), sources, len(skipped), outdir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
