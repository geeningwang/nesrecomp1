"""Check that every byte table embedded in the lifted C appears unchanged in the game's ROM.

Mutation testing cannot judge data tables: a changed table byte survives whenever no test vector reads it. This
check compares the tables directly. It parses `static const uint8_t NAME[...] = { ... };`, drops comments, and
looks for the byte sequence in the 16 KB PRG image (a table may be a slice of a bigger ROM table).

usage: python3 -m nesrecomp.check.tables [file.c ...]    (default: every .c file in config.SRC)
Tables not found are listed: they may be restructured on purpose (records split into fields, bytes re-ordered), so
review them by hand.
"""
import glob
import os
import re
import sys

from nesrecomp import config

ARR = re.compile(r"static\s+const\s+uint8_t\s+(\w+)\s*\[[^\]]*\]\s*=\s*\{(.*?)\};", re.S)


def table_bytes(body):
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    vals = []
    for tok in body.split(","):
        tok = tok.strip()
        if not tok:
            continue
        if re.fullmatch(r"0[xX][0-9A-Fa-f]+|\d+", tok):
            vals.append(int(tok, 0))
        else:
            return None   # symbolic entries (pointers, enums): not a plain byte table
    return bytes(vals)


def main():
    prg = open(config.ROM, "rb").read()[16:16 + 0x4000]
    files = sys.argv[1:] or sorted(glob.glob(os.path.join(config.SRC, "*.c")))
    ok = bad = 0
    for path in files:
        for m in ARR.finditer(open(path).read()):
            name, data = m.group(1), table_bytes(m.group(2))
            if data is None or len(data) < 2:
                continue
            at = prg.find(data)
            if at >= 0:
                ok += 1
            else:
                bad += 1
                print("NOT IN ROM  %s: %s (%d bytes)" % (os.path.basename(path), name, len(data)))
    print("tables found unchanged in ROM: %d, not found: %d" % (ok, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
