/* nrt_hal.h - the only things a platform port implements (plan section 8.1). The runtime itself needs no host services; the
 * port provides a frame sink, controller state, a debug console and, when sound is wanted, a sample sink. */
#ifndef NRT_HAL_H
#define NRT_HAL_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

void     nrt_hal_init(void);                              /* clocks, console, display, input */
void     nrt_hal_putc(char c);                            /* debug console (UART / semihosting / stdout) */
void     nrt_hal_present(const uint8_t *frame_indexed);   /* 256x240 palette indices, once per emulated frame */
void     nrt_hal_pads(uint8_t pads[4]);                   /* live controller state (A=1 B=2 Select=4 Start=8 Up=0x10 ...) */
void     nrt_hal_audio(const int16_t *samples, uint32_t n); /* mono 16-bit samples produced by the frame, may be a no-op */
uint32_t nrt_hal_ticks_us(void);                          /* free-running microsecond counter, for pacing and profiling */

#ifdef __cplusplus
}
#endif
#endif
