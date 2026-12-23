/* nrt.h - public C API of the nesrecomp1 runtime core (NTSC NES, mapper 0).
 *
 * One nrt_machine is the whole console: CPU, PPU, APU, bus and the frame scheduler. All state of a machine
 * lives inside the storage block given to nrt_machine_init(), so machines can be interleaved freely and a
 * machine can be re-initialised deterministically. The core never allocates, opens files or prints; hosts
 * (desktop, web, STM32, the nrt_test harness) own allocation, ROM images, the frame buffer and diagnostics.
 *
 * Behaviour is bit-for-bit the behaviour verified against FCEUX 2.6.6 by nes1 (see doc/parity_spec.md in nes1,
 * observations O-1 .. O-45). The CPU-visible APU (frame counter, length counters, DMC fetches and IRQs) is part of
 * that model; sound output is a separate, optional synthesiser (nrt_audio_*).
 */
#ifndef NRT_H
#define NRT_H

#include <stddef.h>
#include <stdint.h>

#include "nrt_exec.h"

#ifdef __cplusplus
extern "C" {
#endif

#define NRT_SCREEN_WIDTH  256
#define NRT_SCREEN_HEIGHT 240
#define NRT_FRAME_BYTES   (NRT_SCREEN_WIDTH * NRT_SCREEN_HEIGHT)

typedef struct nrt_machine nrt_machine;

/* A PRG image that holds only the bytes the game reads (see doc/code_data_split.md). The generated code carries every
 * opcode and operand as a constant, so the ROM's code bytes are not needed; what remains is data, stored as named
 * regions (one array per run of kept bytes, named after the assembler label it lies in).
 * nrt_prg_unpack() fills `image` (prg_size bytes of writable storage) with NRT_PRG_POISON and copies the regions in. */
#define NRT_PRG_POISON 0xFF
typedef struct nrt_prg_region {
    uint32_t       offset;    /* physical PRG offset */
    uint32_t       size;
    const uint8_t *bytes;
    const char    *name;      /* assembler label (+ offset), for humans and traps */
} nrt_prg_region;
/* A ROM word that holds the address of translated code (a jump table entry, a handler pointer). It is code, not data: the
 * generated code lists it next to the function it refers to, and nrt_prg_unpack() writes the address (little endian). */
typedef struct nrt_code_ptr {
    uint32_t       offset;    /* physical PRG offset of the word */
    uint16_t       address;   /* the value stored: the target's CPU address, or one less for an RTS table */
    const char    *name;      /* "label -> target label" */
    const void    *target;    /* the translated function (nrt_insn_fn) at that address */
} nrt_code_ptr;
typedef struct nrt_prg_pack {
    uint8_t              *image;
    uint32_t              prg_size;
    uint32_t              region_count;
    const nrt_prg_region *regions;
    uint32_t              code_ptr_count;
    const nrt_code_ptr   *code_ptrs;
} nrt_prg_pack;
void nrt_prg_unpack(const nrt_prg_pack *pack);

/* Immutable ROM views. The memory must outlive the machine. */
typedef struct nrt_cart {
    const uint8_t *prg;       /* PRG ROM, a multiple of 16384 bytes, up to 512 KB (a lone 16 KB image is mirrored) */
    uint32_t       prg_size;
    const uint8_t *chr;       /* CHR ROM, a multiple of 8192 bytes, or NULL with chr_size 0 for 8 KB of CHR RAM */
    uint32_t       chr_size;
    uint8_t        vertical_mirroring;   /* the header's fixed mirroring (mappers with control of their own override it) */
    uint8_t        mapper;               /* iNES mapper number: 0, 1 (MMC1), 2 (UxROM), 3 (CNROM), 4 (MMC3), 5 (MMC5, no work RAM), 7 (AxROM) or 91 */
    uint8_t        battery;              /* work RAM at $6000-$7FFF is battery backed */
    const nrt_prg_pack *pack;            /* NULL for a full image; otherwise prg is pack->image and nrt_machine_init() unpacks it */
} nrt_cart;

/* Attached controllers. Pad bits: A=1 B=2 Select=4 Start=8 Up=0x10 Down=0x20 Left=0x40 Right=0x80. */
typedef struct nrt_ports {
    uint8_t port_enabled[2];  /* standard pad plugged into $4016 / $4017 */
    uint8_t four_score;       /* Four Score adapter */
    uint8_t famicom_4player;  /* Famicom four-player adapter on the expansion port */
} nrt_ports;

/* Everything a debugger or the parity harness may look at. Pure observation: filling it has no side effects. */
typedef struct nrt_state {
    uint16_t pc;
    uint8_t  a, x, y, s, p;           /* p is architectural: bit 5 set, bit 4 clear */
    uint64_t cycles;                  /* CPU cycles since power-on, before the instruction at pc */
    uint8_t  ctrl, mask, status, oamaddr;
    uint16_t v, t;
    uint8_t  fine_x, w, readbuf;
    uint8_t  vertical_mirroring;
    uint8_t  data_bus, ppu_latch;
    uint8_t  apu_regs[0x18];          /* last value written to $4000-$4017 */
    uint8_t  apu_internal[0x20];      /* CPU-visible APU internals, layout in nes1 doc/parity_spec.md "APUX layout" */
    uint8_t  io[0x10];                /* controller serial state, nes1 doc/state_dump.md "IO layout" */
    uint8_t  irq[8];                  /* pending interrupt state, nes1 doc/state_dump.md "IRQ layout" */
} nrt_state;

/* Observation points, called from inside the scheduler. Any pointer may be NULL. */
typedef struct nrt_hooks {
    void *ctx;
    /* Before every instruction executes (after interrupt entry): the same point nes1 and FCEUX observe. */
    void (*on_instruction)(void *ctx, nrt_machine *m);
    /* After all work of visible scanline sl (0-239) is done. */
    void (*on_scanline_end)(void *ctx, nrt_machine *m, int sl);
} nrt_hooks;

/* Bytes of storage one machine needs, and its alignment. */
size_t nrt_machine_size(void);
size_t nrt_machine_align(void);

/* Build a machine in caller storage and power it on. Returns NULL for an unsupported cart or bad storage.
 * frame: NRT_FRAME_BYTES of palette-index pixels written line by line (bits 0-5 NES colour, bits 6-7 emphasis
 * flag), or NULL to skip pixel output. */
nrt_machine *nrt_machine_init(void *storage, size_t storage_size, const nrt_cart *cart, uint8_t *frame);

void nrt_set_ports(nrt_machine *m, const nrt_ports *ports);
void nrt_set_pads(nrt_machine *m, const uint8_t pads[4]);
void nrt_set_hooks(nrt_machine *m, const nrt_hooks *hooks);

/* The RESET button (RAM kept) and a full power cycle (RAM pattern restored). Both take effect at once. */
void nrt_soft_reset(nrt_machine *m);
void nrt_power_cycle(nrt_machine *m);

/* Emulate one frame: two "dead" frames without vblank follow every reset or power cycle. */
void nrt_run_frame(nrt_machine *m);

/* Identity of a cart for generated code: FNV-1a 64 over prg_size, chr_size and mapper (u32 little endian each), then PRG, then CHR. */
uint64_t nrt_rom_hash(const nrt_cart *cart);

/* Audio. Synthesis is off until nrt_audio_enable(); it is an independent model of the five channels fed by the CPU's
 * register writes, so it never changes what the game observes (parity with FCEUX is unaffected). Output is mono signed
 * 16-bit at sample_rate (8000-96000 Hz); nrt_run_frame() produces about rate/60.0988 samples that the host drains with
 * nrt_audio_read() (the ring holds 8192 samples; when the host falls behind, new samples are dropped). sample_rate 0 turns it off. */
void     nrt_audio_enable(nrt_machine *m, uint32_t sample_rate);
uint32_t nrt_audio_read(nrt_machine *m, int16_t *out, uint32_t n);
uint32_t nrt_audio_available(const nrt_machine *m);

/* Attach generated code. Returns 0, or a negative value if it was generated for another ROM or ABI (nothing is
 * attached then). Pass NULL to detach. */
int nrt_attach_code(nrt_machine *m, const nrt_code_module *module);

typedef struct nrt_exec_stats {
    uint64_t generated;     /* instructions executed by generated functions */
    uint64_t interpreted;   /* instructions executed by the interpreter */
} nrt_exec_stats;
void nrt_get_exec_stats(const nrt_machine *m, nrt_exec_stats *out);
int  nrt_has_code(const nrt_machine *m, uint16_t pc);   /* nonzero if a generated function would run at pc */

/* Debug aid for the code/data split. `flags` is prg_size bytes owned by the caller: on entry bit 0 says the byte is
 * present in the cart; the runtime sets bit 1 on every read of the byte (data reads, interpreted fetches, DMC) and
 * counts the reads of absent bytes. nrt_prg_flags_init() sets bit 0 from a pack (all bits for a full image: pass NULL). */
void     nrt_prg_flags_init(uint8_t *flags, uint32_t prg_size, const nrt_prg_pack *pack);
void     nrt_prg_track(nrt_machine *m, uint8_t *flags);
uint32_t nrt_prg_absent_reads(const nrt_machine *m);

/* Test hook: continue at pc with the power-on registers of the nestest start state (P=$24, S=$FD). */
void nrt_debug_set_pc(nrt_machine *m, uint16_t pc);

/* Observation. */
void nrt_get_state(const nrt_machine *m, nrt_state *out);
void nrt_get_prg_view(const nrt_machine *m, uint8_t out[0x8000]);   /* CPU $8000-$FFFF as mapped right now */
void nrt_get_chr_view(const nrt_machine *m, uint8_t out[0x2000]);   /* PPU $0000-$1FFF as mapped right now */
uint32_t nrt_prg_offset(const nrt_machine *m, uint16_t pc);         /* physical PRG offset behind CPU address pc (>= $8000) */
int  nrt_current_scanline(const nrt_machine *m);            /* visible line being emulated, or -1 */
const uint8_t *nrt_ram(const nrt_machine *m);               /* 0x800 bytes */
const uint8_t *nrt_wram(const nrt_machine *m);              /* 0x2000 bytes, CPU $6000-$7FFF */
const uint8_t *nrt_nametable_ram(const nrt_machine *m);     /* 0x800 bytes, physical */
const uint8_t *nrt_palette_ram(const nrt_machine *m);       /* 0x20 bytes, mirrors resolved */
const uint8_t *nrt_oam(const nrt_machine *m);               /* 0x100 bytes */
void nrt_logical_nametables(const nrt_machine *m, uint8_t out[0x1000]);   /* $2000-$2FFF as the PPU addresses them */
uint8_t nrt_cpu_peek(const nrt_machine *m, uint16_t addr);  /* side-effect free CPU-visible byte (RAM, WRAM, PRG; else 0) */
void nrt_get_mapper_state(const nrt_machine *m, uint8_t out[16]);   /* mapper registers, for diagnostics only */

/* Battery-backed work RAM. nrt_has_battery() reports the cart's flag; hosts store nrt_wram() (0x2000 bytes) in a file
 * and hand it back with nrt_load_wram() after nrt_machine_init(). A power cycle clears the RAM exactly as the verified
 * model does (parity spec O-41), so a host that wants the save to survive one reloads it afterwards. */
int  nrt_has_battery(const nrt_machine *m);
void nrt_load_wram(nrt_machine *m, const uint8_t *data, uint32_t size);   /* size <= 0x2000, the rest is left as it is */   /* mapper registers, for diagnostics only */

#ifdef __cplusplus
}
#endif

#endif
