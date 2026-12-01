# Splitting code from data

Status: implemented and verified on Mappy (NROM). The method for finding and classifying the data blocks, to be repeated on
the other ROMs, is in [data_block_discovery.md](data_block_discovery.md); this document is the design of the split build.

Goal: a built game neither loads a `.nes` at start nor embeds one. The 6502 code becomes target code; only the ROM bytes the
program really needs as *data* are kept, as named arrays, and code addresses and tiny constants are folded into the code.

Decisions taken with the owner: kept data is embedded in the executable (sparse, named arrays); only bytes the evidence
shows are needed are kept (movie read set plus static rules); every assembled instruction is translated (no interpreted ROM
code); CHR stays whole; real constants and code pointers belong to the code part, real data stays in the data file.

## What the measurements showed (26 games)

1. **The assembler knows code from data.** `game.dbg` (ld65) has a span per assembled line; spans with `type=` are
   `.byte/.word` data, untyped one-instruction spans are code, other untyped spans are `.incbin` blobs (CHR in PRG, DPCM).
   Bytes the CDL saw executing inside typed spans: 0 in 25 games and 3 in Mappy.
2. **Data is the bigger half.** Typed spans are 13-88% of PRG.
3. **Overlap is small.** Bytes both executed and read as data: 33-1,051 per game.
4. **Unused bytes are few and uncertain.** The CDL is a play-through, so "not seen" is not "never used".

## Pipeline

```
game.dbg + movies
   |
   |  1  gen_insn.py --all-code       every assembled instruction is a C function (opcodes and operands are constants)
   |  2  nrt_native, NRT_PRG_READSET  the PRG bytes the movies read; NRT_INDEX_PROFILE: indexes of indexed/indirect reads
   |  3  split_rules.py               rules 1-4 decide the bytes to keep; code pointers and constants are taken out
   |  4  gen_insn.py --read-set       code file (functions, code pointers, constants) + data file (named arrays, region table)
   |  5  split_gate.py                every movie on the split build: 0 interpreted, 0 absent reads, dumps = full build
   v
nrt_game_code.c   nrt_game_data.c   (build artefacts under generated/, never committed)
```

### Runtime (`runtime/include/nrt.h`, `nrt_machine.cpp`)

* `nrt_prg_pack`: `image` (writable PRG-sized storage), `regions[]` (`nrt_prg_region`: offset, size, bytes, name) and
  `code_ptrs[]` (`nrt_code_ptr`: offset, address, name, the translated function it refers to).
  `nrt_machine_init()` calls `nrt_prg_unpack()`: it fills the image with `NRT_PRG_POISON` (`$FF`), copies the regions, and writes
  each code pointer's address little-endian. The mapper code is unchanged; it still sees one PRG image.
* `nrt_rom_hash()` leaves the PRG out for a pack (sizes, mapper, CHR only), so the hash does not depend on which bytes a build
  keeps and the generated code file stays byte-identical across rule sets.
* `nrt_prg_track()` records every PRG read (data reads, DMC, interpreted fetches, the vectors) and counts reads of bytes the pack
  lacks. `nrt_cpu_peek` (debugger view) is not counted.
* `nrt_test` / `nrt_native`: `NRT_PRG_READSET=file` (merged), `NRT_PRG_CHECK=1` (exit 3 on an absent read),
  `NRT_INDEX_PROFILE=file` (per site: opcode, count, index range, effective address range).

### Generated code (`tools/gen_insn.py`)

* **Code pointers** (`nrt_<game>_code_ptrs`): words that hold the address of translated code are code, so they are listed in the
  code file next to the function; the runtime writes their bytes when it builds the image.
* **Constants** (`--inline-max`, default 4): a block whose every reader reads one fixed address (a direct read, or an indexed read
  with a proven single index) is a `case` in the generated function of each reading instruction (`nrt_<game>_k_<site>()`); it also
  sets the data bus as the ROM read would, and any other address goes to the normal read. Nothing is stored.
* **Data**: one array per block, named `nrt_<game>_d_<label>[_<tag>][_plus_XX]`; blocks that contain instruction bytes are
  `nrt_<game>_codebyte_...` with a comment naming the instructions and the bits kept. Each array has a comment with its PRG offset,
  CPU address, size and meaning. The generator writes a file only when its content changed, so builds recompile only what changed.

## Which bytes are kept (`tools/split_rules.py`)

1. **Movie read set.**
2. **Indexed and direct reads**: the part of the block an index can reach (value-set analysis, `tools/index_range.py`); the whole
   label extent when the index comes from memory; `--index-mode full` keeps 256 bytes from every base instead.
3. **Pointer reads**: data labels that source lines reference other than by reads (`#<tbl`, `.word tbl`), transitively; every block
   named by the words of a table that the other rules keep (any entry may be selected by a variable index); the block that follows a
   live block in a family marked `"adjacent"` (streams cut into several labels); inline data right after a `JSR`. Typed bytes covered
   by a translated instruction (the `.byte $2C` BIT trick) are code.
4. **Bit narrowing**: where every reader is a known read site, only the bits bit-liveness shows are used are kept.

Details and the reasoning for each rule are in [data_block_discovery.md](data_block_discovery.md) (steps 4 and 5).

## Hand review, families and decoders

`games/<slug>/blocks.json` (see the discovery document, steps 6 and 7): per-block `size`, `meaning`, `evidence`, `tag`, `summary`;
`_families` (pointer tables whose targets share a meaning, with an optional `decoder` from `tools/block_decode.py`); `_font`
(tile to character). `tools/block_report.py` writes the per-block report.

## Proof that nothing needed was dropped (and its limit)

* `NRT_PRG_CHECK=1` makes the split build exit 3 on a read of an absent byte; the dumps of the split build must equal the full
  build's (which equals FCEUX, by the M1-M5 gates). `tools/split_gate.py` does both for every rule prefix.
* This is circular for the movies used to record. `split.json` lists, per movie, the bytes only that movie reads.
  **A path no movie reaches may read a byte that was dropped; it then sees `$FF`.** The static rules narrow that risk; they do not
  remove it.

## Limits

* The method needs the assembler's debug information. For an arbitrary `.nes` the whole PRG image has to stay.
* Banked mappers are implemented (reads resolve to the reader's bank or the unique fixed bank) but have not been run through the
  gate; only Mappy has.
* A narrowed byte differs from FCEUX in its dead bits between the read and the instruction that overwrites it; a state dump taken
  there differs, the game does not.
* The split cart has been run only through `nrt_native` (the gate harness). That harness still reads the `.nes` named on its command
  line, to identify the game and to check the replay, and then runs from the linked cart, whose PRG is the pack. The desktop
  player `game_<slug>` with no ROM argument takes the registry's cart and should run from the pack the same way, and the web
  build likewise; neither has been built or run against a split cart yet.
* Translated code plus kept data is still derived from the game; the plan's rule (each user generates from their own ROM) stays.
