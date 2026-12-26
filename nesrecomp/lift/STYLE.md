# Style rules for the lifted C (draft for review)

Goal: C that a person can read and maintain, one C function per original assembly routine, behaving exactly like the
6502 routine as far as the rest of the game can observe. This is a pilot; the rules are meant to be argued with.

## 1. What "equivalent" means here

A lifted function is equivalent when, for the recorded real calls, after it returns:

- RAM is identical, except the stack page and scratch bytes `$0000-$0015` that nobody read afterwards;
- the registers/flags the caller read afterwards (the routine's **outputs**) are identical.

The vectors come from the game running; the fact sheet lists which registers and scratch bytes are inputs and outputs.

**Timing is out of scope for the pilot.** Do not add cycle counts to the C. Cycle accounting will be a separate layer.

## 2. Function shape

1. One C function per assembly routine. Keep the original routine boundary. Do not merge routines or inline callees.
2. Name: `snake_case`, describing behaviour, not the address (`release_next_ghost`, not `sub_D1EB`). Put the original label in a
   comment directly above:
   `/* asm: sub_D1EB $D1EB, bank_FF.asm:2633 */`.
3. Parameters and result are what the fact sheet says the routine really takes and returns:
   - register inputs and scratch-byte inputs become **parameters**;
   - register outputs and scratch-byte outputs become the **return value**, or an out-parameter / small struct if there are
     several;
   - a carry result is a `bool`;
   - a routine with no inputs and no outputs is `void f(void)`.
4. Scratch RAM (`$0000-$0015`) is **not state**. Use locals. Only inputs/outputs listed in the fact sheet cross the boundary.
5. Everything else the routine reads or writes lives in the global `g` (`GameState`, `include/pacman_ram.h`) and is accessed
   through named fields: `g.player[0].lives`, `g.mover[slot].state`. No `g.raw[...]` in the final code. If a needed byte has no
   field, add a local accessor with a `NEEDS-NAME` comment (see the header) and explain why you chose the name.
6. Calling other routines: call the lifted C function. Prototypes of lifted routines are in `lifted/<name>.h`. A routine that is
   not lifted yet must not be called: stop and report it.

## 3. 6502 semantics that are easy to get wrong

- All byte arithmetic wraps at 8 bits: `(uint8_t)(a + b)`. Use `uint8_t`/`uint16_t` and cast results back explicitly.
- `CMP/CPX/CPY` + `BCC/BCS` are **unsigned** comparisons. `CMP` sets carry when `reg >= operand`. `BMI/BPL` test bit 7 of the
  last result, which is a signed view only if you write it that way: say so in a comment when you rely on it.
- `ADC` adds the carry flag, `SBC` subtracts `1 - carry`. A `CLC`/`SEC` before them sets it; without one, the carry left by an
  earlier instruction is an input. Trace the carry by hand wherever an `ADC/SBC/ROL/ROR` has no `CLC/SEC` right before it
  (see `sub_E148`: `ADC #$36` runs with carry set by the `CMP`, so it adds `$37`).
- `ASL/LSR/ROL/ROR` move the carry flag. `INC/DEC/INX/INY/DEX/DEY` do not change carry.
- 16-bit values are two bytes (low at the lower address). The low byte can wrap without carrying into the high byte unless
  the code adds the carry explicitly. Reproduce what the code does, not what a 16-bit add would do.
- Indexed addressing `table,X` reads `table[X]`; `(ptr),Y` reads the byte at `ptr + Y` where `ptr` is a 16-bit address held in two
  scratch bytes. Page crossing does not matter for results.
- A loop that ends on `BNE` after `DEX` runs while the counter is not 0, and wraps from 0 to 255 if it starts at 0.
- Flags that a routine leaves behind matter only if the fact sheet lists them as outputs.

## 4. Control flow

- Use `if`, `for`, `while`, `switch`. No `goto` unless the routine really has no structured form; if you need one, say why
  in a comment and keep it local.
- Computed jumps (`JMP (ram_indirect_jmp)` after loading a table entry) become a `switch` on the index, calling or inlining the
  handler code. Handlers are separate routines in the source; the fact sheet says whether their source is included.
- A routine that ends with `JMP other_routine` is a tail call: `return other(...)`/`other(...); return;`.
- A routine that falls through into the next routine at its end calls it at the end.

## 5. Data

- Constant tables are `static const uint8_t tbl_xxxx_what_it_is[] = {...}` in your file, with bytes copied exactly from the fact
  sheet. `.dbyt` is big-endian. Name the table for its meaning, keep the original label in a comment.
- Named constants and enums instead of magic numbers when the meaning is established (`GHOST_LEAVING`, `DIR_LEFT`, `TILE_EATEN`
  are in the header). Do not invent a meaning you cannot support from the code or the guide. Write `/* evidence: ... */` for any
  non-obvious name.

## 6. Comments

- Say **why**, in game terms, not what the next line does. One short comment per block of logic is enough.
- Keep the original asm labels of key branch targets in comments where they help someone compare with the source
  (`/* bra_D1F6 */`).
- Mark anything unproven with `UNVERIFIED:`. Mark behaviour the vectors never exercised (see "never executed" in the fact
  sheet) with `UNTESTED PATH:`.

## 7. Adapters (test glue, at the bottom of each `.c` file)

The harness cannot call your C function directly because it does not know your signature. You provide:

```c
/* Test adapter: called with the registers a 6502 caller had at the JSR. The entry RAM is already in g.raw.
 * Read inputs from `in` and from g.raw scratch bytes as listed in the fact sheet, call the function, and store the
 * outputs into `out` and into g.raw scratch bytes. Do nothing else. */
void adapter_<label>(const Regs *in, Regs *out) { ... }
```

Rules for adapters: no logic beyond moving inputs to arguments and results to outputs; do not touch `g` except scratch
inputs/outputs; no copying expected values; no reading the vectors. The harness already starts `out` equal to `in`.

## 7b. Hardware access (routines that touch the PPU, APU, controllers or OAM DMA)

Include `nes_io.h`. Lifted code never uses raw addresses or pointers for hardware; it calls

```c
uint8_t nes_io_read(uint16_t addr);
void nes_io_write(uint16_t addr, uint8_t value);   /* register names: PPU_CTRL, PPU_ADDR, PPU_DATA, OAM_DMA, JOY1, ... */
```

- Every access of the 6502 original must happen in the same order with the same register and value. Do not add, drop,
  merge or reorder accesses, including reads whose value is ignored (reading `PPU_STATUS` resets the address latch;
  reading `PPU_DATA` advances the VRAM address). The test compares the complete event list.
- Reads return what the original saw; do not assume a value. A wait loop such as `BIT $2002 / BPL loop` becomes a loop
  that reads `PPU_STATUS` until bit 7 is set: it must read exactly as often as the original did on the same inputs.
- `ppu_set_address(addr)` in `nes_io.h` writes the two `PPU_ADDR` bytes (high first).
- `OAM_DMA` copies the RAM page whose number you write; the test checks the page contents at that moment.
- The adapter does not change: it only moves registers.

## 7c. Units that wait for the frame, units that end by jumping, the NMI handler

**Waiting for the NMI.** The original stores 1 in `ram_nmi_wait` ($0040) and spins until the NMI handler stores 0. Write
`g.nmi_wait = 1; wait_for_nmi();` (`nes_platform.h`). `wait_for_nmi()` runs the lifted NMI handler to completion. Never
write a loop on `nmi_wait`. The test replays the NMI at this point, so its hardware accesses are part of your unit's
event list.

**The NMI handler** (`vec_C0FA_NMI`) is a function `void nmi_handler(void)` (this exact name; it is declared in
`nes_platform.h`). It ends with RTI in the original: it must leave A, X, Y and the flags as it found them, which for C
means nothing to do. It calls lifted routines (`sub_DDE9...`, `sub_E21C...`, the sound engine) like any other unit.

**Tail units** are pieces of the main flow that never return with RTS: the reset code, the loop heads
(`loc_C168`, `loc_C1DE`, `loc_C98A`, `loc_C9DD`), the state handlers (`ofs_000_*`, `ofs_003_*`) and `loc_CC94`. They end
by jumping to another tail unit. Your function is `uint16_t name(void)` and returns the address of the unit the
original jumps to, using the enum constants of `pacman_units.h` (`UNIT_loc_C1DE` ...). A computed jump (`JMP (ram_indirect_jmp)`
through a table such as `tbl_C1F5` / `tbl_CA0D`) becomes a `switch` on the index that returns the constant of the table entry;
check the table bytes against the labels in the assembly. The adapter stores the returned address:

```c
void adapter_<label>(const Regs *in, Regs *out) { (void)in; out->exit_pc = <your_function>(); }
```

Put `/* unit: <label> */` in the header next to the prototype of the function (the program's main loop is generated from it).
Falling through into another unit or branching into one is also an exit: return its constant. A tail unit that is entered
in the middle of an `if` of another one (for example `loc_CC94`) is a function of its own, called by returning its constant.
Do not call other tail units directly.

## 8. Files

- `lifted/<name>.c` and `lifted/<name>.h` (prototype and any enums you add). Include `pacman_ram.h`.
- Compiles with `clang -std=c11 -Wall -Wextra -Werror`.
- A short `lifted/<name>.notes.md`: signature rationale, name evidence, `NEEDS-NAME` list, anything unverified, anything in
  the asm you did not understand.

## 9. Things not to do

- Do not change `include/pacman_ram.h`, `harness/`, `nesrecomp/`, `vectors/`, `facts/`.
- Do not copy the assembly into C as a sequence of register operations. The result must read like normal C.
- Do not hide behaviour in macros that emulate flags.
- Do not "fix" suspected bugs in the game. Reproduce them.
