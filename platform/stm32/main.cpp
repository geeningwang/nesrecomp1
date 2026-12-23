// STM32H743 bring-up firmware: the portable runtime plus the recompiled demo game (our own public-safe ROM), a scripted replay,
// and the frame digests of the oracle's hash printed on USART3. Under Renode (platform/stm32/run_renode.sh) or on a board with the
// console on USART3 the digests must equal platform/web/demo/golden.json (the FCEUX 2.6.6 values).
#include <stdint.h>
#include <string.h>

#include "nrt.h"
#include "nrt_hal.h"

extern "C" const nrt_cart nrt_nrt_demo_cart;
extern "C" const nrt_code_module nrt_nrt_demo_module;

#include "demo_input.inc"

namespace {

alignas(16) uint8_t g_machine[48 * 1024];
uint8_t g_frame[NRT_FRAME_BYTES];

inline uint64_t mix64(uint64_t h, uint64_t w)
{
    h ^= w;
    h *= 0x9E3779B97F4A7C15ULL;
    h ^= h >> 32;
    return h;
}

uint64_t frame_hash(const uint8_t *p)
{
    size_t n = NRT_FRAME_BYTES;
    uint64_t h = mix64(0xCBF29CE484222325ULL ^ (uint64_t)NRT_SCREEN_HEIGHT, (uint64_t)n);
    while (n >= 8) {
        uint64_t w;
        memcpy(&w, p, 8);
        h = mix64(h, w);
        p += 8;
        n -= 8;
    }
    uint64_t w = 0;
    for (size_t i = 0; i < n; ++i) w |= (uint64_t)p[i] << (8 * i);
    return mix64(h, w);
}

void puts_(const char *s) { while (*s) nrt_hal_putc(*s++); }

void put_dec(uint32_t v)
{
    char b[11];
    int n = 0;
    do { b[n++] = (char)('0' + v % 10); v /= 10; } while (v);
    while (n) nrt_hal_putc(b[--n]);
}

void put_hex64(uint64_t v)
{
    for (int i = 60; i >= 0; i -= 4) nrt_hal_putc("0123456789ABCDEF"[(v >> i) & 15]);
}

}  // namespace

extern "C" int main(void)
{
    nrt_hal_init();
    puts_("NRT STM32 start\r\n");
    if (nrt_machine_size() > sizeof(g_machine)) { puts_("machine storage too small\r\n"); return 1; }
    nrt_machine *m = nrt_machine_init(g_machine, sizeof(g_machine), &nrt_nrt_demo_cart, g_frame);
    if (!m) { puts_("nrt_machine_init failed\r\n"); return 1; }
    if (nrt_attach_code(m, &nrt_nrt_demo_module) != 0) { puts_("code module rejected\r\n"); return 1; }
    nrt_ports ports = {};
    ports.port_enabled[0] = ports.port_enabled[1] = 1;
    nrt_set_ports(m, &ports);

    static const uint32_t report[] = { 1, 2, 3, 60, 100, 200, 300, 400, 500, 600 };
    const uint32_t frames = (uint32_t)(sizeof(k_replay) / sizeof(k_replay[0]));
    uint32_t next = 0;
    const uint32_t t0 = nrt_hal_ticks_us();
    for (uint32_t f = 1; f <= frames; ++f) {
        const unsigned char *r = k_replay[f - 1];
        if (r[0] & 2) nrt_power_cycle(m);
        if (r[0] & 1) nrt_soft_reset(m);
        const uint8_t pads[4] = { r[1], r[2], 0, 0 };
        nrt_set_pads(m, pads);
        nrt_run_frame(m);
        if (next < sizeof(report) / sizeof(report[0]) && report[next] == f) {
            puts_("frame ");
            put_dec(f);
            puts_(" ");
            put_hex64(frame_hash(g_frame));
#ifdef NRT_STM32_DEBUG
            nrt_state st;
            nrt_get_state(m, &st);
            puts_(" pc "); put_hex64(st.pc); puts_(" cyc "); put_dec((uint32_t)st.cycles); puts_(" ctrl "); put_hex64(st.ctrl);
            puts_(" mask "); put_hex64(st.mask); puts_(" pad "); put_hex64(r[1]);
#endif
            puts_("\r\n");
            ++next;
        }
    }
    nrt_exec_stats st;
    nrt_get_exec_stats(m, &st);
    puts_("generated ");
    put_dec((uint32_t)st.generated);
    puts_(" interpreted ");
    put_dec((uint32_t)st.interpreted);
    puts_("\r\nelapsed_us ");
    put_dec(nrt_hal_ticks_us() - t0);
    puts_("\r\nNRT STM32 DONE\r\n");
#ifdef NRT_HOST
    return 0;
#endif
    for (;;) {}
}

#ifdef NRT_HOST
// Host build of the same firmware logic (digest comparison without a target): console on stdout.
#include <stdio.h>
extern "C" {
void nrt_hal_init(void) {}
void nrt_hal_putc(char c) { putchar(c); }
void nrt_hal_present(const uint8_t *) {}
void nrt_hal_pads(uint8_t pads[4]) { pads[0] = pads[1] = pads[2] = pads[3] = 0; }
void nrt_hal_audio(const int16_t *, uint32_t) {}
uint32_t nrt_hal_ticks_us(void) { return 0; }
}
#else
// ---- the HAL of this port: USART3 console (Renode and the Nucleo's ST-LINK virtual COM port), no display, no pads ----
extern "C" {
#define USART3_BASE 0x40004800u
#define REG32(a) (*(volatile uint32_t *)(a))
void nrt_hal_init(void) { REG32(USART3_BASE + 0x00) = 0x9; }   // CR1: UE | TE
void nrt_hal_putc(char c)
{
    while (!(REG32(USART3_BASE + 0x1C) & 0x80)) {}   // ISR.TXE
    REG32(USART3_BASE + 0x28) = (uint32_t)(unsigned char)c;   // TDR
}
void nrt_hal_present(const uint8_t *) {}
void nrt_hal_pads(uint8_t pads[4]) { pads[0] = pads[1] = pads[2] = pads[3] = 0; }
void nrt_hal_audio(const int16_t *, uint32_t) {}
// DWT cycle counter / 480 would give microseconds on hardware; at the reset clock the counter is read as raw ticks of the core clock.
uint32_t nrt_hal_ticks_us(void)
{
    REG32(0xE000EDFCu) |= 1u << 24;   // DEMCR.TRCENA
    REG32(0xE0001000u) |= 1u;         // DWT_CTRL.CYCCNTENA
    return REG32(0xE0001004u) / 64u;  // 64 MHz HSI after reset
}
}
#endif
