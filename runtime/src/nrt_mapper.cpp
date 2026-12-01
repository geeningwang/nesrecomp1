// nrt_mapper.cpp - cartridge boards: mappers 0 (NROM), 1 (MMC1), 2 (UxROM), 3 (CNROM), 4 (MMC3) and 7 (AxROM).
//
// Written from the documented behaviour of these boards (NESdev wiki: iNES mappers 0-3 and 7, MMC1) and checked
// against FCEUX 2.6.6 with probe ROMs and the games' movies (nes1 doc/parity_spec.md O-44 ff.); where FCEUX differs
// from the hardware documentation the observed FCEUX behaviour is what is implemented and the difference is recorded.
#include "nrt_internal.hpp"

namespace nrt {

static uint32_t pow2_mask(uint32_t n)   // n-1 for powers of two; larger-or-equal power of two otherwise
{
    uint32_t p = 1;
    while (p < n) p <<= 1;
    return p - 1;
}

void Mapper::set_prg16(unsigned window, uint32_t bank)
{
    const uint32_t banks = prg_size / 16384;
    const uint32_t base = (bank % banks) * 16384u;
    prg_page[window * 2] = base;
    prg_page[window * 2 + 1] = base + 0x2000;
}

void Mapper::set_prg32(uint32_t bank)
{
    const uint32_t banks = prg_size / 32768 ? prg_size / 32768 : 1;
    const uint32_t base = (bank % banks) * 32768u;
    for (unsigned i = 0; i < 4; ++i) prg_page[i] = (base + i * 0x2000u) % prg_size;
}

void Mapper::set_chr8(uint32_t bank)
{
    const uint32_t banks = chr_size >= 8192 ? chr_size / 8192 : 1;
    const uint32_t base = (bank & pow2_mask(banks)) * 8192u;
    for (unsigned i = 0; i < 8; ++i) chr_page[i] = (base + i * 1024u) % (chr_size ? chr_size : 8192u);
}

void Mapper::set_chr4(unsigned half, uint32_t bank)
{
    const uint32_t size = chr_size ? chr_size : 8192u;
    const uint32_t banks = size / 4096;
    const uint32_t base = (bank & pow2_mask(banks)) * 4096u;
    for (unsigned i = 0; i < 4; ++i) chr_page[half * 4 + i] = base + i * 1024u;
}

void Mapper::set_prg8(unsigned window, uint32_t bank)
{
    prg_page[window] = (bank & pow2_mask(prg_size / 8192)) * 8192u;
}

void Mapper::set_chr1(unsigned window, uint32_t bank)
{
    const uint32_t size = chr_size ? chr_size : 8192u;
    chr_page[window] = (bank & pow2_mask(size / 1024)) * 1024u;
}

void Mapper::set_mirroring(unsigned mode)
{
    static const uint8_t maps[4][4] = { { 0, 0, 0, 0 }, { 1, 1, 1, 1 }, { 0, 1, 0, 1 }, { 0, 0, 1, 1 } };
    memcpy(nt_map, maps[mode & 3], 4);
}

void Mapper::init(const nrt_cart* cart, uint8_t* chr_ram_storage)
{
    memset(this, 0, sizeof(*this));
    id = cart->mapper;
    prg = cart->prg;
    prg_size = cart->prg_size;
    chr_rom = cart->chr_size ? cart->chr : NULL;
    chr_size = cart->chr_size ? cart->chr_size : 8192;
    chr_ram = chr_ram_storage;
    header_vertical = cart->vertical_mirroring;
    battery = cart->battery;
    has_wram = id != 2 && id != 7;
    has_hb = id == 4;   // FCEUX maps no work RAM for UxROM and AxROM: $6000-$7FFF is open bus
    reg_lo = id == 7 ? 0x4020 : 0x8000;   // FCEUX decodes the AxROM register over $4020-$FFFF
    power();
}

// Power-on state of the board. CHR RAM gets the power-on pattern and the mapper latch is cleared; the header's mirroring applies until the
// board has a say of its own.
void Mapper::power()
{
    memset(reg, 0, sizeof(reg));
    shift = count = 0;
    last_reset = ~(uint64_t)0;
    if (!chr_rom)
        for (unsigned i = 0; i < 0x2000; ++i) chr_ram[i] = (i & 4) ? 0xFF : 0x00;   // FCEUX's power-on RAM pattern
    set_mirroring(header_vertical ? 2 : 3);
    switch (id) {
    case 0:
        if (prg_size == 16384) { set_prg16(0, 0); set_prg16(1, 0); } else set_prg32(0);
        set_chr8(0);
        break;
    case 1:
        reg[0] = 0x1F;           // FCEUX: control = $1F (horizontal, PRG mode 3, 4 KB CHR)
        mmc1_sync();
        break;
    case 2:
        set_prg16(0, 0);
        set_prg16(1, prg_size / 16384 - 1);
        set_chr8(0);
        break;
    case 3:
        if (prg_size == 16384) { set_prg16(0, 0); set_prg16(1, 0); } else set_prg32(0);
        set_chr8(0);
        break;
    case 4:
        mmc3_mirror = header_vertical ? 0 : 1;   // $A000 bit 0 is 1 for horizontal; the header decides at power-on
        mmc3_regs_reset();
        break;
    case 7:
        set_prg32(0);
        set_chr8(0);
        set_mirroring(0);
        break;
    default:
        break;
    }
}

// The RESET button. Only the MMC3 reacts: its bank registers and IRQ counter go back to their power-on values, the
// mirroring register is kept (and re-applied), and the IRQ output is released (FCEUX's reset clears every IRQ source).
void Mapper::reset()
{
    if (id == 4) mmc3_regs_reset();
}

// FCEUX draws the pending part of the current line before a board changes CHR or mirroring (cart.cpp setchr*/
// setmirror call FCEUPPU_LineUpdate), so a bank write moves the picture at the CPU cycle of the write.
void Mapper::line_update()
{
    if (ppu) ppu->sync_from_cpu();
}

void Mapper::mmc1_sync()
{
    const uint8_t control = reg[0];
    set_mirroring(control & 3);
    const uint32_t banks16 = prg_size / 16384;
    const uint32_t b = reg[3] & 0x0F;
    switch ((control >> 2) & 3) {
    case 0:
    case 1: set_prg16(0, b & ~1u); set_prg16(1, (b & ~1u) + 1); break;
    case 2: set_prg16(0, 0); set_prg16(1, b); break;
    default: set_prg16(0, b); set_prg16(1, banks16 - 1); break;
    }
    if (control & 0x10) { set_chr4(0, reg[1]); set_chr4(1, reg[2]); }
    else set_chr8(reg[1] >> 1);
}

// MMC3 -------------------------------------------------------------------------------------------------------------

void Mapper::mmc3_sync_prg()
{
    const uint32_t last = prg_size / 8192 - 1;
    if (mmc3_cmd & 0x40) { set_prg8(2, reg[6]); set_prg8(0, last - 1); }
    else                 { set_prg8(0, reg[6]); set_prg8(2, last - 1); }
    set_prg8(1, reg[7]);
    set_prg8(3, last);
}

void Mapper::mmc3_sync_chr()
{
    const unsigned base = (mmc3_cmd & 0x80) ? 4 : 0;   // the two 2 KB banks and the four 1 KB banks swap halves
    set_chr1((base + 0) & 7, reg[0] & ~1u);
    set_chr1((base + 1) & 7, reg[0] | 1u);
    set_chr1((base + 2) & 7, reg[1] & ~1u);
    set_chr1((base + 3) & 7, reg[1] | 1u);
    set_chr1((base + 4) & 7, reg[2]);
    set_chr1((base + 5) & 7, reg[3]);
    set_chr1((base + 6) & 7, reg[4]);
    set_chr1((base + 7) & 7, reg[5]);
    set_mirroring((mmc3_mirror & 1) ? 3 : 2);
}

void Mapper::mmc3_regs_reset()
{
    static const uint8_t init[8] = { 0, 2, 4, 5, 6, 7, 0, 1 };
    memcpy(reg, init, 8);
    mmc3_cmd = 0;
    irq_count = irq_latch = irq_enable = 0;   // irq_reload is not cleared by a reset
    irq_line = false;
    mmc3_sync_prg();
    mmc3_sync_chr();
}

void Mapper::mmc3_write(uint16_t addr, uint8_t val)
{
    switch (addr & 0xE001) {
    case 0x8000: {
        // Like FCEUX, only a changed mode bit reloads the windows it governs, and only CHR reloads draw the pending line.
        const uint8_t changed = (uint8_t)(val ^ mmc3_cmd);
        mmc3_cmd = val;
        if (changed & 0x40) mmc3_sync_prg();
        if (changed & 0x80) { line_update(); mmc3_sync_chr(); }
        break;
    }
    case 0x8001:
        reg[mmc3_cmd & 7] = val;
        if ((mmc3_cmd & 7) >= 6) mmc3_sync_prg();
        else { line_update(); mmc3_sync_chr(); }
        break;
    case 0xA000:
        line_update();
        mmc3_mirror = val;
        set_mirroring((val & 1) ? 3 : 2);
        break;
    case 0xC000: irq_latch = val; break;
    case 0xC001: irq_reload = 1; break;
    case 0xE000: irq_line = false; irq_enable = 0; break;
    case 0xE001: irq_enable = 1; break;
    default: break;   // $A001 (RAM protect) is not modelled by FCEUX either
    }
}

// One clock of the scanline counter. A counter that reaches zero raises the IRQ if enabled, also when it was reloaded
// with zero (the behaviour of the later chip revision, which is what FCEUX implements).
void Mapper::hb()
{
    const bool reload = irq_count == 0 || irq_reload;
    if (reload) { irq_count = irq_latch; irq_reload = 0; }
    else --irq_count;
    if (irq_count == 0 && irq_enable) irq_line = true;
}

void Mapper::write(uint16_t addr, uint8_t val, uint64_t cycle)
{
    switch (id) {
    case 4:
        mmc3_write(addr, val);
        break;
    case 2:
        line_update();
        set_prg16(0, val);
        break;
    case 3:
        line_update();
        set_chr8(val);
        break;
    case 7:
        line_update();
        set_prg32(val & 0x0F);
        set_mirroring((val >> 4) & 1);
        break;
    case 1: {
        // FCEUX ignores a write that follows a reset-bit write by less than two CPU cycles (the second write of a
        // read-modify-write instruction); two ordinary writes on consecutive cycles both count (m1_mmc1 probe).
        if (last_reset != ~(uint64_t)0 && cycle - last_reset < 2) return;
        if (val & 0x80) {
            last_reset = cycle;
            shift = count = 0;
            reg[0] |= 0x0C;
            mmc1_sync();
            return;
        }
        shift = (uint8_t)(shift | ((val & 1) << count));
        if (++count == 5) {
            const unsigned n = (addr >> 13) & 3;
            reg[n] = shift;
            shift = count = 0;
            if (n != 3) line_update();   // control, CHR0, CHR1 reload CHR; the PRG register does not
            mmc1_sync();
        }
        break;
    }
    default:
        break;
    }
}

}  // namespace nrt
