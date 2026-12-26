/* nes_platform.h - how lifted code waits for the next video frame.
 *
 * The original spins on ram_nmi_wait ($0040): the main code stores 1 there and loops until the NMI handler (which runs
 * once per frame, always while the main code is in such a spin loop) stores 0. In C the wait is a plain call: the NMI
 * handler runs to completion inside it. Lifted code writes
 *
 *     g.nmi_wait = 1;
 *     wait_for_nmi();
 *
 * and must not contain a loop on nmi_wait.
 */
#ifndef NES_PLATFORM_H
#define NES_PLATFORM_H

void nmi_handler(void);   /* the lifted vec_C0FA_NMI; this exact name */

/* Runs the NMI handler to completion. The test harness and the final program each provide this function. */
void wait_for_nmi(void);

#endif
