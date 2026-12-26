"""Every path and every Pac-Man-specific constant of the tier 2 toolchain, in one place.

The other modules import from here and never build paths of their own. Inputs are read from the review folder
(`REVIEW`, default the sibling `pacman_review` of this repository, or the environment variable PACMAN_REVIEW):
disassembly, rebuilt ROM, reader's guide, movie. Build products (vectors, fact sheets, harness builds, results) go
to the work directory `WORK` (default `out/tier2` in this repository, or TIER2_WORK), which is never committed.
The lifted C goes straight to the output package `PKG` (`src/` and `notes/`). The constants below describe the game:
the routines to lift, the unit boundaries, the value domains of the test generator and the Copilot defaults.
"""
import os
import shutil
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))

# --- paths -----------------------------------------------------------------------------------------------------------
REPO = os.path.dirname(os.path.dirname(_HERE))
TOOLS = _HERE
REVIEW = os.path.abspath(os.environ.get("PACMAN_REVIEW") or os.path.join(os.path.dirname(REPO), "pacman_review"))
ASM = os.path.join(REVIEW, "01_original_disassembly", "bank_FF.asm")
RAM_INC = os.path.join(REVIEW, "01_original_disassembly", "bank_ram.inc")
BANK_VAL_INC = os.path.join(REVIEW, "01_original_disassembly", "bank_val.inc")
ROM = os.path.join(REVIEW, "02_rebuilt_rom", "game.nes")
GUIDE = os.path.join(REVIEW, "01_original_disassembly_guide.md")
MOVIE = os.path.join(REVIEW, "04_replay", "pacman_walkthrough.fm2")

WORK = os.path.abspath(os.environ.get("TIER2_WORK") or os.path.join(REPO, "out", "tier2"))
VECTORS = os.path.join(WORK, "vectors")
FACTS = os.path.join(WORK, "facts")
BUILD = os.path.join(WORK, "build")
RESULTS = os.path.join(WORK, "results")
TRACE = os.path.join(WORK, "trace.bin")
INCLUDE_GEN = os.path.join(WORK, "include_gen")
REGISTRY = os.path.join(WORK, "registry.h")

PKG = os.path.join(REVIEW, "03_generated_code", "pac_man_tier2")
SRC = os.path.join(PKG, "src")
NOTES_DIR = os.path.join(PKG, "notes")

INCLUDE = os.path.join(TOOLS, "include")
HARNESS = os.path.join(TOOLS, "harness")
PROMPTS = os.path.join(TOOLS, "prompts")
STYLE = os.path.join(TOOLS, "STYLE.md")

NESTEST_ROM = os.path.join(REPO, "deps", "nes1", "test", "nestest.nes")
NESTEST_LOG = os.path.join(REPO, "deps", "nes1", "test", "nestest.log.txt")

# --- Copilot CLI -----------------------------------------------------------------------------------------------------
COPILOT_MODEL = "gemini-4-hydrogen"
COPILOT_EFFORT = "medium"
COPILOT_CONTEXT = "long_context"      # the 1M window
COPILOT_ALLOW = "write,shell(gcc:*),shell(cc:*),shell(clang:*),shell(python3:*)"
COPILOT_DENY = "shell(rm),shell(git),shell(gcloud),shell(ssh),shell(scp),shell(curl),shell(wget),shell(sudo)"
LIFT_ROUNDS = 3
LIFT_JOBS = 3

# --- recording and test generation -----------------------------------------------------------------------------------
RECORD_FRAMES = 36000
FUZZ_ATTEMPTS = 4000
FUZZ_BORROW = 12
SCRATCH_TOP = 0x16        # zero-page bytes $00-$15 are scratch: compared only when the caller read them afterwards

# C compiler flags
HARNESS_FLAGS = ["-std=c11", "-D_POSIX_C_SOURCE=200809L", "-O1", "-g", "-Wall", "-Wextra",
                 "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined"]
TRACE_FLAGS = ["-std=c11", "-O1", "-g", "-Wall", "-Wno-unused-function", "-fsanitize=address,undefined",
               "-fno-sanitize=bounds", "-fno-sanitize-recover=undefined"]
MUTATE_FLAGS = ["-std=c11", "-D_POSIX_C_SOURCE=200809L", "-O1", "-w"]
if sys.platform == "darwin":    # the harness links its adapters as weak symbols; Mach-O needs this to leave them undefined
    HARNESS_FLAGS.append("-Wl,-undefined,dynamic_lookup")
    MUTATE_FLAGS.append("-Wl,-undefined,dynamic_lookup")

# --- the 77 routines (units) of the game, by address ----------------------------------------------------------------
LABELS = [
    "vec_C033_RESET", "vec_C0FA_NMI", "loc_C168", "loc_C1DE", "ofs_000_C1FB_00", "sub_C21F_draw_logo_screen",
    "sub_C284_set_bg_attr", "ofs_000_C3BD_02", "ofs_000_C458_04", "sub_C4EC", "sub_C51E", "sub_C54E", "sub_C7DE",
    "sub_C812", "sub_C821", "sub_C864", "sub_C8EE", "sub_C930", "loc_C98A", "loc_C9DD", "ofs_003_CA1F_04",
    "ofs_003_CA9D_02", "ofs_003_CC0F_06", "ofs_003_CC3C_08", "loc_CC94", "ofs_003_CCE6_0C", "ofs_003_CD61_0A",
    "ofs_003_CE35_00", "sub_CFFA", "sub_D080", "sub_D0EF", "sub_D1EB", "sub_D20F", "sub_D2FB", "sub_D4C2",
    "sub_D4F2", "sub_D78C", "sub_D87F", "sub_D8AF", "sub_D8C9", "sub_D8F9", "sub_D937", "sub_D956", "sub_D9AB",
    "sub_DA5C", "sub_DDC9", "sub_DDE9_write_buffer_to_ppu", "sub_DEDF_check_for_eating_pellets", "sub_DFC6",
    "sub_E003", "loc_E060", "sub_E148", "sub_E154_calculate_ppu_positions", "sub_E1DD_convert_position_to_ppu",
    "sub_E21C_analyze_obj_ppu_pos", "sub_E240_add_0020", "sub_E24E_sbc_0020", "sub_E25C", "sub_E2FF", "sub_E379",
    "sub_E393", "sub_E3EE", "sub_E42B", "sub_E47C", "sub_E4CD", "sub_E514", "sub_E53B", "ofs_003_E655_0E",
    "sub_E6C4", "ofs_003_E74B_10", "sub_E75A", "sub_E9A5", "sub_EA20", "sub_EE18", "sub_EE40",
    "sub_EE5C_update_sound_engine", "sub_F04F_get_sound_data_and_increase_pointer",
]

# --- unit structure (see asm_model.py) -------------------------------------------------------------------------------
RESET_LABEL = "vec_C033_RESET"
NMI_LABEL = "vec_C0FA_NMI"
IRQ_LABEL = "vec_C167_IRQ"
NMI_WAIT_RAM = "ram_nmi_wait"          # `LDA ram_nmi_wait / BNE back` spin loops are where the NMI arrives
# a routine entered by JMP from several routines, so it is a unit of its own
EXTRA_ENTRY_LABELS = ["loc_E060"]
# the two forever-loops: their heads are unit boundaries (every handler ends by jumping back to one of them)
LOOP_HEAD_LABELS = ["loc_C168", "loc_C1DE", "loc_C98A", "loc_C9DD"]
# code shared by two state handlers (CC3C death animation, CD61 game over), entered by jump from both
SHARED_TAIL_LABELS = ["loc_CC94"]
# jump tables whose handlers are separate units (the handler returns to a loop head, not to its dispatcher)
SPLIT_TABLES = {"tbl_C1F5", "tbl_CA0D"}

# --- value domains of the test generator (fuzz_vectors.py) ----------------------------------------------------------
# Fields whose values are enumerations in the real game; mutants must stay inside them.
DOMAIN = {0x50: range(4), 0x51: range(4), 0x93: range(8), 0xD0: range(8), 0xD4: range(3),
          0xE4: range(0, 56, 2)}   # demo_index walks the 56-byte demo script two bytes at a time
for _a in (0xB8, 0xBA, 0xBC, 0xBE, 0xC0):
    DOMAIN[_a] = (0, 2, 4, 6, 8)         # mover state
    DOMAIN[_a + 1] = range(4)            # mover direction
# zero-page pointers to the sound request bytes ($0600) and the sound channels ($0620), set once by the reset code
DOMAIN.update({0xF0: (0x00,), 0xF1: (0x06,), 0xF2: (0x20,), 0xF3: (0x06,)})

# Per-routine value domains for bytes that mean something else in that routine than elsewhere.
LOCAL_DOMAIN = {
    "sub_C4EC": {0x87: range(0, 0x14, 2)},   # title screen: $87 is the even index of the cast-list step
    "loc_C1DE": {0x3F: (0, 2, 4)},           # title/attract loop: tbl_C1F5 has three entries
    "loc_C9DD": {0x3F: range(0, 0x12, 2)},   # game loop: tbl_CA0D has nine entries
}

# --- fact sheets (facts.py) ------------------------------------------------------------------------------------------
# ROM ranges read through RAM pointers: the sound tables, jump words and sound streams
SOUND_ROM = [(0xEC3A, 0xEE17), (0xEFAA, 0xEFC9), (0xF074, 0xF425)]
POINTER_ROM = {"sub_F04F_get_sound_data_and_increase_pointer": SOUND_ROM, "sub_EE5C_update_sound_engine": SOUND_ROM}

# the field types of the GameState union in include/pacman_ram.h: size in bytes and names of the sub-fields
SIZES = {"uint8_t": 1, "Obj": 4, "Mover": 2, "PlayerData": 16}
SUBFIELDS = {"Obj": ["x_hi", "x_lo", "y_hi", "y_lo"], "Mover": ["state", "dir"],
             "PlayerData": ["lives", "stage", "retry", "pellets_left", "extra_life_given", "power_tile[0]",
                            "power_tile[1]", "power_tile[2]", "power_tile[3]", "score[0]", "score[1]", "score[2]",
                            "score[3]", "score[4]", "score[5]", "u_09"]}

# what a routine is, for the fact sheet (taken from the reader's guide)
NOTES = {
    "sub_E148": "Converts the low nibble of A to a PPU tile id. Used when drawing score digits.",
    "sub_D1EB": "Releases the next ghost from the ghost house: the first of ghost slots 1-3 whose state is 0 (in house) "
                "becomes state 2 (leaving). Guide section 12.5.",
    "sub_DDC9": "Blinks the four power-pellet tiles every 16 frames (01 bright <-> 02 dim; 07 eaten stays). Guide section 10 row 8.",
    "sub_E003": "Reverses the direction of active ghosts when the cell behind is free. Reached by JSR from sub_D0EF and by "
                "falling through from sub_DFC6. Guide section 12.5.",
    "sub_E1DD_convert_position_to_ppu": "Converts a pixel position (inputs in scratch RAM) to a nametable address "
                "(outputs in scratch RAM). Guide section 14.2. Parameters travel through scratch bytes: find them in the dynamic facts.",
    "sub_D2FB": "Pac-Man input and movement for one frame. Guide section 11. In demo mode it reads scripted directions. "
                "It dispatches through jump tables (JMP (ram_indirect_jmp)) to per-direction code that is reached from here.",
    "sub_DFC6": "Starts frightened mode after a power pellet. Its last instructions fall through into sub_E003 "
                "(a separate routine): treat that as a call at the end. Guide section 12.5.",
    "loc_E060": "Adds the pending score digits to the current player's score, converts to tiles, awards the extra life at "
                "10,000, updates the high score. Entered by JMP (tail call) from sub_DEDF and sub_D20F, and it returns "
                "to their caller. Guide section 13.",
    "sub_D0EF": "Frame timers: frightened countdown and flashing, scatter/chase schedule, ghost release by pellets and by "
                "idle time, slot 0 speed-up, fruit timeout. Guide section 12.5.",
    "sub_DEDF_check_for_eating_pellets": "Eats the pellet under Pac-Man: clears it through the PPU buffer, power-pellet effect, "
                "score, fruit spawn, stage clear. Ends with a tail JMP to loc_E060. Guide section 13.",
}


def find_cc():
    """The C compiler: $CC, else gcc, cc or clang; None if there is none."""
    for c in (os.environ.get("CC"), "gcc", "cc", "clang"):
        if c and shutil.which(c):
            return c
    return None
