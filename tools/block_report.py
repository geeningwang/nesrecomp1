#!/usr/bin/env python3
"""Describe every ROM data block of a game: what it is, who reads it, and how big it really is.

    python tools/block_report.py --game "Mappy" [--profile index_profile.txt] [--out report.md]

A block is a data label of the disassembly (tbl_*, off_*, ...). For each block the report gives the label's own
comment, every instruction that reads it (with its routine and the routine's comment), what the value-set analysis
(tools/index_range.py) says about the index at that site, what the movies observed (NRT_INDEX_PROFILE output of
nrt_test), where the index comes from in the source, and the size the evidence supports.
"""
import argparse
import bisect
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import analyze          # noqa: E402
import gen_insn         # noqa: E402
import index_range      # noqa: E402
import split_rules as sr  # noqa: E402
from opcodes import OPCODES  # noqa: E402

TEXT = re.compile(r"00:[0-9A-F]{4}: (?:[0-9A-F]{2} ?)+\s+(.*)")
PREFIX = re.compile(r"^[A-Z-] [A-Z-] [A-Z0-9-] [A-Z-] [A-Z-] [A-Z-] 0x[0-9A-F]{6} 00:[0-9A-F]{4}: ?")


def size_all_in(offsets, cptrs, width):
    """True when every byte of the range belongs to a code-pointer word."""
    offsets = list(offsets)
    return bool(offsets) and all(any(i in range(c, c + width) for c in cptrs if abs(c - i) < width) for i in offsets)


def load_profile(path):
    prof = {}
    if path and os.path.exists(path):
        for l in open(path):
            f = l.split()
            if len(f) == 7:
                prof[int(f[0], 16)] = dict(op=int(f[1], 16), count=int(f[2]), imin=int(f[3]), imax=int(f[4]),
                                           emin=int(f[5], 16), emax=int(f[6], 16))
    return prof


class Source:
    def __init__(self, game_dir, dbg):
        self.dbg, self.cache = dbg, {}
        self.dir = game_dir

    def lines(self, fid):
        if fid not in self.cache:
            name = self.dbg.files[fid]
            name = name[len("copy_"):] if name.startswith("copy_") else name
            path = os.path.join(self.dir, name)
            self.cache[fid] = open(path, encoding="utf-8", errors="replace").read().split("\n") if os.path.exists(path) else []
        return self.cache[fid]

    def at(self, lid):
        if lid is None or lid not in self.dbg.line_info:
            return None
        fid, no = self.dbg.line_info[lid]
        ls = self.lines(fid)
        return (fid, no, ls[no - 1] if 0 < no <= len(ls) else "")

    @staticmethod
    def comment(text):
        return text.split(";", 1)[1].strip() if ";" in text else ""

    @staticmethod
    def insn(text):
        m = TEXT.search(text)
        return m.group(1).strip() if m else text.strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", required=True)
    ap.add_argument("--profile")
    ap.add_argument("--read-set", help="read set of the movies (readset_union.bin): then the report also says which blocks the split build keeps")
    ap.add_argument("--out")
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "out"))
    ap.add_argument("--disasm", default=os.path.join(ROOT, "deps", "disassembly"))
    args = ap.parse_args()
    slug = re.sub(r"[^a-z0-9]+", "_", args.game.lower()).strip("_")
    game = analyze.Game(os.path.join(args.out_dir, slug), args.disasm, args.game)
    rom = open(os.path.join(args.out_dir, slug, "game.nes"), "rb").read()
    mapper = (rom[6] >> 4) | (rom[7] & 0xF0)
    lay = sr.Layout(game, mapper)
    d = game.dbg
    src = Source(os.path.join(args.disasm, args.game), d)
    starts, _, _, _ = gen_insn.code_map(game, set(), [], True)
    starts |= gen_insn.assembler_instructions(game)
    sites = sr.read_sites(lay, starts)
    sets = index_range.index_sets(lay, starts)
    prof = load_profile(args.profile)
    import json
    bj = os.path.join(ROOT, "games", slug, "blocks.json")
    reviewed = {k: v for k, v in json.load(open(bj)).items() if k not in ("_about", "_families", "_font")} if os.path.exists(bj) else {}
    # classification as the split build decides it (tools/split_rules.py), and the names/meanings of families and hand entries
    overrides = {k: v["size"] for k, v in reviewed.items() if "size" in v}
    ranges = sr.rule2(lay, sites, "extent", sets, overrides, [])
    folds, folded = sr.fold_constants(lay, ranges, bytearray(b"\x01" * lay.n), 4, set(overrides), sets)
    cptrs = sr.code_pointers(lay, starts)
    fam = sr.family_tags(lay, gen_insn.load_families(slug), gen_insn.load_font(slug))
    tags = {**fam, **gen_insn.load_block_tags(slug)}
    kept_all = None
    if args.read_set:
        obs = bytearray(open(args.read_set, "rb").read())
        _, kept_all, _, _, _, _ = sr.apply(game, mapper, set(starts), obs, {1, 2, 3, 4}, "extent", overrides, 4, gen_insn.chain_label_names(lay, slug))
    span_line = {}
    for lid, spans in d.lines.items():
        for sid in spans:
            span_line.setdefault(sid, lid)
    off_span = {off: sid for sid, (off, size, typed) in lay.spans.items()}

    def line_of(off):
        return src.at(span_line.get(off_span.get(off)))

    # blocks: data labels, plus table labels that sit on code
    block_offs = sorted(o for o, (nm, refs, code) in lay.labels.items()
                        if lay.kind[o] in (sr.DATA, sr.BLOB) or nm.startswith("tbl_"))
    all_offs = lay.label_offs

    def block_end(o):
        k = bisect.bisect_right(all_offs, o)
        e = all_offs[k] if k < len(all_offs) else lay.n
        return e

    readers = {o: [] for o in block_offs}
    for off, mn, mode, size, op in sites:
        if mn in sr.STORES or op < 0x8000 or mode not in ("absolute", "absolute_x", "absolute_y", "jmp_indirect"):
            continue
        if mode == "absolute" and mn in ("JMP", "JSR"):
            continue
        for p in lay.resolve(op, off):
            k = bisect.bisect_right(block_offs, p) - 1
            if k >= 0 and p < block_end(block_offs[k]) + (256 if lay.kind[block_offs[k]] == sr.INSTR else 0):
                readers[block_offs[k]].append((off, mn, mode, op, p))

    def routine_of(off):
        k = bisect.bisect_right(all_offs, off) - 1
        while k >= 0:
            nm = lay.labels[all_offs[k]][0]
            if nm.startswith(("sub_", "loc_")):
                return all_offs[k], nm
            k -= 1
        return None, "?"

    def index_source(off, mode):
        regs = ("LDX", "TAX", "DEX", "INX", "TSX") if mode == "absolute_x" else ("LDY", "TAY", "DEY", "INY")
        cur = line_of(off)
        if not cur:
            return ""
        fid, no, _ = cur
        ls = src.lines(fid)
        for i in range(no - 2, max(no - 16, 0), -1):
            t = src.insn(ls[i])
            if t.split(" ")[0] in regs:
                return "%s (line %d)" % (t, i + 1)
        return ""

    out = ["# Data blocks of %s\n" % args.game,
           "Generated by tools/block_report.py. Sizes: `label` = bytes up to the next label; `analysis` = index values the "
           "value-set analysis allows; `observed` = what the replayed movies reached.\n"]
    summary = {"blocks": 0, "with_readers": 0, "bounded_static": 0, "observed_only": 0, "unbounded": 0}
    for o in block_offs:
        nm, refs, code = lay.labels[o]
        rd = readers[o]
        end = block_end(o)
        lsize = end - o
        cpu = game.off_to_cpu(o)
        out.append("### %s\n" % nm)
        dl = src.at(d.label_def.get(nm))
        out.append("- PRG `$%05X`, CPU `$%04X`; label size %d bytes%s" % (o, cpu if cpu is not None else 0, lsize,
                                                                         " (in code)" if lay.kind[o] == sr.INSTR else ""))
        if size_all_in(range(o, end), cptrs, 2):
            cls = "code pointer table: the words are addresses of translated code; they are in the code file (`nrt_%s_code_ptrs`), not in the data file" % slug
        elif o in folded:
            cls = "constant: every reader reads one fixed address, so the value is in the generated code of the reading instruction, not in the data file"
        elif any(lay.kind[i] == sr.INSTR for i in range(o, end)):
            cls = "data that overlaps code: kept in a `codebyte_` array"
        elif kept_all is not None and not any(kept_all[i] for i in range(o, end)):
            cls = "not kept: no movie read it and nothing in the code reaches it, so the split build drops it"
        elif lay.kind[o] == sr.BLOB:
            cls = "blob: kept whole"
        else:
            cls = "data: kept in the data file"
        out.append("- class: " + cls)
        tg = tags.get(nm)
        if tg and (tg[0] or tg[1]):
            out.append("- name and meaning: `%s`%s" % ("_".join(x for x in (nm, tg[0]) if x), " - " + tg[1] if tg[1] else ""))
        if dl:
            out.append("- defined at line %d: `%s`%s" % (dl[1], dl[2].strip()[:100], "" if not src.comment(dl[2]) else ""))
        prev = []
        if dl:
            ls = src.lines(dl[0])
            i = dl[1] - 2
            while i >= 0 and ls[i].strip().startswith(";"):
                prev.insert(0, ls[i].strip("; \t"))
                i -= 1
        if prev:
            out.append("- comment above: " + " / ".join(prev))
        static_hi, obs_hi, unb = -1, -1, False
        for off, mn, mode, op, p in sorted(set(rd)):
            ln = line_of(off)
            ro, rn = routine_of(off)
            rl = src.at(d.label_def.get(rn)) if ro is not None else None
            rc = src.comment(rl[2]) if rl else ""
            text = src.insn(ln[2]) if ln else "%s" % mn
            cpu_site = game.off_to_cpu(off)
            line = "- read by `%s` at CPU `$%04X` (line %s) in `%s`%s" % (text, cpu_site or 0, ln[1] if ln else "?", rn, " (%s)" % rc if rc else "")
            if mode in ("absolute_x", "absolute_y"):
                s = sets.get(off, index_range.FULL)
                n = bin(s).count("1")
                vals = list(index_range.bits(s))
                if n == 256:
                    unb = True
                    line += "\n  - analysis: any index 0-255; index from `%s`" % (index_source(off, mode) or "?")
                else:
                    line += "\n  - analysis: index in {%s} (%d values)" % (
                        ",".join(map(str, vals[:12])) + (",..." if len(vals) > 12 else ""), n)
                    static_hi = max(static_hi, p - o + max(vals) + 1)
                pr = prof.get(off)
                if pr:
                    line += "\n  - observed: index %d-%d over %d executions, addresses `$%04X-$%04X`" % (
                        pr["imin"], pr["imax"], pr["count"], pr["emin"], pr["emax"])
                    obs_hi = max(obs_hi, pr["emax"] - (cpu or 0) + 1)
            else:
                static_hi = max(static_hi, p - o + (2 if mode == "jmp_indirect" else 1))
            out.append(line)
        if not rd:
            out.append("- no direct reader: reached through a pointer (referenced from the lines below)")
        shown = 0
        for lid in refs:
            r = src.at(lid)
            if r and shown < 4 and not (rd and any(True for _ in rd)):
                out.append("  - referenced at line %d: `%s`" % (r[1], src.insn(r[2])[:90]))
                shown += 1
        if rd:
            summary["with_readers"] += 1
        if nm in reviewed:
            summary["reviewed"] = summary.get("reviewed", 0) + 1
            out.append("- meaning: " + reviewed[nm].get("meaning", ""))
            out.append("- evidence: " + reviewed[nm].get("evidence", ""))
            rsize = reviewed[nm].get("size", lsize)
            verdict = "hand-reviewed: %d bytes%s" % (rsize, "" if rsize == lsize else " (label extent is %d)" % lsize)
        elif obs_hi > lsize:
            summary["review"] = summary.get("review", 0) + 1
            verdict = "REVIEW: the movies read %d bytes but the label extent is %d; read the code and add the block to games/%s/blocks.json" % (obs_hi, lsize, slug)
        elif rd and not unb and static_hi > 0:
            summary["bounded_static"] += 1
            verdict = "static analysis bounds the block to %d bytes" % static_hi
        elif obs_hi > 0:
            summary["observed_only"] += 1
            verdict = "index comes from RAM; movies reached %d bytes (unverified beyond that)" % obs_hi
        else:
            summary["unbounded"] += 1
            verdict = "no evidence: keep label size %d" % lsize
        summary["blocks"] += 1
        out.append("- **size evidence: %s**\n" % verdict)
    out.insert(2, "Summary: %s\n" % summary)
    text = "\n".join(out)
    if args.out:
        open(args.out, "w", encoding="utf-8").write(text)
    else:
        print(text)
    print("%d blocks: %s" % (summary["blocks"], summary), file=sys.stderr)


if __name__ == "__main__":
    main()
