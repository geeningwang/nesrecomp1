// nrt_host.hpp - what every front end (desktop, web, test tools) needs around the runtime core: an iNES loader, the
// machine storage, a NESINPUT replay reader, the frame digest, and a WAV writer. Header only, no platform calls.
#ifndef NRT_HOST_HPP
#define NRT_HOST_HPP

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <string>
#include <vector>

#include "nrt.h"

namespace nrt_host {

// The 64-bit digest the oracle tools use for the frame buffer (nes1 common/nesdump.h hash64 with seed = row count), so a
// frame of a running front end can be compared with the FB= field of a nes1/FCEUX/nrt_test dump.
inline uint64_t mix64(uint64_t h, uint64_t w)
{
    h ^= w;
    h *= 0x9E3779B97F4A7C15ULL;
    h ^= h >> 32;
    return h;
}

inline uint64_t hash64(const void *data, size_t n, uint64_t seed = 0)
{
    const uint8_t *p = static_cast<const uint8_t *>(data);
    uint64_t h = mix64(0xCBF29CE484222325ULL ^ seed, (uint64_t)n);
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

inline uint64_t frame_hash(const uint8_t *frame)
{
    return hash64(frame, (size_t)NRT_SCREEN_WIDTH * NRT_SCREEN_HEIGHT, (uint64_t)NRT_SCREEN_HEIGHT);
}

// An iNES image split into the views nrt_cart wants.
struct Rom {
    std::vector<uint8_t> prg, chr;
    bool vertical = false, battery = false;
    unsigned mapper = 0;

    nrt_cart cart() const
    {
        nrt_cart c = {};
        c.prg = prg.data();
        c.prg_size = (uint32_t)prg.size();
        c.chr = chr.empty() ? nullptr : chr.data();
        c.chr_size = (uint32_t)chr.size();
        c.vertical_mirroring = vertical ? 1 : 0;
        c.mapper = (uint8_t)mapper;
        c.battery = battery ? 1 : 0;
        return c;
    }
};

inline bool parse_ines(const uint8_t *d, size_t n, Rom &rom, std::string &err)
{
    if (n < 16 || memcmp(d, "NES\x1a", 4) != 0) { err = "not an iNES ROM"; return false; }
    if ((d[7] & 0x0C) == 0x08) { err = "NES 2.0 headers are not supported"; return false; }
    if (d[6] & 4) { err = "trainers are not supported"; return false; }
    if (d[6] & 8) { err = "four-screen cartridges are not supported"; return false; }
    const size_t prg = (size_t)d[4] * 16384, chr = (size_t)d[5] * 8192;
    if (d[4] < 1 || n != 16 + prg + chr) { err = "file size does not match the iNES header"; return false; }
    rom.mapper = (unsigned)((d[6] >> 4) | (d[7] & 0xF0));
    rom.vertical = (d[6] & 1) != 0;
    rom.battery = (d[6] & 2) != 0;
    rom.prg.assign(d + 16, d + 16 + prg);
    rom.chr.assign(d + 16 + prg, d + n);
    return true;
}

inline bool read_file(const std::string &path, std::vector<uint8_t> &out)
{
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) return false;
    uint8_t buf[8192];
    size_t k;
    out.clear();
    while ((k = fread(buf, 1, sizeof(buf), f)) != 0) out.insert(out.end(), buf, buf + k);
    fclose(f);
    return true;
}

inline bool write_file(const std::string &path, const void *data, size_t n)
{
    FILE *f = fopen(path.c_str(), "wb");
    if (!f) return false;
    const bool ok = fwrite(data, 1, n, f) == n;
    fclose(f);
    return ok;
}

// One machine with its storage and frame buffer.
struct Console {
    std::vector<uint8_t> storage;
    std::vector<uint8_t> frame;
    nrt_machine *m = nullptr;

    bool init(const nrt_cart &cart, const nrt_code_module *module, std::string &err)
    {
        frame.assign(NRT_FRAME_BYTES, 0);
        storage.assign(nrt_machine_size() + nrt_machine_align(), 0);
        uintptr_t p = ((uintptr_t)storage.data() + nrt_machine_align() - 1) & ~(uintptr_t)(nrt_machine_align() - 1);
        m = nrt_machine_init((void *)p, storage.size() - (size_t)(p - (uintptr_t)storage.data()), &cart, frame.data());
        if (!m) { err = "the runtime rejected this cart"; return false; }
        nrt_ports ports = {};
        ports.port_enabled[0] = ports.port_enabled[1] = 1;
        nrt_set_ports(m, &ports);
        if (module) {
            const int rc = nrt_attach_code(m, module);
            if (rc) { err = "generated code rejected (" + std::to_string(rc) + ")"; return false; }
        }
        return true;
    }
    void run(uint8_t pad1, uint8_t pad2)
    {
        const uint8_t pads[4] = { pad1, pad2, 0, 0 };
        nrt_set_pads(m, pads);
        nrt_run_frame(m);
    }
};

// NESINPUT 1 replay files (nes1 doc/state_dump.md): header lines, "data", then "cmd p1 p2 p3 p4" in hex per frame.
// cmd bit 0 = soft reset, bit 1 = power cycle, both applied before the frame runs.
struct Replay {
    struct Frame { uint8_t cmd, pad[4]; };
    std::vector<Frame> frames;
    int ports[3] = { 1, 1, 0 };
    bool four_score = false;

    bool parse(const std::string &text, std::string &err)
    {
        size_t pos = 0;
        bool data = false;
        int line_no = 0;
        while (pos < text.size()) {
            size_t e = text.find('\n', pos);
            if (e == std::string::npos) e = text.size();
            std::string line = text.substr(pos, e - pos);
            pos = e + 1;
            while (!line.empty() && (line.back() == '\r' || line.back() == ' ')) line.pop_back();
            ++line_no;
            if (line.empty()) continue;
            if (!data) {
                if (line_no == 1) { if (line != "NESINPUT 1") { err = "not a NESINPUT 1 file"; return false; } continue; }
                if (line == "data") { data = true; continue; }
                const size_t eq = line.find('=');
                if (eq == std::string::npos) continue;
                const std::string key = line.substr(0, eq);
                const int v = atoi(line.c_str() + eq + 1);
                if (key == "fourscore") four_score = v != 0;
                else if (key == "port0") ports[0] = v;
                else if (key == "port1") ports[1] = v;
                else if (key == "port2") ports[2] = v;
                continue;
            }
            unsigned v[5];
            if (sscanf(line.c_str(), "%x %x %x %x %x", &v[0], &v[1], &v[2], &v[3], &v[4]) != 5) { err = "bad replay line " + std::to_string(line_no); return false; }
            Frame f;
            f.cmd = (uint8_t)v[0];
            for (int i = 0; i < 4; ++i) f.pad[i] = (uint8_t)v[1 + i];
            frames.push_back(f);
        }
        if (!data) { err = "replay has no data section"; return false; }
        return true;
    }
};

// 16-bit mono PCM WAV, written when closed (the size fields need the final length).
struct WavWriter {
    std::vector<int16_t> samples;
    uint32_t rate = 48000;

    bool save(const std::string &path) const
    {
        const uint32_t bytes = (uint32_t)(samples.size() * 2);
        uint8_t h[44];
        auto u32 = [&](int o, uint32_t v) { for (int i = 0; i < 4; ++i) h[o + i] = (uint8_t)(v >> (8 * i)); };
        auto u16 = [&](int o, uint16_t v) { h[o] = (uint8_t)v; h[o + 1] = (uint8_t)(v >> 8); };
        memcpy(h, "RIFF", 4); u32(4, 36 + bytes); memcpy(h + 8, "WAVEfmt ", 8); u32(16, 16); u16(20, 1); u16(22, 1);
        u32(24, rate); u32(28, rate * 2); u16(32, 2); u16(34, 16); memcpy(h + 36, "data", 4); u32(40, bytes);
        FILE *f = fopen(path.c_str(), "wb");
        if (!f) return false;
        bool ok = fwrite(h, 1, 44, f) == 44;
        if (bytes) ok = ok && fwrite(samples.data(), 1, bytes, f) == bytes;
        fclose(f);
        return ok;
    }
};

}  // namespace nrt_host

#endif
