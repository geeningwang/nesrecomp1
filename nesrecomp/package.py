"""Assemble the review package (config.PKG) from the lifted code, the generated main loop and the verification results.

Writes only the files it owns: include/ (the four headers), ROUTINE_MAP.md (original label to C function, instruction
count and vectors passed), program/ (the generated pacman_main.c, main.h, trace_test.c, build_and_test.sh and
trace.bin.gz from <WORK>/trace.bin when it exists) and verification/ (final_verification.json|md and the
triage, triage.json|md, when they exist) and verification/reports/ (the stage logs of <WORK>/logs, the lift report,
the test-call coverage, the LLM usage summary). The lifted src/ and
notes/ are written by lift/lift.py. It never touches platform/, web/, assets/, README*.md or the Makefile of the package.

usage: python3 -m nesrecomp.package [--verification FILE] [--out DIR]
       defaults: <WORK>/results/final_verification.json, config.PKG
"""
import argparse
import glob
import gzip
import json
import os
import re
import shutil
import subprocess
import sys

from nesrecomp import config
from nesrecomp.machine.asm_model import Asm

BUILD_AND_TEST = """#!/bin/bash
# Build the whole program from src/ and replay the recorded trace of the original game against it.
#   program/build_and_test.sh
# Needs gcc or clang (CC=clang to choose). The result is "PASS: 4695341 events and 35975 frames reproduced".
# Use a host that may run freshly built programs.
set -e
cd "$(dirname "$0")/.."
CC="${CC:-gcc}"
[ -f program/trace.bin ] || gunzip -c program/trace.bin.gz > program/trace.bin
# -fno-sanitize=bounds: g.ppu_buffer and a few other fields are views into the 2 KB RAM image, and the original
# code indexes past the nominal length of such a field into the next one.
$CC %(flags)s -Iinclude -Isrc -Iprogram src/*.c program/pacman_main.c program/trace_test.c \\
    -o program/trace_test
echo "built program/trace_test"
./program/trace_test program/trace.bin
"""


def first_function(path):
    """Name of the main (non-static, non-adapter) function(s) defined in a lifted .c file."""
    names = []
    for line in open(path):
        m = re.match(r"^(?:[A-Za-z_][\w \*]*?)\s+\*?(\w+)\s*\([^;]*\)\s*\{\s*$", line)
        if m and not line.startswith(("static", "typedef", "enum")) and not m.group(1).startswith("adapter_") \
                and m.group(1) not in ("if", "while", "for", "switch"):
            names.append(m.group(1))
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verification", default=os.path.join(config.RESULTS, "final_verification.json"))
    ap.add_argument("--out", default=config.PKG)
    args = ap.parse_args()
    asm = Asm()
    rows = {}
    if os.path.exists(args.verification):
        rows = {r["label"]: r for r in json.load(open(args.verification))}
    else:
        print("warning: %s not found (run the lift or check stage); vectors passed will be '-'" % args.verification)
    out = os.path.abspath(args.out)
    for sub in ("include", "program", "verification"):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
    for h in (config.RAM_HEADER, "nes_io.h", "nes_platform.h"):
        shutil.copy(config.include_file(h), os.path.join(out, "include", h))
    gen = os.path.join(config.INCLUDE_GEN, "pacman_units.h")
    if not os.path.exists(gen):
        sys.exit("%s not found: run the tests stage first" % gen)
    shutil.copy(gen, os.path.join(out, "include", "pacman_units.h"))

    labels = sorted(f[:-2] for f in os.listdir(config.SRC) if f.endswith(".c"))
    table = []
    total_lines = 0
    for l in labels:
        src = os.path.join(config.SRC, l + ".c")
        total_lines += sum(1 for _ in open(src))
        addr = asm.labels.get(l)
        size = len(asm.closure(addr)[0]) if addr is not None else 0
        table.append((addr or 0, l, first_function(src), size, rows.get(l, {})))
    table.sort()
    with open(os.path.join(out, "ROUTINE_MAP.md"), "w") as fh:
        fh.write("# Routine map: original label to C function\n\n")
        fh.write("One row per lifted unit (the original routine plus any jump-table handlers it dispatches to). "
                 "The C file is in `src/`, the author's notes (signature rationale, name evidence, unverified items) "
                 "in `notes/`. `vectors passed` is the unit-level test (real calls from the recorded play plus "
                 "generated ones, compared with the original 6502 code).\n\n")
        fh.write("| CPU address | asm label | C function(s) | instructions | vectors passed | file |\n|---|---|---|---|---|---|\n")
        for addr, l, fns, size, r in table:
            vec = "%d / %d" % (r["passed"], r["total"]) if r else "-"
            fh.write("| `$%04X` | `%s` | %s | %d | %s | [src/%s.c](src/%s.c) |\n" % (
                addr, l, ", ".join("`%s`" % f for f in fns) or "-", size, vec, l, l))

    prog = os.path.join(out, "program")
    subprocess.run(config.module_cmd("lift.trampoline", config.SRC, os.path.join(prog, "pacman_main.c")), check=True,
                   cwd=config.REPO, env=config.subprocess_env())
    for f in ("main.h", "trace_test.c"):
        shutil.copy(os.path.join(config.HARNESS, f), os.path.join(prog, f))
    script = os.path.join(prog, "build_and_test.sh")
    with open(script, "w") as fh:
        fh.write(BUILD_AND_TEST % dict(flags=" ".join(config.TRACE_FLAGS)))
    os.chmod(script, 0o755)
    if os.path.exists(config.TRACE):
        with open(config.TRACE, "rb") as fi, gzip.GzipFile(os.path.join(prog, "trace.bin.gz"), "wb", 9, mtime=0) as fo:
            shutil.copyfileobj(fi, fo)
    else:
        print("warning: %s not found (run the check stage); program/trace.bin.gz not written" % config.TRACE)

    for f in ("final_verification.json", "final_verification.md", "triage.json", "triage.md", "verdicts_proposed.json"):
        s = os.path.join(os.path.dirname(args.verification), f)
        if os.path.exists(s):
            shutil.copy(s, os.path.join(out, "verification", f))
    # the evidence of the run: stage logs, the lift report, the test-call coverage, the LLM usage; everything in the
    # output folder except docs/ is written by this repository's tools
    rep = os.path.join(out, "verification", "reports")
    os.makedirs(rep, exist_ok=True)
    for src, name in [(p, os.path.basename(p)) for p in sorted(glob.glob(os.path.join(config.LOGS, "*.log")))] + [
            (os.path.join(config.WORK, "lift", "report.md"), "lift_report.md"),
            (os.path.join(config.WORK, "lift", "report.json"), "lift_report.json"),
            (os.path.join(config.VECTORS, "coverage.json"), "vector_coverage.json"),
            (os.path.join(config.VECTORS, "vectors.json"), "vectors_recorded.json")]:
        if os.path.exists(src):
            shutil.copy(src, os.path.join(rep, name))
    if os.path.exists(config.LLM_LOG):
        from nesrecomp import llm
        with open(os.path.join(rep, "llm_usage.txt"), "w") as fh:
            fh.write(llm.summary() + "\n")
    print("package: %d units, %d lines of C -> %s" % (len(labels), total_lines, out))


if __name__ == "__main__":
    main()
