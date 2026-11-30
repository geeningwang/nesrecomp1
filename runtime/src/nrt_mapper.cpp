// nrt_mapper.cpp - cartridge boards: mappers 0 (NROM), 1 (MMC1), 2 (UxROM), 3 (CNROM) and 7 (AxROM).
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
    has_wram = id != 2 && id != 7;   // FCEUX maps no work RAM for UxROM and AxROM: $6000-$7FFF is open bus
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
    case 7:
        set_prg32(0);
        set_chr8(0);
        set_mirroring(0);
        break;
    default:
        break;
    }
}

void Mapper::reset()
{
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

void Mapper::write(uint16_t addr, uint8_t val, uint64_t cycle)
{
    switch (id) {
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
