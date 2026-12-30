/* mappy_ram.h - Mappy's 2 KB of CPU RAM for the lifted C: a placeholder for the L4 dry run (no named fields yet; L5
 * names them from source/disassembly/bank_ram.inc). */
#ifndef MAPPY_RAM_H
#define MAPPY_RAM_H

#include <stdint.h>

typedef union {
    uint8_t raw[0x800];
} GameState;

extern GameState g;

#endif
