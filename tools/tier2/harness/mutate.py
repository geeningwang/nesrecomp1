#!/usr/bin/env python3
"""Mutation test for lifted C files: how well do the test vectors catch a planted bug?

For each <label>.c in the lifted source directory (config.SRC, or $LIFTED) it applies one small mutation at a time
(operator flips, constant +1) to the function code (everything before the adapter), builds the harness against
<WORK>/vectors/vectors_all.bin and runs the vectors for <label>. A mutant is KILLED if the harness fails. Mutants that
survive are listed: they are either equivalent code or a gap in the test vectors. Builds go to <WORK>/build/mutate.
Needs a host that may execute freshly built programs.

usage: python3 mutate.py [label ...]     (default: every routine in config.LABELS)
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402

LIFTED = os.environ.get("LIFTED", config.SRC)   # directory holding the lifted .c/.h files
VECTORS = os.path.join(config.VECTORS, "vectors_all.bin")
BUILD = os.path.join(config.BUILD, "mutate")
EXE = os.path.join(BUILD, "harness_test")
CC = [config.find_cc() or "gcc"] + config.MUTATE_FLAGS + ["-I" + config.INCLUDE, "-I" + config.HARNESS,
                                                          "-I" + config.INCLUDE_GEN, "-I" + config.WORK]
OPS = [
    (r"==", "!="), (r"!=", "=="), (r"<=", "<"), (r"(?<![<-])<(?![<=])", "<="), (r">=", ">"),
    (r"(?<![>-])>(?![>=])", ">="), (r"&&", "||"), (r"\|\|", "&&"),
    (r"(?<=\s)\+(?=\s)", "-"), (r"(?<=\s)-(?=\s)", "+"),
    (r"(?<![&])&(?![&=])(?=\s*[0-9A-Za-z(])(?<=\s&)", "|"),
    (r"(?<=[\s)])\|(?![|=])", "&"),
    (r"\+\+", "--"), (r"--", "++"),
]
NUM = re.compile(r"\b(0x[0-9A-Fa-f]+|[0-9]+)\b")


def code_spans(src):
    """Yield (start, end) of code characters before the adapter, skipping comments."""
    cut = src.find("Test adapter")
    cut = src.rfind("/*", 0, cut) if cut >= 0 else len(src)
    out, i = [], 0
    while i < cut:
        if src.startswith("/*", i):
            i = src.index("*/", i) + 2
        elif src.startswith("//", i):
            i = src.index("\n", i)
        elif src.startswith("#", i) and (i == 0 or src[i - 1] == "\n"):
            i = src.index("\n", i)
        elif src[i] == '"':
            i = src.index('"', i + 1) + 1
        else:
            j = i
            while j < cut and not src.startswith(("/*", "//", '"'), j) and not (src[j] == "#" and src[j - 1] == "\n"):
                j += 1
            out.append((i, j))
            i = j
    return out


def mutants(src):
    for s, e in code_spans(src):
        chunk = src[s:e]
        for pat, rep in OPS:
            for m in re.finditer(pat, chunk):
                yield s + m.start(), s + m.end(), rep, "%s -> %s" % (m.group(0), rep)
        for m in NUM.finditer(chunk):
            lit = m.group(0)
            v = int(lit, 16) if lit.lower().startswith("0x") else int(lit)
            if v > 255 and not lit.lower().startswith("0x"):
                continue
            new = ("0x%X" % (v + 1)) if lit.lower().startswith("0x") else str(v + 1)
            yield s + m.start(), s + m.end(), new, "%s -> %s" % (lit, new)


def run(label):
    try:
        r = subprocess.run([EXE, VECTORS, label], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return 1
    except OSError as e:
        sys.exit("error: cannot start %s: %s. Run the mutate stage on a host that may execute freshly built programs." % (EXE, e))
    if r.returncode < 0 and not (r.stdout or r.stderr):
        sys.exit("error: %s was killed by signal %d before it printed anything. This host probably does not allow freshly "
                 "built programs to run; use a host that does." % (EXE, -r.returncode))
    return r.returncode


def main():
    total_k = total_s = 0
    os.makedirs(BUILD, exist_ok=True)
    for label in sys.argv[1:] or config.LABELS:
        path = os.path.join(LIFTED, "%s.c" % label)
        src = open(path).read()
        lib = [f for f in os.listdir(LIFTED) if f.endswith(".c") and f != label + ".c"]
        killed, survived, skipped = 0, [], 0
        for k, (s, e, rep, desc) in enumerate(mutants(src)):
            msrc = src[:s] + rep + src[e:]
            mp = os.path.join(BUILD, "%s_%d.c" % (label, k))
            open(mp, "w").write(msrc)
            deps = [os.path.join(LIFTED, f) for f in lib]
            cc = subprocess.run(CC + ["-I" + LIFTED, os.path.join(config.HARNESS, "harness.c"), mp] + deps
                                + ["-o", EXE], capture_output=True, text=True)
            if cc.returncode:
                skipped += 1
                continue
            if run(label):
                killed += 1
            else:
                line = src.count("\n", 0, s) + 1
                survived.append((line, desc, src.split("\n")[line - 1].strip()))
        total_k += killed
        total_s += len(survived)
        print("%-42s mutants %3d  killed %3d  survived %3d  (not compiling: %d)" % (
            label, killed + len(survived), killed, len(survived), skipped))
        for line, desc, text in survived:
            print("    SURVIVOR line %d: %s    | %s" % (line, desc, text[:100]))
    print("TOTAL killed %d survived %d" % (total_k, total_s))


if __name__ == "__main__":
    main()
