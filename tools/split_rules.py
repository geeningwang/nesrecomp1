"""Static rules that decide which ROM bytes a split build keeps besides the bytes the movies read
(doc/code_data_split.md, "Rules"). All of them use the assembler's debug info (ld65 game.dbg).

    1  the bytes the movies read (the read set), done by the caller
    2  indexed reads: LDA tbl,X / tbl,Y keep the whole index range (256 bytes from the base, up to the end of the bank:
       the index is 8 bits, and tables may run into code, as Mappy's tbl_C000 does); direct and JMP (ind) reads keep
       their bytes
    3  pointer reads: every data label that any source line references (#<tbl, .word tbl, ...), transitively through
       kept data, plus data that follows a code label (inline data)
    4  code bytes that are read as data keep only the bits their readers use (bit-liveness after the read)
"""
import bisect

from opcodes import OPCODES

STORES = {"STA", "STX", "STY", "*SAX", "*SHA", "*SHX", "*SHY", "*SHS", "*XAA"}
INSTR, DATA, BLOB = 1, 2, 3
FC, FZ, FV, FN = 1, 2, 4, 8
FULL = (0xFF, 0xF)


class Layout:
    """Per-byte class (instruction / typed data / blob) and the labels of one game."""

    def __init__(self, game, mapper):
        self.game, self.mapper = game, mapper
        self.prg = game.prg
        n = self.n = len(game.prg)
        d = game.dbg
        self.kind = bytearray(n)
        self.insn_start = {}
        whole = {(r["off"], r["size"]) for r in game.regions}
        self.line_spans = d.lines
        self.spans = {}
        for sid, (seg, start, size) in d.spans.items():
            oo = d.segs[seg]["ooffs"]
            if oo is not None and size and oo + start + size <= n and (oo + start, size) not in whole:
                self.spans[sid] = (oo + start, size, d.span_typed[sid])
        for off, size, typed in self.spans.values():
            if typed:
                k = DATA
            elif size <= 3 and OPCODES[self.prg[off]][2] == size and OPCODES[self.prg[off]][0] != "*KIL":
                k = INSTR
            else:
                k = BLOB
            for i in range(off, off + size):
                self.kind[i] = k
                if k == INSTR:
                    self.insn_start[i] = off
        self.labels = {}                 # offset -> (name, refs)
        for name, addr, seg, refs in d.labels_ex():
            hits = [r for r in game.regions if r["start"] <= addr < r["start"] + r["size"]
                    and (seg is None or r["name"].startswith(seg))]
            if len(hits) != 1:
                continue
            off = hits[0]["off"] + addr - hits[0]["start"]
            code = self.kind[off] == INSTR
            old = self.labels.get(off)
            if old is None:
                self.labels[off] = (name, list(refs), code)
            else:
                better = old[0] if not old[0].startswith(("bra_", "loc_", "sub_", "vec_")) else name
                self.labels[off] = (better, old[1] + list(refs), code)
        self.label_offs = sorted(self.labels)
        self.ref_labels = {}             # offset of an instruction -> data labels its source line names
        for o, (nm, refs, code) in self.labels.items():
            if self.kind[o] in (DATA, BLOB):
                for lid in refs:
                    for lo, sz in self.line_offsets(lid):
                        if self.kind[lo] == INSTR:
                            self.ref_labels.setdefault(lo, set()).add(o)

    def region_end(self, off):
        for r in self.game.regions:
            if r["off"] <= off < r["off"] + r["size"]:
                return r["off"] + r["size"]
        return self.n

    def resolve(self, addr, near):
        """Physical offsets a CPU address in ROM space can reach from code at offset `near`."""
        g = self.game
        o = g.cpu_to_off(addr, near)
        if o is not None:
            return [o]
        hits = [r["off"] + addr - r["start"] for r in g.regions if r["start"] <= addr < r["start"] + r["size"]]
        if hits:
            return hits
        if self.mapper in (0, 3):
            return [(addr - 0x8000) & 0x3FFF] if self.n == 16384 else [addr - 0x8000]
        return []

    def line_offsets(self, lid):
        return [self.spans[s][:2] for s in self.line_spans.get(lid, []) if s in self.spans]

    def extent_end(self, off):
        """End of the label block that contains `off`: the next label, or the end of the image."""
        k = bisect.bisect_right(self.label_offs, off)
        return self.label_offs[k] if k < len(self.label_offs) else self.n

    def label_before(self, off):
        k = bisect.bisect_right(self.label_offs, off) - 1
        return self.label_offs[k] if k >= 0 else None


def read_sites(lay, starts):
    """[(offset, mnemonic, mode, size, operand)] of translated instructions."""
    out = []
    for off in sorted(starts):
        mn, mode, size, cyc, extra = OPCODES[lay.prg[off]]
        if mn == "*KIL" or off + size > lay.n:
            continue
        op = (lay.prg[off + 1] | (lay.prg[off + 2] << 8)) if size == 3 else (lay.prg[off + 1] if size == 2 else 0)
        out.append((off, mn, mode, size, op))
    return out


# ------------------------------------------------------------------------------------------------- rule 2

def rule2(lay, sites, mode="extent", sets=None, overrides=None, flags=None):
    """Ranges [(start, end, site_offset, site_mnemonic, site_mode)] that reads can reach.

    mode "extent": a table is the assembler label's extent (label to the next label); an indexed read keeps the part of it
    that its index values can reach (the value-set analysis, or all of it when the index comes from memory).
    mode "full": every indexed read keeps 256 bytes from its base, to the end of the bank.
    overrides {label: size}: blocks whose real size was decided by hand (tools/block_report.py explains them); every
    read whose base lies in one keeps all of it. `flags` collects reads whose analysed index values run past the table."""
    out = []
    ov = {}
    for name, size in (overrides or {}).items():
        for o, (nm, refs, code) in lay.labels.items():
            if nm == name:
                ov[o] = o + size
    ov_starts = sorted(ov)
    for off, mn, mode_, size, op in sites:
        if mn in STORES or op < 0x8000:
            continue
        if mode_ in ("absolute_x", "absolute_y"):
            span = 256
        elif mode_ == "absolute" and mn not in ("JMP", "JSR"):
            span = 1
        elif mode_ == "jmp_indirect":
            span = 2
        else:
            continue
        for p in lay.resolve(op, off):
            k = bisect.bisect_right(ov_starts, p) - 1
            if k >= 0 and p < ov[ov_starts[k]]:
                out.append((ov_starts[k], ov[ov_starts[k]], off, mn, mode_))
                continue
            region_end = lay.region_end(p)
            if mode == "full" or span < 256:
                lim = min(p + span, region_end, lay.n)
                if lim > p:
                    out.append((p, lim, off, mn, mode_))
                continue
            # the table is the block of the label the instruction names (tbl - $02,Y starts before it)
            named = [o for o in lay.ref_labels.get(off, ()) if o <= p + 256 and lay.extent_end(o) > p]
            ext_end = min(max([lay.extent_end(p)] + [lay.extent_end(o) for o in named]), region_end)
            idx = sets.get(off, FULL_SET) if sets else FULL_SET
            if idx == FULL_SET:
                out.append((p, ext_end, off, mn, mode_))
                continue
            vals = [v for v in _bits(idx) if p + v < ext_end]
            if flags is not None and any(p + v >= ext_end for v in _bits(idx)):
                flags.append((off, p, ext_end, max(_bits(idx))))
            run = None
            for v in vals:
                if run and p + v == run[1]:
                    run[1] += 1
                else:
                    if run:
                        out.append((run[0], run[1], off, mn, mode_))
                    run = [p + v, p + v + 1]
            if run:
                out.append((run[0], run[1], off, mn, mode_))
    return out


FULL_SET = (1 << 256) - 1


def _bits(s):
    while s:
        low = s & -s
        yield low.bit_length() - 1
        s ^= low


# ------------------------------------------------------------------------------------------------- rule 3

def _covered_by_rule2(lay, off):
    """A reference from a direct or indexed read (LDA tbl,X) is handled by rule 2, which knows the index range."""
    mn, mode, size, cyc, extra = OPCODES[lay.prg[off]]
    return mode in ("absolute", "absolute_x", "absolute_y") and mn not in STORES and mn not in ("JMP", "JSR")


def rule3(lay, funcs=None, seeds=None, chain=()):
    """Bytes of data that source lines reference (directly or through other kept data) and inline data."""
    n = lay.n
    keep = bytearray(n)
    offs = lay.label_offs

    def extent(o):
        k = bisect.bisect_right(offs, o)
        end = offs[k] if k < len(offs) else n
        e = o
        while e < end and lay.kind[e] in (DATA, BLOB):
            e += 1
        return e

    ref_sites = {}                               # offset of a referencing line -> labels it references
    for o in offs:
        if lay.kind[o] not in (DATA, BLOB):
            continue
        for lid in lay.labels[o][1]:
            for lo, sz in lay.line_offsets(lid):
                ref_sites.setdefault(lo, set()).add(o)
    live, work = set(), []
    for lo, labs in ref_sites.items():
        if lay.kind[lo] == INSTR and not _covered_by_rule2(lay, lo):
            for o in labs:
                if o not in live:
                    live.add(o)
                    work.append(o)
    # A table that other rules keep (read with a variable index, so any entry may be used) makes every block its words name live,
    # although the table's own bytes stay as rule 2 decided.
    if seeds is not None:
        for o in offs:
            if lay.kind[o] in (DATA, BLOB) and o not in live and any(seeds[i] for i in range(o, extent(o))):
                for i in range(o, extent(o)):
                    for o2 in ref_sites.get(i, ()):
                        if o2 not in live:
                            live.add(o2)
                            work.append(o2)
    def drain():
        while work:
            o = work.pop()
            e = extent(o)
            for i in range(o, e):
                keep[i] = 1
            for i in range(o, e):
                for o2 in ref_sites.get(i, ()):
                    if o2 not in live:
                        live.add(o2)
                        work.append(o2)

    drain()
    # Streams that the disassembly cut into several labels run on from one label into the next: a live block of such a family
    # makes the block that follows it live too.
    changed = True
    while changed and chain:
        changed = False
        seeded = {o for o in chain if seeds is not None and any(seeds[i] for i in range(o, extent(o)))}
        for o in sorted(live | seeded):
            nxt = extent(o)
            if o in chain and nxt in chain and lay.kind[nxt] in (DATA, BLOB) and not keep[nxt]:
                live.add(nxt)
                work.append(nxt)
                changed = True
        drain()
    # Inline data: typed data right after a JSR (arguments the callee reads through the return address). Typed bytes that a
    # translated instruction covers are code written as .byte (the `.byte $2C` BIT trick that skips the next instruction), not data,
    # and typed data that nothing reaches (the disassembly marks some as garbage) is not kept.
    covered = bytearray(n)
    for off, (mn, mode, size, cyc, extra) in ((o, OPCODES[lay.prg[o]]) for o in (funcs or ())):
        for i in range(off, min(off + size, n)):
            covered[i] = 1
    for i in range(1, n):
        if lay.kind[i] in (DATA, BLOB) and not covered[i] and lay.kind[i - 1] == INSTR:
            st = lay.insn_start.get(i - 1)
            if st is not None and OPCODES[lay.prg[st]][0] == "JSR":
                j = i
                while j < n and lay.kind[j] in (DATA, BLOB) and (j == i or j not in lay.labels):
                    keep[j] = 1
                    j += 1
    return keep


# ------------------------------------------------------------------------------------------------- rule 4

def _branch_target(lay, off, op):
    cpu = lay.game.off_to_cpu(off)
    if cpu is None:
        return None
    return lay.game.cpu_to_off((cpu + 2 + (op - 256 if op >= 128 else op)) & 0xFFFF, off)


class Liveness:
    """Which bits of A (and which of N/Z/C/V) are demanded by the instructions that follow an instruction."""

    def __init__(self, lay):
        self.lay = lay

    def before(self, off, depth=0):
        lay = self.lay
        if off is None or off < 0 or off >= lay.n or depth > 12 or lay.kind[off] != INSTR:
            return FULL
        mn, mode, size, cyc, extra = OPCODES[lay.prg[off]]
        op = (lay.prg[off + 1] | (lay.prg[off + 2] << 8)) if size == 3 else (lay.prg[off + 1] if size == 2 else 0)
        nxt = off + size
        if mn in ("BCC", "BCS", "BEQ", "BNE", "BMI", "BPL", "BVC", "BVS"):
            flag = {"BCC": FC, "BCS": FC, "BEQ": FZ, "BNE": FZ, "BMI": FN, "BPL": FN, "BVC": FV, "BVS": FV}[mn]
            t = _branch_target(lay, off, op)
            a1, f1 = self.before(nxt, depth + 1)
            a2, f2 = self.before(t, depth + 1)
            return a1 | a2, f1 | f2 | flag
        if mn == "JMP" and mode == "jmp_absolute":
            t = lay.resolve(op, off)
            return self.before(t[0], depth + 1) if len(t) == 1 else FULL
        if mn in ("JSR", "JMP", "RTS", "RTI", "BRK"):
            return FULL
        a, f = self.before(nxt, depth + 1)
        both = FC | FZ | FV | FN
        if mn == "NOP" or mn in ("SEI", "CLI", "SED", "CLD"):
            return a, f
        if mn == "LDA":
            return 0, f & (FC | FV)
        if mn in ("LDX", "LDY"):
            return a, f & (FC | FV)
        if mn in ("STX", "STY"):
            return a, f
        if mn == "STA":
            return 0xFF, f
        if mn == "CLC" or mn == "SEC":
            return a, f & ~FC
        if mn == "CLV":
            return a, f & ~FV
        if mn in ("INX", "INY", "DEX", "DEY"):
            return a, f & (FC | FV)
        if mode == "accumulator" and mn in ("LSR", "ASL", "ROL", "ROR"):
            z = 0xFF if f & FZ else 0
            if mn == "LSR":
                return (((a << 1) & 0xFF) | (1 if f & FC else 0) | (z & 0xFE)), f & FV
            if mn == "ASL":
                return ((a >> 1) | (0x80 if f & FC else 0) | (z & 0x7F) | (0x40 if f & FN else 0)), f & FV
            if mn == "ROL":
                need_c = (a & 1) or (f & FZ)
                return ((a >> 1) | (0x80 if f & FC else 0) | (z & 0x7F) | (0x40 if f & FN else 0)), (f & FV) | (FC if need_c else 0)
            need_c = (a & 0x80) or (f & FN) or (f & FZ)
            return (((a << 1) & 0xFF) | (1 if f & FC else 0) | (z & 0xFE)), (f & FV) | (FC if need_c else 0)
        if mode == "immediate" and mn in ("AND", "ORA", "EOR"):
            dem = a | (0xFF if f & FZ else 0) | (0x80 if f & FN else 0)
            sel = {"AND": op, "ORA": (~op) & 0xFF, "EOR": 0xFF}[mn]
            return dem & sel, f & (FC | FV)
        if mode == "immediate" and mn == "CMP":
            return (0xFF if f & (FC | FZ | FN) else 0), f & FV
        return FULL


def rule4(lay, ranges):
    """Per-byte mask of the bits any covering read site uses; 0 where no static site covers the byte."""
    live = Liveness(lay)
    acc = bytearray(lay.n)
    cache = {}
    for start, end, soff, mn, mode in ranges:
        if soff not in cache:
            if mn == "LDA" and mode in ("absolute", "absolute_x", "absolute_y"):
                a, f = live.before(soff + OPCODES[lay.prg[soff]][2])
                cache[soff] = (a | (0xFF if f & FZ else 0) | (0x80 if f & FN else 0)) & 0xFF
            else:
                cache[soff] = 0xFF
        m = cache[soff]
        for i in range(start, end):
            acc[i] |= m
    return acc


# ------------------------------------------------------------------------------------------------- code pointers

def code_pointers(lay, funcs):
    """ROM words that hold the address of translated code (`.word ofs_C84F`, `.word sub_C123 - 1`): they are code, not
    data. Returns {offset of the word: (target offset, CPU address stored, label of the target)}. The assembler names the
    target on the word's source line, and the stored value must be that label's CPU address (or one less: RTS tables)."""
    out = {}
    for t, (name, refs, code) in lay.labels.items():
        if lay.kind[t] != INSTR or t not in funcs:
            continue
        cpu = lay.game.off_to_cpu(t)
        if cpu is None:
            continue
        for lid in refs:
            for lo, sz in lay.line_offsets(lid):
                if sz == 2 and lay.kind[lo] == DATA:
                    word = lay.prg[lo] | (lay.prg[lo + 1] << 8)
                    if word in (cpu, (cpu - 1) & 0xFFFF):
                        out[lo] = (t, word, name)
    return out


# ------------------------------------------------------------------------------------------------- constants

def _single_address(lay, site, sets):
    mn, mode, size, cyc, extra = OPCODES[lay.prg[site]]
    if mode == "absolute":
        return True
    if mode in ("absolute_x", "absolute_y") and sets is not None:
        s = sets.get(site, FULL_SET)
        return s != FULL_SET and bin(s).count("1") == 1
    return False


def fold_constants(lay, ranges, kept, inline_max, protected=(), sets=None):
    """Tiny blocks (<= inline_max bytes) whose every reader reads one fixed address (a direct read, or an indexed read whose
    index the value-set analysis proves to be a single value) are constants, not data: the generated code of those sites carries
    the value and nothing is stored. A table that is indexed by a variable stays data however small it is. Returns
    ({site offset: {cpu address: (value, label)}}, set of dropped offsets)."""
    cover = {}
    for s, e, soff, mn, mode in ranges:
        for i in range(s, e):
            cover.setdefault(i, set()).add(soff)
    folds, dropped = {}, set()
    for o, (nm, refs, code) in lay.labels.items():
        if lay.kind[o] != DATA or nm in protected:
            continue
        end = lay.extent_end(o)
        size = end - o
        if size > inline_max or not any(kept[i] for i in range(o, end)):
            continue
        ref_sites, ok = set(), True
        for lid in refs:
            for lo, sz in lay.line_offsets(lid):
                if lay.kind[lo] == INSTR and _covered_by_rule2(lay, lo):
                    ref_sites.add(lo)
                else:
                    ok = False
        if not ok or not ref_sites:
            continue
        readers = set()
        for i in range(o, end):
            readers |= cover.get(i, set())
        if not readers <= ref_sites:
            continue
        if not all(_single_address(lay, site, sets) for site in ref_sites):
            continue
        cpu = lay.game.off_to_cpu(o)
        if cpu is None or any(lay.resolve(cpu, site) != [o] for site in ref_sites):
            continue
        for site in ref_sites:
            for k in range(size):
                folds.setdefault(site, {})[cpu + k] = (lay.prg[o + k], nm)
        dropped.update(range(o, end))
    return folds, dropped


# ------------------------------------------------------------------------------------------------- families

def _decode(lay, fam, o, nm, font):
    """(tag, summary) of one block of a family: from its content when the family names a decoder that parses it."""
    dec = fam.get("decoder")
    if dec:
        import block_decode
        r = block_decode.DECODERS[dec](lay.prg, o, lay.extent_end(o), font or {}, *( (nm,) if dec == "sound_label" else ()))
        if r:
            return fam["tag"] + "_" + r[0], r[1]
    return fam["tag"], fam["summary"]


def family_tags(lay, families, font=None):
    """Pointer tables and what they point to: {label: (tag, summary)} for the tables listed in a family and for every data block
    their words name (one level; a child that is itself a table is listed as its own family when its meaning differs)."""
    out = {}
    by_name = {nm: o for o, (nm, refs, code) in lay.labels.items()}
    import re
    for fam in families:
        if fam.get("members_regex"):          # blocks named by a pattern (e.g. the sound streams that point at each other)
            rx = re.compile(fam["members_regex"])
            for o, (nm, refs, code) in lay.labels.items():
                if lay.kind[o] in (DATA, BLOB) and rx.search(nm):
                    out.setdefault(nm, _decode(lay, fam, o, nm, font))
        work = []
        for parent in fam["parents"]:
            po = by_name.get(parent)
            if po is not None:
                out.setdefault(parent, (fam.get("parent_tag", fam["tag"] + "_table"), fam.get("parent_summary", "pointers to " + fam["summary"])))
                work.append(po)
        seen = set(work)
        while work:                                       # the blocks that the table's words name, and (transitive) theirs
            po = work.pop()
            end = lay.extent_end(po)
            for o, (nm, refs, code) in lay.labels.items():
                if lay.kind[o] not in (DATA, BLOB) or o in seen:
                    continue
                for lid in refs:
                    if any(po <= lo < end and lay.kind[lo] == DATA for lo, sz in lay.line_offsets(lid)):
                        out.setdefault(nm, _decode(lay, fam, o, nm, font))
                        if fam.get("transitive"):
                            seen.add(o)
                            work.append(o)
                        break
    return out


# ------------------------------------------------------------------------------------------------- driver

def apply(game, mapper, starts, observed_kept, rules, index_mode="extent", overrides=None, inline_max=0, chain_names=()):
    """observed_kept: bytearray (rule 1 plus anything the caller must keep). Returns (kept, mask, named, stats)."""
    lay = Layout(game, mapper)
    n = lay.n
    kept = bytearray(observed_kept)
    mask = bytearray(b"\xFF" * n)
    named = []
    stats = {"rule1": sum(1 for b in kept if b)}
    ranges = []
    sites = read_sites(lay, starts)
    if 2 in rules or 4 in rules:
        from index_range import index_sets
        sets = index_sets(lay, starts)
        flags = []
        ranges = rule2(lay, sites, index_mode, sets, overrides, flags)
        stats["overrun_sites"] = len(flags)
    if 2 in rules:
        for s, e, soff, mn, mode in ranges:
            for i in range(s, e):
                kept[i] = 1
        for name, size in (overrides or {}).items():
            for o, (nm, refs, code) in lay.labels.items():
                if nm == name:
                    for i in range(o, min(o + size, n)):
                        kept[i] = 1
                    named.append((o, min(o + size, n), nm))
        stats["rule2"] = sum(1 for b in kept if b)
    if 3 in rules:
        chain = {o for o, (nm, refs, code) in lay.labels.items() if nm in chain_names}
        r3 = rule3(lay, starts, kept, chain)
        for i in range(n):
            if r3[i]:
                kept[i] = 1
        stats["rule3"] = sum(1 for b in kept if b)
    code_bytes = [i for i in range(n) if kept[i] and lay.kind[i] == INSTR]
    stats["code_bytes_kept"] = len(code_bytes)
    stats["bits_kept"] = 8 * sum(1 for i in range(n) if kept[i])
    if 4 in rules:
        # A byte keeps only the bits that its readers use when every reader is a known read site (rule 2): code bytes read as
        # data, and data bytes that no pointer or inline reference can reach (rule 3's set). Blobs (DPCM, ...) stay whole.
        acc = rule4(lay, ranges)
        pointer_reached = rule3(lay, starts, kept, {o for o, (nm, refs, code) in lay.labels.items() if nm in chain_names})
        for i in range(n):
            if not kept[i]:
                continue
            if lay.kind[i] == INSTR:
                mask[i] = acc[i] or 0xFF
            elif lay.kind[i] == DATA and acc[i] and not pointer_reached[i]:
                mask[i] = acc[i]
        stats["bits_kept"] = sum(bin(mask[i]).count("1") for i in range(n) if kept[i])
    folds = {}
    if inline_max and 2 in rules:
        folds, dropped = fold_constants(lay, ranges, kept, inline_max, set(overrides or ()), sets)
        for i in dropped:
            kept[i] = 0
        stats["constant_bytes"] = len(dropped)
        stats["constant_sites"] = len(folds)
    keep_named, last_end = [], 0
    for s_, e_, nm in sorted(set(named)):   # one array per index table: drop ranges that overlap an earlier one
        if s_ >= last_end:
            keep_named.append((s_, e_, nm))
            last_end = e_
    return lay, kept, mask, keep_named, stats, folds
