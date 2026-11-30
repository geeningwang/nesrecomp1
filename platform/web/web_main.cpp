// web_main.cpp - the WebAssembly front end's C interface (Emscripten). The page (www/nrt-web.js) owns the canvas, the audio
// worklet, input and storage; this file only wraps the runtime for it. It builds with or without generated code linked in:
// a ROM whose identity matches a linked game runs recompiled, anything else runs in the interpreter.
#include <emscripten.h>

#include <stdint.h>
#include <string.h>

#include <string>
#include <vector>

#include "nrt_host.hpp"
#include "nrt_video.h"

#ifdef NRT_EMBEDDED_GAME
extern "C" const nrt_game_entry nrt_game_registry[];
extern "C" const unsigned nrt_game_registry_count;
#endif

namespace {

nrt_host::Rom g_rom;
nrt_host::Console g_con;
std::vector<uint32_t> g_argb(NRT_FRAME_BYTES);
std::vector<uint8_t> g_rgba(NRT_FRAME_BYTES * 4);
std::vector<int16_t> g_audio(4096);
int g_audio_count = 0;
int g_generated = 0;
uint64_t g_rom_id = 0;
std::string g_error;

const nrt_game_entry *find_game(const nrt_cart &cart)
{
#ifdef NRT_EMBEDDED_GAME
    const uint64_t hash = nrt_rom_hash(&cart);
    for (unsigned i = 0; i < nrt_game_registry_count; ++i)
        if (nrt_game_registry[i].module->rom_hash == hash) return &nrt_game_registry[i];
#else
    (void)cart;
#endif
    return nullptr;
}

bool start(const nrt_cart &cart, const nrt_code_module *module, int rate)
{
    g_con = nrt_host::Console();
    std::string err;
    if (!g_con.init(cart, module, err)) { g_error = err; return false; }
    g_generated = module ? 1 : 0;
    g_rom_id = nrt_rom_hash(&cart);
    nrt_audio_enable(g_con.m, (uint32_t)rate);
    return true;
}

}  // namespace

extern "C" {

// Load an iNES image. Returns 0 on success, 1 for a bad image, 2 if the runtime rejected the cart.
EMSCRIPTEN_KEEPALIVE int nrt_web_init(const uint8_t *data, int size, int rate)
{
    g_error.clear();
    if (!nrt_host::parse_ines(data, (size_t)size, g_rom, g_error)) return 1;
    const nrt_cart cart = g_rom.cart();
    const nrt_game_entry *game = find_game(cart);
    return start(game ? *game->cart : cart, game ? game->module : nullptr, rate) ? 0 : 2;
}

// Start the first linked game without a ROM file (private builds). Returns 0, or 3 if nothing is linked in.
EMSCRIPTEN_KEEPALIVE int nrt_web_init_embedded(int rate)
{
#ifdef NRT_EMBEDDED_GAME
    if (nrt_game_registry_count) {
        g_error.clear();
        return start(*nrt_game_registry[0].cart, nrt_game_registry[0].module, rate) ? 0 : 2;
    }
#endif
    (void)rate;
    return 3;
}

EMSCRIPTEN_KEEPALIVE const char *nrt_web_error(void) { return g_error.c_str(); }
EMSCRIPTEN_KEEPALIVE int nrt_web_generated(void) { return g_generated; }

// One frame with the given pad bytes (A=1 B=2 Select=4 Start=8 Up=0x10 Down=0x20 Left=0x40 Right=0x80).
EMSCRIPTEN_KEEPALIVE void nrt_web_frame(int pad1, int pad2)
{
    g_con.run((uint8_t)pad1, (uint8_t)pad2);
    g_audio_count = (int)nrt_audio_read(g_con.m, g_audio.data(), (uint32_t)g_audio.size());
}

// The finished frame as RGBA bytes (canvas ImageData order) and the audio produced by the last frame.
EMSCRIPTEN_KEEPALIVE const uint8_t *nrt_web_pixels(void)
{
    nrt_frame_to_argb(g_con.frame.data(), g_argb.data());
    for (size_t i = 0; i < g_argb.size(); ++i) {
        const uint32_t p = g_argb[i];
        g_rgba[i * 4 + 0] = (uint8_t)(p >> 16);
        g_rgba[i * 4 + 1] = (uint8_t)(p >> 8);
        g_rgba[i * 4 + 2] = (uint8_t)p;
        g_rgba[i * 4 + 3] = 0xFF;
    }
    return g_rgba.data();
}
EMSCRIPTEN_KEEPALIVE const int16_t *nrt_web_audio(void) { return g_audio.data(); }
EMSCRIPTEN_KEEPALIVE int nrt_web_audio_count(void) { return g_audio_count; }

// The oracle's frame digest (nes1 hash64 of the palette-index frame), as two 32-bit halves.
EMSCRIPTEN_KEEPALIVE uint32_t nrt_web_hash_lo(void) { return (uint32_t)nrt_host::frame_hash(g_con.frame.data()); }
EMSCRIPTEN_KEEPALIVE uint32_t nrt_web_hash_hi(void) { return (uint32_t)(nrt_host::frame_hash(g_con.frame.data()) >> 32); }

EMSCRIPTEN_KEEPALIVE void nrt_web_soft_reset(void) { nrt_soft_reset(g_con.m); }
EMSCRIPTEN_KEEPALIVE void nrt_web_power_cycle(void)
{
    std::vector<uint8_t> keep(nrt_wram(g_con.m), nrt_wram(g_con.m) + 0x2000);
    nrt_power_cycle(g_con.m);
    if (nrt_has_battery(g_con.m)) nrt_load_wram(g_con.m, keep.data(), (uint32_t)keep.size());
}

// Battery RAM and the id the page keys its IndexedDB records with.
EMSCRIPTEN_KEEPALIVE int nrt_web_battery(void) { return nrt_has_battery(g_con.m); }
EMSCRIPTEN_KEEPALIVE const uint8_t *nrt_web_wram(void) { return nrt_wram(g_con.m); }
EMSCRIPTEN_KEEPALIVE void nrt_web_load_wram(const uint8_t *data, int size) { nrt_load_wram(g_con.m, data, (uint32_t)size); }
EMSCRIPTEN_KEEPALIVE uint32_t nrt_web_rom_id_lo(void) { return (uint32_t)g_rom_id; }
EMSCRIPTEN_KEEPALIVE uint32_t nrt_web_rom_id_hi(void) { return (uint32_t)(g_rom_id >> 32); }

EMSCRIPTEN_KEEPALIVE int nrt_web_audio_ring(void) { return (int)nrt_audio_available(g_con.m); }

}  // extern "C"
