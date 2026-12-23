// nrt_mapper.cpp - cartridge boards: mappers 0 (NROM), 1 (MMC1), 2 (UxROM), 3 (CNROM), 4 (MMC3), 5 (MMC5), 7 (AxROM) and 91.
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
    has_wram = id != 2 && id != 5 && id != 7 && id != 91;
    has_hb = id == 4 || id == 91;   // FCEUX maps no work RAM for UxROM, AxROM and mapper 91: $6000-$7FFF is open bus
    reg_lo = (id == 7 || id == 5) ? 0x4020 : id == 91 ? 0x6000 : 0x8000;   // AxROM and MMC5 decode from $4020, mapper 91 over $6000-$7FFF
    split_chr = id == 5;
    power();
}

// Power-on state of the board. CHR RAM gets the power-on pattern and the mapper latch is cleared; the header's mirroring applies until the
// board has a say of its own.
void Mapper::power()
{
    uint8_t keep91[8];
    memcpy(keep91, reg, sizeof(keep91));
    const uint8_t keep_hi = m5.hi;
    const uint8_t keep_count = irq_count, keep_enable = irq_enable;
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
    case 5:
        mmc5_power();
        m5.hi = power_cycles++ ? keep_hi : 0;   // FCEUX does not clear $5130 on a power cycle
        break;
    case 91:
        // FCEUX keeps the board's registers in static variables that a power cycle does not clear (m91_reset probe): only
        // the first power-on starts from zero. The CPU reset releases the IRQ output.
        if (power_cycles++) { memcpy(reg, keep91, sizeof(reg)); irq_count = keep_count; irq_enable = keep_enable; }
        irq_line = false;
        sync91();
        break;
    default:
        break;
    }
}

// Mapper 91 (FCEUX boards/91.cpp, read for the details below): $6000-$6FFF select four 2 KB CHR banks (address bits 0-1),
// $7000/$7001 the 8 KB PRG banks at $8000/$A000, the last two 8 KB banks are fixed at $C000/$E000, $7002 clears and disables
// the IRQ counter, $7003 enables it. The counter clocks once per rendered line (the MMC3 hook) up to 8 and then raises the IRQ.
void Mapper::sync91()
{
    set_prg8(0, reg[4]);
    set_prg8(1, reg[5]);
    set_prg8(2, ~1u);
    set_prg8(3, ~0u);
    for (unsigned i = 0; i < 4; ++i) {
        set_chr1(i * 2, (uint32_t)reg[i] * 2);
        set_chr1(i * 2 + 1, (uint32_t)reg[i] * 2 + 1);
    }
}

// MMC5 -------------------------------------------------------------------------------------------------------------
// Written from FCEUX 2.6.6 boards/mmc5.cpp (parity spec O-51 ff.), including where it differs from the documented chip:
// ExRAM is readable in every mode, $5204 reports "in frame" from the first line of rendering until the frame ends.

uint8_t* Mapper::exram() const { return ppu->nt + 0x800; }

static uint32_t chr_offset(uint32_t bank, uint32_t kb, uint32_t size)
{
    return (bank & pow2_mask(size / (kb * 1024))) * kb * 1024u;
}

// A window whose register has bit 7 clear selects work RAM. The boards this runtime models have none, and FCEUX then leaves
// the window mapped as it was (it only marks it as not driving the bus), so such a window keeps its previous ROM bank here.
void Mapper::mmc5_prg()
{
    const uint32_t size = prg_size;
    const uint8_t* r = m5.prg;
    switch (m5.prg_mode & 3) {
    case 0: {
        const uint32_t base = (((uint32_t)(r[3] & 0x7F) >> 2) & pow2_mask(size / 32768 ? size / 32768 : 1)) * 32768u;
        for (unsigned i = 0; i < 4; ++i) prg_page[i] = (base + i * 0x2000u) % size;
        break;
    }
    case 1:
        for (unsigned i = 0; i < 2; ++i) {
            const uint32_t rv = i ? r[3] : r[1];
            if (i == 0 && !(rv & 0x80)) continue;
            const uint32_t base = (((rv & 0x7F) >> 1) & pow2_mask(size / 16384)) * 16384u;
            prg_page[i * 2] = base;
            prg_page[i * 2 + 1] = base + 0x2000;
        }
        break;
    case 2: {
        if (r[1] & 0x80) {
            const uint32_t base = (((r[1] & 0x7F) >> 1) & pow2_mask(size / 16384)) * 16384u;
            prg_page[0] = base;
            prg_page[1] = base + 0x2000;
        }
        if (r[2] & 0x80) prg_page[2] = (uint32_t)(r[2] & 0x7F & pow2_mask(size / 8192)) * 8192u;
        prg_page[3] = (uint32_t)(r[3] & 0x7F & pow2_mask(size / 8192)) * 8192u;
        break;
    }
    default:
        for (unsigned i = 0; i < 4; ++i)
            if (i == 3 || (r[i] & 0x80)) prg_page[i] = (uint32_t)(r[i] & 0x7F & pow2_mask(size / 8192)) * 8192u;
        break;
    }
}

void Mapper::mmc5_chr_a()
{
    const uint32_t sz = chr_size;
    const uint16_t* a = m5.chr_a;
    switch (m5.chr_mode & 3) {
    case 0:
        for (unsigned i = 0; i < 8; ++i) chr_a_page[i] = chr_offset(a[7], 8, sz) + i * 1024u;
        break;
    case 1:
        for (unsigned i = 0; i < 8; ++i) chr_a_page[i] = chr_offset(a[i < 4 ? 3 : 7], 4, sz) + (i & 3) * 1024u;
        break;
    case 2:
        for (unsigned i = 0; i < 8; ++i) chr_a_page[i] = chr_offset(a[(i >> 1) * 2 + 1], 2, sz) + (i & 1) * 1024u;
        break;
    default:
        for (unsigned i = 0; i < 8; ++i) chr_a_page[i] = chr_offset(a[i], 1, sz);
        break;
    }
}

void Mapper::mmc5_chr_b()
{
    const uint32_t sz = chr_size;
    const uint16_t* b = m5.chr_b;
    switch (m5.chr_mode & 3) {
    case 0:
        for (unsigned i = 0; i < 8; ++i) chr_b_page[i] = chr_offset(b[3], 8, sz) + i * 1024u;
        break;
    case 1:
        for (unsigned i = 0; i < 8; ++i) chr_b_page[i] = chr_offset(b[3], 4, sz) + (i & 3) * 1024u;
        break;
    case 2:
        for (unsigned i = 0; i < 8; ++i) chr_b_page[i] = chr_offset(b[(i & 2) ? 3 : 1], 2, sz) + (i & 1) * 1024u;
        break;
    default:
        for (unsigned i = 0; i < 8; ++i) chr_b_page[i] = chr_offset(b[i & 3], 1, sz);
        break;
    }
}

// The CPU's view of CHR ($2007) is whichever set was applied last: the A set unless a B register was written since.
void Mapper::mmc5_chr_view()
{
    memcpy(chr_page, m5.ab_mode ? chr_b_page : chr_a_page, sizeof(chr_page));
}

void Mapper::mmc5_nt()
{
    for (unsigned x = 0; x < 4; ++x) nt_map[x] = (m5.ntam >> (x * 2)) & 3;
}

void Mapper::mmc5_fill_nt()
{
    uint8_t* fill = exram() + 0x400;
    memset(fill, m5.ntfill, 0x3C0);
    const uint8_t at = (uint8_t)(m5.atfill | (m5.atfill << 2) | (m5.atfill << 4) | (m5.atfill << 6));
    memset(fill + 0x3C0, at, 0x40);
}

void Mapper::power_vram()
{
    if (id != 5 || !ppu) return;
    uint8_t* ex = exram();
    for (unsigned i = 0; i < 0x400; ++i) ex[i] = (i & 4) ? 0xFF : 0x00;   // FCEUX's power-on RAM pattern
    mmc5_fill_nt();
}

// FCEUX GenMMC5Power: registers to their power-on values (the PRG, CHR and nametable registers read $FF), then Synco().
void Mapper::mmc5_power()
{
    const uint8_t hi = m5.hi;
    memset(&m5, 0, sizeof(m5));
    m5.hi = hi;
    memset(m5.prg, 0xFF, sizeof(m5.prg));
    for (unsigned i = 0; i < 8; ++i) m5.chr_a[i] = 0xFF;
    for (unsigned i = 0; i < 4; ++i) m5.chr_b[i] = 0xFF;
    m5.ntam = m5.ntfill = m5.atfill = 0xFF;
    m5.prg_mode = m5.chr_mode = 3;
    irq_line = false;
    power_vram();
    mmc5_prg();
    mmc5_nt();
    mmc5_chr_b();
    mmc5_chr_a();
    mmc5_chr_view();
}

void Mapper::mmc5_write(uint16_t addr, uint8_t val)
{
    if (addr >= 0x5C00) {
        if ((m5.ex_mode & 3) != 3 && ppu) exram()[addr & 0x3FF] = val;   // $5104 = 3: ExRAM is read-only
        return;
    }
    switch (addr) {
    case 0x5100: m5.prg_mode = val; mmc5_prg(); break;
    case 0x5101:
        line_update();
        m5.chr_mode = val;
        mmc5_chr_b();
        mmc5_chr_a();
        mmc5_chr_view();
        break;
    case 0x5104: m5.ex_mode = val; break;
    case 0x5105: m5.ntam = val; mmc5_nt(); break;   // no line_update: FCEUX redirects the nametable pages directly
    case 0x5106: m5.ntfill = val; mmc5_fill_nt(); break;
    case 0x5107: m5.atfill = val; mmc5_fill_nt(); break;
    case 0x5114: case 0x5115: case 0x5116: case 0x5117:
        m5.prg[addr & 3] = val;
        mmc5_prg();
        break;
    case 0x5120: case 0x5121: case 0x5122: case 0x5123: case 0x5124: case 0x5125: case 0x5126: case 0x5127:
        m5.ab_mode = 0;   // FCEUX sets the mode before the bank change draws the pending pixels, so those use the new mode
        line_update();
        m5.chr_a[addr & 7] = (uint16_t)(val | ((m5.hi & 3) << 8));
        mmc5_chr_a();
        mmc5_chr_view();
        break;
    case 0x5128: case 0x5129: case 0x512A: case 0x512B:
        m5.ab_mode = 1;
        line_update();
        m5.chr_b[addr & 3] = (uint16_t)(val | ((m5.hi & 3) << 8));
        mmc5_chr_b();
        mmc5_chr_view();
        break;
    case 0x5130: m5.hi = val; break;
    case 0x5203: irq_line = false; m5.irq_scan = val; break;
    case 0x5204: irq_line = false; m5.irq_en = val & 0x80; break;
    case 0x5205: m5.mul[0] = val; break;
    case 0x5206: m5.mul[1] = val; break;
    default: break;   // $5000-$5015 expansion audio, $5102/$5103 RAM protect, $5113 RAM page, $5200-$5202 split: not modelled
    }
}

uint8_t Mapper::mmc5_read(uint16_t addr, uint8_t bus)
{
    switch (addr) {
    case 0x5204: {
        const uint8_t x = m5.irqr;
        irq_line = false;
        m5.irqr &= 0x40;
        return x;
    }
    case 0x5205: return (uint8_t)(m5.mul[0] * m5.mul[1]);
    case 0x5206: return (uint8_t)((m5.mul[0] * m5.mul[1]) >> 8);
    default: break;
    }
    return addr >= 0x5C00 && ppu ? exram()[addr & 0x3FF] : bus;
}

// FCEUX MMC5_hb(): `scanline` is the line about to be drawn (0-239) or 240 after the last one.
void Mapper::mmc5_hb(int scanline)
{
    const int sl = scanline + 1;
    if (!ppu || !(ppu->reg_mask & 0x18) || sl >= 241) {
        m5.irqr &= (uint8_t)~0xC0;
        m5.line = 0;
        irq_line = false;
        return;
    }
    if (!(m5.irqr & 0x40)) {
        m5.irqr = (uint8_t)((m5.irqr | 0x40) & ~0x80);
        m5.line = 0;
        irq_line = false;
    } else if (++m5.line == m5.irq_scan) {
        m5.irqr |= 0x80;
        if (m5.irq_en & 0x80) irq_line = true;
    }
}

// The RESET button. Only the MMC3 reacts: its bank registers and IRQ counter go back to their power-on values, the
// mirroring register is kept (and re-applied), and the IRQ output is released (FCEUX's reset clears every IRQ source).
void Mapper::reset()
{
    if (id == 4) mmc3_regs_reset();
    if (id == 91 || id == 5) irq_line = false;   // registers and counter are kept; the CPU reset releases the IRQ output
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
    if (id == 91) {
        if (irq_count < 8 && irq_enable && ++irq_count >= 8) irq_line = true;
        return;
    }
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
    case 5:
        if (addr < 0x6000) mmc5_write(addr, val);   // ROM (write-protected) and the absent work RAM ignore writes
        break;
    case 91:
        if (addr < 0x7000) {
            line_update();
            reg[addr & 3] = val;
            sync91();
        } else {
            switch (addr & 3) {
            case 0: case 1: line_update(); reg[4 + (addr & 1)] = val; sync91(); break;   // FCEUX's Sync() also reloads CHR
            case 2: irq_enable = 0; irq_count = 0; irq_line = false; break;
            default: irq_enable = 1; irq_line = false; break;
            }
        }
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
