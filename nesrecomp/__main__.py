"""One command line for the whole process: the 6502 routines of an NES game lifted to readable C and checked automatically.

Each stage is a module of this package; this file only chains them with the paths and defaults of config.py (the game is
chosen with NESRECOMP_GAME, default pacman; see games/<game>/profile.py). Stages (run in the order given, default:
check record fuzz units lift):
  prepare  copy the disassembly, rebuild the ROM (needs ca65/ld65), convert the movie   -> <OUT>/source/{disassembly,rom,replay}
  check    tools present, inputs present, CPU core against nestest (skipped when the nestest files are missing)
  record   play the ROM in the Python machine, record real call vectors       -> <WORK>/vectors/vectors.bin|json
  fuzz     replay check and mutation of the recorded calls                    -> <WORK>/vectors/vectors_all.bin, coverage.json
  units    pacman_units.h, then one fact sheet per routine, then registry.h   -> <WORK>/include_gen, facts, registry.h
  facts    fact sheets only (run again after fuzz: they list coverage)        -> <WORK>/facts/<label>.md
  lift     Copilot CLI writes each routine, the harness checks it, repair     -> <PKG>/src, <PKG>/notes, <run dir>/report.md
  verify   every lifted routine against the final vectors, no AI call         -> <WORK>/results/final_verification.json|md
  mutate   plant bugs in the lifted C and check that the vectors catch them (slow)
  trace    record the original's whole-program trace, build the lifted program, replay the trace against it
  package  assemble the output package (include, ROUTINE_MAP.md, program/, verification/)
  platform Copilot CLI writes the playable front end, frontend/check.py checks it (--install: into <PKG>)
Stages that run C programs (lift, verify, mutate, trace) need a host that may execute freshly built binaries; they use
the local gcc/clang and fail with a clear message when a binary cannot start. The other stages are plain Python.

usage: python3 -m nesrecomp [options] [stage ...]
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys

from nesrecomp import config

STAGES = ("prepare", "check", "record", "fuzz", "units", "facts", "lift", "verify", "mutate", "trace", "package", "platform")
DEFAULT_STAGES = ("check", "record", "fuzz", "units", "lift")


def run(cmd, args, **kw):
    """Run a command (or just print it with --dry-run); return its exit code."""
    print("$ " + " ".join(cmd), flush=True)
    if args.dry_run:
        return 0
    kw.setdefault("cwd", config.REPO)
    kw.setdefault("env", config.subprocess_env())
    try:
        return subprocess.run(cmd, **kw).returncode
    except OSError as e:
        print("error: cannot start %s: %s" % (cmd[0], e))
        return 1


def stage_prepare(args):
    src, dst = config.DISASSEMBLY_ORIG, config.DISASM_DIR
    if not os.path.isdir(src):
        print("error: %s not found (the disassembly of %s). Clone https://github.com/geeningwang/NES-Games-Disassembly "
              "next to this repository or set NESRECOMP_DISASSEMBLY." % (src, config.DISPLAY_NAME))
        return 1
    print("copy %s -> %s" % (src, dst))
    if not args.dry_run:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)

    # the ROM: rebuild with ca65/ld65, or keep an existing one
    missing = [t for t in ("ca65", "ld65") if not shutil.which(t)
               and not (os.name == "nt" and os.path.exists(os.path.join(src, t + ".exe")))]
    if missing:
        print("cannot rebuild the ROM: %s not found (install cc65: https://cc65.github.io)" % " and ".join(missing))
        if os.path.exists(config.ROM):
            print("using the existing %s" % config.ROM)
        else:
            print("error: %s does not exist either" % config.ROM)
            return 1
    else:
        rc = run(config.module_cmd("prepare.build_rom", config.DISASSEMBLY_DIR, "--disasm", config.DEPS_DISASSEMBLY,
                                   "--out", config.ROM_DIR, "--flat"), args)
        if rc:
            return rc

    # the movie and its converted input file
    misc = os.path.join(dst, "_misc")
    movies = sorted(glob.glob(os.path.join(misc, "*.fm2")))
    movie = os.path.join(misc, config.MOVIE_NAME)
    if not os.path.exists(movie):
        if len(movies) != 1 and not args.dry_run:
            print("error: %s not found and %s holds %d .fm2 files" % (movie, misc, len(movies)))
            return 1
        movie = movies[0] if movies else movie
    print("copy %s -> %s" % (movie, config.MOVIE))
    if not args.dry_run:
        os.makedirs(config.REPLAY_DIR, exist_ok=True)
        shutil.copy2(movie, config.MOVIE)
    return run(config.module_cmd("prepare.make_input", config.MOVIE, "--rom", config.ROM, "--output", config.INPUT,
                                 "--frames", config.INPUT_FRAMES), args)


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
        if run(config.module_cmd("check.nestest"), args):
            bad += 1
    else:
        print("nestest files not found (%s): skipping the CPU check" % config.NESTEST_ROM)
    return 1 if bad else 0


def stage_record(args):
    return run(config.module_cmd("vectors.record", "--frames", args.frames, "--allow-nmi", *args.labels), args)


def stage_fuzz(args):
    return run(config.module_cmd("vectors.fuzz", "--borrow", args.borrow, "--attempts", args.attempts,
                                 "--seed", args.seed), args)


def stage_facts(args):
    if args.dry_run:
        print("DRY RUN: would write fact sheets of %d routines to %s" % (len(args.labels), config.FACTS))
        return 0
    from nesrecomp.lift import facts
    facts.write_sheets(args.labels)
    return 0


def stage_units(args):
    if args.dry_run:
        print("DRY RUN: would write pacman_units.h, %d fact sheets and registry.h under %s" % (len(args.labels), config.WORK))
        return 0
    from nesrecomp.lift import facts, units
    from nesrecomp.machine.asm_model import Asm
    asm = Asm()
    units.write_units(asm)
    facts.write_sheets(args.labels, asm)
    if not os.path.exists(os.path.join(config.VECTORS, "vectors.json")):
        print("error: %s not found: run the record stage first" % os.path.join(config.VECTORS, "vectors.json"))
        return 1
    units.write_registry()
    return 0


def stage_lift(args):
    cmd = config.module_cmd("lift.lift", "--model", args.model, "--effort", args.effort, "--context", args.context,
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
    # lift.lift has its own --dry-run (it builds the work directories and shows the Copilot command)
    return subprocess.run(cmd + args.labels, cwd=config.REPO, env=config.subprocess_env()).returncode


def stage_verify(args):
    return run(config.module_cmd("check.verify", "--labels", " ".join(args.labels), "--jobs", args.jobs or 4), args)


def stage_mutate(args):
    return run(config.module_cmd("check.mutate", *args.labels), args)


def stage_trace(args):
    if args.rerecord or not os.path.exists(config.TRACE):
        rc = run(config.module_cmd("vectors.trace", "--frames", args.frames, "--out", config.TRACE), args)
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
        from nesrecomp.lift import units
        units.write_units()
    rc = run(config.module_cmd("lift.trampoline", config.SRC, main_c), args)
    if rc:
        return rc
    cmd = [cc] + config.TRACE_FLAGS + ["-I" + d for d in config.INCLUDE_DIRS] \
        + ["-I" + config.INCLUDE_GEN, "-I" + config.SRC, "-I" + config.HARNESS, "-I" + bd] \
        + sorted(glob.glob(os.path.join(config.SRC, "*.c"))) \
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
    return run(config.module_cmd("package"), args)


def stage_platform(args):
    cmd = config.module_cmd("frontend.generate", "--model", args.model, "--effort", args.effort,
                            "--context", args.context, "--cli", args.cli)
    if args.rounds:
        cmd += ["--rounds", str(args.rounds)]
    if args.install:
        cmd.append("--install")
    if args.fake_from:
        cmd += ["--fake-from", args.fake_from]
    if args.dry_run:
        cmd.append("--dry-run")
    return subprocess.run(cmd, cwd=config.REPO, env=config.subprocess_env()).returncode


HANDLERS = dict(prepare=stage_prepare, platform=stage_platform, check=stage_check, record=stage_record, fuzz=stage_fuzz,
                units=stage_units, facts=stage_facts, lift=stage_lift, verify=stage_verify, mutate=stage_mutate,
                trace=stage_trace, package=stage_package)


def main():
    ap = argparse.ArgumentParser(prog="python3 -m nesrecomp", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stages", nargs="*", metavar="stage", help="one or more of: %s (default: %s)"
                    % (" ".join(STAGES), " ".join(DEFAULT_STAGES)))
    ap.add_argument("--labels", default=None, help='routines to process, e.g. "sub_E148 sub_D1EB" (default: all %d)'
                    % len(config.LABELS))
    ap.add_argument("--model", default=os.environ.get("COPILOT_MODEL", config.COPILOT_MODEL),
                    help="Copilot model (default: %s)" % config.COPILOT_MODEL)
    ap.add_argument("--effort", default=os.environ.get("COPILOT_EFFORT", config.COPILOT_EFFORT),
                    help="reasoning effort (default: %s)" % config.COPILOT_EFFORT)
    ap.add_argument("--context", default=os.environ.get("COPILOT_CONTEXT", config.COPILOT_CONTEXT),
                    help="context window: default|long_context (default: %s)" % config.COPILOT_CONTEXT)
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
    ap.add_argument("--install", action="store_true", help="platform: copy a passing front end into the package")
    ap.add_argument("--rerecord", action="store_true", help="trace: record trace.bin again even if it exists")
    args = ap.parse_args()
    for s in args.stages:
        if s not in STAGES:
            ap.error("unknown stage %r (stages: %s)" % (s, " ".join(STAGES)))
    args.labels = args.labels.split() if args.labels else list(config.LABELS)
    unknown = [l for l in args.labels if l not in config.LABELS]
    if unknown:
        ap.error("not routines of LABELS in %s: %s" % (config.PROFILE, " ".join(unknown)))
    print("game: %s\nwork: %s\nout: %s" % (config.GAME, config.WORK, config.OUT))
    for s in args.stages or DEFAULT_STAGES:
        print("=== stage: %s" % s, flush=True)
        rc = HANDLERS[s](args)
        if rc:
            print("stage %s failed (exit %d)" % (s, rc))
            sys.exit(rc)


if __name__ == "__main__":
    main()
