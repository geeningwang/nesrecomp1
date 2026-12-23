// nrt_internal.hpp - machine state shared by the runtime's components. Not part of the public API.
//
// Derived from the exercised paths of nes1 (MIT) - the lazy line renderer, the interpreter and the CPU-visible
// APU - restructured so that a machine owns all of its state (no globals, no allocation, no host headers).
#pragma once

#include <stdint.h>
#include <string.h>

#include "nrt.h"

namespace nrt {

struct Cpu;
struct Ppu;
struct Apu;

// Cartridge board: bank windows and the register logic of mappers 0, 1, 2, 3, 4 and 7. The CPU sees PRG through four
// 8 KB windows, the PPU sees CHR through eight 1 KB windows, and the four logical nametables map onto the two
// physical 1 KB pages of internal VRAM.
struct Mapper {
    uint8_t        id;
    const uint8_t* prg;
    uint32_t       prg_size;
    uint8_t*       prg_flags;     // optional per-byte tracking, see nrt_prg_track()
    mutable uint32_t absent_reads;
    const uint8_t* chr_rom;       // NULL for CHR RAM
    uint32_t       chr_size;      // bytes of CHR ROM or RAM
    uint8_t*       chr_ram;       // 8 KB inside the machine, used when chr_rom is NULL
    uint8_t        header_vertical;
    uint8_t        battery;
    uint8_t        has_wram;      // $6000-$7FFF is RAM (otherwise open bus)
    uint16_t       reg_lo;        // lowest CPU address that reaches write()
    Ppu*           ppu;           // synchronised before CHR / mirroring changes (FCEUX FCEUPPU_LineUpdate)

    uint32_t       prg_page[4];   // byte offset into prg of each 8 KB window, $8000 / $A000 / $C000 / $E000
    uint32_t       chr_page[8];   // byte offset into the CHR data of each 1 KB window
    uint8_t        nt_map[4];     // physical page of each logical nametable

    uint8_t        reg[8];        // mapper registers (meaning depends on the board)
    uint8_t        shift, count;  // MMC1 serial port
    uint64_t       last_reset;    // CPU cycle of the last MMC1 reset-bit write

    // MMC3 (mapper 4): bank select, mirroring register, and the scanline counter.
    uint8_t        mmc3_cmd, mmc3_mirror, irq_latch, irq_count, irq_enable, irq_reload;
    bool           irq_line;      // level of the cartridge's IRQ output
    uint32_t       power_cycles;  // mapper 91: number of power-ons so far (the first one starts from zero registers)
    bool           has_hb;        // the board clocks a counter once per rendered line (hb())

    // MMC5 (mapper 5): the registers a Castlevania-III-class board needs. Work RAM, expansion audio, the vertical split and
    // ExRAM extended attributes are not modelled (doc/runtime.md).
    struct Mmc5 {
        uint8_t  prg_mode, chr_mode, ex_mode, ntam, ntfill, atfill, ab_mode, hi;
        uint8_t  irq_scan, irq_en, irqr, line;
        uint8_t  prg[4], mul[2];
        uint16_t chr_a[8], chr_b[4];
    } m5;
    bool           split_chr;     // MMC5: sprites, background and the CPU can see different CHR banks
    uint32_t       chr_a_page[8], chr_b_page[8];

    void init(const nrt_cart* cart, uint8_t* chr_ram_storage);
    void power();
    void reset();                 // the RESET button
    void line_update();
    void hb();                    // MMC3: one scanline-counter clock (called by the scheduler where FCEUX calls GameHBIRQHook)
    bool wram_on() const { return has_wram && !(id == 1 && (reg[3] & 0x10)); }   // MMC1: PRG register bit 4 disables the RAM
    void write(uint16_t addr, uint8_t val, uint64_t cycle);
    void mmc5_hb(int scanline);   // MMC5: FCEUX calls MMC5_hb at the start of every visible line and once after the last one
    uint8_t mmc5_read(uint16_t addr, uint8_t bus);
    uint8_t* exram() const;       // MMC5: the 1 KB ExRAM, the third page of the PPU's nametable storage
    void power_vram();            // MMC5: power-on contents of ExRAM and the fill nametable
    uint8_t prg_byte(uint16_t addr) const
    {
        const uint32_t off = prg_page[(addr >> 13) & 3] + (addr & 0x1FFF);
        if (prg_flags) note_read(off);
        return prg[off];
    }
    void note_read(uint32_t off) const
    {
        if (!(prg_flags[off] & 1)) ++absent_reads;
        prg_flags[off] |= 2;
    }
    uint32_t prg_offset(uint16_t addr) const { return prg_page[(addr >> 13) & 3] + (addr & 0x1FFF); }
    uint8_t chr_byte(uint16_t addr) const
    {
        const uint8_t* base = chr_rom ? chr_rom : chr_ram;
        return base[chr_page[(addr >> 10) & 7] + (addr & 0x3FF)];
    }
    void chr_write(uint16_t addr, uint8_t val)
    {
        if (!chr_rom) chr_ram[chr_page[(addr >> 10) & 7] + (addr & 0x3FF)] = val;   // CHR ROM ignores writes (O-32)
    }
    // Pattern fetches of the background and of sprites: they use their own bank sets on an MMC5. FCEUX: the background sees
    // set B with 8x16 sprites and otherwise the set last written, sprites always see set A.
    uint8_t chr_byte_bg(uint16_t addr, bool tall) const
    {
        if (!split_chr) return chr_byte(addr);
        const uint8_t* base = chr_rom ? chr_rom : chr_ram;
        return base[((tall || m5.ab_mode) ? chr_b_page : chr_a_page)[(addr >> 10) & 7] + (addr & 0x3FF)];
    }
    uint8_t chr_byte_spr(uint16_t addr) const
    {
        if (!split_chr) return chr_byte(addr);
        const uint8_t* base = chr_rom ? chr_rom : chr_ram;
        return base[chr_a_page[(addr >> 10) & 7] + (addr & 0x3FF)];
    }
    uint32_t chr_banks_1k() const { return chr_size >> 10; }

private:
    void set_prg16(unsigned window, uint32_t bank);   // window 0 = $8000, 1 = $C000
    void set_prg32(uint32_t bank);
    void set_chr8(uint32_t bank);
    void set_chr4(unsigned half, uint32_t bank);
    void set_mirroring(unsigned mode);                // 0 / 1 single screen, 2 vertical, 3 horizontal
    void mmc1_sync();
    void mmc3_regs_reset();
    void mmc3_sync_prg();
    void sync91();
    void mmc5_power();
    void mmc5_prg();
    void mmc5_chr_a();
    void mmc5_chr_b();
    void mmc5_chr_view();
    void mmc5_nt();
    void mmc5_fill_nt();
    void mmc5_write(uint16_t addr, uint8_t val);
    void mmc3_sync_chr();
    void mmc3_write(uint16_t addr, uint8_t val);
    void set_prg8(unsigned window, uint32_t bank);
    void set_chr1(unsigned window, uint32_t bank);
};

// One length-counter channel: pulse 1, pulse 2, triangle, noise. Envelope, sweep and timer state only
// matter for audio synthesis, which this milestone does not provide.
struct Channel {
    bool    enabled;
    bool    halt;      // length counter halt ($4000/$4004/$400C bit 5, $4008 bit 7)
    uint8_t length;
};

struct Apu {
    uint8_t  reg_shadow[0x18];
    Channel  ch[4];
    int32_t  fhcnt;            // time to the next frame-sequencer step in 1/48 CPU cycle units
    uint8_t  fcnt;
    uint8_t  irq_mode;         // $4017 >> 6
    uint8_t  ch_enable;        // $4015 bits 0-4 as last written
    uint8_t  sirq;             // bit 6 frame IRQ flag, bit 7 DMC IRQ flag
    uint8_t  dmc_format, dmc_dac, dmc_addr_latch, dmc_size_latch;
    uint32_t dmc_addr;
    int32_t  dmc_size;
    uint8_t  dmc_shift, dmc_bits, dmc_buf;
    bool     dmc_have_sample, dmc_have_dma;
    int32_t  dmc_acc, dmc_period;

    const Mapper*  map;        // DMC sample fetches read CPU $8000-$FFFF through the mapped PRG windows

    static const int32_t kFrameStepUnits = 14915 * 24;

    void init(const Mapper* mapper);
    void reset();
    void power();
    void write(uint16_t addr, uint8_t val);
    uint8_t read_status();
    bool irq_line() const { return (sirq & 0xC0) != 0; }
    uint32_t advance(uint32_t cycles, uint8_t& bus);

private:
    void dmc_prepare();
    void frame_update();
    void clock_half_frame();
};

struct Ppu {
    uint8_t  reg_ctrl, reg_mask, reg_status, reg_oam_addr, io_latch, oam_spl;
    uint16_t v, t;
    uint8_t  fine_x, w, data_buf;
    Mapper*  map;              // CHR windows and nametable mapping
    bool     vis_scanline;     // FCEUX's `scanline < 240`, set by the frame scheduler (parity spec O-34)

    uint8_t  nt[0x1000];       // physical nametable RAM; pages 2 and 3 are the MMC5's ExRAM and fill nametable
    uint8_t  pal[0x20];        // palette RAM with the $3F10/14/18/1C mirrors resolved at write time
    uint8_t  oam[0x100];

    // Lazy line renderer state (parity spec O-19)
    bool     rl_on;
    int      rl_sl, rl_first, rl_px;
    uint8_t  bg_pipeline[2][8];
    bool     rl_tofix;
    int64_t  rl_origin;
    uint8_t  ln_col[NRT_SCREEN_WIDTH];
    uint8_t  ln_op[NRT_SCREEN_WIDTH];
    uint8_t  spr_flag[NRT_SCREEN_WIDTH], spr_col[NRT_SCREEN_WIDTH];
    uint8_t  nxt_flag[NRT_SCREEN_WIDTH], nxt_c2[NRT_SCREEN_WIDTH], nxt_pal[NRT_SCREEN_WIDTH];
    int      sphitx;
    uint8_t  sphitdata;
    int      nxt_sphitx;
    uint8_t  nxt_sphitdata;

    uint8_t* fb;               // host frame buffer or NULL
    Cpu*     cpu;

    void init(Mapper* mapper, uint8_t* frame, Cpu* c);
    void reset_registers();
    void power();

    uint8_t cpu_read(uint16_t addr);
    void    cpu_write(uint16_t addr, uint8_t val);
    bool    nmi_enabled() const { return (reg_ctrl & 0x80) != 0; }
    void    raise_vblank();
    void    end_vblank();      // vblank, sprite-0 and overflow flags cleared together
    void    begin_frame() { reg_status &= (uint8_t)~0x40; }
    void    write_oam_byte(uint8_t val);
    void    oam_dma_byte(uint8_t val) { write_oam_byte(val); }

    uint16_t nt_index(uint16_t addr) const;
    uint8_t  mem_read(uint16_t addr) const;
    void     mem_write(uint16_t addr, uint8_t val);

    void copy_horizontal_bits();
    void copy_t_to_v();
    void line_start_frame(int64_t origin_dots, int overshoot);
    void line_next(int sl, int64_t origin_dots, int overshoot);
    void carry_sprite0() { resolve_sprites(); }
    void line_end256(int sl);
    void sync_from_cpu();

private:
    void line_begin(int sl, int64_t origin_dots, int lastpixel);
    void line_sync(int lastpixel);
    void bg_fetch_tile();
    void bg_output_tile(int pos);
    void bg_fill_tile(int pos);
    void check_sprite_hit(int lastpixel);
    void prepare_sprites(int sl);
    void resolve_sprites();
    void y_increment();
};

// Audio synthesis (nrt_audio.cpp): an independent model of the five sound channels, driven by the CPU's writes to
// $4000-$4017 and by the cycle count. It never touches CPU-visible APU state, so enabling it cannot change what a
// game observes; the DMC reads PRG through the mapper windows without side effects.
struct Synth {
    static const uint32_t kRing = 8192;
    static const uint32_t kCpuHz = 1789773;

    struct Env { uint8_t start, divider, decay, period, vol_const, loop; };
    struct Pulse {
        Env e; uint8_t duty, seq, enabled; uint16_t timer, period; int32_t length;
        uint8_t sw_en, sw_period, sw_neg, sw_shift, sw_reload, sw_div;
    };
    struct Tri { uint8_t enabled, control, reload_flag, reload, linear, seq; uint16_t timer, period; int32_t length; };
    struct Noise { Env e; uint8_t enabled, mode; uint16_t timer, period, lfsr; int32_t length; };
    struct Dmc {
        uint8_t enabled, irq_en, loop, level, shift, bits, silence, has, buf;
        uint16_t timer, rate;
        uint32_t addr, start_addr, remaining, start_len;
    };

    bool     on;
    uint32_t rate;
    uint64_t last;               // CPU cycle up to which output has been produced
    uint8_t  fc_mode;            // $4017 bit 7: 5-step
    uint32_t fc_cycle;
    uint8_t  odd;
    Pulse    p[2];
    Tri      tri;
    Noise    noise;
    Dmc      dmc;
    uint32_t acc_n, resample;    // cycles accumulated for the current output sample / rate accumulator
    uint32_t acc[5];
    float    hp_x, hp_y, lp_y, hp_a, lp_a;
    int16_t  ring[kRing];
    uint32_t rd, wr;
    const Mapper* map;

    void init(const Mapper* mapper);
    void enable(uint32_t sample_rate, const uint8_t regs[0x18], uint64_t now);
    void disable() { on = false; }
    void reset_channels();
    void write(uint64_t cycle, uint16_t addr, uint8_t val);
    void run_to(uint64_t cycle);
    uint32_t read(int16_t* out, uint32_t n);
    uint32_t available() const { return wr - rd; }

private:
    void step();
    void clock_quarter();
    void clock_half();
    void emit();
    void dmc_fill();
    void write_reg(uint16_t addr, uint8_t val);
};

// The registers are the canonical C-compatible state (nrt_exec.h) shared with generated code.
struct Cpu : nrt_cpu_regs {
    uint8_t  ram[0x800];
    uint8_t  wram[0x2000];
    Mapper*  map;

    const uint16_t*    code_slot;   // generated instructions: slot by PRG offset (0 = interpret) into code_fns, or NULL
    const nrt_insn_fn* code_fns;
    uint64_t gen_count, interp_count;

    uint8_t  pads[4];
    bool     four_score, famicom4;
    bool     port_enabled[2];
    uint8_t  joy_readbit[2], joy_fc_readbit[2];
    uint8_t  last_strobe;

    Ppu* ppu;
    Apu* apu;
    Synth* synth;              // audio synthesis, or NULL

    void init(Mapper* mapper, Ppu* p, Apu* a);
    void reset();              // power-on reset
    void hot_reset();          // the RESET button
    void power();
    bool step();               // interpret the instruction at rpc; false for an undefined opcode
    void run_one();            // the generated instruction at rpc if there is one, else step()
    bool nmi();
    void arm_delayed_nmi() { if (nmi_state == 0) nmi_state = 1; }
    bool take_pending_nmi();
    bool irq_pending() const { return (apu->irq_line() || map->irq_line) && !(rpi & 0x04) && !jammed; }
    void irq();

    uint8_t rd8(uint16_t a) const;      // side-effect free view of RAM / WRAM / PRG, 0 elsewhere
    uint16_t rd16(uint16_t a) const { return (uint16_t)(rd8(a) | (rd8((uint16_t)(a + 1)) << 8)); }
    uint8_t mem_read(uint16_t addr);
    void    mem_write(uint16_t addr, uint8_t val);
};

}  // namespace nrt

struct nrt_machine {
    nrt::Cpu  cpu;
    nrt::Ppu  ppu;
    nrt::Apu  apu;
    nrt::Mapper map;
    nrt::Synth synth;
    uint8_t   chr_ram[0x2000]; // CHR RAM of boards without CHR ROM
    nrt_hooks hooks;
    uint8_t*  frame;
    int       ppu_budget;      // CPU budget in PPU dots; negative = overshoot debt carried to the next slice (O-9)
    int       kook;            // alternating pre-render length (0 -> 16 dots, 1 -> 15 dots)
    int       ppudead;         // frames still to run without vblank after power-on or reset
    int       cur_scanline;    // visible line being emulated, or -1
    uint64_t  rom_hash;        // identity of the cart, checked when generated code is attached

    void run_ppu(int dots);
    void run_frame();
    bool counter_clock_wanted() const;
    void scanline_counter_clock();
};
