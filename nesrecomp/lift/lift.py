#!/usr/bin/env python3
"""Lift a game's routines to C with the GitHub Copilot CLI and verify them against recorded 6502 vectors.

Runs entirely from a terminal (no VS Code). For every routine it
  1. builds a private work directory (style rules, fact sheet, RAM header, callee headers, reference source),
  2. runs `copilot -p ...` non-interactively in that directory,
  3. compiles the result and runs the test vectors with the C harness,
  4. on failure writes failure.txt and asks Copilot (same directory, `--continue`) to repair, up to --rounds times.
Routines are processed in dependency waves (callees first); routines in a wave run in parallel. The lifted C goes
straight to the output package (config.SRC for .c/.h, config.NOTES_DIR for .notes.md), which is also where the headers
of already lifted callees are looked up. The run directory (--out) holds the work directories and report.json/md.

usage: python3 -m nesrecomp.lift.lift [options] [label ...]      (default: every routine in config.LABELS)
   e.g. python3 -m nesrecomp.lift.lift --model claude-sonnet-5 --jobs 3 sub_E148 sub_D1EB sub_DDC9
(normally started through `python3 -m nesrecomp lift`)

Requires: python3, a C compiler (gcc or clang), the copilot CLI logged in (or COPILOT_GITHUB_TOKEN set), and
<WORK>/vectors/vectors_all.bin + vectors.json (stages record and fuzz).
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import shutil
import subprocess
import sys
import time

from nesrecomp import config
from nesrecomp.lift import facts, units
from nesrecomp.machine.asm_model import Asm


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def find_cc():
    cc = config.find_cc()
    if not cc:
        sys.exit("no C compiler found (set CC)")
    return cc


def callees_of(asm, label):
    """Names of routines this routine calls, tail-jumps to or falls through into (jump-table handlers excluded:
    they are part of the routine itself)."""
    entry = asm.addr(label)
    body, handlers = asm.closure(entry)
    out = set()
    for a in body:
        d = asm.ins[a]
        if d["op"] == "JSR":
            t = asm.tgt(a)
            if t is not None and t != entry and t not in handlers:   # handlers are lifted inline
                out.add(asm.name(t))
    exits = set()
    for x in {entry} | handlers:
        exits |= asm.body(x)[1]
    for e in exits - handlers - {entry}:
        if asm.ins[e]["op"] == "RTS":     # a bare RTS shared as a fall-through target needs no lifting
            continue
        if entry in asm.tail_units:       # a tail unit hands over to the next unit through the trampoline
            continue
        out.add(asm.name(e))
    if asm.spins & body and entry != asm.nmi_entry:
        out.add(asm.name(asm.nmi_entry))  # wait_for_nmi() runs the lifted NMI handler
    out.discard(label)
    return out


def waves(deps, labels):
    done, order, rest = set(), [], list(labels)
    while rest:
        ready = [l for l in rest if all((d in done) or (d not in labels) for d in deps[l])]
        if not ready:
            sys.exit("dependency cycle among: %s" % rest)
        order.append(ready)
        done |= set(ready)
        rest = [l for l in rest if l not in ready]
    return order


def read(path):
    return open(path).read()


def make_workdir(out, label, callees, cc, asm):
    wd = os.path.join(out, "work", label)
    if os.path.exists(wd):
        shutil.rmtree(wd)
    for sub in ("include", "facts", "reference", "lifted", "logs"):
        os.makedirs(os.path.join(wd, sub))
    shutil.copy(config.STYLE, wd)
    for h in (config.RAM_HEADER, "nes_io.h", "nes_platform.h"):
        shutil.copy(config.include_file(h), os.path.join(wd, "include"))
    shutil.copy(os.path.join(config.INCLUDE_GEN, "pacman_units.h"), os.path.join(wd, "include"))
    shutil.copy(os.path.join(config.FACTS, label + ".md"), os.path.join(wd, "facts"))
    shutil.copy(config.ASM, os.path.join(wd, "reference"))
    shutil.copy(config.RAM_INC, os.path.join(wd, "reference"))
    shutil.copy(config.BANK_VAL_INC, os.path.join(wd, "reference"))
    shutil.copy(config.GUIDE, os.path.join(wd, "reference", "guide.md"))
    have = []
    for c in sorted(callees):
        h = os.path.join(config.SRC, c + ".h")
        if os.path.exists(h):
            shutil.copy(h, os.path.join(wd, "lifted"))
            n = os.path.join(config.NOTES_DIR, c + ".notes.md")
            if os.path.exists(n):
                shutil.copy(n, os.path.join(wd, "lifted"))
            have.append(c)
    return wd, have


def build_prompt(template, label, have, missing, cc, body_text):
    if have:
        cnote = ("It calls (or tail-jumps / falls through into) routines that are ALREADY lifted: %s. Include their headers "
                 "(lifted/<name>.h) and call those functions; read the .notes.md next to a header if you need its semantics. "
                 "A tail JMP means: call it and return." % ", ".join(have))
        cread = "4. " + ", ".join("lifted/%s.h" % c for c in have) + " - prototypes of the callees.\n"
    else:
        cnote, cread = "", ""
    if missing:
        cnote += (" WARNING: these callees are not lifted yet and you must not call them: %s. Stop and say so in your report."
                  % ", ".join(missing))
    ppu = ""
    if "ppu_buffer" in body_text:
        ppu = ("\nNOTE ON THE PPU BUFFER: if the routine appends to g.ppu_buffer, reproduce exactly which bytes are written "
               "where (the buffer is scanned for the $FF end marker); write it as readable C (a small static helper that "
               "finds the end marker and appends a record), not as raw index juggling.\n")
    return (template.replace("{LABEL}", label).replace("{CALLEE_NOTE}", cnote).replace("{CALLEE_READ}", cread)
            .replace("{CC}", cc).replace("{PPU_NOTE}", ppu).replace("{GAME}", config.DISPLAY_NAME)
            .replace("{ASM_FILE}", config.ASM_FILE).replace("{RAM_HEADER}", config.RAM_HEADER))


def run_copilot(args, wd, prompt, continue_session):
    # -s would hide the usage statistics at the end of the output; keep them so the cost of each run is on record
    cmd = [args.cli, "-p", prompt, "--no-ask-user", "--no-color", "--no-auto-update", "--disable-builtin-mcps",
           "--allow-tool=" + config.COPILOT_ALLOW, "--deny-tool=" + config.COPILOT_DENY, "--log-dir", os.path.join(wd, "logs"),
           "--model", args.model, "--reasoning-effort", args.effort, "--context", args.context]
    if args.max_credits:
        cmd += ["--max-ai-credits", str(args.max_credits)]
    if continue_session:
        cmd += ["--continue"]
    if args.dry_run:
        log("DRY RUN: would run in %s:\n  %s" % (wd, " ".join(c if len(c) < 60 else c[:57] + "..." for c in cmd)))
        return 0, "(dry run)"
    try:
        r = subprocess.run(cmd, cwd=wd, capture_output=True, text=True, timeout=args.timeout)
    except subprocess.TimeoutExpired:
        return 124, "copilot timed out after %ds" % args.timeout
    return r.returncode, (r.stdout + ("\n[stderr]\n" + r.stderr if r.returncode else "")).strip()


def compile_check(cc, wd, label):
    r = subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-Iinclude", "-Ilifted", "-fsyntax-only",
                        "lifted/%s.c" % label], cwd=wd, capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


class CannotRun(Exception):
    """The host cannot start a freshly built program (for example macOS killing unsigned binaries)."""


def compile_check_pkg(cc, label):
    """The same check as compile_check, on the output package instead of a work directory."""
    r = subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror"] + ["-I" + d for d in config.INCLUDE_DIRS]
                       + ["-I" + config.INCLUDE_GEN, "-I" + config.SRC, "-fsyntax-only",
                          os.path.join(config.SRC, label + ".c")],
                       capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def needed_sources(asm, label):
    """Source files of `label` and its transitive callees, taken from config.SRC."""
    need, todo, missing = set(), [label], []
    while todo:
        n = todo.pop()
        if n in need:
            continue
        need.add(n)
        todo.extend(callees_of(asm, n))
    srcs = {}
    for n in sorted(need):
        p = os.path.join(config.SRC, n + ".c")
        if os.path.exists(p):
            srcs[n] = p
        else:
            missing.append(n)
    return srcs, missing


def run_harness(cc, label, vectors, asm):
    bd = os.path.join(config.BUILD, label)
    os.makedirs(bd, exist_ok=True)
    srcs, missing = needed_sources(asm, label)
    if missing:
        return False, "callee(s) not lifted yet: %s" % ", ".join(missing)
    exe = os.path.join(bd, "harness_test")
    cmd = [cc] + config.HARNESS_FLAGS
    cmd += ["-I" + d for d in config.INCLUDE_DIRS]
    cmd += ["-I" + config.HARNESS, "-I" + config.INCLUDE_GEN, "-I" + config.WORK,
            "-I" + config.SRC, os.path.join(config.HARNESS, "harness.c")] + sorted(srcs.values()) + ["-o", exe]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        return False, "compile (harness build) failed:\n" + (r.stdout + r.stderr)[-3000:]
    try:
        t = subprocess.run([exe, vectors, label], capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return False, "harness timed out"
    except OSError as e:
        raise CannotRun("cannot start %s: %s. Run the C stages on a host that may execute freshly built programs." % (exe, e))
    text = (t.stdout + t.stderr).strip()
    if t.returncode < 0 and not text:
        raise CannotRun("%s was killed by signal %d before it printed anything. This host probably does not allow "
                        "freshly built programs to run; use a host that does." % (exe, -t.returncode))
    ok = t.returncode == 0 and re.search(r"^%s\s+ok\s" % re.escape(label), text, re.M) is not None
    return ok, text


def failure_report(kind, text, vectors, label):
    lines = ["Failure kind: %s" % kind, "", text[-6000:], ""]
    m = re.search(r"FAIL \S+ vector (\d+)", text)
    if m:
        ex = subprocess.run([sys.executable, "-m", "nesrecomp.vectors.explain", m.group(1), "--trace", "150",
                             "--vectors", vectors], capture_output=True, text=True, cwd=config.REPO,
                            env=config.subprocess_env())
        lines += ["==== details of the first failing vector (original 6502 behaviour) ====", ex.stdout[-9000:]]
    return "\n".join(lines)


def process(label, args, asm, deps, cc, template, repair_tpl, vectors):
    t0 = time.time()
    res = dict(label=label, status="error", rounds=0, notes="")
    wd, have = make_workdir(args.out, label, deps[label], cc, asm)
    missing = sorted(set(deps[label]) - set(have))
    body_text = read(os.path.join(config.FACTS, label + ".md"))
    prompt = build_prompt(template, label, have, missing, cc, body_text)
    open(os.path.join(wd, "prompt.txt"), "w").write(prompt)
    for rnd in range(1, args.rounds + 1):
        res["rounds"] = rnd
        if args.fake_from:
            for ext in (".c", ".h", ".notes.md"):
                src = os.path.join(args.fake_from, label + ext)
                if os.path.exists(src):
                    shutil.copy(src, os.path.join(wd, "lifted", label + ext))
            rc, msg = 0, "(files copied from %s)" % args.fake_from
        else:
            p = prompt if rnd == 1 else repair_tpl.replace("{LABEL}", label).replace("{CC}", cc).replace(
                "{ROUND}", str(rnd)).replace("{MAX_ROUNDS}", str(args.rounds))
            log("%s: round %d, calling copilot" % (label, rnd))
            rc, msg = run_copilot(args, wd, p, continue_session=rnd > 1)
        open(os.path.join(wd, "agent_round%d.txt" % rnd), "w").write(msg)
        res["usage"] = "\n".join(msg.strip().split("\n")[-8:])   # the CLI's token/credit summary, if printed
        if args.dry_run:
            res["status"] = "dry-run"
            break
        res["agent_exit"] = rc
        cfile = os.path.join(wd, "lifted", label + ".c")
        if not os.path.exists(cfile):
            res["notes"] = "agent produced no lifted/%s.c (exit %s)" % (label, rc)
            open(os.path.join(wd, "failure.txt"), "w").write("Failure kind: missing file\nlifted/%s.c does not exist." % label)
            continue
        ok, text = compile_check(cc, wd, label)
        if not ok:
            open(os.path.join(wd, "failure.txt"), "w").write(failure_report("compile", text, vectors, label))
            res["notes"] = "compile failed"
            continue
        os.makedirs(config.SRC, exist_ok=True)
        os.makedirs(config.NOTES_DIR, exist_ok=True)
        for ext, dest in ((".c", config.SRC), (".h", config.SRC), (".notes.md", config.NOTES_DIR)):
            s = os.path.join(wd, "lifted", label + ext)
            if os.path.exists(s):
                shutil.copy(s, os.path.join(dest, label + ext))
        ok, text = run_harness(cc, label, vectors, asm)
        summary = [l for l in text.split("\n") if l.startswith(label)]
        res["harness"] = summary[0].strip() if summary else text.split("\n")[-1][:120]
        if ok:
            res["status"] = "pass"
            mm = re.search(r"pass (\d+) / (\d+)", res.get("harness", ""))
            res["notes"] = ("%d fuzz vectors hit UB (out-of-domain state)" % (int(mm.group(2)) - int(mm.group(1)))
                            if mm and mm.group(1) != mm.group(2) else "")
            break
        open(os.path.join(wd, "failure.txt"), "w").write(failure_report("test", text, vectors, label))
        res["notes"] = "tests failed"
        res["status"] = "fail"
    else:
        res["status"] = "fail"
    res["seconds"] = round(time.time() - t0)
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("labels", nargs="*", help="default: every routine in config.LABELS")
    ap.add_argument("--out", default=os.path.join(config.WORK, "lift"), help="run directory: work dirs and report")
    ap.add_argument("--cli", default=os.environ.get("COPILOT", "copilot"))
    ap.add_argument("--model", default=os.environ.get("COPILOT_MODEL", config.COPILOT_MODEL),
                    help="default: %s (the project's chosen model)" % config.COPILOT_MODEL)
    ap.add_argument("--effort", default=os.environ.get("COPILOT_EFFORT", config.COPILOT_EFFORT),
                    help="reasoning effort (default: %s)" % config.COPILOT_EFFORT)
    ap.add_argument("--context", default=os.environ.get("COPILOT_CONTEXT", config.COPILOT_CONTEXT),
                    help="context window: default|long_context (default: %s, the 1M window)" % config.COPILOT_CONTEXT)
    ap.add_argument("--rounds", type=int, default=config.LIFT_ROUNDS, help="max attempts per routine (1 + repairs)")
    ap.add_argument("--jobs", type=int, default=config.LIFT_JOBS, help="parallel routines per wave")
    ap.add_argument("--timeout", type=int, default=1200, help="seconds per copilot call")
    ap.add_argument("--max-credits", type=int, default=None)
    ap.add_argument("--vectors", default=os.path.join(config.VECTORS, "vectors_all.bin"))
    ap.add_argument("--dry-run", action="store_true", help="build work directories and show the command; do not call copilot")
    ap.add_argument("--fake-from", default=None, help="copy lifted files from this directory instead of calling copilot "
                    "(tests the harness side of the pipeline without an LLM)")
    args = ap.parse_args()
    args.labels = args.labels or list(config.LABELS)
    args.out = os.path.abspath(args.out)
    os.makedirs(args.out, exist_ok=True)
    if not args.dry_run and not args.fake_from and not shutil.which(args.cli) and not os.path.exists(args.cli):
        sys.exit("copilot CLI not found; use --cli PATH, --dry-run or --fake-from")
    if not args.dry_run and not os.path.exists(args.vectors):
        sys.exit("%s not found: run the record and fuzz stages first" % args.vectors)
    cc = find_cc()
    asm = Asm()
    units.write_units(asm)
    if os.path.exists(os.path.join(config.VECTORS, "vectors.json")):
        units.write_registry()
    todo = [l for l in args.labels if not os.path.exists(os.path.join(config.FACTS, l + ".md"))]
    if todo:
        facts.write_sheets(todo, asm)
    deps = {l: callees_of(asm, l) for l in args.labels}
    template = read(os.path.join(config.PROMPTS, "lift_routine.md"))
    repair_tpl = read(os.path.join(config.PROMPTS, "repair_routine.md"))
    plan = waves(deps, args.labels)
    log("output: %s (lifted C: %s)" % (args.out, config.SRC))
    log("plan: " + " -> ".join("[" + ", ".join(w) + "]" for w in plan))
    results = []
    for w in plan:
        with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
            futs = [ex.submit(process, l, args, asm, deps, cc, template, repair_tpl, args.vectors) for l in w]
            for f in futs:
                try:
                    r = f.result()
                except CannotRun as e:
                    for g in futs:
                        g.cancel()
                    sys.exit("error: %s" % e)
                results.append(r)
                log("%-42s %-8s rounds=%d %s %s" % (r["label"], r["status"], r["rounds"], r.get("harness", ""), r["notes"]))
    json.dump(results, open(os.path.join(args.out, "report.json"), "w"), indent=1)
    with open(os.path.join(args.out, "report.md"), "w") as fh:
        fh.write("| routine | status | rounds | seconds | harness line | notes |\n|---|---|---|---|---|---|\n")
        for r in results:
            fh.write("| %s | %s | %d | %s | %s | %s |\n" % (r["label"], r["status"], r["rounds"], r.get("seconds", ""),
                                                          r.get("harness", ""), r["notes"]))
    log("report: %s" % os.path.join(args.out, "report.md"))
    sys.exit(0 if all(r["status"] in ("pass", "dry-run") for r in results) else 1)


if __name__ == "__main__":
    main()
