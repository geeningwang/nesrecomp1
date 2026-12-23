#!/usr/bin/env python3
"""Compare the USART3 console of the STM32 firmware (or its host build) with the FCEUX golden digests.

    python tests/check_stm32.py console.log [platform/web/demo/golden.json]
    nrt_stm32_host | python tests/check_stm32.py -

Exit 0 when the firmware reached "NRT STM32 DONE", every reported frame digest equals the FCEUX 2.6.6 digest in the golden
file, and no instruction was interpreted (the generated code ran everything).
"""
import json
import os
import re
import sys


def main():
    log = sys.stdin.read() if sys.argv[1] == "-" else open(sys.argv[1]).read()
    golden_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "platform", "web", "demo", "golden.json")
    golden = json.load(open(golden_path))["frames"]
    seen = {m.group(1): m.group(2) for m in re.finditer(r"^frame (\d+) ([0-9A-F]{16})", log, re.M)}
    bad = 0
    for frame, digest in golden.items():
        got = seen.get(frame)
        ok = got == digest
        bad += not ok
        print("frame %-4s %s  %s" % (frame, got or "missing", "ok" if ok else "DIFFERS (FCEUX %s)" % digest))
    m = re.search(r"generated (\d+) interpreted (\d+)", log)
    if not m:
        print("no execution statistics: the firmware did not finish")
        bad += 1
    else:
        print("generated %s interpreted %s" % m.groups())
        bad += int(m.group(2)) != 0
    if "NRT STM32 DONE" not in log:
        print("NRT STM32 DONE not seen")
        bad += 1
    print("PASS" if not bad else "FAIL (%d problems)" % bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
