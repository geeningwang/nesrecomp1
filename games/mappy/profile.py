"""Game profile of Mappy (J): a first, generated profile for the L4 dry run (roadmap step L4: the toolchain without
Pac-Man built in). Not yet curated: LABELS is every routine reached by JSR plus the vectors (L5 makes the real unit list,
the value domains, the RAM header and the notes).
"""

# --- identity and input files ----------------------------------------------------------------------------------------
SLUG = "mappy"
DISPLAY_NAME = "Mappy"
DISASSEMBLY_DIR = "Mappy"
ASM_FILE = "bank_FF.asm"
RAM_INC_FILE = "bank_ram.inc"
BANK_VAL_INC_FILE = "bank_val.inc"
RAM_HEADER = "mappy_ram.h"
MOVIE_NAME = "mappy_walkthrough.fm2"
INPUT_NAME = "mappy_walkthrough_3000f.in"
INPUT_FRAMES = 3000

# --- the routines: every JSR target and the vectors (generated, 162) --------------------------------------------------
LABELS = [
    "vec_C031_RESET", "sub_C0D0", "sub_C128", "sub_C141", "sub_C146",
    "sub_C150_write_buffer_to_ppu_and_read_from_ppu", "sub_C1C9_read_joy_regs", "sub_C239_enable_rendering",
    "sub_C241_disable_rendering", "sub_C249_read_joy_regs", "sub_C25C", "sub_C297_restore_score",
    "sub_C2B3_save_data_and_score_before_clearing_memory", "sub_C2D5_save_score", "sub_C2E5_clear_0020_00FF",
    "vec_C2EF_NMI", "sub_C305_update_sprites_for_animation", "sub_C342_object_animation_handler",
    "sub_C3B4_get_spr_A", "sub_C3D7", "sub_C3E3", "sub_C401", "sub_C40F", "sub_C415_write_spr_data",
    "sub_C465_try_to_hide_sprite_behind_background", "sub_C540", "sub_C543", "sub_C563", "sub_C63D", "sub_C64C",
    "sub_C65C", "sub_C78E_write_data_to_buffer", "sub_C7C9", "sub_C7E2", "sub_C818", "sub_CA81_swap_data_for_players",
    "sub_CAA7_clear_data_of_all_objects", "sub_CAB4", "sub_CAC3", "sub_CB02", "sub_CB14", "sub_CB31", "sub_CB3B",
    "sub_CB60", "sub_CB7B", "sub_CBB1", "sub_CBF5_clear_ppu_2000_27FF", "sub_CC15", "sub_CD2B", "sub_CD3E",
    "sub_CD49", "sub_CDB7", "sub_CDFF", "sub_CE1A", "sub_CE94", "sub_CEBB", "sub_CECD", "sub_CF69", "sub_D126",
    "sub_D4BE", "sub_D4CA", "sub_D4E5_increase_counter", "sub_D5AB", "sub_D5D9", "sub_D629",
    "sub_D694_check_max_score", "sub_D6AA", "sub_D6E8", "sub_D703", "sub_D71C", "sub_D735", "sub_D73E", "sub_D77A",
    "sub_D7F1_write_player_data___1", "sub_D80B_write_player_data___2",
    "sub_D825_prepare_data_pointers_and_camera_position", "sub_D846_fat_and_small_cat", "sub_D894", "sub_D8C0",
    "sub_D8D8", "sub_D939", "sub_D9F0", "sub_DA02", "sub_DA2C_object_state_handler", "sub_DAEF", "sub_DEA6",
    "sub_DEE9", "sub_DF09", "sub_DF8A", "sub_DFCD", "sub_E018", "sub_E06A", "sub_E0B7", "sub_E102", "sub_E134",
    "sub_E18E_write_player_data", "sub_E35B", "sub_E3BD", "sub_E3DE", "sub_E3FE", "sub_E410", "sub_E427", "sub_E456",
    "sub_E469", "sub_E4A4", "sub_E5C5", "sub_E614", "sub_E634_items_handler", "sub_E64A_item_handler", "sub_E70A",
    "sub_E71E", "sub_E72C", "sub_E757_fat_cat_hide_inside_item", "sub_E7F5", "sub_E84D", "sub_E862", "sub_E8B2",
    "sub_E8CC", "sub_E8FF", "sub_E91D", "sub_E94D", "sub_E9A4", "sub_E9B8", "sub_EA05", "sub_EA46_indirect_jump",
    "sub_EA90", "sub_ED4E_objects_handler", "sub_ED65_object_handler", "sub_EDE2", "sub_EE4D_move_object_X_axis",
    "sub_EE77", "sub_EEC9", "sub_EEEB_move_object_X_axis", "sub_EF17_write_bells_data", "sub_EF3F_bells_handler",
    "sub_EF4E_bell_handler", "sub_EF9B", "sub_F001_prepare_platform_data", "sub_F013_prepare_data",
    "sub_F04D_draw_platform_tiles", "sub_F054_draw_tiles", "sub_F06D_draw_platform_tiles", "sub_F0B1", "sub_F0B8",
    "sub_F0CE", "sub_F0E7", "sub_F0F0", "sub_F13A", "sub_F18F_balloon_handler", "sub_F1A5_balloon_handler",
    "sub_F215", "sub_F233", "sub_F2E6", "sub_F383", "sub_F3B2", "sub_F3C1_write_round_data",
    "sub_F49F_jump_to_pointers_after_jsr", "sub_F4B5", "sub_F4BF", "sub_F4F1_update_sound_engine",
    "sub_F7F4_prepare_pointers", "sub_F80B_read_sound_data",
]

# --- unit structure --------------------------------------------------------------------------------------------------
RESET_LABEL = "vec_C031_RESET"
NMI_LABEL = "vec_C2EF_NMI"
IRQ_LABEL = None                       # the IRQ vector points at the NMI handler's RTI ($C304): unused
NMI_WAIT_RAM = "ram_nmi_trigger_flag"  # the NMI sets it; the main loop spins `LDA ram_nmi_trigger_flag / BEQ back`
NMI_WAIT_ADDR = 0x0020
NMI_WAIT_BRANCH = "BEQ"
EXTRA_ENTRY_LABELS = []
LOOP_HEAD_LABELS = ["loc_C06D_main_game_script_loop"]
SHARED_TAIL_LABELS = []
SPLIT_TABLES = set()

# --- value domains of the test generator -----------------------------------------------------------------------------
SCRATCH_TOP = 0x10        # $00-$0F: temporaries (to be checked in L5)
DOMAIN = {}
LOCAL_DOMAIN = {}

# --- fact sheets -----------------------------------------------------------------------------------------------------
SOUND_ROM = []
POINTER_ROM = {}
SIZES = {"uint8_t": 1}
SUBFIELDS = {}
NOTES = {}
