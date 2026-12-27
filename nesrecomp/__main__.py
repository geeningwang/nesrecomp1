"""One command line for the whole process: the 6502 routines of an NES game lifted to readable C and checked automatically.

Five stages, run in this order (default: all five). The game is chosen with NESRECOMP_GAME (default pacman; see
games/<game>/profile.py); paths and defaults are in config.py.
  prepare  copy the disassembly, rebuild the ROM (ca65/ld65), convert the movie, build nes1-run (the emulator, ../nes1),
           self-test (tools, nes1's CPU against the nestest log)
                                                                        -> <OUT>/source/{disassembly,rom,replay}
  tests    record real calls from the movie, generate more calls inside the profile's value ranges (expected results
           from the original 6502 code), then the unit list and one fact sheet per routine
                                                                        -> <WORK>/vectors, <WORK>/facts, <WORK>/include_gen
  lift     the LLM agent (nesrecomp/llm.py: Gemini CLI or Copilot CLI) writes each routine, the harness tests every attempt, repair rounds; routines that already
           pass are kept (--redo lifts them again); then every routine is verified and every failing call triaged;
           calls the triage finds probably real get --triage-rounds automatic repair passes
                                                                        -> <PKG>/src, <PKG>/notes, <WORK>/results/triage.md
           The stage passes when no routine fails a real call and every failing generated call is `impossible` by a
           reviewed verdict in games/<game>/verdicts.json (see check/triage.py).
  check    every routine against all calls, the whole-program trace replay; --mutate adds the mutation test
                                                                        -> <WORK>/results, <WORK>/trace.bin
  package  assemble the output folder (include, ROUTINE_MAP.md, program/, verification/); --frontend also lets the
           LLM agent write the playable front end (until the shared runtime replaces it, roadmap L2)
All 6502 emulation runs in nes1 (decision D8): tests records the movie and replays calls in nes1-run, lift's triage and
check replay calls and the trace there. Stages that run built programs (prepare, tests, lift, check) need a host that may
execute freshly built binaries; they use the local
gcc/clang and fail with a clear message when a binary cannot start. Every step is also a module that can be run alone,
e.g. python3 -m nesrecomp.vectors.fuzz, python3 -m nesrecomp.check.triage.

usage: python3 -m nesrecomp [options] [stage ...]
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time

from nesrecomp import config, llm

STAGES = ("prepare", "tests", "lift", "check", "package")
DEFAULT_STAGES = STAGES
OLD_STAGES = {"check (nestest)": "prepare", "record": "tests", "fuzz": "tests", "units": "tests", "facts": "tests",
              "verify": "lift (and check)", "trace": "check", "mutate": "check --mutate",
              "platform": "package --frontend"}


class Tee:
    """Write to the terminal and to a stage log at the same time."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for st in self.streams:
            st.write(text)
            st.flush()
        return len(text)

    def flush(self):
        for st in self.streams:
            st.flush()


def stream(cmd, **kw):
    """Run a command, passing its output (stdout and stderr) through our stdout, so it reaches the stage log; exit code."""
    kw.setdefault("cwd", config.REPO)
    kw.setdefault("env", config.subprocess_env())
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, errors="replace",
                         **kw)
    for line in p.stdout:
        sys.stdout.write(line)
    return p.wait()


def run(cmd, args, **kw):
    """Run a command (or just print it with --dry-run); return its exit code."""
    print("$ " + " ".join(cmd), flush=True)
    if args.dry_run:
        return 0
    try:
        return stream(cmd, **kw)
    except OSError as e:
        print("error: cannot start %s: %s" % (cmd[0], e))
        return 1


def copy_and_build_inputs(args):
    """Copy the disassembly, rebuild the ROM, copy and convert the movie."""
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


def build_nes1(args):
    """Build nes1-run (nes1's core and headless tool) with CMake, unless NESRECOMP_NES1_RUN names one."""
    if os.environ.get("NESRECOMP_NES1_RUN"):
        print("nes1-run: %s (NESRECOMP_NES1_RUN)" % config.NES1_RUN)
        return 0
    core = os.path.join(config.NES1, "core")
    if not os.path.isdir(core):
        print("error: %s not found (nes1, the emulator). Clone https://github.com/geeningwang/nes1 next to this repository "
              "or set NESRECOMP_NES1." % core)
        return 1
    if not shutil.which("cmake"):
        print("cmake not found: cannot build nes1-run")
        return 0 if os.path.exists(config.NES1_RUN) else 1
    if not os.path.exists(os.path.join(config.NES1_BUILD, "CMakeCache.txt")):
        rc = run(["cmake", "-S", core, "-B", config.NES1_BUILD, "-DCMAKE_BUILD_TYPE=Release"], args)
        if rc:
            return rc
    return run(["cmake", "--build", config.NES1_BUILD, "-j4", "--target", "nes1-run"], args)


def self_test(args):
    """Tools and inputs present; nes1's CPU against the nestest log."""
    bad = 0
    print("python3: %s" % sys.version.split()[0])
    cc = config.find_cc()
    if cc:
        print("C compiler: %s" % cc)
    else:
        print("no C compiler found (set CC): needed by lift and check")
        bad += 1
    why = llm.problem(args)
    if why:
        print("LLM agent: %s (needed by the lift stage)" % why)
    else:
        try:
            out = subprocess.run([args.cli, "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            out = "?"
        print("LLM agent: %s %s, model %s" % (args.llm, out.split("\n")[-1] if out else "", args.model))
    for name, path in (("disassembly", config.ASM), ("RAM names", config.RAM_INC), ("ROM", config.ROM),
                       ("guide", config.GUIDE), ("movie", config.MOVIE), ("nes1-run", config.NES1_RUN)):
        ok = os.path.exists(path)
        print("%-12s %s%s" % (name, path, "" if ok else "  MISSING"))
        bad += not ok
    if all(os.path.exists(p) for p in (config.NESTEST_ROM, config.NESTEST_LOG, config.NESTEST_CHECK, config.NES1_RUN)):
        out = os.path.join(config.WORK, "nestest")
        if not args.dry_run:
            shutil.rmtree(out, ignore_errors=True)
        if run([config.NES1_RUN, config.NESTEST_ROM, "--dump", out, "--init-pc", "C000", "--frames", "1",
                "--trace-frames", "1", "--digest"], args) \
                or run([sys.executable, config.NESTEST_CHECK, os.path.join(out, "trace_f000001.txt"),
                        "--log", config.NESTEST_LOG], args):
            print("nes1's CPU check failed (or nes1-run cannot start on this host)")
            bad += 1
    else:
        print("nestest files or nes1-run not found (%s): skipping the CPU check" % config.NESTEST_ROM)
    return 1 if bad else 0



def whole_program_trace(args):
    """Record the original's whole-program trace (once), build the lifted program, replay the trace against it."""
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
        rc = stream([exe, config.TRACE])
    except OSError as e:
        print("error: cannot start %s: %s. Run the check stage on a host that may execute freshly built programs." % (exe, e))
        return 1
    if rc < 0:
        print("error: %s was killed by signal %d. This host probably does not allow freshly built programs to run; "
              "use a host that does." % (exe, -rc))
        return 1
    return rc


def llm_front_end(args):
    """The front end written by the LLM agent (until the shared runtime of roadmap step L2 replaces it)."""
    cmd = config.module_cmd("frontend.generate", *llm.forward(args))
    if args.rounds:
        cmd += ["--rounds", str(args.rounds)]
    if args.install:
        cmd.append("--install")
    if args.fake_from:
        cmd += ["--fake-from", args.fake_from]
    if args.dry_run:
        cmd.append("--dry-run")
    print("$ " + " ".join(cmd), flush=True)
    return stream(cmd)


def stage_prepare(args):
    return copy_and_build_inputs(args) or build_nes1(args) or self_test(args)


def stage_tests(args):
    rc = run(config.module_cmd("vectors.record", "--frames", args.frames, "--allow-nmi", *args.labels), args)
    if rc:
        return rc
    rc = run(config.module_cmd("vectors.fuzz", "--borrow", args.borrow, "--attempts", args.attempts, "--seed", args.seed),
             args)
    if rc:
        return rc
    if args.dry_run:
        print("DRY RUN: would write pacman_units.h, registry.h and %d fact sheets under %s" % (len(args.labels), config.WORK))
        return 0
    from nesrecomp.lift import facts, units
    from nesrecomp.machine.asm_model import Asm
    asm = Asm()
    units.write_units(asm)
    units.write_registry()
    facts.write_sheets(args.labels, asm)      # after fuzz, so every sheet lists the coverage
    return 0


def lift_cmd(args, *extra):
    cmd = config.module_cmd("lift.lift", *llm.forward(args), *extra)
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
    return cmd


def verify(args):
    return run(config.module_cmd("check.verify", "--labels", " ".join(args.labels), "--jobs", args.jobs or 4), args)


def triage(args):
    cmd = config.module_cmd("check.triage", "--labels", " ".join(args.labels))
    if args.draft:
        cmd += ["--draft"] + llm.forward(args)
    return run(cmd, args)


def stage_lift(args):
    # lift.lift has its own --dry-run (it builds the work directories and shows the Copilot command)
    cmd = lift_cmd(args, *(["--redo"] if args.redo else []), *args.labels)
    print("$ " + " ".join(cmd), flush=True)
    rc = stream(cmd)
    if args.dry_run:
        return rc
    # lift.lift exits 1 when a routine is still failing after its rounds: the verification and the triage decide
    for n in range(args.triage_rounds + 1):
        rc = verify(args)
        if rc not in (0, 1):
            return rc
        rc = triage(args)
        if rc == 0:
            print("lift: every routine passes (no real failure; every failing generated call impossible by a verdict)")
            return 0
        tri = config.TRIAGE_JSON
        probably = os.path.exists(tri) and any(c["verdict"] == "probably-real"
                                               for r in json.load(open(tri))["routines"].values() for c in r["calls"])
        if not probably or n == args.triage_rounds:
            break
        print("=== lift: repair pass %d of %d for calls the triage finds probably real" % (n + 1, args.triage_rounds))
        cmd = lift_cmd(args, "--repair-from", tri, *args.labels)
        print("$ " + " ".join(cmd), flush=True)
        stream(cmd)
    print("lift: not every routine passes yet; see %s. Repair the real failures, or review the proposals in %s and add "
          "them to %s, then run `tests` and `lift` again." % (config.TRIAGE_MD,
                                                             os.path.join(config.RESULTS, "verdicts_proposed.json"),
                                                             config.VERDICTS_FILE))
    return 1


def stage_check(args):
    rc = verify(args)
    if rc:
        return rc
    rc = whole_program_trace(args)
    if rc:
        return rc
    if args.mutate:
        return run(config.module_cmd("check.mutate", *args.labels), args)
    return 0


def stage_package(args):
    rc = run(config.module_cmd("package"), args)
    if rc or not args.frontend:
        return rc
    return llm_front_end(args)


HANDLERS = dict(prepare=stage_prepare, tests=stage_tests, lift=stage_lift, check=stage_check, package=stage_package)


def main():
    ap = argparse.ArgumentParser(prog="python3 -m nesrecomp", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stages", nargs="*", metavar="stage", help="one or more of: %s (default: %s)"
                    % (" ".join(STAGES), " ".join(DEFAULT_STAGES)))
    ap.add_argument("--labels", default=None, help='routines to process, e.g. "sub_E148 sub_D1EB" (default: all %d)'
                    % len(config.LABELS))
    llm.add_arguments(ap)
    ap.add_argument("--jobs", type=int, default=None, help="routines in parallel (lift default %d, verification 4)" % config.LIFT_JOBS)
    ap.add_argument("--rounds", type=int, default=None, help="attempts per routine, 1 + repairs (default %d)" % config.LIFT_ROUNDS)
    ap.add_argument("--out", default=None, help="run directory of the lift stage (default: <WORK>/lift)")
    ap.add_argument("--dry-run", action="store_true",
                    help="show what would run; lift builds its work directories and prints the Copilot command")
    ap.add_argument("--fake-from", default=None, help="lift: copy lifted files from DIR instead of calling the agent")
    ap.add_argument("--frames", type=int, default=config.RECORD_FRAMES,
                    help="frames of the movie for tests and the trace of check (default %d; 0 = the whole movie)"
                    % config.RECORD_FRAMES)
    ap.add_argument("--attempts", type=int, default=config.FUZZ_ATTEMPTS, help="tests: generation attempts per routine")
    ap.add_argument("--borrow", type=int, default=config.FUZZ_BORROW,
                    help="tests: seeds borrowed from other calls for routines the recording never reaches")
    ap.add_argument("--seed", type=int, default=1, help="tests: random seed of the generator")
    ap.add_argument("--redo", action="store_true", help="lift: lift again routines that already pass")
    ap.add_argument("--triage-rounds", type=int, default=config.TRIAGE_ROUNDS,
                    help="lift: automatic repair passes for calls the triage finds probably real (default %d)"
                    % config.TRIAGE_ROUNDS)
    ap.add_argument("--draft", action="store_true", help="lift: let the LLM agent draft the reasons of the triage proposals")
    ap.add_argument("--mutate", action="store_true", help="check: also run the mutation test (hours)")
    ap.add_argument("--rerecord", action="store_true", help="check: record trace.bin again even if it exists")
    ap.add_argument("--frontend", action="store_true",
                    help="package: let the LLM agent write the front end (until the shared runtime replaces it)")
    ap.add_argument("--install", action="store_true", help="package --frontend: copy a passing front end into the package")
    args = llm.finish_arguments(ap.parse_args())
    for s in args.stages:
        if s not in STAGES:
            old = {k.split()[0]: v for k, v in OLD_STAGES.items()}.get(s)
            ap.error("unknown stage %r (stages: %s)%s" % (s, " ".join(STAGES),
                                                         "; %r is now part of: %s" % (s, old) if old else ""))
    args.labels = args.labels.split() if args.labels else list(config.LABELS)
    unknown = [l for l in args.labels if l not in config.LABELS]
    if unknown:
        ap.error("not routines of LABELS in %s: %s" % (config.PROFILE, " ".join(unknown)))
    print("game: %s\nwork: %s\nout: %s" % (config.GAME, config.WORK, config.OUT))
    terminal = sys.stdout
    for s in args.stages or DEFAULT_STAGES:
        # every stage's output (with that of the programs it runs) also goes to <WORK>/logs/<n>_<stage>.log; the package
        # stage copies the logs into the output folder (verification/reports/)
        os.makedirs(config.LOGS, exist_ok=True)
        path = os.path.join(config.LOGS, "%d_%s.log" % (STAGES.index(s) + 1, s))
        with open(path, "w", encoding="utf-8") as log:
            sys.stdout = Tee(terminal, log)
            try:
                print("=== stage: %s   %s   %s" % (s, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                  " ".join(sys.argv)), flush=True)
                rc = HANDLERS[s](args)
                if rc:
                    print("stage %s failed (exit %d)" % (s, rc))
            finally:
                sys.stdout = terminal
        if rc:
            sys.exit(rc)


if __name__ == "__main__":
    main()
