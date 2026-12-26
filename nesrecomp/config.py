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
FRONTEND = os.path.join(PACKAGE_DIR, "frontend")
FRONTEND_PROMPTS = os.path.join(FRONTEND, "prompts")
FRONTEND_SPEC = os.path.join(FRONTEND, "SPEC.md")
FRONTEND_GOLDEN = os.path.join(GAME_DIR, "frontend_golden.json")


def include_file(name):
    """Path of a header in the generic or the game's include folder."""
    for d in INCLUDE_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    raise FileNotFoundError("header %s not found in %s" % (name, " or ".join(INCLUDE_DIRS)))


NESTEST_ROM = os.path.join(REPO, "tests", "data", "nestest", "nestest.nes")
NESTEST_LOG = os.path.join(REPO, "tests", "data", "nestest", "nestest.log.txt")

# --- Copilot CLI -----------------------------------------------------------------------------------------------------
COPILOT_MODEL = "gemini-4-hydrogen"
COPILOT_EFFORT = "medium"
COPILOT_CONTEXT = "long_context"      # the 1M window
COPILOT_ALLOW = "write,shell(gcc:*),shell(cc:*),shell(clang:*),shell(python3:*)"
COPILOT_DENY = "shell(rm),shell(git),shell(gcloud),shell(ssh),shell(scp),shell(curl),shell(wget),shell(sudo)"
LIFT_ROUNDS = 3
LIFT_JOBS = 3

# --- recording and test generation -----------------------------------------------------------------------------------
RECORD_FRAMES = 36000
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
