"""Value-set analysis of the 6502 index registers: which values can X and Y hold when an indexed ROM read executes.

The domain is an exact set of byte values (a 256-bit integer) for A, X and Y, plus what is known about the carry and
which register the last N/Z flags came from (so that DEX / BPL, CPX #n / BCC, ... narrow the set on each branch edge).
Calls clobber all registers, and every routine entry (JSR target, labelled entry, instruction nothing flows into) starts
with every value possible, so the result holds for any caller. Memory is not modelled: a register loaded from
memory is "any value".

index_sets(lay, starts) -> {site offset: set of index values (bit i = value i possible)}; sites the analysis could not
narrow get the full set.
"""
from opcodes import OPCODES

FULL = (1 << 256) - 1
LOW = (1 << 128) - 1          # values 0..127
HIGH = FULL ^ LOW             # values 128..255
BRANCH = {"BCC", "BCS", "BEQ", "BNE", "BMI", "BPL", "BVC", "BVS"}


def bits(s):
    while s:
        low = s & -s
        yield low.bit_length() - 1
        s ^= low


def mapset(s, f):
    out = 0
    for v in bits(s):
        out |= 1 << (f(v) & 0xFF)
    return out


def rot(s, n):
    n %= 256
    return ((s << n) | (s >> (256 - n))) & FULL


class State:
    __slots__ = ("a", "x", "y", "carry", "fl")

    def __init__(self, a=FULL, x=FULL, y=FULL, carry=None, fl=None):
        self.a, self.x, self.y, self.carry, self.fl = a, x, y, carry, fl

    def copy(self):
        return State(self.a, self.x, self.y, self.carry, self.fl)

    def key(self):
        return (self.a, self.x, self.y, self.carry, self.fl)


def join(s1, s2):
    if s1 is None:
        return s2
    return State(s1.a | s2.a, s1.x | s2.x, s1.y | s2.y, s1.carry if s1.carry == s2.carry else None, s1.fl if s1.fl == s2.fl else None)


def reg_get(st, r):
    return {"A": st.a, "X": st.x, "Y": st.y}[r]


def reg_set(st, r, v):
    if r == "A":
        st.a = v
    elif r == "X":
        st.x = v
    else:
        st.y = v


WRITES_A = {"LDA", "TXA", "TYA", "PLA", "ADC", "SBC", "AND", "ORA", "EOR"}
WRITES_X = {"LDX", "TAX", "TSX", "INX", "DEX"}
WRITES_Y = {"LDY", "TAY", "INY", "DEY"}


def local_writes(mn, mode):
    """Registers an instruction may change: bit 0 = A, 1 = X, 2 = Y."""
    if mn.startswith("*"):
        return 7
    w = 0
    if mn in WRITES_A or (mode == "accumulator" and mn in ("ASL", "LSR", "ROL", "ROR")):
        w |= 1
    if mn in WRITES_X:
        w |= 2
    if mn in WRITES_Y:
        w |= 4
    return w


def step(st, mn, mode, op, clobber=7):
    """State after executing the instruction (not its branch edges)."""
    s = st.copy()
    imm = mode == "immediate"
    if mn.startswith("*"):
        return State()
    if mn == "LDA":
        s.a = (1 << op) if imm else FULL
        s.fl = ("A", "z")
    elif mn == "LDX":
        s.x = (1 << op) if imm else FULL
        s.fl = ("X", "z")
    elif mn == "LDY":
        s.y = (1 << op) if imm else FULL
        s.fl = ("Y", "z")
    elif mn in ("TAX", "TAY", "TXA", "TYA"):
        src, dst = {"TAX": ("A", "X"), "TAY": ("A", "Y"), "TXA": ("X", "A"), "TYA": ("Y", "A")}[mn]
        reg_set(s, dst, reg_get(s, src))
        s.fl = (dst, "z")
    elif mn == "TSX":
        s.x, s.fl = FULL, ("X", "z")
    elif mn in ("INX", "DEX", "INY", "DEY"):
        r = mn[2]
        reg_set(s, r, rot(reg_get(s, r), 1 if mn[0] == "I" else -1))
        s.fl = (r, "z")
    elif mn in ("CMP", "CPX", "CPY"):
        r = {"CMP": "A", "CPX": "X", "CPY": "Y"}[mn]
        s.fl = (r, "c", op) if imm else None
        s.carry = None
    elif mn in ("AND", "ORA", "EOR") and imm:
        f = {"AND": lambda v: v & op, "ORA": lambda v: v | op, "EOR": lambda v: v ^ op}[mn]
        s.a, s.fl = mapset(s.a, f), ("A", "z")
    elif mn in ("AND", "ORA", "EOR"):
        s.a, s.fl = FULL, ("A", "z")
    elif mn == "LSR" and mode == "accumulator":
        s.a, s.fl, s.carry = mapset(s.a, lambda v: v >> 1), ("A", "z"), None
    elif mn == "ASL" and mode == "accumulator":
        s.a, s.fl, s.carry = mapset(s.a, lambda v: v << 1), ("A", "z"), None
    elif mn in ("ROL", "ROR") and mode == "accumulator":
        s.a, s.fl, s.carry = FULL, ("A", "z"), None
    elif mn in ("ADC", "SBC"):
        if imm and s.carry is not None:
            f = (lambda v: v + op + s.carry) if mn == "ADC" else (lambda v: v - op - (1 - s.carry))
            s.a = mapset(s.a, f)
        else:
            s.a = FULL
        s.fl, s.carry = ("A", "z"), None
    elif mn == "CLC":
        s.carry = 0
    elif mn == "SEC":
        s.carry = 1
    elif mn == "PLA":
        s.a, s.fl = FULL, ("A", "z")
    elif mn == "JSR":                       # only the registers the callee (and what it calls) may write change
        s.fl, s.carry = None, None
        if clobber & 1:
            s.a = FULL
        if clobber & 2:
            s.x = FULL
        if clobber & 4:
            s.y = FULL
    elif mn in ("STA", "STX", "STY", "NOP", "PHA", "PHP", "TXS", "SEI", "CLI", "SED", "CLD"):
        pass
    else:   # BIT, INC/DEC/shifts on memory, PLP, CLV, ...: flags change in ways not modelled
        s.fl = None
        s.carry = None
    return s


def refine(st, mn, taken):
    """Narrow the state along a branch edge using what is known about the flags."""
    s = st.copy()
    fl = s.fl
    if fl is None:
        return s
    r = fl[0]
    v = reg_get(s, r)
    if fl[1] == "z":
        zero_taken = (mn == "BEQ") == taken      # the edge says Z is set
        if mn in ("BEQ", "BNE"):
            v = v & 1 if zero_taken else v & ~1
        elif mn in ("BMI", "BPL"):
            neg = (mn == "BMI") == taken
            v = v & HIGH if neg else v & LOW
        else:
            return s
    else:
        k = fl[2]
        below = (1 << k) - 1
        if mn in ("BCC", "BCS"):
            carry_set = (mn == "BCS") == taken      # carry set means r >= k
            v = v & ~below if carry_set else v & below
        elif mn in ("BEQ", "BNE"):
            eq = (mn == "BEQ") == taken
            v = v & (1 << k) if eq else v & ~(1 << k)
        else:
            return s
    reg_set(s, r, v)
    return s


def analyse(lay, starts):
    """Fixpoint over the instruction graph. Returns {offset: State before the instruction}."""
    prg = lay.prg
    info = {}
    for off in starts:
        mn, mode, size, cyc, extra = OPCODES[prg[off]]
        if mn == "*KIL" or off + size > lay.n or lay.kind[off] != 1:
            continue
        op = (prg[off + 1] | (prg[off + 2] << 8)) if size == 3 else (prg[off + 1] if size == 2 else 0)
        info[off] = (mn, mode, size, op)
    succ, has_pred, entries = {}, set(), set()
    for off, (mn, mode, size, op) in info.items():
        out = []
        if mn in BRANCH:
            t = _target(lay, off, op)
            out.append((off + size, False))
            if t is not None:
                out.append((t, True))
        elif mn == "JMP" and mode == "jmp_absolute":
            t = lay.resolve(op, off)
            out = [(t[0], None)] if len(t) == 1 else []
        elif mn in ("RTS", "RTI", "BRK", "JMP"):
            out = []
        else:
            out.append((off + size, None))
            if mn == "JSR":
                for t in lay.resolve(op, off):
                    entries.add(t)
        succ[off] = out
        for t, _ in out:
            has_pred.add(t)
    # A routine that is only ever called by JSR (nothing falls into it or jumps to it, and its label is named by JSR
    # operands only) starts with the join of the states at its call sites; every other entry starts with any value.
    jsr_only = set()
    for t, (name, refs, code) in lay.labels.items():
        if t in info and t not in has_pred and refs:
            ref_ins = [lo for lid in refs for lo, sz in lay.line_offsets(lid)]
            if ref_ins and all(lo in info and info[lo][0] == "JSR" for lo in ref_ins):
                jsr_only.add(t)
    for off in info:
        if off in jsr_only:
            continue
        if off not in has_pred:
            entries.add(off)
        lab = lay.labels.get(off)
        if lab is not None and not lab[0].startswith("bra_"):
            entries.add(off)
    entries -= jsr_only
    # what each called routine may write, through everything it reaches (calls included)
    callees = {off: [t for t in lay.resolve(op, off) if t in info] if mn == "JSR" else [] for off, (mn, mode, size, op) in info.items()}
    targets = {t for ts in callees.values() for t in ts}
    local, calls = {}, {}
    for f in targets:
        seen, stack, w, cs = set(), [f], 0, set()
        while stack:
            o = stack.pop()
            if o in seen or o not in info:
                continue
            seen.add(o)
            w |= local_writes(info[o][0], info[o][1])
            cs.update(callees[o])
            stack.extend(t for t, _ in succ[o])
        local[f], calls[f] = w, cs
    summary = dict(local)
    changed = True
    while changed:
        changed = False
        for f in targets:
            w = summary[f]
            for c in calls[f]:
                w |= summary.get(c, 7)
            if w != summary[f]:
                summary[f], changed = w, True
    clob = {}
    for off, ts in callees.items():
        mn, mode, size, op = info[off]
        if mn == "JSR":
            n_targets = len(lay.resolve(op, off))
            clob[off] = 7 if (not ts or len(ts) != n_targets) else _or(summary[t] for t in ts)
    states = {off: State() for off in entries if off in info}
    work = list(states)
    steps = 0
    while work:
        off = work.pop()
        mn, mode, size, op = info[off]
        st = states[off]
        after = step(st, mn, mode, op, clob.get(off, 7))
        if mn == "JSR":
            call = st.copy()
            call.fl, call.carry = None, None
            for t in callees[off]:
                if t in jsr_only:
                    new = join(states.get(t), call)
                    if states.get(t) is None or new.key() != states[t].key():
                        states[t] = new
                        work.append(t)
        for t, taken in succ[off]:
            if t not in info:
                continue
            out = after if taken is None else refine(after, mn, taken)
            if mn in BRANCH and out.fl is not None:
                pass
            new = join(states.get(t), out)
            old = states.get(t)
            if old is None or new.key() != old.key():
                states[t] = new
                work.append(t)
        steps += 1
        if steps > 3_000_000:
            raise RuntimeError("value-set analysis did not converge")
    return states


def _or(it):
    w = 0
    for x in it:
        w |= x
    return w


def _target(lay, off, op):
    cpu = lay.game.off_to_cpu(off)
    if cpu is None:
        return None
    return lay.game.cpu_to_off((cpu + 2 + (op - 256 if op >= 128 else op)) & 0xFFFF, off)


def index_sets(lay, starts):
    """{site offset: index values possible when the indexed read runs}, for abs,X and abs,Y sites."""
    states = analyse(lay, starts)
    out = {}
    for off, st in states.items():
        mn, mode, size, cyc, extra = OPCODES[lay.prg[off]]
        if mode == "absolute_x":
            out[off] = st.x
        elif mode == "absolute_y":
            out[off] = st.y
    return out
