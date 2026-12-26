"""Generate one fact sheet per routine: the input of the lifting agent.

A fact sheet has the annotated source of the routine, its operands mapped to the named fields of the game's RAM header
(games/<game>/include), callers and callees, the data tables it reads, and (when the recording exists) the observed
inputs and outputs, the untested paths and examples of its hardware access log.

usage: python3 -m nesrecomp.lift.facts [label ...]     (default: every routine in config.LABELS)
reads  <WORK>/vectors/vectors.json, vectors.bin and coverage.json when they exist
writes <WORK>/facts/<label>.md
"""
import json
import os
import re
import struct
import sys

from nesrecomp import config
from nesrecomp.config import NOTES, POINTER_ROM, SIZES, SUBFIELDS
from nesrecomp.machine.asm_model import Asm, BR

HEADER = config.include_file(config.RAM_HEADER)
GUIDE = os.path.basename(config.GUIDE)

def parse_header():
    """offset -> g.<field expression>, from the GameState union in the RAM header."""
    text = open(HEADER).read()
    body = text.split("typedef union {")[1].split("} GameState;")[0]
    off, names = 0, {}
    for line in body.split("\n"):
        line = line.split("/*")[0].strip()
        m = re.match(r"^(uint8_t|Obj|Mover|PlayerData)\s+(.+);$", line)
        if not m:
            continue
        typ, rest = m.groups()
        for item in rest.split(","):
            item = item.strip()
            mm = re.match(r"^(\w+)(?:\[(.+)\])?$", item)
            if not mm:
                continue
            name, cnt = mm.group(1), mm.group(2)
            if name == "raw":
                continue
            n = eval(cnt, {}, {}) if cnt else None
            size = SIZES[typ]
            count = n if n else 1
            for i in range(count):
                for k in range(size):
                    a = off + i * size + k
                    idx = "[%d]" % i if n else ""
                    if typ == "uint8_t":
                        names[a] = "g.%s%s" % (name, idx)
                    else:
                        names[a] = "g.%s%s.%s" % (name, idx, SUBFIELDS[typ][k])
            off += size * count
    return names


FIELD = parse_header()


def load_ram_addr_by_name(asm):
    d = {}
    for a, n in asm.ram_names.items():
        d[n] = a
    return d


READ = {"LDA", "LDX", "LDY", "CMP", "CPX", "CPY", "AND", "ORA", "EOR", "ADC", "SBC", "BIT"}
WRITE = {"STA", "STX", "STY"}
RMW = {"INC", "DEC", "ASL", "LSR", "ROL", "ROR"}
PREFIX = re.compile(r"^[-C] [-D0-9] [-0-9] [-J] [-0-9] [-A-Z0-9] 0x\w+ 00:")


def resolve(arg, ramaddr):
    """Return (kind, base_addr or None, text) for an operand."""
    a = arg.split(";")[0].strip()
    if not a or a.startswith("#") or a in ("A",):
        return None
    ptr = re.match(r"^\((.+?)(?:,X)?\)(?:,Y)?$", a)
    if ptr:
        inner = ptr.group(1)
        base = _addr(inner.split(",")[0], ramaddr)
        return ("pointer", base, a)
    idx = None
    m = re.match(r"^(.+?),([XY])$", a)
    if m:
        a, idx = m.group(1).strip(), m.group(2)
    base = _addr(a, ramaddr)
    kind = "indexed-%s" % idx if idx else "direct"
    return (kind, base, arg.strip())


def _addr(expr, ramaddr):
    m = re.match(r"^(\w+)(?:\s*\+\s*\$([0-9A-Fa-f]+))?$", expr.strip())
    if not m:
        return None
    n, add = m.groups()
    if re.match(r"^\$[0-9A-Fa-f]+$", n):
        base = int(n[1:], 16)
    elif n in ramaddr:
        base = ramaddr[n]
    else:
        return None
    return base + (int(add, 16) if add else 0)


IO_NAMES = {0x2000: "PPU_CTRL", 0x2001: "PPU_MASK", 0x2002: "PPU_STATUS", 0x2003: "OAM_ADDR", 0x2004: "OAM_DATA",
            0x2005: "PPU_SCROLL", 0x2006: "PPU_ADDR", 0x2007: "PPU_DATA", 0x4014: "OAM_DMA", 0x4015: "APU_STATUS",
            0x4016: "JOY1", 0x4017: "JOY2"}


def io_examples(vec, label, limit=2, max_events=40):
    """Event lists of a few real calls of `label` from vectors.bin (see vectors/record.py)."""
    path = os.path.join(config.VECTORS, "vectors.bin")
    if not os.path.exists(path):
        return []
    fid = next((f["id"] for f in vec["functions"] if f["label"] == label), None)
    data = open(path, "rb").read()
    n = struct.unpack_from("<I", data, 4)[0]
    off, found = 8, []
    for _ in range(n):
        rec_fid = data[off]
        off += 16 + 2048 * 2      # fixed part of a record, see REC in vectors/fuzz.py
        _exit_pc, cnt = struct.unpack_from("<II", data, off)
        off += 8
        evs = [struct.unpack_from("<BBHI", data, off + 8 * k) for k in range(cnt)]
        off += 8 * cnt
        if rec_fid == fid and evs:
            found.append(evs)
    found.sort(key=len)
    if not found:
        return []
    picks = [found[0]] + ([found[len(found) // 2]] if len(found) > 2 else []) + ([found[-1]] if len(found) > 1 else [])
    out, seen = [], set()
    for evs in picks[:limit + 1]:
        if id(evs) in seen:
            continue
        seen.add(id(evs))
        names = []
        for k, v, a, aux in evs[:max_events]:
            names.append("%s %s%s" % ("W" if k else "R", IO_NAMES.get(a, "$%04X" % a),
                                      " <- $%02X" % v if k else " -> $%02X" % v))
        out.append((len(evs), names))
    return out


def sheet(asm, label, vec):
    addr = asm.addr(label)
    ramaddr = load_ram_addr_by_name(asm)
    main_body, exits = asm.body(addr)
    body, handlers = asm.closure(addr)
    lines = sorted(asm.ins[a]["line"] for a in body)
    out = ["# Fact sheet: `%s` (`$%04X`)" % (label, addr), ""]
    out.append("Source: `source/disassembly/%s`, instructions on lines %d-%d (%d instructions)."
               % (config.ASM_FILE, lines[0], lines[-1], len(body)))
    if handlers:
        out.append("")
        out.append("**Scope.** This routine dispatches through jump tables (`JMP (ram_indirect_jmp)`). The handler routines "
                   "below are part of the same behaviour and **must be lifted inside this function** (a `switch` that does "
                   "what each handler does). Their source is included in the listing. Handlers: " +
                   ", ".join("`%s` (`$%04X`)" % (asm.name(h), h) for h in sorted(handlers)) + ".")
    out.append("")
    if label in NOTES:
        out += ["## What it is (from `%s`)" % GUIDE, "", NOTES[label], ""]
    if addr == asm.nmi_entry:
        out += ["**Kind: the NMI handler.** Write it as `void nmi_handler(void)` (STYLE.md section 7c). It ends with RTI in "
                "the original; registers and flags are preserved, so there is nothing to return.", ""]
    elif addr in asm.tail_units:
        exits_all = set()
        for x in {addr} | handlers:
            exits_all |= asm.body(x)[1]
        names = sorted({asm.name(e) for e in exits_all - handlers - {addr}})
        ind_sites = [a for a in body if asm.ins[a]["op"] == "JMP" and asm.ins[a]["arg"].startswith("(")]
        tables = set()
        for a in ind_sites:
            for b in sorted((x for x in body if x < a and a - x <= 24), reverse=True):
                m = re.match(r"^(tbl_\w+)", asm.ins[b]["arg"])
                if m and m.group(1) in asm.words:
                    tables.add(m.group(1))
                    break
        table_txt = "; ".join("`%s`: %s" % (t, ", ".join("`UNIT_%s`" % w for w in asm.words[t])) for t in sorted(tables))
        out += ["**Kind: tail unit** (STYLE.md section 7c). It never returns with RTS: it ends by jumping to another unit and "
                "your function returns that unit's address (`UNIT_<label>` constants from `pacman_units.h`). Static exits "
                "found by the analysis: " + (", ".join("`%s`" % n for n in names) or "none") + "." +
                ((" It also ends with a computed jump `JMP (ram_indirect_jmp)` at " +
                  ", ".join("`$%04X`" % a for a in sorted(ind_sites)) + ". The table(s) and the constants of their entries, in "
                  "order (the index is the byte offset, so entry 0 is at offset 0, entry 1 at offset 2, ...): " + table_txt + ".")
                 if ind_sites else ""), ""]
    if asm.spins & body:
        out += ["**Waits for the NMI** at " + ", ".join("`$%04X`" % a for a in sorted(asm.spins & body)) +
                ": write `g.nmi_wait = 1; wait_for_nmi();` instead of the spin loop (STYLE.md section 7c). The lifted "
                "`%s` runs inside `wait_for_nmi()`." % config.NMI_LABEL, ""]
    # callers / callees
    callers, callees, tails = [], [], []
    for a, d in sorted(asm.ins.items()):
        if d["op"] in ("JSR", "JMP") and asm.tgt(a) == addr:
            owner = max((e for e in asm.all_entries if e <= a and a in asm.body(e)[0]), default=None, key=lambda e: e)
            callers.append("%s from `%s` (`$%04X`)" % (d["op"], asm.name(owner) if owner else "?", a))
    for a in sorted(body):
        d = asm.ins[a]
        if d["op"] == "JSR":
            callees.append("`%s`" % asm.name(asm.tgt(a)))
        if d["op"] == "JMP" and not d["arg"].startswith("(") and asm.tgt(a) in asm.all_entries:
            tails.append("`%s` (tail jump at `$%04X`)" % (asm.name(asm.tgt(a)), a))
    out += ["## Calls", "", "Callers: " + ("; ".join(callers) or "none found"),
            "", "Calls (JSR): " + (", ".join(sorted(set(callees))) or "none"),
            "", "Tail jumps out of this routine: " + (", ".join(tails) or "none"),
            "", "Falls through into another entry at the end: " +
            (", ".join("`%s`" % asm.name(e) for e in sorted(exits) if all(
                asm.tgt(a) != e for a in body if asm.ins[a]["op"] in ("JSR", "JMP"))) or "no"), ""]
    ind = [a for a in main_body if asm.ins[a]["op"] == "JMP" and asm.ins[a]["arg"].startswith("(")]
    if ind:
        out += ["Contains computed jumps `JMP (ram_indirect_jmp)` at: " + ", ".join("`$%04X`" % a for a in ind) +
                ". Their targets are the handlers listed in the Scope note above.", ""]

    # RAM access
    acc = {}
    for a in sorted(body):
        d = asm.ins[a]
        r = resolve(d["arg"], ramaddr) if d["op"] not in BR | {"JSR", "JMP"} else None
        if not r:
            continue
        kind, base, text = r
        mode = "r" if d["op"] in READ else "w" if d["op"] in WRITE else "rw" if d["op"] in RMW else "?"
        key = (kind, base, text)
        acc.setdefault(key, set()).add(mode)
    out += ["## RAM and table operands (static)", "",
            "| operand | kind | address | named field | access |", "|---|---|---|---|---|"]
    for (kind, base, text), modes in sorted(acc.items(), key=lambda kv: (kv[0][1] is None, kv[0][1] or 0, kv[0][2])):
        if base is None:
            out.append("| `%s` | %s | | (table or constant) | %s |" % (text, kind, "/".join(sorted(modes))))
        else:
            if base < 0x800:
                nf = FIELD.get(base, "(raw $%04X)" % base)
            elif 0x2000 <= base < 0x4020:
                nf = "hardware: %s" % IO_NAMES.get(0x2000 | (base & 7) if base < 0x4000 else base, "$%04X" % base)
            else:
                nf = "ROM $%04X" % base
            out.append("| `%s` | %s | `$%04X` | `%s` | %s |" % (text, kind, base, nf, "/".join(sorted(modes))))
    out.append("")
    out.append("`indexed-X/Y` rows give the first address only: the index decides which element is touched. `pointer` rows "
               "are 16-bit pointers stored in scratch RAM and dereferenced; find what they point to in the source.")
    out.append("")

    # tables
    tbls = sorted({re.match(r"^\(?(\w+)", asm.ins[a]["arg"]).group(1) for a in body
                   if re.match(r"^\(?(tbl_\w+|_off\w+)", asm.ins[a]["arg"])})
    handlers = []
    for a in ind:
        pass
    if tbls:
        out += ["## Data tables read by this routine (exact bytes)", ""]
        for t in tbls:
            if t not in asm.labels:
                continue
            start = None
            for n, l in enumerate(asm.lines):
                if l.startswith(t + ":"):
                    start = n
                    break
            if start is None:
                continue
            chunk = []
            for l in asm.lines[start:start + 80]:
                if chunk and re.match(r"^(sub|loc|tbl|ofs|_off|vec)\w*:", l):
                    break
                if PREFIX.match(l):
                    l = PREFIX.sub("", l)
                if l.strip():
                    chunk.append(l.rstrip())
            out += ["`%s`" % t, "```", *chunk[:60], "```", ""]

    # source
    if label in POINTER_ROM:
        prg = open(config.ROM, "rb").read()[16:16 + 0x4000]
        out += ["## ROM data reachable through RAM pointers (exact bytes)", "",
                "This routine reads bytes through pointers held in RAM, `(ram_xxxx),Y`. The pointers can point anywhere in the "
                "ranges below (sound parameter tables and the sound streams). Embed them as `static const` arrays with exactly "
                "these bytes (the test reads them at the addresses the real game used).", ""]
        for lo, hi in POINTER_ROM[label]:
            out += ["ROM `$%04X-$%04X`" % (lo, hi), "```"]
            for a0 in range(lo, hi + 1, 16):
                out.append("%04X: %s" % (a0, " ".join("%02X" % prg[x - 0xC000] for x in range(a0, min(a0 + 16, hi + 1)))))
            out += ["```", ""]

    # source
    out += ["## Source (annotated disassembly, CDL columns removed)", "", "```asm"]
    prev = None
    for n in range(lines[0] - 1, lines[-1]):
        l = asm.lines[n]
        in_body = (n + 1) in set(lines)
        is_label = re.match(r"^[A-Za-z_]\w*:", l)
        is_comment = l.startswith(";") and l.strip(";").strip()
        if not (in_body or is_label or is_comment):
            continue
        if in_body or is_comment:
            l = PREFIX.sub("", l)
        if is_label and prev == "gap":
            pass
        out.append(l.rstrip())
    out += ["```", ""]
    if handlers:
        out += ["Handlers' source is included above; they are not separate routines for this pilot.", ""]

    # dynamic facts
    cov = None
    covpath = os.path.join(config.VECTORS, "coverage.json")
    if os.path.exists(covpath):
        cov = json.load(open(covpath)).get(label)
    if vec and label in vec["summary"]:
        s = vec["summary"][label]
        out += ["## Observed behaviour (dynamic, from %d real calls while the game ran)" % s["observed_calls"], "",
                "- test vectors: %d real (distinct paths seen: %d)%s" % (
                    s["vectors"], s["distinct_paths"],
                    (" + %d generated by mutating real calls and running the original 6502 code" % cov["fuzz"]) if cov else ""),
                ]
        if cov:
            out.append("- instructions of this routine (including handlers) executed by real calls: %d of %d; by real + "
                       "generated vectors: %d of %d" % (cov["covered_real"], cov["size"], cov["covered_all"], cov["size"]))
            out.append("- never executed by any vector (mark `UNTESTED PATH`): %s" %
                       (", ".join("$" + u for u in cov["uncovered_all"]) or "none"))
            out.append("- executed only by generated vectors (real play never reached them): %s" %
                       (", ".join("$" + u for u in cov["only_fuzz"]) or "none"))
        out += [
                "- registers/flags READ before being written by the routine (inputs): %s" % (", ".join(s["input_regs"]) or "none"),
                "- registers/flags WRITTEN by the routine and READ by its caller afterwards (outputs): %s"
                % (", ".join(s["output_regs"]) or "none"),
                "- scratch RAM ($0000-$0015) bytes READ before written (inputs through memory): %s"
                % (", ".join(s["scratch_inputs"]) or "none"),
                "- scratch RAM bytes WRITTEN and then READ by the caller (outputs through memory): %s"
                % (", ".join(s["scratch_outputs"]) or "none"),
                "- calls that touched PPU/APU registers: %d" % s["calls_with_io"], ""]
        ex = io_examples(vec, label)
        if ex:
            out += ["### Hardware access (I/O event log)", "",
                    "Lifted code must reach the hardware only through `nes_io_read` / `nes_io_write` (see include/nes_io.h "
                    "and STYLE.md). The test compares the complete event sequence: order, register, value written, and for "
                    "OAM DMA the 256-byte page. Reads return the recorded value. Real examples (R = read -> value, "
                    "W = write <- value), shortest, middle, longest:", ""]
            for cnt, names in ex:
                out += ["- %d events: %s%s" % (cnt, ", ".join(names), " ..." if cnt > len(names) else "")]
            out.append("")
        out += [
                "A scratch byte that is neither an input nor an output is a temporary: use a local variable. "
                "Inputs and outputs listed here are the routine's real parameters and results.", ""]
    return "\n".join(out)


def write_sheets(labels, asm=None):
    """Write the fact sheets of `labels` to <WORK>/facts, using the recording and coverage when they exist."""
    vpath = os.path.join(config.VECTORS, "vectors.json")
    vec = json.load(open(vpath)) if os.path.exists(vpath) else None
    asm = asm or Asm()
    outdir = config.FACTS
    os.makedirs(outdir, exist_ok=True)
    for label in labels:
        text = sheet(asm, label, vec)
        path = os.path.join(outdir, label + ".md")
        open(path, "w").write(text)
        print("wrote", path, len(text.split("\n")), "lines")


def main():
    write_sheets(sys.argv[1:] or config.LABELS)


if __name__ == "__main__":
    main()
