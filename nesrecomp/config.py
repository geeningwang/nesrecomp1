"""Generic paths and defaults of the toolchain, plus the game profile.

The other modules import from here and never build paths of their own.

Game: environment variable NESRECOMP_GAME (default "pacman") selects `games/<game>/profile.py`. It is imported by file path
and every public name of it (SLUG, LABELS, DOMAIN, NOTES, ...) is re-exported from this module.

Output root `OUT`: environment variable NESRECOMP_OUT, default `<parent of the repository>/<SLUG>_review`:
    source/disassembly/   the game's disassembly (copied by the prepare stage)
    source/rom/           game.nes (+ game.dbg, game.map, rom_info.json, build.log)
    source/replay/        the movie (.fm2) and the converted input file
    lifted_c/             the package `PKG`: src/ notes/ include/ program/ platform/ web/ assets/ Makefile ROUTINE_MAP.md verification/
    docs/                 the reader's guide to the disassembly (`GUIDE`)
Input `DEPS_DISASSEMBLY`: the clone of https://github.com/geeningwang/NES-Games-Disassembly, environment variable
NESRECOMP_DISASSEMBLY, default `<parent of the repository>/NES-Games-Disassembly`.
Scratch data (vectors, fact sheets, harness builds, results) go to `WORK`: environment variable NESRECOMP_WORK, default
`<repository>/out/<SLUG>`; never committed. The lifted C goes straight to the package (`SRC`, `NOTES_DIR`).
"""
import importlib.util
import os
import shutil
import sys

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(PACKAGE_DIR)

# --- the game profile ------------------------------------------------------------------------------------------------
GAME = os.environ.get("NESRECOMP_GAME") or "pacman"
GAMES = os.path.join(REPO, "games")
GAME_DIR = os.path.join(GAMES, GAME)
PROFILE = os.path.join(GAME_DIR, "profile.py")


def _load_profile():
    if not os.path.isfile(PROFILE):
        sys.exit("error: no game profile %s (NESRECOMP_GAME=%s; games: %s)" % (
            PROFILE, GAME, " ".join(sorted(d for d in os.listdir(GAMES) if os.path.isfile(os.path.join(GAMES, d, "profile.py"))))
            if os.path.isdir(GAMES) else "none"))
    spec = importlib.util.spec_from_file_location("nesrecomp_profile_" + GAME, PROFILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_profile = _load_profile()
globals().update({k: v for k, v in vars(_profile).items() if not k.startswith("_")})

# --- names the toolchain generates for the game (roadmap L4: derived from the profile, overridable there) ---------------
UNITS_HEADER = globals().get("UNITS_HEADER") or SLUG + "_units.h"     # enum of the tail units' addresses
RUN_FUNCTION = globals().get("RUN_FUNCTION") or SLUG + "_run"         # the trampoline: runs the game from the reset unit
MAIN_C = globals().get("MAIN_C") or SLUG + "_main.c"                  # the generated file that holds it
GAME_CONFIG_H = "game_config.h"   # generated: RAM header, scratch range and run function for the generic harness C
# The NMI wait loop: `LDA <NMI_WAIT_RAM> / <NMI_WAIT_BRANCH> back`. BNE (Pac-Man): the main code sets the variable and
# waits until the NMI clears it; BEQ (Mappy): the NMI sets it and the main code waits until it is nonzero.
NMI_WAIT_BRANCH = globals().get("NMI_WAIT_BRANCH") or "BNE"


def cpu_rom(path=None):
    """The cartridge's PRG as the CPU sees it at $8000-$FFFF (32 KB; a 16 KB image is mirrored), from the iNES file.
    Mapper 0 only (banked games come with roadmap L7). Index with addr - 0x8000."""
    data = open(path or ROM, "rb").read()
    prg = data[16:16 + data[4] * 0x4000]
    if len(prg) == 0x4000:
        prg = prg + prg
    if len(prg) != 0x8000:
        raise ValueError("%s: %d KB of PRG; only 16 or 32 KB (mapper 0) are supported" % (path or ROM, len(prg) // 1024))
    return prg

# --- triage verdicts -------------------------------------------------------------------------------------------------
# games/<game>/verdicts.json holds the verdicts of the triage (check/triage.py): "this input of this routine never has
# these values in the game", with the reason. Only verdicts with "reviewed": true count. Each one narrows the value range
# the test generator may use for that input (LOCAL_DOMAIN for RAM bytes, REG_DOMAIN for A/X/Y), so the next `tests` run
# no longer makes such calls, and the triage marks old calls outside the range as impossible.
VERDICTS_FILE = os.path.join(GAME_DIR, "verdicts.json")
REG_NAMES = ("A", "X", "Y")


def parse_input(text):
    """'$0089' -> ('ram', 0x89); 'A'/'X'/'Y' -> ('reg', 0/1/2)."""
    t = text.strip().upper()
    if t in REG_NAMES:
        return "reg", REG_NAMES.index(t)
    if t.startswith("$"):
        a = int(t[1:], 16)
        if 0 <= a < 0x800:
            return "ram", a
    raise ValueError("bad verdict input %r (use $XXXX for RAM below $0800, or A, X, Y)" % text)


def parse_values(text):
    """'0-3', '$00-$03', '0,2,4' or '0-3,8' -> a frozenset of byte values."""
    out = set()
    for part in str(text).split(","):
        part = part.strip().replace("$", "0x")
        if not part:
            continue
        lo, _, hi = part.partition("-")
        lo = int(lo, 0)
        hi = int(hi, 0) if hi else lo
        if not 0 <= lo <= hi <= 0xFF:
            raise ValueError("bad verdict values %r" % text)
        out.update(range(lo, hi + 1))
    if not out:
        raise ValueError("empty verdict values %r" % text)
    return frozenset(out)


def load_verdicts(path=None):
    """The reviewed verdicts as a list of dicts with parsed 'kind', 'where' and 'allowed'."""
    import json
    path = path or VERDICTS_FILE
    if not os.path.exists(path):
        return []
    out = []
    for v in json.load(open(path)).get("verdicts", []):
        if not v.get("reviewed"):
            continue
        kind, where = parse_input(v["input"])
        # optional "when": {"$0088": "2", ...}: the verdict holds only for calls whose entry values of those inputs
        # are in the given sets (for a value that is real in one state of the routine and impossible in another)
        when = [parse_input(k) + (parse_values(w),) for k, w in v.get("when", {}).items()]
        out.append(dict(v, kind=kind, where=where, allowed=parse_values(v["values"]), when_parsed=when))
    return out


VERDICTS = load_verdicts()
LOCAL_DOMAIN = {k: dict(v) for k, v in globals().get("LOCAL_DOMAIN", {}).items()}
REG_DOMAIN = {}
for _v in VERDICTS:
    if _v["when_parsed"] or _v.get("possible"):
        continue           # a conditional verdict only judges failing calls; the generator's domains are unconditional;
                           # a "possible" verdict lists reachable values, not a domain
    if _v["kind"] == "ram":
        _d = LOCAL_DOMAIN.setdefault(_v["routine"], {})
        _old = _d.get(_v["where"])
        _d[_v["where"]] = tuple(sorted(_v["allowed"] & set(_old) if _old is not None else _v["allowed"]))
    else:
        _d = REG_DOMAIN.setdefault(_v["routine"], {})
        _old = _d.get(_v["where"])
        _d[_v["where"]] = tuple(sorted(_v["allowed"] & set(_old) if _old is not None else _v["allowed"]))

# --- paths -----------------------------------------------------------------------------------------------------------
OUT = os.path.abspath(os.environ.get("NESRECOMP_OUT") or os.path.join(os.path.dirname(REPO), SLUG + "_review"))
SOURCE = os.path.join(OUT, "source")
DEPS_DISASSEMBLY = os.path.abspath(os.environ.get("NESRECOMP_DISASSEMBLY")
                                   or os.path.join(os.path.dirname(REPO), "NES-Games-Disassembly"))
DISASSEMBLY_ORIG = os.path.join(DEPS_DISASSEMBLY, DISASSEMBLY_DIR)    # where the prepare stage copies from
DISASM_DIR = os.path.join(SOURCE, "disassembly")
ASM = os.path.join(DISASM_DIR, ASM_FILE)
RAM_INC = os.path.join(DISASM_DIR, RAM_INC_FILE)
BANK_VAL_INC = os.path.join(DISASM_DIR, BANK_VAL_INC_FILE)
ROM_DIR = os.path.join(SOURCE, "rom")
ROM = os.path.join(ROM_DIR, "game.nes")
REPLAY_DIR = os.path.join(SOURCE, "replay")
MOVIE = os.path.join(REPLAY_DIR, MOVIE_NAME)
INPUT = os.path.join(REPLAY_DIR, INPUT_NAME)
GUIDE = os.path.join(OUT, "docs", "disassembly_guide.md")

WORK = os.path.abspath(os.environ.get("NESRECOMP_WORK") or os.path.join(REPO, "out", SLUG))
VECTORS = os.path.join(WORK, "vectors")
FACTS = os.path.join(WORK, "facts")
BUILD = os.path.join(WORK, "build")
RESULTS = os.path.join(WORK, "results")
TRACE = os.path.join(WORK, "trace.bin")
LOGS = os.path.join(WORK, "logs")               # one log per stage of python3 -m nesrecomp
TRIAGE_JSON = os.path.join(RESULTS, "triage.json")
TRIAGE_MD = os.path.join(RESULTS, "triage.md")
VERIFY_JSON = os.path.join(RESULTS, "final_verification.json")
LLM_LOG = os.path.abspath(os.environ.get("NESRECOMP_LLM_LOG") or os.path.join(WORK, "llm", "calls.jsonl"))   # every LLM call
LLM_SESSIONS = os.path.join(os.path.dirname(LLM_LOG), "sessions")   # the Gemini CLI transcripts of those calls
INCLUDE_GEN = os.path.join(WORK, "include_gen")
REGISTRY = os.path.join(WORK, "registry.h")

PKG = os.path.join(OUT, "lifted_c")
SRC = os.path.join(PKG, "src")
NOTES_DIR = os.path.join(PKG, "notes")

INCLUDE = os.path.join(PACKAGE_DIR, "include")                 # generic headers (nes_io.h, nes_platform.h)
GAME_INCLUDE = os.path.join(GAME_DIR, "include")               # the game's named RAM header
INCLUDE_DIRS = [INCLUDE, GAME_INCLUDE]
HARNESS = os.path.join(PACKAGE_DIR, "harness")
PROMPTS = os.path.join(PACKAGE_DIR, "lift", "prompts")
STYLE = os.path.join(PACKAGE_DIR, "lift", "STYLE.md")
REFERENCE_FRAMES = os.path.join(GAME_DIR, "reference_frames.json")   # frame digests of the original (FCEUX-verified), hashes only


def include_file(name):
    """Path of a header in the generic or the game's include folder."""
    for d in INCLUDE_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    raise FileNotFoundError("header %s not found in %s" % (name, " or ".join(INCLUDE_DIRS)))



# --- the LLM agent (nesrecomp/llm.py) ----------------------------------------------------------------------------------
LLM_BACKEND = "gemini"                # gemini (Gemini CLI, GEMINI_API_KEY) or copilot (GitHub Copilot CLI); env NESRECOMP_LLM
GEMINI_MODEL = "gemini-helium"        # env GEMINI_MODEL: first attempt of every routine (fast, cheap)
GEMINI_REPAIR_MODELS = ("gemini-4-neon", "gemini-4-carbon")
# env GEMINI_REPAIR_MODELS (comma separated): the models of the repair rounds in order, a cascade: round 2 of a routine
# uses the first, round 3 the second, later rounds the last; a triage repair starts with the first. "model:level" asks
# for a thinking level (low, medium, high), but the Gemini CLI 0.74 ignores it in headless runs (tested 2026-12-30:
# model-config overrides in the workspace or system settings had no effect, not even temperature 99), so the default
# cascade uses Carbon at its own level (medium); the Copilot backend passes it as --reasoning-effort.
# Helium first: chosen by a comparison on 2026-12-26 (three hard Pac-Man routines, 3 rounds each: Neon passed 2 of 3,
# Helium 1, the fastest and cheapest, Hydrogen 0; see docs/overview.md, section 5). Repairs: the cascade Neon, then
# Carbon since 2026-12-30 (the owner's choice; he asked for Carbon with high thinking, which the CLI cannot set yet);
# Carbon alone on 2026-12-29, Neon before
COPILOT_MODEL = "gemini-4-hydrogen"
COPILOT_EFFORT = "medium"
COPILOT_CONTEXT = "long_context"      # the 1M window
COPILOT_ALLOW = "write,shell(gcc:*),shell(cc:*),shell(clang:*),shell(python3:*)"
COPILOT_DENY = "shell(rm),shell(git),shell(gcloud),shell(ssh),shell(scp),shell(curl),shell(wget),shell(sudo)"
# --- nes1 (decision D8: the only 6502 emulator) ------------------------------------------------------------------------
# Every 6502 emulation (recording, the whole-program trace, single calls) runs in nes1's core through its headless tool
# nes1-run (core/tools/nes1_run.cpp), built by the prepare stage with CMake.
NES1 = os.path.abspath(os.environ.get("NESRECOMP_NES1") or os.path.join(os.path.dirname(REPO), "nes1"))
NES1_BUILD = os.path.join(NES1, "build", "core")
NES1_RUN = os.environ.get("NESRECOMP_NES1_RUN") or os.path.join(NES1_BUILD, "nes1-run" + (".exe" if os.name == "nt" else ""))
NESTEST_ROM = os.path.join(NES1, "test", "nestest.nes")
NESTEST_LOG = os.path.join(NES1, "test", "nestest.log.txt")
NESTEST_CHECK = os.path.join(NES1, "tool", "check_nestest.py")

LIFT_ROUNDS = 3
LIFT_JOBS = 3
TRIAGE_ROUNDS = 1        # automatic repair passes of the lift stage for calls the triage finds probably real

# --- recording and test generation -----------------------------------------------------------------------------------
RECORD_FRAMES = 0         # frames of the movie that record and trace play; 0 = the whole movie (Pac-Man: 113,002 frames,
                          # 31 minutes; the run of 2026-12-26 used the first 36,000)
FUZZ_ATTEMPTS = 4000
FUZZ_BORROW = 12

# C compiler flags
HARNESS_FLAGS = ["-std=c11", "-D_POSIX_C_SOURCE=200809L", "-O1", "-g", "-Wall", "-Wextra",
                 "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined"]
TRACE_FLAGS = ["-std=c11", "-O1", "-g", "-Wall", "-Wno-unused-function", "-fsanitize=address,undefined",
               "-fno-sanitize=bounds", "-fno-sanitize-recover=undefined"]
MUTATE_FLAGS = ["-std=c11", "-D_POSIX_C_SOURCE=200809L", "-O1", "-w"]
if sys.platform == "darwin":    # the harness links its adapters as weak symbols; Mach-O needs this to leave them undefined
    HARNESS_FLAGS.append("-Wl,-undefined,dynamic_lookup")
    MUTATE_FLAGS.append("-Wl,-undefined,dynamic_lookup")


def subprocess_env():
    """Environment for `python -m nesrecomp.<sub>.<mod>` children: the repository on PYTHONPATH, so it works from any directory."""
    env = dict(os.environ)
    env["PYTHONPATH"] = REPO + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def module_cmd(module, *args):
    """Command line that runs a module of this package with the current interpreter."""
    return [sys.executable, "-m", "nesrecomp." + module] + [str(a) for a in args]


def find_cc():
    """The C compiler: $CC, else gcc, cc or clang; None if there is none."""
    for c in (os.environ.get("CC"), "gcc", "cc", "clang"):
        if c and shutil.which(c):
            return c
    return None
