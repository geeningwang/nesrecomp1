// nrt_audio.cpp - sound synthesis: pulse x2, triangle, noise and DMC, the NES nonlinear mixer, a high-pass and a
// low-pass filter, and a rate converter to the host's sample rate.
//
// Written from the public NESdev description of the 2A03 channels. The CPU-visible side of the APU (frame IRQ, length
// status, DMC fetch stalls) is modelled in nrt_apu.cpp and verified against FCEUX; this file is a separate model that
// only listens to the register writes, so it cannot disturb that parity. Audio output is judged by ear and by
// spectral checks (tests/audio_test.cpp), not compared with FCEUX sample by sample.
#include <math.h>

#include "nrt_internal.hpp"

namespace nrt {

static const uint8_t kLength[32] = {
    10, 254, 20, 2, 40, 4, 80, 6, 160, 8, 60, 10, 14, 12, 26, 14,
    12, 16, 24, 18, 48, 20, 96, 22, 192, 24, 72, 26, 16, 28, 32, 30
};
static const uint8_t kDuty[4][8] = {
    { 0, 1, 0, 0, 0, 0, 0, 0 }, { 0, 1, 1, 0, 0, 0, 0, 0 }, { 0, 1, 1, 1, 1, 0, 0, 0 }, { 1, 0, 0, 1, 1, 1, 1, 1 }
};
static const uint16_t kNoisePeriod[16] = { 4, 8, 16, 32, 64, 96, 128, 160, 202, 254, 380, 508, 762, 1016, 2034, 4068 };
static const uint16_t kDmcRate[16] = { 428, 380, 340, 320, 286, 254, 226, 214, 190, 160, 142, 128, 106, 84, 72, 54 };

void Synth::init(const Mapper* mapper)
{
    memset(this, 0, sizeof(*this));
    map = mapper;
    reset_channels();
}

void Synth::reset_channels()
{
    memset(p, 0, sizeof(p));
    memset(&tri, 0, sizeof(tri));
    memset(&noise, 0, sizeof(noise));
    memset(&dmc, 0, sizeof(dmc));
    noise.lfsr = 1;
    dmc.rate = kDmcRate[0];
    dmc.timer = (uint16_t)(dmc.rate - 1);
    dmc.bits = 8;
    dmc.silence = 1;
    fc_mode = 0;
    fc_cycle = 0;
    odd = 0;
}

void Synth::enable(uint32_t sample_rate, const uint8_t regs[0x18], uint64_t now)
{
    if (sample_rate < 8000) sample_rate = 8000;
    if (sample_rate > 96000) sample_rate = 96000;
    rate = sample_rate;
    on = false;
    reset_channels();
    acc_n = resample = 0;
    memset(acc, 0, sizeof(acc));
    hp_x = hp_y = lp_y = 0.0f;
    hp_a = expf(-6.2831853f * 40.0f / (float)rate);
    lp_a = 1.0f - expf(-6.2831853f * 14000.0f / (float)rate);
    rd = wr = 0;
    last = now;
    on = true;
    // Bring the channels to the state the registers describe (length counters stay empty until the next write).
    write_reg(0x4015, regs[0x15] & 0x1F);
    for (uint16_t a = 0x4000; a <= 0x4013; ++a) {
        const bool length_load = (a & 3) == 3 && a <= 0x400F;
        if (length_load) continue;
        write_reg(a, regs[a - 0x4000]);
    }
}

void Synth::write(uint64_t cycle, uint16_t addr, uint8_t val)
{
    if (!on) return;
    run_to(cycle);
    write_reg(addr, val);
}

void Synth::write_reg(uint16_t addr, uint8_t val)
{
    if (addr <= 0x4007) {
        Pulse& c = p[(addr >> 2) & 1];
        switch (addr & 3) {
        case 0:
            c.duty = val >> 6;
            c.e.loop = (val >> 5) & 1;
            c.e.vol_const = (val >> 4) & 1;
            c.e.period = val & 15;
            break;
        case 1:
            c.sw_en = val >> 7;
            c.sw_period = (val >> 4) & 7;
            c.sw_neg = (val >> 3) & 1;
            c.sw_shift = val & 7;
            c.sw_reload = 1;
            break;
        case 2:
            c.period = (uint16_t)((c.period & 0x700) | val);
            break;
        default:
            c.period = (uint16_t)((c.period & 0xFF) | ((val & 7) << 8));
            if (c.enabled) c.length = kLength[val >> 3];
            c.seq = 0;
            c.e.start = 1;
            break;
        }
    } else if (addr >= 0x4008 && addr <= 0x400B) {
        switch (addr & 3) {
        case 0: tri.control = val >> 7; tri.reload = val & 0x7F; break;
        case 2: tri.period = (uint16_t)((tri.period & 0x700) | val); break;
        case 3:
            tri.period = (uint16_t)((tri.period & 0xFF) | ((val & 7) << 8));
            if (tri.enabled) tri.length = kLength[val >> 3];
            tri.reload_flag = 1;
            break;
        default: break;
        }
    } else if (addr >= 0x400C && addr <= 0x400F) {
        switch (addr & 3) {
        case 0:
            noise.e.loop = (val >> 5) & 1;
            noise.e.vol_const = (val >> 4) & 1;
            noise.e.period = val & 15;
            break;
        case 2:
            noise.mode = val >> 7;
            noise.period = kNoisePeriod[val & 15];
            break;
        case 3:
            if (noise.enabled) noise.length = kLength[val >> 3];
            noise.e.start = 1;
            break;
        default: break;
        }
    } else if (addr == 0x4010) {
        dmc.irq_en = val >> 7;
        dmc.loop = (val >> 6) & 1;
        dmc.rate = kDmcRate[val & 15];
    } else if (addr == 0x4011) {
        dmc.level = val & 0x7F;
    } else if (addr == 0x4012) {
        dmc.start_addr = 0xC000u + ((uint32_t)val << 6);
    } else if (addr == 0x4013) {
        dmc.start_len = ((uint32_t)val << 4) + 1;
    } else if (addr == 0x4015) {
        p[0].enabled = val & 1;
        p[1].enabled = (val >> 1) & 1;
        tri.enabled = (val >> 2) & 1;
        noise.enabled = (val >> 3) & 1;
        if (!p[0].enabled) p[0].length = 0;
        if (!p[1].enabled) p[1].length = 0;
        if (!tri.enabled) tri.length = 0;
        if (!noise.enabled) noise.length = 0;
        dmc.enabled = (val >> 4) & 1;
        if (!dmc.enabled) dmc.remaining = 0;
        else if (dmc.remaining == 0) { dmc.addr = dmc.start_addr; dmc.remaining = dmc.start_len; }
    } else if (addr == 0x4017) {
        fc_mode = val >> 7;
        fc_cycle = 0;
        if (fc_mode) { clock_quarter(); clock_half(); }
    }
}

static void clock_env(Synth::Env& e)
{
    if (e.start) {
        e.start = 0;
        e.decay = 15;
        e.divider = e.period;
    } else if (e.divider == 0) {
        e.divider = e.period;
        if (e.decay) --e.decay;
        else if (e.loop) e.decay = 15;
    } else {
        --e.divider;
    }
}

static int pulse_target(const Synth::Pulse& c, int index)
{
    const int change = c.period >> c.sw_shift;
    if (c.sw_neg) return c.period - change - (index == 0 ? 1 : 0);
    return c.period + change;
}

void Synth::clock_quarter()
{
    clock_env(p[0].e);
    clock_env(p[1].e);
    clock_env(noise.e);
    if (tri.reload_flag) tri.linear = tri.reload;
    else if (tri.linear) --tri.linear;
    if (!tri.control) tri.reload_flag = 0;
}

void Synth::clock_half()
{
    for (int i = 0; i < 2; ++i) {
        Pulse& c = p[i];
        if (!c.e.loop && c.length > 0) --c.length;
        const int target = pulse_target(c, i);
        const bool mute = c.period < 8 || target > 0x7FF;
        if (c.sw_div == 0 && c.sw_en && c.sw_shift && !mute) c.period = (uint16_t)target;
        if (c.sw_div == 0 || c.sw_reload) { c.sw_div = c.sw_period; c.sw_reload = 0; }
        else --c.sw_div;
    }
    if (!tri.control && tri.length > 0) --tri.length;
    if (!noise.e.loop && noise.length > 0) --noise.length;
}

void Synth::dmc_fill()
{
    if (dmc.has || dmc.remaining == 0) return;
    dmc.buf = map->prg_byte((uint16_t)(dmc.addr | 0x8000u));
    dmc.has = 1;
    dmc.addr = 0x8000u | ((dmc.addr + 1) & 0x7FFFu);
    if (--dmc.remaining == 0 && dmc.loop) { dmc.addr = dmc.start_addr; dmc.remaining = dmc.start_len; }
}

void Synth::step()
{
    // Frame sequencer.
    ++fc_cycle;
    if (!fc_mode) {
        switch (fc_cycle) {
        case 7457: clock_quarter(); break;
        case 14913: clock_quarter(); clock_half(); break;
        case 22371: clock_quarter(); break;
        case 29829: clock_quarter(); clock_half(); break;
        case 29830: fc_cycle = 0; break;
        default: break;
        }
    } else {
        switch (fc_cycle) {
        case 7457: clock_quarter(); break;
        case 14913: clock_quarter(); clock_half(); break;
        case 22371: clock_quarter(); break;
        case 37281: clock_quarter(); clock_half(); break;
        case 37282: fc_cycle = 0; break;
        default: break;
        }
    }

    // Timers. Pulse timers run at half the CPU rate, the others at the CPU rate.
    odd ^= 1;
    if (odd) {
        for (int i = 0; i < 2; ++i) {
            Pulse& c = p[i];
            if (c.timer == 0) { c.timer = c.period; c.seq = (uint8_t)((c.seq + 1) & 7); }
            else --c.timer;
        }
    }
    if (tri.timer == 0) {
        tri.timer = tri.period;
        if (tri.length > 0 && tri.linear > 0) tri.seq = (uint8_t)((tri.seq + 1) & 31);
    } else --tri.timer;
    if (noise.timer == 0) {
        noise.timer = (uint16_t)((noise.period ? noise.period : 4) - 1);   // the table holds CPU cycles per step
        const uint16_t fb = (uint16_t)((noise.lfsr & 1) ^ ((noise.lfsr >> (noise.mode ? 6 : 1)) & 1));
        noise.lfsr = (uint16_t)((noise.lfsr >> 1) | (fb << 14));
    } else --noise.timer;
    dmc_fill();
    if (dmc.timer == 0) {
        dmc.timer = (uint16_t)(dmc.rate - 1);   // the table holds CPU cycles per bit
        if (!dmc.silence) {
            if (dmc.shift & 1) { if (dmc.level <= 125) dmc.level += 2; }
            else if (dmc.level >= 2) dmc.level -= 2;
            dmc.shift >>= 1;
        }
        if (--dmc.bits == 0) {
            dmc.bits = 8;
            if (dmc.has) { dmc.shift = dmc.buf; dmc.has = 0; dmc.silence = 0; }
            else dmc.silence = 1;
        }
    } else --dmc.timer;

    // Channel outputs.
    uint32_t o[5];
    for (int i = 0; i < 2; ++i) {
        const Pulse& c = p[i];
        const bool mute = c.length == 0 || c.period < 8 || pulse_target(c, i) > 0x7FF || !kDuty[c.duty][c.seq];
        o[i] = mute ? 0u : (c.e.vol_const ? c.e.period : c.e.decay);
    }
    o[2] = tri.period < 2 ? 7u : (tri.seq < 16 ? 15u - tri.seq : (uint32_t)tri.seq - 16u);
    o[3] = (noise.length == 0 || (noise.lfsr & 1)) ? 0u : (noise.e.vol_const ? noise.e.period : noise.e.decay);
    o[4] = dmc.level;
    for (int i = 0; i < 5; ++i) acc[i] += o[i];
    ++acc_n;
}

void Synth::emit()
{
    const float n = (float)acc_n;
    const float p1 = (float)acc[0] / n, p2 = (float)acc[1] / n, t = (float)acc[2] / n, ns = (float)acc[3] / n,
                d = (float)acc[4] / n;
    float out = 0.0f;
    if (p1 + p2 > 0.0f) out += 95.88f / (8128.0f / (p1 + p2) + 100.0f);
    const float tnd = t / 8227.0f + ns / 12241.0f + d / 22638.0f;
    if (tnd > 0.0f) out += 159.79f / (1.0f / tnd + 100.0f);
    for (int i = 0; i < 5; ++i) acc[i] = 0;
    acc_n = 0;

    // First-order high-pass (about 40 Hz) removes the DC level, first-order low-pass (about 14 kHz) softens the top.
    hp_y = hp_a * (hp_y + out - hp_x);
    hp_x = out;
    lp_y += lp_a * (hp_y - lp_y);
    float v = lp_y * 40000.0f;
    if (v > 32767.0f) v = 32767.0f;
    if (v < -32768.0f) v = -32768.0f;
    if (wr - rd < kRing) ring[wr++ % kRing] = (int16_t)v;
}

void Synth::run_to(uint64_t cycle)
{
    if (!on) return;
    if (cycle > last + 2000000) last = cycle - 2000000;   // never spin for more than ~1 s of CPU time
    while (last < cycle) {
        step();
        ++last;
        resample += rate;
        if (resample >= kCpuHz) { resample -= kCpuHz; emit(); }
    }
}

uint32_t Synth::read(int16_t* out, uint32_t n)
{
    uint32_t c = 0;
    while (c < n && rd != wr) out[c++] = ring[rd++ % kRing];
    return c;
}

}  // namespace nrt
