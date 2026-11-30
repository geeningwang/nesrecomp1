// main.cpp - the SDL2 desktop front end (Windows, Linux, SteamOS).
//
//   game_<name> [options]          a game with its generated code linked in (NRT_EMBEDDED_GAME)
//   nrt_play game.nes [options]    any supported .nes file, interpreter only
//
// The deterministic core (nrt_run_frame) is separate from wall-clock pacing: the loop below only decides when to
// call it. Options (all optional):
//   --scale N        window size multiple (default 3)      --fullscreen    start fullscreen (F11 toggles)
//   --rate HZ        audio sample rate (default 48000)     --no-audio      silent
//   --sav FILE       battery RAM file (default: next to the ROM, or in the user's preference folder)
//   --input FILE     play a NESINPUT replay instead of the keyboard/gamepad
//   --frames N       run N frames and exit, unpaced (smoke tests and digests)
//   --hash LIST      with --frames: print the oracle frame digest after each listed frame (comma list; N is implied)
//   --wav FILE       with --frames: write the audio produced to a WAV file
//   --ppm FILE       with --frames: write the last frame as a binary PPM picture
//   --seconds S      play for S seconds, then quit        --stats         print the achieved frame rate at exit
//   --headless       with --frames: do not start SDL at all
// Keys, player 1: arrows = D-pad, X = A, Z = B, Right Shift or Backspace = Select, Enter = Start.
//       player 2: I/K/J/L = D-pad, O = A, U = B, Right Ctrl = Select, H or Right Alt = Start.
// Gamepads (SDL game controller): D-pad or left stick, south/west = B, east/north = A, Back = Select, Start = Start.
// F1 soft reset, F2 power cycle (battery RAM is kept), F11 or Alt+Enter fullscreen, P pause, Esc quit.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <algorithm>
#include <string>
#include <vector>

#include "nrt_host.hpp"
#include "nrt_video.h"

#ifdef NRT_EMBEDDED_GAME
extern "C" const nrt_game_entry nrt_game_registry[];
extern "C" const unsigned nrt_game_registry_count;
#endif

#ifndef NRT_NO_SDL
#include <SDL.h>
#endif

namespace {

struct Options {
    std::string rom, sav, input, wav, ppm;
    int scale = 3;
    bool fullscreen = false, audio = true, headless = false, par = false, stats = false;
    double seconds = 0;
    int frames = 0;
    uint32_t rate = 48000;
    std::vector<int> hashes;
};

bool parse_args(int argc, char **argv, Options &o, std::string &err)
{
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        auto next = [&](std::string &out) { if (i + 1 >= argc) { err = a + " needs a value"; return false; } out = argv[++i]; return true; };
        std::string v;
        if (a == "--scale") { if (!next(v)) return false; o.scale = std::max(1, atoi(v.c_str())); }
        else if (a == "--fullscreen") o.fullscreen = true;
        else if (a == "--no-audio") o.audio = false;
        else if (a == "--headless") o.headless = true;
        else if (a == "--par") o.par = true;
        else if (a == "--stats") o.stats = true;
        else if (a == "--seconds") { if (!next(v)) return false; o.seconds = atof(v.c_str()); }
        else if (a == "--rate") { if (!next(v)) return false; o.rate = (uint32_t)atoi(v.c_str()); }
        else if (a == "--sav") { if (!next(o.sav)) return false; }
        else if (a == "--input") { if (!next(o.input)) return false; }
        else if (a == "--wav") { if (!next(o.wav)) return false; }
        else if (a == "--ppm") { if (!next(o.ppm)) return false; }
        else if (a == "--frames") { if (!next(v)) return false; o.frames = atoi(v.c_str()); }
        else if (a == "--hash") {
            if (!next(v)) return false;
            size_t p = 0;
            while (p < v.size()) {
                size_t e = v.find(',', p);
                if (e == std::string::npos) e = v.size();
                o.hashes.push_back(atoi(v.substr(p, e - p).c_str()));
                p = e + 1;
            }
        }
        else if (!a.empty() && a[0] != '-' && o.rom.empty()) o.rom = a;
        else { err = "unknown option " + a; return false; }
    }
    if (o.rate < 8000 || o.rate > 96000) { err = "--rate must be 8000-96000"; return false; }
    if (o.headless && o.frames <= 0) { err = "--headless needs --frames"; return false; }
    return true;
}

// The frame of a replay (1-based like the oracle tools): commands first, then the pads.
void apply_replay_frame(nrt_host::Console &con, const nrt_host::Replay &r, int frame, uint8_t pads[2])
{
    pads[0] = pads[1] = 0;
    if (frame < 1 || (size_t)frame > r.frames.size()) return;
    const nrt_host::Replay::Frame &f = r.frames[(size_t)frame - 1];
    if (f.cmd & 2) nrt_power_cycle(con.m);
    if (f.cmd & 1) nrt_soft_reset(con.m);
    pads[0] = f.pad[0];
    pads[1] = f.pad[1];
}

// ----- battery RAM ---------------------------------------------------------------------------------------------

struct Battery {
    std::string path;
    uint64_t saved_hash = 0;

    void load(nrt_machine *m)
    {
        std::vector<uint8_t> d;
        if (!path.empty() && nrt_host::read_file(path, d)) nrt_load_wram(m, d.data(), (uint32_t)d.size());
        saved_hash = nrt_host::hash64(nrt_wram(m), 0x2000);
    }
    void save(nrt_machine *m, bool force = false)
    {
        if (path.empty()) return;
        const uint64_t h = nrt_host::hash64(nrt_wram(m), 0x2000);
        if (h == saved_hash && !force) return;
        if (nrt_host::write_file(path, nrt_wram(m), 0x2000)) saved_hash = h;
        else fprintf(stderr, "warning: cannot write %s\n", path.c_str());
    }
};

#ifndef NRT_NO_SDL

uint8_t keyboard_pad(const Uint8 *k, int player)
{
    uint8_t p = 0;
    if (player == 0) {
        if (k[SDL_SCANCODE_X]) p |= 0x01;
        if (k[SDL_SCANCODE_Z]) p |= 0x02;
        if (k[SDL_SCANCODE_RSHIFT] || k[SDL_SCANCODE_BACKSPACE]) p |= 0x04;
        if (k[SDL_SCANCODE_RETURN]) p |= 0x08;
        if (k[SDL_SCANCODE_UP]) p |= 0x10;
        if (k[SDL_SCANCODE_DOWN]) p |= 0x20;
        if (k[SDL_SCANCODE_LEFT]) p |= 0x40;
        if (k[SDL_SCANCODE_RIGHT]) p |= 0x80;
    } else {
        if (k[SDL_SCANCODE_O]) p |= 0x01;
        if (k[SDL_SCANCODE_U]) p |= 0x02;
        if (k[SDL_SCANCODE_RCTRL]) p |= 0x04;
        if (k[SDL_SCANCODE_RALT] || k[SDL_SCANCODE_H]) p |= 0x08;
        if (k[SDL_SCANCODE_I]) p |= 0x10;
        if (k[SDL_SCANCODE_K]) p |= 0x20;
        if (k[SDL_SCANCODE_J]) p |= 0x40;
        if (k[SDL_SCANCODE_L]) p |= 0x80;
    }
    return p;
}

uint8_t controller_pad(SDL_GameController *c)
{
    if (!c) return 0;
    uint8_t p = 0;
    auto b = [&](SDL_GameControllerButton x) { return SDL_GameControllerGetButton(c, x) != 0; };
    if (b(SDL_CONTROLLER_BUTTON_B) || b(SDL_CONTROLLER_BUTTON_Y)) p |= 0x01;   // east / north -> A
    if (b(SDL_CONTROLLER_BUTTON_A) || b(SDL_CONTROLLER_BUTTON_X)) p |= 0x02;   // south / west -> B
    if (b(SDL_CONTROLLER_BUTTON_BACK)) p |= 0x04;
    if (b(SDL_CONTROLLER_BUTTON_START)) p |= 0x08;
    if (b(SDL_CONTROLLER_BUTTON_DPAD_UP)) p |= 0x10;
    if (b(SDL_CONTROLLER_BUTTON_DPAD_DOWN)) p |= 0x20;
    if (b(SDL_CONTROLLER_BUTTON_DPAD_LEFT)) p |= 0x40;
    if (b(SDL_CONTROLLER_BUTTON_DPAD_RIGHT)) p |= 0x80;
    const int lx = SDL_GameControllerGetAxis(c, SDL_CONTROLLER_AXIS_LEFTX), ly = SDL_GameControllerGetAxis(c, SDL_CONTROLLER_AXIS_LEFTY);
    if (ly < -16000) p |= 0x10;
    if (ly > 16000) p |= 0x20;
    if (lx < -16000) p |= 0x40;
    if (lx > 16000) p |= 0x80;
    return p;
}

#endif

}  // namespace

int main(int argc, char **argv)
{
    Options opt;
    std::string err;
    if (!parse_args(argc, argv, opt, err)) {
        fprintf(stderr, "error: %s\n", err.c_str());
        return 2;
    }

    // ----- the cart -----
    nrt_host::Rom rom;
    nrt_cart cart = {};
    const nrt_code_module *module = nullptr;
    std::string rom_name = "game";
#ifdef NRT_EMBEDDED_GAME
    const nrt_game_entry *game = nullptr;
    if (!opt.rom.empty()) {
        std::vector<uint8_t> data;
        if (!nrt_host::read_file(opt.rom, data) || !nrt_host::parse_ines(data.data(), data.size(), rom, err)) {
            fprintf(stderr, "error: %s: %s\n", opt.rom.c_str(), err.empty() ? "cannot read" : err.c_str());
            return 2;
        }
        const nrt_cart given = rom.cart();
        const uint64_t hash = nrt_rom_hash(&given);
        for (unsigned i = 0; i < nrt_game_registry_count; ++i)
            if (nrt_game_registry[i].module->rom_hash == hash) game = &nrt_game_registry[i];
        if (!game) { fprintf(stderr, "error: %s is not a ROM this program was generated from\n", opt.rom.c_str()); return 2; }
    } else if (nrt_game_registry_count == 1) {
        game = &nrt_game_registry[0];
    } else {
        fprintf(stderr, "error: this program contains %u games; name the ROM\n", nrt_game_registry_count);
        return 2;
    }
    cart = *game->cart;
    if (!getenv("NRT_NO_CODE")) module = game->module;
    rom_name = game->name ? game->name : "game";
#else
    if (opt.rom.empty()) {
        fprintf(stderr, "usage: nrt_play game.nes [options]\n");
        return 2;
    }
    {
        std::vector<uint8_t> data;
        if (!nrt_host::read_file(opt.rom, data) || !nrt_host::parse_ines(data.data(), data.size(), rom, err)) {
            fprintf(stderr, "error: %s: %s\n", opt.rom.c_str(), err.empty() ? "cannot read" : err.c_str());
            return 2;
        }
        cart = rom.cart();
        rom_name = opt.rom;
    }
#endif

    nrt_host::Console con;
    if (!con.init(cart, module, err)) { fprintf(stderr, "error: %s\n", err.c_str()); return 2; }

    nrt_host::Replay replay;
    const bool have_replay = !opt.input.empty();
    if (have_replay) {
        std::vector<uint8_t> d;
        if (!nrt_host::read_file(opt.input, d) || !replay.parse(std::string(d.begin(), d.end()), err)) {
            fprintf(stderr, "error: %s: %s\n", opt.input.c_str(), err.empty() ? "cannot read" : err.c_str());
            return 2;
        }
        nrt_ports ports = {};
        ports.port_enabled[0] = replay.ports[0] == 1;
        ports.port_enabled[1] = replay.ports[1] == 1;
        ports.four_score = replay.four_score;
        ports.famicom_4player = replay.ports[2] == 3;
        nrt_set_ports(con.m, &ports);
    }

    // Battery RAM.
    Battery battery;
    if (nrt_has_battery(con.m)) {
        battery.path = opt.sav;
        if (battery.path.empty()) {
#ifdef NRT_EMBEDDED_GAME
            battery.path = rom_name + ".sav";
#else
            battery.path = opt.rom;
            const size_t dot = battery.path.rfind('.');
            if (dot != std::string::npos) battery.path.resize(dot);
            battery.path += ".sav";
#endif
        }
        battery.load(con.m);
    }

    const bool want_audio = opt.audio || !opt.wav.empty();
    if (want_audio) nrt_audio_enable(con.m, opt.rate);

    // ----- headless / batch mode (no wall clock) -----
    const bool batch = opt.frames > 0;
    nrt_host::WavWriter wav;
    wav.rate = opt.rate;
    std::vector<int16_t> abuf(8192);

#ifndef NRT_NO_SDL
    SDL_Window *window = nullptr;
    SDL_Renderer *renderer = nullptr;
    SDL_Texture *texture = nullptr;
    SDL_AudioDeviceID audio_dev = 0;
    SDL_GameController *pads[2] = { nullptr, nullptr };
    if (!opt.headless) {
        if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_AUDIO | SDL_INIT_GAMECONTROLLER | SDL_INIT_TIMER) != 0) {
            fprintf(stderr, "error: SDL_Init: %s\n", SDL_GetError());
            return 3;
        }
        const int logical_w = opt.par ? 292 : NRT_SCREEN_WIDTH;
        window = SDL_CreateWindow(rom_name.c_str(), SDL_WINDOWPOS_CENTERED, SDL_WINDOWPOS_CENTERED, logical_w * opt.scale,
                                  NRT_SCREEN_HEIGHT * opt.scale, SDL_WINDOW_RESIZABLE | (opt.fullscreen ? SDL_WINDOW_FULLSCREEN_DESKTOP : 0));
        if (!window) { fprintf(stderr, "error: SDL_CreateWindow: %s\n", SDL_GetError()); return 3; }
        renderer = SDL_CreateRenderer(window, -1, batch ? 0 : SDL_RENDERER_PRESENTVSYNC);
        if (!renderer) renderer = SDL_CreateRenderer(window, -1, SDL_RENDERER_SOFTWARE);
        if (!renderer) { fprintf(stderr, "error: SDL_CreateRenderer: %s\n", SDL_GetError()); return 3; }
        SDL_RenderSetLogicalSize(renderer, logical_w, NRT_SCREEN_HEIGHT);
        SDL_RenderSetIntegerScale(renderer, SDL_TRUE);
        texture = SDL_CreateTexture(renderer, SDL_PIXELFORMAT_ARGB8888, SDL_TEXTUREACCESS_STREAMING, NRT_SCREEN_WIDTH, NRT_SCREEN_HEIGHT);
        if (!texture) { fprintf(stderr, "error: SDL_CreateTexture: %s\n", SDL_GetError()); return 3; }
        if (opt.audio && !batch) {
            SDL_AudioSpec want, have;
            SDL_zero(want);
            want.freq = (int)opt.rate;
            want.format = AUDIO_S16SYS;
            want.channels = 1;
            want.samples = 512;
            audio_dev = SDL_OpenAudioDevice(nullptr, 0, &want, &have, 0);
            if (audio_dev) {
                if (have.freq != (int)opt.rate) { opt.rate = (uint32_t)have.freq; nrt_audio_enable(con.m, opt.rate); }
                SDL_PauseAudioDevice(audio_dev, 0);
            } else {
                fprintf(stderr, "warning: no audio device (%s); running silent\n", SDL_GetError());
            }
        }
        int slot = 0;
        for (int i = 0; i < SDL_NumJoysticks() && slot < 2; ++i)
            if (SDL_IsGameController(i)) pads[slot++] = SDL_GameControllerOpen(i);
    }
#else
    if (!opt.headless) { fprintf(stderr, "error: built without SDL; use --headless --frames N\n"); return 2; }
#endif

    std::vector<uint32_t> rgba(NRT_FRAME_BYTES);
    const int last_frame = batch ? opt.frames : 0x7FFFFFFF;
    bool paused = false, quit = false;
    int frame_no = 0;
    uint64_t audio_samples = 0;
    uint64_t perf_freq = 0, next_tick = 0;
#ifndef NRT_NO_SDL
    if (!opt.headless) { perf_freq = SDL_GetPerformanceFrequency(); next_tick = SDL_GetPerformanceCounter(); }
    uint32_t last_save_ms = 0;
    const uint64_t t_start = SDL_GetPerformanceCounter();
#endif
    const double frame_seconds = 1.0 / 60.0988;

    while (!quit && frame_no < last_frame) {
        uint8_t pad[2] = { 0, 0 };
#ifndef NRT_NO_SDL
        if (!opt.headless) {
            SDL_Event e;
            while (SDL_PollEvent(&e)) {
                if (e.type == SDL_QUIT) quit = true;
                else if (e.type == SDL_KEYDOWN && !e.key.repeat) {
                    switch (e.key.keysym.sym) {
                    case SDLK_ESCAPE: quit = true; break;
                    case SDLK_F1: nrt_soft_reset(con.m); break;
                    case SDLK_F2: {
                        std::vector<uint8_t> keep(nrt_wram(con.m), nrt_wram(con.m) + 0x2000);
                        nrt_power_cycle(con.m);
                        if (nrt_has_battery(con.m)) nrt_load_wram(con.m, keep.data(), (uint32_t)keep.size());
                        break;
                    }
                    case SDLK_p: paused = !paused; break;
                    case SDLK_F11: {
                        const bool fs = (SDL_GetWindowFlags(window) & SDL_WINDOW_FULLSCREEN_DESKTOP) != 0;
                        SDL_SetWindowFullscreen(window, fs ? 0 : SDL_WINDOW_FULLSCREEN_DESKTOP);
                        break;
                    }
                    case SDLK_RETURN:
                        if (e.key.keysym.mod & KMOD_ALT) {
                            const bool fs = (SDL_GetWindowFlags(window) & SDL_WINDOW_FULLSCREEN_DESKTOP) != 0;
                            SDL_SetWindowFullscreen(window, fs ? 0 : SDL_WINDOW_FULLSCREEN_DESKTOP);
                        }
                        break;
                    default: break;
                    }
                } else if (e.type == SDL_CONTROLLERDEVICEADDED) {
                    for (int s = 0; s < 2; ++s)
                        if (!pads[s]) { pads[s] = SDL_GameControllerOpen(e.cdevice.which); break; }
                }
            }
            if (quit) break;
            const Uint8 *k = SDL_GetKeyboardState(nullptr);
            for (int p = 0; p < 2; ++p) pad[p] = (uint8_t)(keyboard_pad(k, p) | controller_pad(pads[p]));
            if (paused) { SDL_Delay(16); next_tick = SDL_GetPerformanceCounter(); continue; }
        }
#endif
        ++frame_no;
        if (have_replay) apply_replay_frame(con, replay, frame_no, pad);
        con.run(pad[0], pad[1]);

        uint32_t got = 0;
        if (want_audio) {
            got = nrt_audio_read(con.m, abuf.data(), (uint32_t)abuf.size());
            audio_samples += got;
            if (!opt.wav.empty()) wav.samples.insert(wav.samples.end(), abuf.begin(), abuf.begin() + got);
        }
        if (std::find(opt.hashes.begin(), opt.hashes.end(), frame_no) != opt.hashes.end() || (batch && frame_no == last_frame))
            printf("FB %d %016llX\n", frame_no, (unsigned long long)nrt_host::frame_hash(con.frame.data()));

#ifndef NRT_NO_SDL
        if (!opt.headless) {
            nrt_frame_to_argb(con.frame.data(), rgba.data());
            SDL_UpdateTexture(texture, nullptr, rgba.data(), NRT_SCREEN_WIDTH * 4);
            SDL_RenderClear(renderer);
            SDL_RenderCopy(renderer, texture, nullptr, nullptr);
            SDL_RenderPresent(renderer);
            if (audio_dev && !batch) {
                if (got) SDL_QueueAudio(audio_dev, abuf.data(), got * 2);
                // The audio clock paces the game: keep about three frames of sound queued.
                const uint32_t target = opt.rate / 20 * 2;
                while (SDL_GetQueuedAudioSize(audio_dev) > target && !quit) SDL_Delay(1);
                next_tick = SDL_GetPerformanceCounter();
            } else if (!batch) {
                // No audio device: pace by the clock at 60.0988 Hz.
                next_tick += (uint64_t)(frame_seconds * (double)perf_freq);
                const uint64_t now = SDL_GetPerformanceCounter();
                if (next_tick > now) SDL_Delay((Uint32)((next_tick - now) * 1000 / perf_freq));
                else if (now - next_tick > perf_freq / 4) next_tick = now;
            }
            const uint32_t ms = SDL_GetTicks();
            if (ms - last_save_ms > 5000) { battery.save(con.m); last_save_ms = ms; }
            if (opt.seconds > 0 && (double)(SDL_GetPerformanceCounter() - t_start) / (double)perf_freq >= opt.seconds) quit = true;
        }
#endif
    }

    battery.save(con.m);
#ifndef NRT_NO_SDL
    if (opt.stats && !opt.headless) {
        const double secs = (double)(SDL_GetPerformanceCounter() - t_start) / (double)SDL_GetPerformanceFrequency();
        printf("ran %d frames in %.2f s = %.2f fps\n", frame_no, secs, frame_no / secs);
    }
#endif
    if (!opt.ppm.empty()) {
        nrt_frame_to_argb(con.frame.data(), rgba.data());
        std::vector<uint8_t> img;
        const std::string head = "P6\n" + std::to_string(NRT_SCREEN_WIDTH) + " " + std::to_string(NRT_SCREEN_HEIGHT) + "\n255\n";
        img.assign(head.begin(), head.end());
        for (uint32_t px : rgba) { img.push_back((uint8_t)(px >> 16)); img.push_back((uint8_t)(px >> 8)); img.push_back((uint8_t)px); }
        if (!nrt_host::write_file(opt.ppm, img.data(), img.size())) fprintf(stderr, "warning: cannot write %s\n", opt.ppm.c_str());
    }
    if (!opt.wav.empty()) {
        if (!wav.save(opt.wav)) fprintf(stderr, "warning: cannot write %s\n", opt.wav.c_str());
    }
    if (batch) {
        nrt_exec_stats st;
        nrt_get_exec_stats(con.m, &st);
        printf("done %d frames, %llu audio samples, generated %llu interpreted %llu instructions\n", frame_no,
               (unsigned long long)audio_samples, (unsigned long long)st.generated, (unsigned long long)st.interpreted);
    }
#ifndef NRT_NO_SDL
    if (!opt.headless) {
        if (audio_dev) SDL_CloseAudioDevice(audio_dev);
        for (int s = 0; s < 2; ++s) if (pads[s]) SDL_GameControllerClose(pads[s]);
        if (texture) SDL_DestroyTexture(texture);
        if (renderer) SDL_DestroyRenderer(renderer);
        if (window) SDL_DestroyWindow(window);
        SDL_Quit();
    }
#endif
    (void)rgba; (void)paused; (void)perf_freq; (void)next_tick; (void)frame_seconds;
    return 0;
}
