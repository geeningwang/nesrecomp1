The current conversion of **{LABEL}** (lifted/{LABEL}.c, written in an earlier round, possibly by another model) did not pass the automatic checks (round {ROUND} of {MAX_ROUNDS}). If you have not read them yet in this session, read STYLE.md, the fact sheet in facts/ and lifted/{LABEL}.c first. The failure report is in failure.txt in this directory. Read it, then fix lifted/{LABEL}.c (and the .h and .notes.md if needed).

How to read the report:
- "compile" failures: fix the C so the check command passes: {CC} -std=c11 -Wall -Wextra -Werror -Iinclude -Ilifted -fsyntax-only lifted/{LABEL}.c
- "FAIL ... want XX got YY" lines are test mismatches: the original 6502 code produced the value after "want", your C produced the value after "got". `[00D9]` is a RAM address; the section "original 6502 trace" shows exactly what the original code did for that vector, instruction by instruction, with the named entry state.
- "(real)" vectors came from the real game: a mismatch there is always a bug in your C. "(fuzz)" vectors are mutated states: the original code is still the reference, but if the mismatch is only possible in a state the game can never reach (for example a direction value above 3), say so in lifted/{LABEL}.notes.md and keep the C simple. Do not add code just to match garbage states unless the original does it for reachable states too.
- If failure.txt starts with "Triage:", the call was chosen by the automatic triage because every input value it uses also
  occurs in real calls of the game: treat it like a real-call mismatch, a bug in your C.
- "CRASH" means your C hit undefined behaviour or looped forever on a vector (for example an out-of-range array index).

Do not modify any other file. Finish with a short report: what was wrong, what you changed.
