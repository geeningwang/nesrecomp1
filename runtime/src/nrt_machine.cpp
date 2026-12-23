// nrt_machine.cpp - the frame scheduler and the C API.
//
// The scheduler is nes1's verified frame loop (parity spec O-9, O-25, O-28, O-34, O-38): time is kept in PPU dots,
// an instruction starts whenever any budget is left, and the overshoot of the last instruction is carried into the
// next slice. Per frame: post-render line, vblank + NMI, the rest of vblank, the pre-render line and 240 visible
// lines in the slices 256 + 6 + 63 + 16 dots.
#include "nrt_internal.hpp"

// Interrupt entry costs 7 CPU cycles of the budget.
static const int kDotsPerCpuCycle = 3;

void nrt_machine::run_ppu(int dots)
{
    ppu_budget += dots;
    while (ppu_budget > 0) {
        // Interrupt entry is checked before every instruction (spec O-25, O-28).
        if (cpu.nmi_state) {
            // An NMI armed by a $2000 write is converted at the next boundary and taken at the one after.
            if (cpu.nmi_state == 1) cpu.nmi_state = 2;
            else if (cpu.take_pending_nmi()) {
                ppu_budget -= kDotsPerCpuCycle * 7;
                if (ppu_budget <= 0) break;
            }
        } else if (cpu.irq_pending()) {
            cpu.irq();
            ppu_budget -= kDotsPerCpuCycle * 7;
            if (ppu_budget <= 0) break;
        }
        if (hooks.on_instruction) hooks.on_instruction(hooks.ctx, this);
        const uint64_t before = cpu.cycle;
        cpu.run_one();
        ppu_budget -= kDotsPerCpuCycle * (int)(cpu.cycle - before);
    }
}

// FCEUX: the board's per-line hook runs when the background or sprites are enabled and PPUCTRL bits 3-5 are not both
// pattern tables at $1000 with 8x8 sprites ((PPU[0] & 0x38) != 0x18).
bool nrt_machine::counter_clock_wanted() const
{
    return (ppu.reg_mask & 0x18) != 0 && (ppu.reg_ctrl & 0x38) != 0x18;
}

void nrt_machine::scanline_counter_clock()
{
    if (map.has_hb && counter_clock_wanted()) map.hb();
}

void nrt_machine::run_frame()
{
    // The first two frames after power-on or reset are "ppudead": no vblank flag and no NMI, so the program stays
    // in its vblank wait loop; the frame buffer holds the all-$80 power-up picture (spec O-4).
    if (ppudead > 0) {
        --ppudead;
        run_ppu(262 * 341);
        if (frame) memset(frame, 0x80, NRT_FRAME_BYTES);
        return;
    }

    run_ppu(341);                 // post-render line
    ppu.raise_vblank();
    run_ppu(12);                  // NMI timing window
    if (ppu.nmi_enabled() && cpu.nmi())
        ppu_budget -= kDotsPerCpuCycle * 7;   // the entry's 7 cycles come out of the vblank budget
    run_ppu(6808);                // rest of vblank: (262-242)*341 - 12
    ppu.end_vblank();

    // Pre-render line: 256 + 69 + (16 - kook) dots; line 0 begins at dot 325, where V is loaded from T.
    run_ppu(256);
    scanline_counter_clock();   // FCEUX clocks a line counter here too, before the pre-render line's last 69 dots
    run_ppu(69);
    ppu.copy_t_to_v();
    ppu.line_start_frame((int64_t)cpu.cycle * kDotsPerCpuCycle + ppu_budget, -ppu_budget);
    run_ppu(16 - kook);
    kook ^= 1;
    ppu.begin_frame();

    // 240 visible lines of 341 dots in four slices (256 + 6 + 63 + 16); the line was started at the end of the
    // previous line's third slice and its tiles are drawn lazily as the CPU touches PPU registers (O-19).
    ppu.vis_scanline = true;
    for (int sl = 0; sl < 240; ++sl) {
        cur_scanline = sl;
        if (map.id == 5) map.mmc5_hb(sl);   // before the line's CPU time, as in FCEUX's DoLine
        run_ppu(256);
        ppu.line_end256(sl);
        // FCEUX decides here whether the board's line counter is clocked in the middle of the next slices (rendering on and
        // not both pattern tables at $1000). If rendering was off now but is on after the slices, it is clocked at their end.
        const bool hb_mid = map.has_hb && counter_clock_wanted();
        run_ppu(6);
        ppu.copy_horizontal_bits();
        if (hb_mid) {
            run_ppu(4);
            map.hb();
            run_ppu(59);
        } else {
            run_ppu(63);
            if (map.has_hb && counter_clock_wanted()) map.hb();
        }
        if (sl + 1 < 240)
            ppu.line_next(sl + 1, (int64_t)cpu.cycle * kDotsPerCpuCycle + ppu_budget, -ppu_budget);
        else
            ppu.carry_sprite0();
        if (sl == 239) ppu.vis_scanline = false;   // the tail of line 239 already counts as line 240
        run_ppu(16);
        if (hooks.on_scanline_end) hooks.on_scanline_end(hooks.ctx, this, sl);
        cur_scanline = -1;
    }
    if (map.id == 5) map.mmc5_hb(240);   // FCEUX calls MMC5_hb(scanline) once after the visible lines, before the post-render line
}

extern "C" {

size_t nrt_machine_size(void) { return sizeof(nrt_machine); }
size_t nrt_machine_align(void) { return alignof(nrt_machine); }

void nrt_prg_unpack(const nrt_prg_pack *pack)
{
    memset(pack->image, NRT_PRG_POISON, pack->prg_size);
    for (uint32_t i = 0; i < pack->region_count; ++i) {
        const nrt_prg_region &r = pack->regions[i];
        if (r.offset + r.size <= pack->prg_size) memcpy(pack->image + r.offset, r.bytes, r.size);
    }
    for (uint32_t i = 0; i < pack->code_ptr_count; ++i) {
        const nrt_code_ptr &c = pack->code_ptrs[i];
        if (c.offset + 2 <= pack->prg_size) { pack->image[c.offset] = (uint8_t)c.address; pack->image[c.offset + 1] = (uint8_t)(c.address >> 8); }
    }
}

void nrt_prg_flags_init(uint8_t *flags, uint32_t prg_size, const nrt_prg_pack *pack)
{
    memset(flags, pack ? 0 : 1, prg_size);
    if (!pack) return;
    for (uint32_t i = 0; i < pack->region_count; ++i)
        for (uint32_t k = 0; k < pack->regions[i].size && pack->regions[i].offset + k < prg_size; ++k)
            flags[pack->regions[i].offset + k] = 1;
    for (uint32_t i = 0; i < pack->code_ptr_count; ++i)
        if (pack->code_ptrs[i].offset + 2 <= prg_size) flags[pack->code_ptrs[i].offset] = flags[pack->code_ptrs[i].offset + 1] = 1;
}

void nrt_prg_track(nrt_machine *m, uint8_t *flags)
{
    m->map.prg_flags = flags;
    m->map.absent_reads = 0;
    if (flags) {   // the power-on reset read the reset vector before tracking could start
        m->map.note_read(m->map.prg_offset(0xFFFC));
        m->map.note_read(m->map.prg_offset(0xFFFD));
    }
}
uint32_t nrt_prg_absent_reads(const nrt_machine *m) { return m->map.absent_reads; }

nrt_machine *nrt_machine_init(void *storage, size_t storage_size, const nrt_cart *cart, uint8_t *frame)
{
    if (!storage || storage_size < sizeof(nrt_machine) || ((uintptr_t)storage % alignof(nrt_machine)) != 0) return NULL;
    if (!cart || !cart->prg) return NULL;
    if (cart->prg_size == 0 || cart->prg_size % 16384 != 0 || cart->prg_size > 524288) return NULL;
    if (cart->chr_size != 0 && (cart->chr_size % 8192 != 0 || cart->chr_size > 524288 || !cart->chr)) return NULL;
    switch (cart->mapper) {
    case 0: if ((cart->prg_size != 16384 && cart->prg_size != 32768) || cart->chr_size != 8192) return NULL; break;
    case 1: case 2: case 3: case 4: case 5: case 7: case 91: break;
    default: return NULL;
    }

    if (cart->pack) nrt_prg_unpack(cart->pack);
    nrt_machine *m = (nrt_machine *)storage;
    memset(m, 0, sizeof(*m));
    m->frame = frame;
    m->rom_hash = nrt_rom_hash(cart);
    m->ppudead = 2;
    m->cur_scanline = -1;
    m->map.init(cart, m->chr_ram);
    m->apu.init(&m->map);
    m->ppu.init(&m->map, frame, &m->cpu);
    m->map.ppu = &m->ppu;
    m->map.power_vram();
    m->cpu.init(&m->map, &m->ppu, &m->apu);
    m->synth.init(&m->map);
    m->cpu.synth = &m->synth;
    return m;
}

uint64_t nrt_rom_hash(const nrt_cart *cart)
{
    uint64_t h = 14695981039346656037ULL;
    const uint32_t sizes[3] = { cart->prg_size, cart->chr_size, cart->mapper };
    for (int i = 0; i < 3; ++i)
        for (int b = 0; b < 4; ++b) { h ^= (uint8_t)(sizes[i] >> (8 * b)); h *= 1099511628211ULL; }
    if (!cart->pack)   // a split cart holds only part of the PRG: it is identified by its sizes, mapper and CHR
        for (uint32_t i = 0; i < cart->prg_size; ++i) { h ^= cart->prg[i]; h *= 1099511628211ULL; }
    for (uint32_t i = 0; i < cart->chr_size; ++i) { h ^= cart->chr[i]; h *= 1099511628211ULL; }
    return h;
}

int nrt_attach_code(nrt_machine *m, const nrt_code_module *module)
{
    if (!module) { m->cpu.code_slot = NULL; m->cpu.code_fns = NULL; return 0; }
    if (module->abi != NRT_CODE_ABI || !module->slot || !module->fns) return -1;
    if (module->prg_size != m->map.prg_size) return -2;
    if (module->rom_hash != m->rom_hash) return -3;
    m->cpu.code_slot = module->slot;
    m->cpu.code_fns = module->fns;
    return 0;
}

int nrt_has_code(const nrt_machine *m, uint16_t pc)
{
    return m->cpu.code_slot && pc >= 0x8000 && m->cpu.code_slot[m->map.prg_offset(pc)] != 0;
}

void nrt_get_exec_stats(const nrt_machine *m, nrt_exec_stats *out)
{
    out->generated = m->cpu.gen_count;
    out->interpreted = m->cpu.interp_count;
}

void nrt_set_ports(nrt_machine *m, const nrt_ports *ports)
{
    m->cpu.port_enabled[0] = ports->port_enabled[0] != 0;
    m->cpu.port_enabled[1] = ports->port_enabled[1] != 0;
    m->cpu.four_score = ports->four_score != 0;
    m->cpu.famicom4 = ports->famicom_4player != 0;
}

void nrt_set_pads(nrt_machine *m, const uint8_t pads[4]) { memcpy(m->cpu.pads, pads, 4); }

void nrt_set_hooks(nrt_machine *m, const nrt_hooks *hooks)
{
    if (hooks) m->hooks = *hooks;
    else memset(&m->hooks, 0, sizeof(m->hooks));
}

void nrt_soft_reset(nrt_machine *m)
{
    m->cpu.hot_reset();
    m->map.reset();
    m->ppu.reset_registers();
    m->apu.reset();
    m->synth.reset_channels();
    m->kook = 0;
    m->ppudead = 2;
}

void nrt_power_cycle(nrt_machine *m)
{
    m->map.power();
    m->cpu.power();
    m->ppu.power();
    m->apu.power();
    m->synth.reset_channels();
    m->ppu_budget = 0;
    m->kook = 0;
    m->ppudead = 2;
}

void nrt_run_frame(nrt_machine *m)
{
    m->run_frame();
    m->synth.run_to(m->cpu.cycle);
}

void nrt_audio_enable(nrt_machine *m, uint32_t sample_rate)
{
    if (sample_rate == 0) m->synth.disable();
    else m->synth.enable(sample_rate, m->apu.reg_shadow, m->cpu.cycle);
}

uint32_t nrt_audio_read(nrt_machine *m, int16_t *out, uint32_t n) { return m->synth.read(out, n); }
uint32_t nrt_audio_available(const nrt_machine *m) { return m->synth.available(); }

void nrt_debug_set_pc(nrt_machine *m, uint16_t pc)
{
    m->cpu.rpc = pc;
    m->cpu.rp = 0x24;
    m->cpu.rsp = 0xFD;
    m->cpu.data_bus = 0;
}

void nrt_get_state(const nrt_machine *m, nrt_state *s)
{
    const nrt::Cpu &c = m->cpu;
    const nrt::Ppu &p = m->ppu;
    const nrt::Apu &a = m->apu;
    memset(s, 0, sizeof(*s));
    s->pc = c.rpc;
    s->a = c.ra; s->x = c.rx; s->y = c.ry; s->s = c.rsp; s->p = c.rp;
    s->cycles = c.cycle;
    s->ctrl = p.reg_ctrl; s->mask = p.reg_mask; s->status = p.reg_status; s->oamaddr = p.reg_oam_addr;
    s->v = p.v; s->t = p.t;
    s->fine_x = p.fine_x; s->w = p.w; s->readbuf = p.data_buf;
    s->vertical_mirroring = p.map->nt_map[0] == p.map->nt_map[2] && p.map->nt_map[0] != p.map->nt_map[1];   // FCEUX's rule
    s->data_bus = c.data_bus; s->ppu_latch = p.io_latch;

    memcpy(s->apu_regs, a.reg_shadow, sizeof(s->apu_regs));
    uint8_t *z = s->apu_internal;
    for (int i = 0; i < 4; ++i) z[i] = a.ch[i].length;
    z[4] = a.fcnt; z[5] = a.irq_mode; z[6] = a.sirq; z[7] = a.ch_enable;
    for (int k = 0; k < 4; ++k) z[8 + k] = (uint8_t)((uint32_t)a.fhcnt >> (8 * k));
    z[12] = (uint8_t)a.dmc_addr;  z[13] = (uint8_t)(a.dmc_addr >> 8);
    z[14] = (uint8_t)a.dmc_size;  z[15] = (uint8_t)(a.dmc_size >> 8);
    z[16] = a.dmc_shift;  z[17] = a.dmc_bits;
    z[18] = (uint8_t)a.dmc_acc;     z[19] = (uint8_t)(a.dmc_acc >> 8);
    z[20] = (uint8_t)a.dmc_period;  z[21] = (uint8_t)(a.dmc_period >> 8);
    z[22] = a.dmc_have_sample;  z[23] = a.dmc_have_dma;
    z[24] = a.dmc_buf;  z[25] = a.dmc_dac;  z[26] = a.dmc_format;

    s->io[0] = c.joy_readbit[0];  s->io[1] = c.joy_readbit[1];
    s->io[2] = c.joy_fc_readbit[0];  s->io[3] = c.joy_fc_readbit[1];
    s->io[4] = c.last_strobe;
    s->irq[0] = c.nmi_state;
    s->irq[1] = (a.irq_line() || m->map.irq_line) ? 1 : 0;
    s->irq[2] = c.jammed ? 1 : 0;
}

void nrt_get_prg_view(const nrt_machine *m, uint8_t out[0x8000])
{
    for (unsigned w = 0; w < 4; ++w)
        memcpy(out + w * 0x2000, m->map.prg + m->map.prg_page[w], 0x2000);
}

void nrt_get_chr_view(const nrt_machine *m, uint8_t out[0x2000])
{
    const uint8_t *base = m->map.chr_rom ? m->map.chr_rom : m->map.chr_ram;
    for (unsigned w = 0; w < 8; ++w)
        memcpy(out + w * 0x400, base + m->map.chr_page[w], 0x400);
}

uint32_t nrt_prg_offset(const nrt_machine *m, uint16_t pc) { return m->map.prg_offset(pc); }

void nrt_get_mapper_state(const nrt_machine *m, uint8_t out[16])
{
    memset(out, 0, 16);
    memcpy(out, m->map.reg, 8);
    out[8] = m->map.shift;
    out[9] = m->map.count;
    out[10] = m->map.mmc3_cmd;  out[11] = m->map.irq_latch;  out[12] = m->map.irq_count;
    out[13] = (uint8_t)(m->map.irq_enable | (m->map.irq_reload << 1) | (m->map.irq_line ? 4 : 0));
}

int nrt_current_scanline(const nrt_machine *m) { return m->cur_scanline; }
const uint8_t *nrt_ram(const nrt_machine *m) { return m->cpu.ram; }
const uint8_t *nrt_wram(const nrt_machine *m) { return m->cpu.wram; }
int nrt_has_battery(const nrt_machine *m) { return m->map.battery != 0; }
void nrt_load_wram(nrt_machine *m, const uint8_t *data, uint32_t size)
{
    if (size > sizeof(m->cpu.wram)) size = (uint32_t)sizeof(m->cpu.wram);
    if (data && size) memcpy(m->cpu.wram, data, size);
}
const uint8_t *nrt_nametable_ram(const nrt_machine *m) { return m->ppu.nt; }
const uint8_t *nrt_palette_ram(const nrt_machine *m) { return m->ppu.pal; }
const uint8_t *nrt_oam(const nrt_machine *m) { return m->ppu.oam; }

void nrt_logical_nametables(const nrt_machine *m, uint8_t out[0x1000])
{
    for (unsigned i = 0; i < 0x1000; ++i)
        out[i] = m->ppu.nt[m->ppu.nt_index((uint16_t)(0x2000 + i))];
}

// A debugger view: it must not count as the program reading the byte (nrt_prg_track).
uint8_t nrt_cpu_peek(const nrt_machine *m, uint16_t addr)
{
    return addr >= 0x8000 ? m->map.prg[m->map.prg_offset(addr)] : m->cpu.rd8(addr);
}

}  // extern "C"
