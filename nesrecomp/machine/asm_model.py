"""Parse bank_FF.asm (the ca65 disassembly) into an instruction map, labels and routine bodies.

Also derives the structure of the program that the rest of the toolchain relies on: routine entries, jump-table
handlers, the reset/NMI vectors, loop heads, shared tails, NMI-wait spin loops and the "tail units" (code entered by a
jump that ends by jumping to another entry). The game-specific label lists come from the game profile (via config.py).
Shared by lift/facts.py, vectors/record.py, vectors/fuzz.py, lift/lift.py and the generators.
"""
import collections
import re

from nesrecomp import config
from nesrecomp.config import ASM, RAM_INC

BR = {"BPL", "BMI", "BVC", "BVS", "BCC", "BCS", "BNE", "BEQ"}
_lab = re.compile(r"^([A-Za-z_]\w*):")
_ins = re.compile(r"^[-C] [-D0-9] [-0-9] [-J] [-0-9] [-A-Z0-9] 0x\w+ 00:(\w+): ((?:[0-9A-F]{2} ?)+?)\s{2,}(\S+)\s*([^;]*)(;.*)?$")


class Asm:
    def __init__(self, path=ASM):
        self.lines = open(path).read().split("\n")
        self.ins = {}
        self.labels = {}
        self.words = collections.defaultdict(list)
        pend, cur = [], None
        for n, l in enumerate(self.lines, 1):
            m = _lab.match(l)
            if m:
                pend.append(m.group(1))
                cur = m.group(1)
                continue
            mm = re.search(r"\.word (\w+)", l)
            if mm and cur:
                self.words[cur].append(mm.group(1))
            m = _ins.match(l)
            if m:
                addr = int(m.group(1), 16)
                op, arg = m.group(3), m.group(4).strip()
                for p in pend:
                    self.labels[p] = addr
                pend = []
                if not op.startswith("."):
                    self.ins[addr] = dict(size=len(m.group(2).split()), op=op, arg=arg, line=n,
                                          comment=(m.group(5) or "").strip())
        self.names = {}
        for k, v in self.labels.items():
            if k.startswith("bra_"):
                continue
            cur = self.names.get(v)
            if cur is None or (cur.startswith("tbl_") and not k.startswith("tbl_")):
                self.names[v] = k   # a data label that landed on the same address as a routine loses
        self.ram_names = {}
        for l in open(RAM_INC):
            m = re.match(r"^(\w+)\s*=\s*\$([0-9A-Fa-f]+)", l)
            if m:
                self.ram_names.setdefault(int(m.group(2), 16), m.group(1))
        self.entries = {self.tgt(a) for a, d in self.ins.items() if d["op"] == "JSR" and self.tgt(a)}
        self.handlers = {self.labels[w] for ws in self.words.values() for w in ws
                         if w in self.labels and self.labels[w] in self.ins}
        self.vectors = {self.labels[config.RESET_LABEL], self.labels[config.NMI_LABEL]}
        # shared tail-jump targets that are routines in their own right (entered by JMP from several routines)
        self.extra_entries = {self.labels[l] for l in config.EXTRA_ENTRY_LABELS}
        # the forever-loops: their heads are unit boundaries (every handler ends by jumping back to one of them)
        self.loop_heads = {self.labels[l] for l in config.LOOP_HEAD_LABELS}
        self.extra_entries |= self.loop_heads
        # code shared by two state handlers, entered by jump from both
        self.shared_tails = {self.labels[l] for l in config.SHARED_TAIL_LABELS}
        self.extra_entries |= self.shared_tails
        self.all_entries = self.entries | self.handlers | self.vectors | self.extra_entries
        # jump tables whose handlers are separate units (the handler returns to a loop head, not to its dispatcher)
        self.split_tables = set(config.SPLIT_TABLES)
        # `LDA ram_nmi_wait / BNE back` spin loops (BEQ for games whose NMI sets the variable, config.NMI_WAIT_BRANCH): the
        # NMI arrives here, so they are where NMI-time code runs
        self.spins = {a for a, d in self.ins.items() if d["op"] == "LDA" and d["arg"] == config.NMI_WAIT_RAM
                      and self.ins.get(a + d["size"], {}).get("op") == config.NMI_WAIT_BRANCH
                      and self.tgt(a + d["size"]) == a}
        self.nmi_entry = self.labels[config.NMI_LABEL]
        # units entered by a jump (or an interrupt) instead of JSR: they end by jumping to another entry
        self.tail_units = (self.vectors | self.loop_heads | self.shared_tails
                           | {self.labels[w] for t in self.split_tables
                              for w in self.words.get(t, []) if w in self.labels}) \
            - self.entries - ({self.labels[config.IRQ_LABEL]} if config.IRQ_LABEL else set())

    def tgt(self, a):
        d = self.ins[a]
        if d["op"] in BR or d["op"] in ("JMP", "JSR"):
            m = re.match(r"\(?(\w+)", d["arg"])
            if m:
                n = m.group(1)
                if n in self.labels:
                    return self.labels[n]
                if re.match(r"^\$[0-9A-F]{4}$", n):
                    return int(n[1:], 16)
        return None

    def succ(self, a):
        d = self.ins[a]
        op, n = d["op"], a + d["size"]
        if op in BR:
            return [x for x in (self.tgt(a), n) if x is not None]
        if op == "JMP":
            if d["arg"].startswith("("):
                return []
            t = self.tgt(a)
            return [t] if t else []
        if op == "JSR":
            return [n]
        if op in ("RTS", "RTI", "BRK"):
            return []
        return [n]

    def body(self, e):
        """Instructions reachable from entry e without crossing into another routine entry."""
        seen, st, exits = set(), [e], set()
        while st:
            a = st.pop()
            if a in seen or a not in self.ins:
                continue
            if a != e and a in self.all_entries:
                exits.add(a)
                continue
            seen.add(a)
            st.extend(self.succ(a))
        return seen, exits

    def name(self, a):
        return self.names.get(a, "$%04X" % a)

    def dispatch_handlers(self, body):
        """Handler entry addresses reachable through `LDA tbl,Y ... JMP (ram_indirect_jmp)` inside body."""
        hs = set()
        addrs = sorted(body)
        for a in addrs:
            d = self.ins[a]
            if d["op"] == "JMP" and d["arg"].startswith("("):
                for b in reversed([x for x in addrs if x < a and a - x <= 24]):
                    m = re.match(r"^(tbl_\w+)", self.ins[b]["arg"])
                    if m and m.group(1) in self.words:
                        if m.group(1) in self.split_tables:
                            break
                        for w in self.words[m.group(1)]:
                            if w in self.labels:
                                hs.add(self.labels[w])
                        break
        return hs

    def closure(self, e):
        """Body of e plus the bodies of every jump-table handler it dispatches to (recursively).
        Returns (instruction addresses, handler entry addresses)."""
        total, handlers, todo = set(), set(), [e]
        while todo:
            x = todo.pop()
            if x in total:
                continue
            b, _ = self.body(x)
            total |= b
            for h in self.dispatch_handlers(b):
                if h not in handlers:
                    handlers.add(h)
                    todo.append(h)
        return total, handlers

    def addr(self, label):
        return self.labels[label]
