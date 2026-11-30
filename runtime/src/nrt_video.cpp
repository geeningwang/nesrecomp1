// nrt_video.cpp - palette-index frame buffer to 32-bit pixels.
//
// The palette is the one nes1 uses (MIT), measured from FCEUX 2.6.6. The frame buffer keeps only two emphasis flag
// bits per pixel (0x40: some colour emphasis, 0xC0: all three), not which channels, so emphasis is shown as dimming.
#include "nrt_video.h"

static const uint32_t kPalette[64] = {
    0x757575, 0x24188E, 0x0000AA, 0x45009E, 0x8E0075, 0xAA0010, 0xA60000, 0x7D0800,
    0x412C00, 0x004500, 0x005100, 0x003C14, 0x183C5D, 0x000000, 0x000000, 0x000000,
    0xBEBEBE, 0x0071EF, 0x2038EF, 0x8200F3, 0xBE00BE, 0xE70059, 0xDB2800, 0xCB4D0C,
    0x8A7100, 0x009600, 0x00AA00, 0x009238, 0x00828A, 0x000000, 0x000000, 0x000000,
    0xFFFFFF, 0x3CBEFF, 0x5D96FF, 0xCF8AFF, 0xF779FF, 0xFF75B6, 0xFF7561, 0xFF9A38,
    0xF3BE3C, 0x82D310, 0x4DDF49, 0x59FB9A, 0x00EBDB, 0x797979, 0x000000, 0x000000,
    0xFFFFFF, 0xAAE7FF, 0xC7D7FF, 0xD7CBFF, 0xFFC7FF, 0xFFC7DB, 0xFFBEB2, 0xFFDBAA,
    0xFFE7A2, 0xE3FFA2, 0xAAF3BE, 0xB2FFCF, 0x9EFFF3, 0xC7C7C7, 0x000000, 0x000000,
};

extern "C" {

uint32_t nrt_palette_argb(unsigned index)
{
    const uint32_t c = kPalette[index & 0x3F];
    const unsigned flag = (index >> 6) & 3;
    if (flag == 0 || flag == 2) return 0xFF000000u | c;   // 0x80: rendering on, no emphasis; 0 never occurs but is harmless
    const unsigned num = flag == 3 ? 3u : 7u, den = flag == 3 ? 4u : 8u;   // all emphasis: 75%, partial: 87.5%
    const uint32_t r = ((c >> 16) & 0xFF) * num / den, g = ((c >> 8) & 0xFF) * num / den, b = (c & 0xFF) * num / den;
    return 0xFF000000u | (r << 16) | (g << 8) | b;
}

void nrt_frame_to_argb(const uint8_t *frame, uint32_t *out)
{
    uint32_t table[256];
    for (unsigned i = 0; i < 256; ++i) table[i] = nrt_palette_argb(i);
    for (unsigned i = 0; i < NRT_FRAME_BYTES; ++i) out[i] = table[frame[i]];
}

}  // extern "C"
