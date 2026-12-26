#!/usr/bin/env python3
"""One command line for the whole tier 2 process: Pac-Man 6502 routines lifted to C and checked automatically.

Each stage is a separate script of this directory; this file only chains them with the paths and defaults of
config.py. Stages (run in the order given, default: check record fuzz units lift):
  check    tools present, inputs present, CPU core against nestest (skipped when the nestest files are missing)
  record   play the ROM in the Python machine, record real call vectors       -> <WORK>/vectors/vectors.bin|json
  fuzz     replay check and mutation of the recorded calls                    -> <WORK>/vectors/vectors_all.bin, coverage.json
  units    pacman_units.h, then one fact sheet per routine, then registry.h   -> <WORK>/include_gen, facts, registry.h
  facts    fact sheets only (run again after fuzz: they list coverage)        -> <WORK>/facts/<label>.md
  lift     Copilot CLI writes each routine, the harness checks it, repair     -> <PKG>/src, <PKG>/notes, <out>/report.md
  verify   every lifted routine against the final vectors, no AI call         -> <WORK>/results/final_verification.json|md
  mutate   plant bugs in the lifted C and check that the vectors catch them (slow)
  trace    record the original's whole-program trace, build the lifted program, replay the trace against it
  package  assemble the output package (include, ROUTINE_MAP.md, program/, verification/)
  ref      oracle frame hashes of nrt_test (needs --nrt-test)                 -> <WORK>/ref, platform/golden_frames.json
  platform Copilot CLI writes the playable front end, platform/check_platform.py checks it (--install: into <PKG>)
Stages that run C programs (lift, verify, mutate, trace) need a host that may execute freshly built binaries; they use
the local gcc/clang and fail with a clear message when a binary cannot start. The other stages are plain Python.

usage: python3 tier2.py [options] [stage ...]
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys

import config

STAGES = ("check", "record", "fuzz", "units", "facts", "lift", "verify", "mutate", "trace", "package", "ref", "platform")
DEFAULT_STAGES = ("check", "record", "fuzz", "units", "lift")


def tool(name):
    return os.path.join(config.TOOLS, name)


def run(cmd, args, **kw):
    """Run a command (or just print it with --dry-run); return its exit code."""
    print("$ " + " ".join(cmd), flush=True)
    if args.dry_run:
        return 0
    try:
        return subprocess.run(cmd, **kw).returncode
    except OSError as e:
        print("error: cannot start %s: %s" % (cmd[0], e))
        return 1


def py(script, *rest):
    return [sys.executable, tool(script)] + list(rest)


def stage_check(args):
    bad = 0
    print("python3: %s" % sys.version.split()[0])
    cc = config.find_cc()
    if cc:
        print("C compiler: %s" % cc)
    else:
        print("no C compiler found (set CC): needed by lift, verify, mutate and trace")
        bad += 1
    cli = shutil.which(args.cli)
    if cli:
        out = subprocess.run([cli, "version"], capture_output=True, text=True).stdout.strip().split("\n")[0]
        print("copilot: %s" % out)
    else:
        print("copilot CLI not found (needed for the lift stage)")
    for name, path in (("disassembly", config.ASM), ("RAM names", config.RAM_INC), ("ROM", config.ROM),
                       ("guide", config.GUIDE), ("movie", config.MOVIE)):
        ok = os.path.exists(path)
        print("%-12s %s%s" % (name, path, "" if ok else "  MISSING"))
        bad += not ok
    if os.path.exists(config.NESTEST_ROM) and os.path.exists(config.NESTEST_LOG):
        if run(py("check_nestest.py"), args):
            bad += 1
    else:
        print("nestest files not found (%s): skipping the CPU check" % config.NESTEST_ROM)
    return 1 if bad else 0


def stage_record(args):
    return run(py("record_vectors.py", "--frames", str(args.frames), "--allow-nmi", *args.labels), args)


def stage_fuzz(args):
    return run(py("fuzz_vectors.py", "--borrow", str(args.borrow), "--attempts", str(args.attempts),
                  "--seed", str(args.seed)), args)


def stage_facts(args):
    if args.dry_run:
        print("DRY RUN: would write fact sheets of %d routines to %s" % (len(args.labels), config.FACTS))
        return 0
    import facts
    facts.write_sheets(args.labels)
    return 0


def stage_units(args):
    if args.dry_run:
        print("DRY RUN: would write pacman_units.h, %d fact sheets and registry.h under %s" % (len(args.labels), config.WORK))
        return 0
    import gen_units
    from asm_model import Asm
    asm = Asm()
    gen_units.write_units(asm)
    import facts
    facts.write_sheets(args.labels, asm)
    if not os.path.exists(os.path.join(config.VECTORS, "vectors.json")):
        print("error: %s not found: run the record stage first" % os.path.join(config.VECTORS, "vectors.json"))
        return 1
    gen_units.write_registry()
    return 0


def stage_lift(args):
    cmd = py("lift.py", "--model", args.model, "--effort", args.effort, "--context", args.context,
             "--cli", args.cli)
    if args.jobs:
        cmd += ["--jobs", str(args.jobs)]
    if args.rounds:
        cmd += ["--rounds", str(args.rounds)]
    if args.out:
        cmd += ["--out", args.out]
    if args.dry_run:
        cmd.append("--dry-run")
    if args.fake_from:
        cmd += ["--fake-from", args.fake_from]
    # lift.py has its own --dry-run (it builds the work directories and shows the Copilot command)
    return subprocess.run(cmd + args.labels).returncode


def stage_verify(args):
    return run(py("verify.py", "--labels", " ".join(args.labels), "--jobs", str(args.jobs or 4)), args)


def stage_mutate(args):
    return run([sys.executable, os.path.join(config.HARNESS, "mutate.py")] + args.labels, args)


def stage_trace(args):
    if args.rerecord or not os.path.exists(config.TRACE):
        rc = run(py("record_trace.py", "--frames", str(args.frames), "--out", config.TRACE), args)
        if rc:
            return rc
    else:
        print("reusing %s (use --rerecord to record it again)" % config.TRACE)
    cc = config.find_cc()
    if not cc:
        print("error: no C compiler found (set CC)")
        return 1
    bd = os.path.join(config.BUILD, "trace")
    main_c = os.path.join(bd, "pacman_main.c")
    exe = os.path.join(bd, "trace_test")
    if not args.dry_run:
        os.makedirs(bd, exist_ok=True)
        import gen_units
        gen_units.write_units()
    rc = run(py("gen_trampoline.py", config.SRC, main_c), args)
    if rc:
        return rc
    cmd = [cc] + config.TRACE_FLAGS + ["-I" + config.INCLUDE, "-I" + config.INCLUDE_GEN, "-I" + config.SRC,
                                       "-I" + config.HARNESS, "-I" + bd] + sorted(glob.glob(os.path.join(config.SRC, "*.c"))) \
        + [main_c, os.path.join(config.HARNESS, "trace_test.c"), "-o", exe]
    rc = run(cmd, args)
    if rc:
        return rc
    print("built %s" % exe)
    if args.dry_run:
        print("$ %s %s" % (exe, config.TRACE))
        return 0
    try:
        r = subprocess.run([exe, config.TRACE])
    except OSError as e:
        print("error: cannot start %s: %s. Run the trace stage on a host that may execute freshly built programs." % (exe, e))
        return 1
    if r.returncode < 0:
        print("error: %s was killed by signal %d. This host probably does not allow freshly built programs to run; "
              "use a host that does." % (exe, -r.returncode))
        return 1
    return r.returncode


def stage_package(args):
    return run(py("package.py"), args)


def stage_ref(args):
    if not args.nrt_test:
        print("error: ref needs --nrt-test PATH (nesrecomp1's nrt_test binary, built on a host that may run it)")
        return 1
    return run(py(os.path.join("platform", "ref_frames.py"), "--nrt-test", args.nrt_test), args)


def stage_platform(args):
    cmd = py(os.path.join("platform", "platform_gen.py"), "--model", args.model, "--effort", args.effort,
             "--context", args.context, "--cli", args.cli)
    if args.rounds:
        cmd += ["--rounds", str(args.rounds)]
    if args.install:
        cmd.append("--install")
    if args.fake_from:
        cmd += ["--fake-from", args.fake_from]
    if args.dry_run:
        cmd.append("--dry-run")
    return subprocess.run(cmd).returncode


HANDLERS = dict(ref=stage_ref, platform=stage_platform, check=stage_check, record=stage_record, fuzz=stage_fuzz, units=stage_units, facts=stage_facts,
                lift=stage_lift, verify=stage_verify, mutate=stage_mutate, trace=stage_trace, package=stage_package)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stages", nargs="*", metavar="stage", help="one or more of: %s (default: %s)"
                    % (" ".join(STAGES), " ".join(DEFAULT_STAGES)))
    ap.add_argument("--labels", default=None, help='routines to process, e.g. "sub_E148 sub_D1EB" (default: all %d)'
                    % len(config.LABELS))
    ap.add_argument("--model", default=os.environ.get("COPILOT_MODEL", config.COPILOT_MODEL),
                    help="Copilot model (default: %s)" % config.COPILOT_MODEL)
    ap.add_argument("--effort", default=os.environ.get("COPILOT_EFFORT", config.COPILOT_EFFORT),
                    help="reasoning effort (default: %s)" % config.COPILOT_EFFORT)
    ap.add_argument("--context", default=os.environ.get("COPILOT_CONTEXT", config.COPILOT_CONTEXT),
                    help="context tier: default|long_context (default: %s)" % config.COPILOT_CONTEXT)
    ap.add_argument("--jobs", type=int, default=None, help="routines in parallel (lift default %d, verify 4)" % config.LIFT_JOBS)
    ap.add_argument("--rounds", type=int, default=None, help="attempts per routine, 1 + repairs (default %d)" % config.LIFT_ROUNDS)
    ap.add_argument("--out", default=None, help="run directory of the lift stage (default: <WORK>/lift)")
    ap.add_argument("--dry-run", action="store_true",
                    help="show what would run; lift builds its work directories and prints the Copilot command")
    ap.add_argument("--fake-from", default=None, help="lift: copy lifted files from DIR instead of calling Copilot")
    ap.add_argument("--cli", default=os.environ.get("COPILOT", "copilot"), help="path of the Copilot CLI")
    ap.add_argument("--frames", type=int, default=config.RECORD_FRAMES,
                    help="frames of play for record and trace (default %d, about 8 minutes)" % config.RECORD_FRAMES)
    ap.add_argument("--attempts", type=int, default=config.FUZZ_ATTEMPTS, help="fuzz: mutation attempts per routine")
    ap.add_argument("--borrow", type=int, default=config.FUZZ_BORROW,
                    help="fuzz: seeds borrowed from other calls for routines the recording never reaches")
    ap.add_argument("--seed", type=int, default=1, help="fuzz: random seed")
    ap.add_argument("--nrt-test", default=os.environ.get("NRT_TEST"), help="ref: path of the nrt_test binary")
    ap.add_argument("--install", action="store_true", help="platform: copy a passing front end into the package")
    ap.add_argument("--rerecord", action="store_true", help="trace: record trace.bin again even if it exists")
    args = ap.parse_args()
    for s in args.stages:
        if s not in STAGES:
            ap.error("unknown stage %r (stages: %s)" % (s, " ".join(STAGES)))
    args.labels = args.labels.split() if args.labels else list(config.LABELS)
    unknown = [l for l in args.labels if l not in config.LABELS]
    if unknown:
        ap.error("not routines of config.LABELS: %s" % " ".join(unknown))
    print("work: %s\nreview: %s" % (config.WORK, config.REVIEW))
    for s in args.stages or DEFAULT_STAGES:
        print("=== stage: %s" % s, flush=True)
        rc = HANDLERS[s](args)
        if rc:
            print("stage %s failed (exit %d)" % (s, rc))
            sys.exit(rc)


if __name__ == "__main__":
    main()
