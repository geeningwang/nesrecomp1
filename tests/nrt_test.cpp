// nrt_test - headless harness for the runtime core. It takes the command line of nes1's and FCEUX's dump mode
// (`<rom> --dump DIR --frames N --input FILE ...`, see nes1 doc/state_dump.md) and writes the same NESDUMP 3
// files, so tool/compare_dumps.py can compare it with either of them.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <map>
#include <algorithm>
#include <set>
#include <vector>

#include "common/nesdump.h"
#include "nrt.h"

#ifdef NRT_EMBEDDED_GAME
// Built together with the output of tools/gen_insn.py + gen_registry.py: the games' PRG/CHR images and generated
// code are linked in and found by the identity of the ROM given on the command line.
extern "C" const nrt_game_entry nrt_game_registry[];
extern "C" const unsigned nrt_game_registry_count;
#endif

namespace {

// One ROM read site (an instruction at a physical PRG offset) and what its index registers and effective addresses were.
struct SiteProfile {
    uint8_t op = 0;
    uint64_t count = 0;
    int idx_min = 256, idx_max = -1;              // index register value (X or Y); the pointer's Y for (zp),Y
    int eff_min = 0x10000, eff_max = -1;          // effective CPU address
};

struct Harness {
    std::map<uint32_t, SiteProfile> sites;        // NRT_INDEX_PROFILE: ROM read sites with indexed / indirect addressing
    bool profile_sites = false;
    std::set<uint32_t> interpreted_offsets;   // physical PRG offsets that ran in the interpreter although generated code is attached
    nrt_machine*      machine = nullptr;
    nesdump::Recorder rec;
    mutable std::vector<uint8_t> prg32, chr;   // dump views: CPU $8000-$FFFF and PPU $0000-$1FFF as currently mapped
    std::vector<uint8_t> frame;
    int frame_no = 0;
    bool track_coverage = false;

    void fill(nesdump::State& s) const
    {
        nrt_state st;
        nrt_get_state(machine, &st);
        s.pc = st.pc; s.a = st.a; s.x = st.x; s.y = st.y; s.s = st.s; s.p = st.p;
        s.cycles = st.cycles;
        s.ctrl = st.ctrl; s.mask = st.mask; s.status = st.status; s.oamaddr = st.oamaddr;
        s.v = st.v; s.t = st.t;
        s.fine_x = st.fine_x; s.w = st.w; s.readbuf = st.readbuf;
        s.mirror = st.vertical_mirroring ? 'V' : 'H';
        s.db = st.data_bus; s.ppu_latch = st.ppu_latch;
        memcpy(s.apu, st.apu_regs, sizeof(s.apu));
        memcpy(s.apuz, st.apu_internal, sizeof(s.apuz));
        memcpy(s.io, st.io, sizeof(s.io));
        memcpy(s.irq, st.irq, sizeof(s.irq));
        memcpy(s.ram, nrt_ram(machine), sizeof(s.ram));
        memcpy(s.wram, nrt_wram(machine), sizeof(s.wram));
        memcpy(s.nt, nrt_nametable_ram(machine), sizeof(s.nt));
        nrt_logical_nametables(machine, s.ntv);
        memcpy(s.pal, nrt_palette_ram(machine), sizeof(s.pal));
        memcpy(s.oam, nrt_oam(machine), sizeof(s.oam));
        nrt_get_chr_view(machine, chr.data());
        nrt_get_prg_view(machine, prg32.data());
        s.chr = chr.data();
        s.prg = prg32.data();
        s.fb = frame.data();
    }

    void emit(const char* event, int pc_trigger, int pc_hit, int insn_no)
    {
        nesdump::State s;
        memset(&s, 0, sizeof(s));
        s.event = event;
        s.frame = frame_no;
        s.scanline = nrt_current_scanline(machine);
        s.pc_trigger = pc_trigger;
        s.pc_hit = pc_hit;
        s.insn_no = insn_no;
        fill(s);
        rec.write_event(s);
    }

    // Reads that can reach the ROM through an index or a pointer: ALU group (zp,X) (zp),Y abs,Y abs,X, LDX abs,Y, LDY abs,X.
    void profile(nrt_machine* m, const nrt_state& st)
    {
        const uint8_t op = nrt_cpu_peek(m, st.pc);
        const bool alu = (op & 3) == 1 && (op >> 5) != 4 && op != 0x89;
        const unsigned mode = (op >> 2) & 7;
        int idx = -1, eff = -1;
        const uint8_t* ram = nrt_ram(m);
        const uint8_t lo = nrt_cpu_peek(m, (uint16_t)(st.pc + 1)), hi = nrt_cpu_peek(m, (uint16_t)(st.pc + 2));
        if ((alu && mode == 7) || op == 0xBC) { idx = st.x; eff = (uint16_t)((hi << 8 | lo) + st.x); }
        else if ((alu && mode == 6) || op == 0xBE) { idx = st.y; eff = (uint16_t)((hi << 8 | lo) + st.y); }
        else if (alu && mode == 4) { idx = st.y; eff = (uint16_t)((ram[lo] | (ram[(uint8_t)(lo + 1)] << 8)) + st.y); }
        else if (alu && mode == 0) { idx = st.x; const unsigned z = (uint8_t)(lo + st.x); eff = ram[z] | (ram[(uint8_t)(z + 1)] << 8); }
        else if (op == 0x6C) { eff = hi << 8 | lo; idx = 0; }
        else return;
        if (eff < 0x8000) return;
        SiteProfile& p = sites[nrt_prg_offset(m, st.pc)];
        p.op = op;
        ++p.count;
        if (idx < p.idx_min) p.idx_min = idx;
        if (idx > p.idx_max) p.idx_max = idx;
        if (eff < p.eff_min) p.eff_min = eff;
        if (eff > p.eff_max) p.eff_max = eff;
    }

    static void on_instruction(void* ctx, nrt_machine* m)
    {
        Harness& h = *static_cast<Harness*>(ctx);
        nrt_state st;
        nrt_get_state(m, &st);
        if (h.track_coverage && st.pc >= 0x8000 && !nrt_has_code(m, st.pc)) h.interpreted_offsets.insert(nrt_prg_offset(m, st.pc));
        if (h.profile_sites && st.pc >= 0x8000) h.profile(m, st);
        nesdump::Insn i;
        i.pc = st.pc;  i.op = nrt_cpu_peek(m, st.pc);
        i.a = st.a;  i.x = st.x;  i.y = st.y;  i.s = st.s;  i.p = st.p;
        i.db = st.data_bus;  i.pl = st.ppu_latch;  i.cycles = st.cycles;
        i.frame = h.frame_no;
        i.scanline = nrt_current_scanline(m);
        const int r = h.rec.insn(i);
        if (r & 1) h.emit("pc", i.pc, h.rec.pc_hit(i.pc), 0);
        if (r & 2) h.emit("insn", -1, 0, h.rec.insn_number());
    }

    static void on_scanline_end(void* ctx, nrt_machine*, int sl)
    {
        Harness& h = *static_cast<Harness*>(ctx);
        if (h.rec.want_scanline(h.frame_no, sl)) h.emit("scanline", -1, 0, 0);
    }
};

struct RomInfo {
    std::vector<uint8_t> prg, chr;
    bool vertical = false, battery = false;
    unsigned mapper = 0;
};

bool load_rom(const char* path, RomInfo& rom, std::string& err)
{
    FILE* f = fopen(path, "rb");
    if (!f) { err = std::string("cannot open ") + path; return false; }
    std::vector<uint8_t> data;
    uint8_t buf[4096];
    size_t n;
    while ((n = fread(buf, 1, sizeof(buf), f)) != 0) data.insert(data.end(), buf, buf + n);
    fclose(f);
    if (data.size() < 16 || memcmp(data.data(), "NES\x1a", 4) != 0) { err = "not an iNES ROM"; return false; }
    // NES 2.0 only as far as it is the same layout: mapper and size bytes without extension (the MMC5 probes use it to declare no work RAM)
    if ((data[7] & 0x0C) == 0x08 && (data[8] != 0 || data[9] != 0)) { err = "NES 2.0 headers with extended fields are not supported"; return false; }
    if (data[6] & 4) { err = "trainers are not supported"; return false; }
    if (data[6] & 8) { err = "four-screen cartridges are not supported"; return false; }
    rom.mapper = (unsigned)((data[6] >> 4) | (data[7] & 0xF0));
    const size_t prg_size = (size_t)data[4] * 16384, chr_size = (size_t)data[5] * 8192;
    if (data[4] < 1 || data.size() != 16 + prg_size + chr_size) { err = "file size does not match the iNES header"; return false; }
    rom.prg.assign(data.begin() + 16, data.begin() + 16 + (long)prg_size);
    rom.chr.assign(data.begin() + 16 + (long)prg_size, data.end());
    rom.vertical = (data[6] & 1) != 0;
    rom.battery = (data[6] & 2) != 0;
    return true;
}

}  // namespace

int main(int argc, char** argv)
{
    nesdump::Config cfg;
    std::string err;
    if (!cfg.parse(argc, argv, err)) {
        fprintf(stderr, "error: %s\n%s\n", err.c_str(), nesdump::Config::usage());
        return 2;
    }
    if (!cfg.movie_file.empty()) {
        fprintf(stderr, "--movie is only supported by the FCEUX verification runner; use --input\n");
        return 2;
    }
    RomInfo rom;
    if (!load_rom(cfg.rom.c_str(), rom, err)) {
        fprintf(stderr, "error: %s\n", err.c_str());
        return 2;
    }

    Harness h;
    h.chr.assign(0x2000, 0);
    h.prg32.assign(0x8000, 0);
    h.frame.assign(NRT_FRAME_BYTES, 0);

    nrt_cart cart = { rom.prg.data(), (uint32_t)rom.prg.size(), rom.chr.empty() ? nullptr : rom.chr.data(),
                      (uint32_t)rom.chr.size(), rom.vertical ? uint8_t(1) : uint8_t(0), (uint8_t)rom.mapper,
                      rom.battery ? uint8_t(1) : uint8_t(0), nullptr };
#ifdef NRT_EMBEDDED_GAME
    // The ROM named on the command line must be one this executable was generated from; run from the linked image.
    const nrt_game_entry* game = nullptr;
    {
        const uint64_t hash = nrt_rom_hash(&cart);
        for (unsigned i = 0; i < nrt_game_registry_count; ++i)
            if (nrt_game_registry[i].module->rom_hash == hash) game = &nrt_game_registry[i];
        // A split game (nrt_prg_pack) has no ROM image to match; the one linked game stands for the named ROM.
        if (!game && nrt_game_registry_count == 1 && nrt_game_registry[0].cart->pack) game = &nrt_game_registry[0];
    }
    if (!game) {
        fprintf(stderr, "error: %s is not a ROM this executable was generated from\n", cfg.rom.c_str());
        return 2;
    }
    cart = *game->cart;
#endif
    std::vector<uint8_t> storage(nrt_machine_size() + nrt_machine_align());
    void* aligned = storage.data();
    size_t space = storage.size();
    uintptr_t p = ((uintptr_t)aligned + nrt_machine_align() - 1) & ~(uintptr_t)(nrt_machine_align() - 1);
    aligned = (void*)p;
    space -= (size_t)(p - (uintptr_t)storage.data());
    h.machine = nrt_machine_init(aligned, space, &cart, h.frame.data());
    if (!h.machine) { fprintf(stderr, "error: the runtime rejected this cart\n"); return 2; }

    // NRT_PRG_READSET=file: write (merging into an existing file) one byte per PRG byte, 1 where the program read it.
    // NRT_PRG_CHECK=1: fail when the program reads a PRG byte that a split cart does not carry.
    std::vector<uint8_t> prg_flags;
    const char* readset = getenv("NRT_PRG_READSET");
    const bool prg_check = getenv("NRT_PRG_CHECK") != nullptr;
    if (readset || prg_check) {
        prg_flags.resize(cart.prg_size);
        nrt_prg_flags_init(prg_flags.data(), cart.prg_size, cart.pack);
        nrt_prg_track(h.machine, prg_flags.data());
    }

    nrt_ports ports = {};
    ports.port_enabled[0] = cfg.input.ports[0] == 1;
    ports.port_enabled[1] = cfg.input.ports[1] == 1;
    ports.four_score = cfg.input.fourscore;
    ports.famicom_4player = cfg.input.ports[2] == 3;
    nrt_set_ports(h.machine, &ports);
#ifdef NRT_EMBEDDED_GAME
    if (!getenv("NRT_NO_CODE")) {   // NRT_NO_CODE=1: the same executable, interpreter only
        const int rc = nrt_attach_code(h.machine, game->module);
        if (rc) { fprintf(stderr, "error: generated code rejected (%d)\n", rc); return 2; }
        h.track_coverage = true;
    }
#endif
    const char* profile_path = getenv("NRT_INDEX_PROFILE");
    h.profile_sites = profile_path != nullptr;
    nrt_hooks hooks = { &h, Harness::on_instruction, Harness::on_scanline_end };
    nrt_set_hooks(h.machine, &hooks);

    if (!h.rec.open(cfg, "nrt")) return 2;
    {
        nesdump::State s;
        memset(&s, 0, sizeof(s));
        h.fill(s);
        if (!h.rec.write_rom(s)) return 2;
    }
    if (cfg.init_pc >= 0) nrt_debug_set_pc(h.machine, (uint16_t)cfg.init_pc);

    for (int f = 1; f <= cfg.frames; ++f) {
        const uint8_t command = cfg.command_at(f);
        if (command & 2) nrt_power_cycle(h.machine);
        if (command & 1) nrt_soft_reset(h.machine);
        const uint32_t pads = cfg.input_at(f);
        const uint8_t bytes[4] = { (uint8_t)pads, (uint8_t)(pads >> 8), (uint8_t)(pads >> 16), (uint8_t)(pads >> 24) };
        nrt_set_pads(h.machine, bytes);
        h.frame_no = f;
        h.rec.begin_frame(f);
        nrt_run_frame(h.machine);
        if (h.rec.want_frame(f)) h.emit("frame", -1, 0, 0);
        h.rec.end_frame();
    }
    h.rec.close(cfg.frames);
    nrt_exec_stats stats;
    nrt_get_exec_stats(h.machine, &stats);
    {
        const std::string path = cfg.outdir + "/coverage.txt";
        if (FILE* f = fopen(path.c_str(), "w")) {
            fprintf(f, "generated %llu\ninterpreted %llu\n", (unsigned long long)stats.generated, (unsigned long long)stats.interpreted);
            for (uint32_t off : h.interpreted_offsets) fprintf(f, "missed p:%X\n", off);   // physical PRG offsets
            fclose(f);
        }
    }
    if (profile_path) {   // merge into an existing profile: site op count idx_min idx_max eff_min eff_max
        std::map<uint32_t, SiteProfile> all = h.sites;
        if (FILE* f = fopen(profile_path, "r")) {
            unsigned site, op, imin, imax, emin, emax;
            unsigned long long count;
            while (fscanf(f, "%x %x %llu %u %u %x %x", &site, &op, &count, &imin, &imax, &emin, &emax) == 7) {
                SiteProfile& sp = all[site];
                sp.op = (uint8_t)op;
                sp.count += count;
                sp.idx_min = std::min<int>(sp.idx_min, (int)imin);
                sp.idx_max = std::max<int>(sp.idx_max, (int)imax);
                sp.eff_min = std::min<int>(sp.eff_min, (int)emin);
                sp.eff_max = std::max<int>(sp.eff_max, (int)emax);
            }
            fclose(f);
        }
        if (FILE* f = fopen(profile_path, "w")) {
            for (const auto& kv : all)
                fprintf(f, "%X %X %llu %d %d %X %X\n", kv.first, kv.second.op, (unsigned long long)kv.second.count, kv.second.idx_min,
                        kv.second.idx_max, kv.second.eff_min, kv.second.eff_max);
            fclose(f);
        }
    }
    const uint32_t absent = prg_flags.empty() ? 0 : nrt_prg_absent_reads(h.machine);
    if (readset) {
        std::vector<uint8_t> merged(prg_flags.size(), 0);
        if (FILE* f = fopen(readset, "rb")) {
            std::vector<uint8_t> old(merged.size());
            if (fread(old.data(), 1, old.size(), f) == old.size()) merged = old;
            fclose(f);
        }
        for (size_t i = 0; i < merged.size(); ++i) merged[i] |= (prg_flags[i] >> 1) & 1;
        if (FILE* f = fopen(readset, "wb")) { fwrite(merged.data(), 1, merged.size(), f); fclose(f); }
    }
    if (prg_check) {
        const std::string path = cfg.outdir + "/coverage.txt";
        if (FILE* f = fopen(path.c_str(), "a")) { fprintf(f, "absent_prg_reads %u\n", absent); fclose(f); }
        if (absent) fprintf(stderr, "error: %u reads of PRG bytes the split cart does not carry\n", absent);
    }
    printf("nrt dump done: %d frames, output in %s (generated %llu, interpreted %llu instructions)\n", cfg.frames,
           cfg.outdir.c_str(), (unsigned long long)stats.generated, (unsigned long long)stats.interpreted);
    return (prg_check && absent) ? 3 : 0;
}
