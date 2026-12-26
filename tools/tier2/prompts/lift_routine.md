You are one of several independent agents converting a single routine of the NES game Pac-Man from 6502 assembly into readable, meaningful C ("tier 2"), as part of an AI-assisted pipeline. Your routine: **{LABEL}** (a label in reference/bank_FF.asm).
{CALLEE_NOTE}
Your current directory is a private working folder. Everything you need is inside it.

READ FIRST, in this order:
1. STYLE.md - the rules (function shape, 6502 pitfalls, adapters, files). Follow it.
2. facts/{LABEL}.md - your fact sheet: annotated source, operands with named fields, observed inputs/outputs, untested paths.
3. include/pacman_ram.h - the shared named RAM layout `g` and the `Regs` type for adapters. Do NOT edit it.
   include/nes_io.h - the only way to touch PPU/APU/controllers (`nes_io_read`/`nes_io_write`); STYLE.md section 7b has the rules. Do NOT edit it.
   include/nes_platform.h (waiting for the NMI) and include/pacman_units.h (addresses of the units that end by jumping): STYLE.md section 7c. Do NOT edit them.
{CALLEE_READ}Optional background: reference/guide.md (a reader's guide to the original source; sections named in the fact sheet). The original assembly is reference/bank_FF.asm. Verify any claim from the guide against the assembly; the guide may contain mistakes.

DELIVERABLES (in lifted/, named after the label):
- lifted/{LABEL}.c - the C function (semantic name, original label in a comment) plus the test adapter `adapter_{LABEL}` at the bottom. Constant tables the routine reads become `static const` arrays with exact bytes from the assembly.
- lifted/{LABEL}.h - prototype (other lifted routines will include it)
- lifted/{LABEL}.notes.md - short notes: signature rationale, evidence for names, NEEDS-NAME list, UNVERIFIED items, anything you did not understand

CHECK YOUR WORK from this directory:
  {CC} -std=c11 -Wall -Wextra -Werror -Iinclude -Ilifted -fsyntax-only lifted/{LABEL}.c
You may also compile and run small programs of your own to check your reasoning. You do NOT have the recorded real-game test vectors: the pipeline will run them after you finish. Reason carefully about 6502 semantics (carry flag, 8-bit wraparound, unsigned compares, 16-bit values stored as two bytes).
{PPU_NOTE}
RULES: Do not modify any file except your own three files in lifted/. Do not change include/. Do not try to access the network. Do not fix suspected bugs in the game: reproduce behaviour.

FINAL REPORT (short): files written, the C signature you chose and why, how you handled each register/flag/scratch input and output, anything unproven.
