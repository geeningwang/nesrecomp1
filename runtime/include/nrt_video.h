/* nrt_video.h - turning the palette-index frame buffer of nrt.h into pixels (platform independent). */
#ifndef NRT_VIDEO_H
#define NRT_VIDEO_H

#include <stdint.h>

#include "nrt.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 0xAARRGGBB for one frame-buffer byte (bits 0-5 NES colour, bits 6-7 emphasis flag). */
uint32_t nrt_palette_argb(unsigned index);

/* Convert a whole NRT_FRAME_BYTES frame to 0xAARRGGBB pixels (NRT_FRAME_BYTES uint32_t). */
void nrt_frame_to_argb(const uint8_t *frame, uint32_t *out);

#ifdef __cplusplus
}
#endif

#endif
