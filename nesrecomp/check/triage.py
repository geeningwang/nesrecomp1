"""Triage: decide what each failing call of the lifted C means (roadmap step L1).

A call fails when the lifted C gives a different result than the original 6502 code on that input. For a real call
(recorded from the game) that is always a bug. For a generated call (made by the test generator) the input may be a
state the game never has. This module looks at every failing call listed by check/verify.py and gives it a verdict:

  real-failure   a real call fails: a bug in the C, the routine must be repaired
  impossible     a generated call whose input lies outside a reviewed verdict of games/<game>/verdicts.json
                 (the verdict says why the game never has that value)
  unobserved     a generated call with at least one input value that never occurs in the real calls (of this routine,
                 or of any routine if the recording never calls it), but no reviewed verdict yet: needs a reason
  probably-real  a generated call whose input values all occur in real calls, or are listed by a reviewed verdict
                 with "possible": true (values the recording never reached but the game can): probably a real
                 difference; the lift stage sends the routine to a repair round (lift.py --repair-from)

The inputs of a call are the RAM bytes the original code reads before writing them (found by replaying the call on the
Python 6502) and the registers the routine reads. Unobserved inputs become proposals in <RESULTS>/verdicts_proposed.json,
in the format of games/<game>/verdicts.json; with --draft the LLM agent writes a first reason for each proposal. A
person reviews them, sets "reviewed": true and moves them into games/<game>/verdicts.json; the next `tests` run then no
longer generates such inputs.

Acceptance (the lift stage's rule): a routine passes when it has no real failure and every failing generated call is
`impossible`.

usage: python3 -m nesrecomp.check.triage [--labels "a b"] [--verification FILE] [--vectors FILE] [--draft]
writes <RESULTS>/triage.json, triage.md, verdicts_proposed.json; exit 0 when every routine passes the rule
"""
import argparse
import json
import os
import shutil
import struct
import subprocess
import sys

from nesrecomp import config, llm
from nesrecomp.vectors.fuzz import REC, REC_SIZE, Bail, IoModel, Unit, replay

REG_NAMES = config.REG_NAMES


def read_vectors(path):
    """Every record of a VEC2 file as a dict (index, fid, generated, in_m, regs, ram_in, events)."""
    data = open(path, "rb").read()
    if data[:4] != b"VEC2":
        sys.exit("%s is not a VEC2 file" % path)
    n = struct.unpack_from("<I", data, 4)[0]
    off, out = 8, []
    for i in range(n):
        fid, in_m, out_m, kind, sl, rin, rout = REC.unpack_from(data, off)
        ram_in = data[off + REC.size: off + REC.size + 2048]
        off += REC_SIZE
        exit_pc, cnt = struct.unpack_from("<II", data, off)
        off += 8
        events = []
        for k in range(cnt):
            ek, ev, ea, ex = struct.unpack_from("<BBHI", data, off)
            off += 8
            events.append(("w" if ek else "r", ea, ev, ex))
        out.append(dict(index=i, fid=fid, generated=bool(kind), in_m=in_m, regs=rin, ram_in=ram_in, events=events))
    return out


def fmt_values(values):
    """{0, 1, 2, 3, 8} -> '$00-$03,$08'."""
    vs = sorted(values)
    parts, i = [], 0
    while i < len(vs):
        j = i
        while j + 1 < len(vs) and vs[j + 1] == vs[j] + 1:
            j += 1
        parts.append("$%02X" % vs[i] if i == j else "$%02X-$%02X" % (vs[i], vs[j]))
        i = j + 1
    return ",".join(parts)


def field_name(kind, where):
    if kind == "reg":
        return REG_NAMES[where]
    return "$%04X" % where


class Observed:
    """The values each input takes in the real calls: per routine, and over all routines (for routines the recording
    never calls)."""

    def __init__(self, records):
        self.ram = {}        # fid -> addr -> set of values
        self.reg = {}        # fid -> reg -> set of values
        self.ram_all = {}    # addr -> set of values over every real call
        self.calls = {}      # fid -> number of real calls
        for r in records:
            if r["generated"]:
                continue
            f = r["fid"]
            self.calls[f] = self.calls.get(f, 0) + 1
            d = self.ram.setdefault(f, {})
            for a in range(0x800):
                v = r["ram_in"][a]
                d.setdefault(a, set()).add(v)
                self.ram_all.setdefault(a, set()).add(v)
            g = self.reg.setdefault(f, {})
            for j in range(3):
                if (r["in_m"] >> j) & 1:
                    g.setdefault(j, set()).add(r["regs"][j])

    def values(self, fid, kind, where):
        """(set of observed values or None, basis) for one input."""
        if self.calls.get(fid):
            if kind == "ram":
                return self.ram[fid].get(where, set()), "real calls of this routine"
            return self.reg[fid].get(where), "real calls of this routine"
        if kind == "ram":
            return self.ram_all.get(where, set()), "real calls of all routines (this one is never called in the recording)"
        return None, "no real calls"


def call_inputs(prg, unit, rec):
    """RAM bytes the original reads before writing them, and the registers it reads (by the record's input mask)."""
    regs = [j for j in range(3) if (rec["in_m"] >> j) & 1]
    try:
        bus, _, _ = replay(prg, unit.entry, rec["ram_in"], rec["regs"], IoModel(feed=[e[2] for e in rec["events"]
                                                                                   if e[0] == "r"]), unit)
        ram = sorted(bus.first_read)
        how = "replay"
    except Bail as e:
        ram = [a for a in range(0x800) if not 0x100 <= a < 0x200]
        how = "replay stopped (%s): every RAM byte treated as input" % e
    return ram, regs, how


def triage(rows, records, funcs, prg, asm, verdicts):
    by_label = {f["label"]: f for f in funcs}
    rec_by_index = {r["index"]: r for r in records}
    obs = Observed(records)
    vmap = {}
    for v in verdicts:
        vmap.setdefault(v["routine"], []).append(v)
    out = {"routines": {}, "summary": {}}
    proposals = {}
    for row in rows:
        label = row["label"]
        bad = row.get("bad") or []
        if not bad and row.get("status") in ("pass", "fuzz-only", "kept"):
            out["routines"][label] = dict(status=row.get("status"), calls=[], passes=True)
            continue
        f = by_label.get(label)
        unit = Unit(asm, int(f["addr"], 16)) if f else None
        calls = []
        for vec, kind, what in bad:
            c = dict(vector=vec, kind=kind, what=what)
            if kind == "real":
                c.update(verdict="real-failure", unobserved=[])
                calls.append(c)
                continue
            rec = rec_by_index[vec]
            ram, regs, how = call_inputs(prg, unit, rec)
            unobserved, impossible_by = [], []
            for k, where, val in [("ram", a, rec["ram_in"][a]) for a in ram] + [("reg", j, rec["regs"][j]) for j in regs]:
                seen, basis = obs.values(rec["fid"], k, where)
                possible = False
                for v in vmap.get(label, []):
                    applies = all((rec["ram_in"][w] if wk == "ram" else rec["regs"][w]) in wv
                                  for wk, w, wv in v.get("when_parsed", []))
                    if not (applies and v["kind"] == k and v["where"] == where):
                        continue
                    if v.get("possible"):
                        possible = possible or val in v["allowed"]
                    elif val not in v["allowed"]:
                        impossible_by.append(dict(input=field_name(k, where), value="$%02X" % val,
                                                  allowed=v["values"], reason=v.get("reason", "")))
                if seen is not None and val not in seen and not possible:
                    unobserved.append(dict(input=field_name(k, where), value="$%02X" % val, observed=fmt_values(seen),
                                           basis=basis))
            c.update(inputs_found_by=how, unobserved=unobserved)
            if impossible_by:
                c.update(verdict="impossible", by=impossible_by)
            elif unobserved:
                c["verdict"] = "unobserved"
                for u in unobserved:
                    key = (label, u["input"])
                    p = proposals.setdefault(key, dict(routine=label, input=u["input"], values=u["observed"],
                                                       reason="", reviewed=False, calls=[], seen_values=set()))
                    p["calls"].append(vec)
                    p["seen_values"].add(u["value"])
            else:
                c["verdict"] = "probably-real"
            calls.append(c)
        if not calls:
            passes = row.get("status") != "fail"          # e.g. a compile failure lists no calls
        else:
            passes = all(c["verdict"] == "impossible" for c in calls)
        out["routines"][label] = dict(status=row.get("status"), calls=calls, passes=passes, note=row.get("note", ""))
    cnt = {}
    for r in out["routines"].values():
        for c in r["calls"]:
            cnt[c["verdict"]] = cnt.get(c["verdict"], 0) + 1
    out["summary"] = dict(routines=len(out["routines"]), passing=sum(1 for r in out["routines"].values() if r["passes"]),
                          verdicts=cnt)
    props = []
    for p in proposals.values():
        p["calls"] = sorted(p["calls"])
        p["failing_values"] = ",".join(sorted(p.pop("seen_values")))
        props.append(p)
    return out, props


def write_md(path, tri):
    s = tri["summary"]
    lines = ["# Triage of the failing calls", "",
             "%d routines, %d pass the rule (no real failure; every failing generated call `impossible`)." % (
                 s["routines"], s["passing"]), "",
             "Verdicts: " + (", ".join("%s %d" % (k, v) for k, v in sorted(s["verdicts"].items())) or "none"), "",
             "| routine | passes | real-failure | impossible | unobserved | probably-real |", "|---|---|---|---|---|---|"]
    for label, r in tri["routines"].items():
        n = {}
        for c in r["calls"]:
            n[c["verdict"]] = n.get(c["verdict"], 0) + 1
        if r["calls"] or not r["passes"]:
            lines.append("| %s | %s | %d | %d | %d | %d |" % (label, "yes" if r["passes"] else "**no**", n.get("real-failure", 0),
                                                            n.get("impossible", 0), n.get("unobserved", 0),
                                                            n.get("probably-real", 0)))
    for label, r in tri["routines"].items():
        if not r["calls"]:
            continue
        lines += ["", "## %s" % label, ""]
        for c in r["calls"]:
            extra = ""
            if c.get("unobserved"):
                extra = "; unobserved: " + ", ".join("%s=%s (real: %s)" % (u["input"], u["value"], u["observed"])
                                                     for u in c["unobserved"][:4])
                if len(c["unobserved"]) > 4:
                    extra += ", ... %d more" % (len(c["unobserved"]) - 4)
            if c.get("by"):
                extra += "; verdict: " + "; ".join("%s=%s outside %s (%s)" % (b["input"], b["value"], b["allowed"], b["reason"])
                                                   for b in c["by"][:2])
            lines.append("- vector %d (%s, %s): **%s**%s" % (c["vector"], c["kind"], c["what"], c["verdict"], extra))
    open(path, "w").write("\n".join(lines) + "\n")


def draft_reasons(props, args):
    """Let the LLM agent write a first reason for each proposal (the person still reviews every one)."""
    wd = os.path.join(config.WORK, "triage_draft")
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(os.path.join(wd, "reference"))
    os.makedirs(os.path.join(wd, "logs"))
    for p in (config.ASM, config.RAM_INC, config.BANK_VAL_INC):
        shutil.copy(p, os.path.join(wd, "reference"))
    if os.path.exists(config.GUIDE):
        shutil.copy(config.GUIDE, os.path.join(wd, "reference", "guide.md"))
    json.dump({"verdicts": props}, open(os.path.join(wd, "proposals.json"), "w"), indent=1)
    prompt = open(os.path.join(config.PROMPTS, "triage_reason.md")).read().replace("{GAME}", config.DISPLAY_NAME).replace(
        "{ASM_FILE}", config.ASM_FILE)
    rc, msg = llm.run_agent(args, wd, prompt, continue_session=False, shell=(), purpose="triage-draft",
                            meta=dict(proposals=len(props), routines=sorted({p["routine"] for p in props})))
    open(os.path.join(wd, "agent.txt"), "w").write(msg)
    drafted = os.path.join(wd, "proposals.json")
    try:
        got = json.load(open(drafted))["verdicts"]
    except (OSError, ValueError, KeyError):
        print("the draft step produced no readable proposals.json (exit %s); see %s" % (rc, wd))
        return props
    for g in got:
        g["reviewed"] = False         # a person decides, never the agent
    return got


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", default=None, help="space separated routines (default: every routine in the verification)")
    ap.add_argument("--verification", default=config.VERIFY_JSON)
    ap.add_argument("--vectors", default=os.path.join(config.VECTORS, "vectors_all.bin"))
    ap.add_argument("--draft", action="store_true", help="let the LLM agent draft a reason for each proposal")
    llm.add_arguments(ap)
    args = llm.finish_arguments(ap.parse_args())
    args.max_credits, args.dry_run, args.timeout = None, False, 1800
    for p in (args.verification, args.vectors, os.path.join(config.VECTORS, "vectors.json"), config.ROM):
        if not os.path.exists(p):
            sys.exit("%s not found: run the tests and lift stages first" % p)
    from nesrecomp.machine.asm_model import Asm
    rows = json.load(open(args.verification))
    if args.labels:
        want = set(args.labels.split())
        rows = [r for r in rows if r["label"] in want]
    if not rows:
        sys.exit("no routines to triage in %s" % args.verification)
    funcs = json.load(open(os.path.join(config.VECTORS, "vectors.json")))["functions"]
    prg = config.cpu_rom()
    tri, props = triage(rows, read_vectors(args.vectors), funcs, prg, Asm(), config.VERDICTS)
    if args.draft and props:
        props = draft_reasons(props, args)
    os.makedirs(config.RESULTS, exist_ok=True)
    json.dump(tri, open(config.TRIAGE_JSON, "w"), indent=1)
    write_md(config.TRIAGE_MD, tri)
    prop_path = os.path.join(config.RESULTS, "verdicts_proposed.json")
    json.dump({"verdicts": props}, open(prop_path, "w"), indent=1)
    s = tri["summary"]
    print("triage: %d routines, %d pass; verdicts: %s" % (s["routines"], s["passing"], s["verdicts"] or "none"))
    print("wrote %s, %s, %s (%d proposals)" % (config.TRIAGE_JSON, config.TRIAGE_MD, prop_path, len(props)))
    if props:
        print("review the proposals: give each a reason, set \"reviewed\": true and add them to %s" % config.VERDICTS_FILE)
    sys.exit(0 if s["passing"] == s["routines"] else 1)


if __name__ == "__main__":
    main()
