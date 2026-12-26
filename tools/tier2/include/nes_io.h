/* nes_io.h - the only way lifted code touches NES hardware (PPU, APU, controllers, OAM DMA).
 *
 * The test harness supplies these two functions and checks every call against the 6502 original:
 * the order, the register, the value written, and (for OAM DMA) the contents of the 256-byte RAM page.
 * Reads return what the original saw at that moment (vblank flag, VRAM data, controller bit).
 *
 * PPU registers mirror every 8 bytes up to $3FFF; always use the canonical $2000-$2007 names below.
 */
#ifndef NES_IO_H
#define NES_IO_H

#include <stdint.h>

enum nes_reg {
    PPU_CTRL = 0x2000,   /* nametable select, vram increment, sprite/bg pattern tables, NMI enable */
    PPU_MASK = 0x2001,   /* rendering enable, colour effects */
    PPU_STATUS = 0x2002, /* read: bit 7 vblank, bit 6 sprite 0 hit; resets the $2005/$2006 write latch */
    OAM_ADDR = 0x2003,
    OAM_DATA = 0x2004,
    PPU_SCROLL = 0x2005, /* write twice: x then y */
    PPU_ADDR = 0x2006,   /* write twice: high byte then low byte */
    PPU_DATA = 0x2007,
    OAM_DMA = 0x4014,    /* write a RAM page number: copies that 256-byte page to sprite memory */
    APU_STATUS = 0x4015,
    JOY1 = 0x4016,       /* write 1 then 0 to latch the pads; each read returns one button bit */
    JOY2 = 0x4017
};

uint8_t nes_io_read(uint16_t addr);
void nes_io_write(uint16_t addr, uint8_t value);

/* $2006 takes the high byte first. */
static inline void ppu_set_address(uint16_t vram_addr) {
    nes_io_write(PPU_ADDR, (uint8_t)(vram_addr >> 8));
    nes_io_write(PPU_ADDR, (uint8_t)vram_addr);
}

#endif
