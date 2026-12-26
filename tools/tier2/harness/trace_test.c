/* trace_test.c - runs the lifted Pac-Man program against the recorded trace of the original.
 *
 * usage: trace_test trace.bin
 *
 * The program starts at the reset unit. Every nes_io_read returns the value the original saw at that point of the
 * trace; every nes_io_write must equal the next recorded write (register, value, and the page hash for OAM DMA). At
 * each NMI the RAM hash must equal the recorded one. The first difference is reported with its frame number and
 * the test fails; reaching the end of the trace without a difference passes.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "nes_io.h"
#include "nes_platform.h"
#include "pacman_main.h"
#include "pacman_ram.h"

GameState g;

typedef struct { uint8_t kind, val; uint16_t addr; uint32_t aux; } Event;   /* kind 0 read, 1 write, 2 NMI marker */

static Event *ev;
static uint32_t n_ev, pos, frames;

static uint16_t canonical(uint16_t a) { return (a >= 0x2000 && a < 0x4000) ? (uint16_t)(0x2000 | (a & 7)) : a; }

static uint32_t ram_hash(void) {
    uint32_t h = 0x811C9DC5u;
    for (unsigned a = 0x16; a < 0x800; a++) {
        if (a >= 0x100 && a < 0x200) continue;
        h = (h ^ g.raw[a]) * 0x01000193u;
    }
    return h;
}

static uint32_t page_hash(unsigned page) {
    uint32_t h = 0x811C9DC5u;
    for (unsigned i = 0; i < 256; i++) h = (h ^ g.raw[((page & 7) << 8) + i]) * 0x01000193u;
    return h;
}

static void finish(int ok, const char *why, uint32_t got_addr, unsigned got_val) {
    if (ok) {
        printf("PASS: %u events and %u frames reproduced\n", n_ev, frames);
        exit(0);
    }
    printf("FAIL at event %u (frame %u): %s; program did access %04X value %02X", pos, frames, why, got_addr, got_val);
    if (pos < n_ev)
        printf("; trace has %s %04X value %02X", ev[pos].kind == 2 ? "NMI" : ev[pos].kind ? "write" : "read",
               ev[pos].addr, ev[pos].val);
    printf("\n");
    exit(1);
}

uint8_t nes_io_read(uint16_t addr) {
    addr = canonical(addr);
    if (pos >= n_ev) finish(1, "", 0, 0);
    if (ev[pos].kind != 0 || ev[pos].addr != addr) finish(0, "wrong read", addr, 0);
    return ev[pos++].val;
}

void nes_io_write(uint16_t addr, uint8_t value) {
    addr = canonical(addr);
    if (pos >= n_ev) finish(1, "", 0, 0);
    if (ev[pos].kind != 1 || ev[pos].addr != addr || ev[pos].val != value) finish(0, "wrong write", addr, value);
    if (addr == 0x4014 && ev[pos].aux != page_hash(value)) finish(0, "OAM DMA page differs", addr, value);
    pos++;
}

void wait_for_nmi(void) {
    if (pos >= n_ev) finish(1, "", 0, 0);
    if (ev[pos].kind != 2) finish(0, "program waits for an NMI the original did not take", 0, 0);
    if (ev[pos].aux != ram_hash()) {
        printf("RAM differs at the start of the NMI of frame %u (hash %08X, trace %08X)\n", frames, ram_hash(), ev[pos].aux);
        finish(0, "RAM hash", 0, 0);
    }
    pos++;
    frames++;
    nmi_handler();
}

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: %s trace.bin\n", argv[0]); return 2; }
    FILE *f = fopen(argv[1], "rb");
    if (!f) { perror(argv[1]); return 2; }
    char magic[4];
    if (fread(magic, 1, 4, f) != 4 || memcmp(magic, "TRC1", 4) || fread(&n_ev, 4, 1, f) != 1) {
        fprintf(stderr, "bad trace file\n");
        return 2;
    }
    ev = malloc((size_t)n_ev * sizeof *ev);
    if (!ev || fread(ev, sizeof *ev, n_ev, f) != n_ev) { fprintf(stderr, "truncated trace\n"); return 2; }
    fclose(f);
    pacman_run();
    return 0;
}
