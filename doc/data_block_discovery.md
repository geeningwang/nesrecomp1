# Finding every data block in an NES ROM (method)

This is the procedure that turned Mappy's 16 KB PRG into: translated code, a handful of constants and code pointers in the
code file, and 247 named data arrays (5,491 bytes) in the data file, with the executable neither loading nor embedding a
`.nes`. It is meant to be repeated on the other ROMs. [code_data_split.md](code_data_split.md) describes what the split build
does with the result; this document is about **how the blocks are found, classified and understood**.

Only Mappy has been taken all the way. Status per step is marked **(done on Mappy)**, **(general)** when the tool does not
depend on the game, or **(per game)** when a person has to read code.

## 0. What counts as what

Every byte of PRG ends up in exactly one of these classes. The class decides where it goes.

| class | what it is | where it ends up |
|---|---|---|
| **code** | bytes of instructions | translated to C; the opcode and operand bytes are not stored |
| **code pointer** | a ROM word holding the address of translated code (jump table entry, handler pointer, `.word sub_X - 1` RTS table) | the code file (`nrt_<game>_code_ptrs`), next to the function it refers to; the runtime writes the address bytes |
| **constant** | a tiny block (at most 4 bytes) whose every reader reads one fixed address | a `case` in the generated function of each reading instruction; nothing stored |
| **data** | tables, strings, tile lists, music and everything else that a program reads as numbers | one named array per block in the data file |
| **code byte read as data** | instruction bytes that the game also reads as data (a table that runs into code, code used as a random source) | a `codebyte_*` array, with only the bits the readers use |
| **blob** | `.incbin` content: DPCM samples, CHR in PRG | kept whole |
| **unused** | typed data that nothing reads or references (the disassembly marks some "garbage") | dropped |

CHR-ROM is not touched: the PPU can fetch any tile, so evidence cannot prune it.

## 1. What the method needs

* **The assembler's debug information** (`ld65 --dbgfile`, written by `tools/build_rom.py`): one span per assembled line, with
  `type=` on `.byte` / `.word` data, the label table, and for every label the source lines that reference it. This is what
  makes code vs data exact. For the 26 disassemblies in this project the CDL log agrees with it: bytes the CDL saw executing
  inside typed spans are 0 in 25 games and 3 in Mappy.
* **Movies** (`_misc/*.fm2`) replayed on the full build, as evidence of what is read.
* **The runtime and `tools/gen_insn.py`**, for the full build and the split build.

An arbitrary `.nes` without a disassembly has none of the first item. Then only the CDL, the descent code map and the read set
exist, and the whole PRG image has to stay (see "Limits").

## 2. Procedure for a new ROM

### Step 1. Build the ROM with debug info and take the layout **(general)**

`tools/build_rom.py` produces `out/<slug>/game.nes` and `game.dbg`. `tools/split_rules.py: Layout` reads the dbg file and
labels every PRG byte as **instruction**, **typed data** or **blob**:

* an untyped span that is exactly one legal instruction is an instruction;
* a typed span is data;
* any other untyped span (`.incbin`, `.res`) is a blob;
* spans that cover a whole segment are ignored.

It also builds the label table with each label's reference lines, and `extent_end()`: a block is a label's extent, from the label
to the next label.

### Step 2. Translate all code **(general)**

`tools/gen_insn.py --all-code` adds every instruction the assembler emitted to the descent / CDL / seed code map, so that no
ROM opcode byte is read at run time. **Check:** `interpreted_instructions` must be 0 in the gate (Mappy: 0). Code that runs
from RAM (Zelda) is interpreted from RAM, which needs no ROM opcodes.

### Step 3. Record what the movies read **(general)**

Replay every movie on the full build with
`NRT_PRG_READSET=rs.bin NRT_INDEX_PROFILE=profile.txt nrt_native ...` (`tools/split_gate.py` does this):

* the read set marks every PRG byte read as data, by the DMC, or by an interpreted fetch. Opcode fetches of translated code
  are not reads. (A test harness that peeks at opcodes must not count: `nrt_cpu_peek` is untracked.)
* the index profile records, for each indexed or indirect read site, the index values and effective addresses seen.

### Step 4. Decide the bytes to keep (rules 1-4) **(general)**

`tools/split_rules.py`; `tools/split_gate.py` reports each prefix of `1;1,2;1,2,3;1,2,3,4`:

1. **Movie read set.**
2. **Indexed and direct reads.** An indexed read (`LDA tbl,X`) keeps the part of its block that the index can reach. The
   index comes from `tools/index_range.py`, a value-set analysis of A, X and Y that tracks exact sets of byte values, narrows
   them on branch edges (`DEX/BPL`, `CPX #n/BCC`, `AND #m`), clobbers only the registers a callee writes, and starts a routine
   that is only ever called by `JSR` with the register values of its call sites. If the index comes from memory, the whole
   label extent is kept. Direct reads (`LDA $xxxx`, `JMP ($xxxx)`) keep their 1 or 2 bytes.
3. **Pointer reads.** A data label that any source line references other than by a read (`#<tbl`, `.word tbl`), transitively
   through kept data. **A table that the other rules keep makes every block its words name live**, because with a variable
   index any entry may be selected (without this, screens or sounds that no movie reaches were dropped; the report shows it as
   `not kept`). Streams that the disassembly cut into several labels run on from one label into the next, so a family marked
   `"adjacent": true` in `blocks.json` (Mappy's sound streams) keeps the block that follows a live block. Inline data is kept only
   right after a `JSR` (arguments read through the return address). Bytes that a translated instruction covers are code written
   as `.byte` (the `.byte $2C` BIT trick), not data.
4. **Bit narrowing.** Where every reader of a byte is a known read site, only the bits that bit-liveness shows are used are
   kept (`LDA tbl,X / LSR / BCC` needs bit 0).

Rules 2-4 add bytes to rule 1 or shrink them; the point of rule 1 alone (movie evidence) is that paths no movie reaches would
read dropped bytes. The static rules close the gap that can be proven statically; see "Limits".

### Step 5. Classify **(general)**

* **Code pointers** (`split_rules.code_pointers`): a typed 2-byte word whose source line names a code label and whose value is
  that label's CPU address (or one less).
* **Constants** (`split_rules.fold_constants`, `--inline-max`, default 4): a data block of at most 4 bytes whose every reader is
  a direct read or an indexed read with a *proven* single index. A table indexed by a variable stays data however small it is
  (Mappy's 4-byte joypad direction table).
* Everything else kept is data, a code byte read as data, or a blob.

### Step 6. Write the block report and read the code **(per game)**

`python tools/block_report.py --game NAME --profile profile.txt --read-set readset_union.bin` lists every block: label, the comment above it, every reader
with its routine and the routine's comment, the analysed index set, the observed index range, the source of the index, and
the size the evidence supports. It also gives the class the split build assigns (code pointer table, constant, data, `not kept`), and the
array name and meaning from `blocks.json`, the families and the decoders. It flags **REVIEW** where the movies read past the label extent,
and `not kept` for blocks the build drops (a block nobody reaches; check each one, it is where an unplayed path would break).

What a person decides from it (for each block that is not obviously a label-sized table):

* **Real size.** The label extent is the default and was right nearly everywhere. Exceptions are recorded in
  `games/<slug>/blocks.json` with `size`, `meaning`, `evidence`: a table the disassembly split over several labels (Mappy's
  sound table, 50 bytes), or a table that runs into code on purpose (`tbl_C000`, the copyright text read 256 bytes deep as a
  random-bit source indexed by the frame counter).
* **Meaning.** Read the routine that reads the block; render the tiles if it is graphics; look at who writes the index.
  Record `tag` (a word that goes into the array name) and `summary` (the comment above the array).

### Step 7. Give families of blocks their meaning **(per game, then automatic)**

Most blocks are not read directly. They are targets of pointer tables, and the code that reads the pointer table defines what
all its targets are. List the tables in `_families` of `blocks.json` with the tag, the summary and, where the format is
known, a `decoder` (`tools/block_decode.py`):

| decoder | format (read off the game's reader routine) | name from content |
|---|---|---|
| `ppu_text` | entries (count, PPU address low, high, tiles), 0 ends | the text the tiles spell (`hi_score`), `palette`, or the PPU address |
| `ppu_rle` | entries (repeat, PPU address, then (run, tile) pairs, 0), 0 ends | the PPU address; summary counts tiles |
| `tile_strip` | (count, tiles...) written at an object's own PPU address, 0 ends | text, or the first tile numbers |
| `ppu_block` | PPU address, size, data | the PPU address |
| `sound_label` | label conventions of the sound engine | sound id, or the stream command that targets it (loop A/B/C, jump) |

The text decoder needs the game's font: `"_font"` in `blocks.json` maps tile numbers to characters. Read it by rendering the
tiles (`python tools/render_tiles.py game.nes --first 0 --count 48`); for Mappy tile 0 is blank, 1-10 are digits, 11-36 are letters. **Check a decoded name
against a block whose text is known** (Mappy: `BONUS ROUND` = `0C 19 18 1F 1D 00 1C 19 1F 18 0E`).

A family is only as good as the reader routine behind it. Reading the routine is the step that cannot be skipped: the first
attempt tagged 72 blocks as one "draw list" family, and only 21 of them parsed in that format. They were then split by reader.

### Step 8. Generate, verify, review the names **(general)**

* `python tools/gen_insn.py --game NAME --read-set rs.bin --rules 1,2,3,4` writes the code file (functions, code pointers,
  constants) and the data file (one array per block, a region table, comments).
* `python tools/split_gate.py --game NAME` rebuilds the full image, replays every movie, builds the split image for each rule
  prefix and checks: 0 interpreted instructions, 0 reads of absent bytes (`NRT_PRG_CHECK=1`), state dumps identical to the
  full build. `--reuse` keeps the full build and the read sets, so a change that touches only names, comments or data
  recompiles one small file.
* Read the generated data file once: every array should have a name that says what it is. The report ends with the counts
  (`reviewed`, `review`); a name that is still only the disassembly's generic label means the block is not understood yet.

## 3. Naming of arrays

`nrt_<game>_d_<label>[_<tag>][_plus_XX]` for data, `nrt_<game>_codebyte_...` for blocks that contain instruction bytes.
`<label>` is the assembler label the block lies in, `<tag>` the meaning from `blocks.json` or a decoder, `_plus_XX` the
offset (hex) when a block starts inside a label's extent (a table read only in part). Each array carries a comment with its PRG
offset, CPU address, byte count and the summary; arrays that contain code bytes also say which instructions the bytes belong
to and which bits are kept.

## 4. What Mappy showed

| | bytes |
|---|---|
| PRG | 16,384 |
| data file | 5,491 (33.5%), 247 arrays |
| code pointers (code file, 78 words) | 156 |
| constants folded into code | 15 |

All 256 data blocks are accounted for: 7 code-pointer tables and 7 constants (no data arrays), 242 kept as data, 0 dropped.

The movie read set alone was 3,949 bytes. A full 256-byte range for every indexed read would have kept 10,412 (63.5%). The
gate passes for every rule prefix (the harness runs from the pack; the desktop and web players have not been built against a split cart yet).

Findings worth repeating on other games:

* The first measurement of the read set was inflated by the test harness peeking at opcodes. Always compare the read set with
  the CDL: kept bytes that the CDL never saw read are suspect.
* Label extents are the real table sizes almost everywhere. Where they are not, it is because (a) the disassembly split one
  table over several labels, (b) a table runs into code on purpose, or (c) a label is used with an offset (`tbl - 2,Y`), so the
  base lies before the label. The report's REVIEW flag finds (a) and (b); case (c) is why rule 2 takes the label the
  instruction *names* as the table.
* Many "data" blocks are code in disguise: code pointers, `.byte $2C` skip tricks, constants loaded from a one-entry table
  (`tbl_C140_stack_pointer_3F`: the second task's initial stack pointer, read with `Y` = 0).
* Interprocedural register values matter: without the call-site states, `Y` at a callee was "any value", and no constant
  could be proven.

## 5. Limits (read before trusting a build)

* **Movie evidence is aggressive.** A path no movie reaches may read a byte that was dropped; it then sees `$FF`. The static
  rules (index ranges, label extents, references) close most of that gap, not all of it: an index from RAM is bounded only by
  the label extent; a pointer built by arithmetic is not found. `split.json` reports, per movie, the bytes only that movie
  reads (what a build trained without it would have lost).
* **Narrowed bytes differ from FCEUX in their dead bits** for the few instructions between the read and the overwrite; nothing
  the game observes depends on them. A state dump taken in that window differs there.
* **The method needs the disassembly.** Without typed spans and references, only the read set and the CDL exist.
* **Mapper banks.** A banked game maps the same CPU address to different banks. Resolution uses the reading instruction's bank,
  or the unique fixed bank; reads whose bank is only known at run time are kept per candidate bank. This is implemented
  but **not yet run on a banked game**: only Mappy (NROM) has been through the gate.
* **Meaning is per game work.** The method finds and sizes every block and classifies it automatically, but naming a block
  after what it is needs someone to read its reader. Mappy: 38 blocks hand-reviewed, the rest named by family decoders.
  Sound ids are not named (the disassembly does not name them; the triggers go through `ram_sounds,X`).
* Translated code plus kept data is still derived from the game; the plan's rule (each user generates from their own ROM) stays.

## 6. Checklist for the next ROM

1. `tools/build_rom.py` the game; confirm `game.dbg` has typed spans (`Layout` should find data and instruction spans).
2. `python tools/split_gate.py --game NAME --rules "1"`: all-code build, read set, profile, rule 1. Interpreted instructions must be 0.
3. `python tools/block_report.py --game NAME --profile ...`; read every **REVIEW** and every block with no reader.
4. Write `games/<slug>/blocks.json`: sizes and meanings of the reviewed blocks; `_font` once the text tiles are read; `_families`
   for the pointer tables, with decoders where the format is known (add a decoder to `tools/block_decode.py` for a new format).
5. `python tools/split_gate.py --game NAME --reuse` with all rules; fix what fails (an absent read means a rule missed a block).
6. Read the generated data file; give every remaining generic name a meaning or note why it stays.
7. Record what the game needed that was not general (a new decoder, a mapper case) in this document.
