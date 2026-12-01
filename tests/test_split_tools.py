from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import block_decode
import index_range as ir


FONT = block_decode.make_font({"ranges": [[0, " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"]], "tiles": {"A0": "H", "A1": "I"}})


class DecodeTests(unittest.TestCase):
    def test_font_spells_the_bonus_round_text(self):
        self.assertEqual(block_decode.text_of([0x0C, 0x19, 0x18, 0x1F, 0x1D, 0x00, 0x1C, 0x19, 0x1F, 0x18, 0x0E], FONT), "BONUS ROUND")

    def test_ppu_text_names_the_block_after_its_text(self):
        data = bytes([3, 0x4B, 0x20, 0x0C, 0x19, 0x18, 0x00])      # 3 tiles "BON" at PPU $204B, end
        suffix, summary = block_decode.ppu_text(data, 0, len(data), FONT)
        self.assertEqual(suffix, "bon")
        self.assertIn("nametable 0 row 2 col 11 (PPU $204B)", summary)

    def test_palette_list_is_recognised(self):
        data = bytes([4, 0x00, 0x3F, 0x0F, 0x30, 0x16, 0x21, 0x00])
        suffix, summary = block_decode.ppu_text(data, 0, len(data), FONT)
        self.assertEqual(suffix, "palette")
        self.assertIn("0F 30 16 21", summary)

    def test_rle_counts_tiles_and_repeats(self):
        data = bytes([5, 0x01, 0x21, 0x01, 0x5A, 0x1C, 0x84, 0x00, 0x00])    # 5x (1 + 28 tiles) at $2101
        suffix, summary = block_decode.ppu_rle(data, 0, len(data), FONT)
        self.assertEqual(suffix, "at_2101")
        self.assertIn("5x 29 tiles", summary)

    def test_truncated_list_does_not_parse(self):
        self.assertIsNone(block_decode.ppu_text(bytes([9, 0x00, 0x20, 1, 2]), 0, 5, FONT))

    def test_sound_labels(self):
        self.assertEqual(block_decode.sound_label(b"", 0, 0, FONT, "_off006_FE86_00")[0], "id_00")
        self.assertEqual(block_decode.sound_label(b"", 0, 0, FONT, "off_F9_FA18")[0], "jump_target")
        self.assertEqual(block_decode.sound_label(b"", 0, 0, FONT, "off_F4_FD84")[0], "loop_b_target")
        self.assertIsNone(block_decode.sound_label(b"", 0, 0, FONT, "tbl_C000"))


class ValueSetTests(unittest.TestCase):
    def test_dex_bpl_loop_narrows_the_counter(self):
        st = ir.State(x=1 << 5)                           # X = 5
        st = ir.step(st, "DEX", "implicit", 0)           # X = 4, flags from X
        taken = ir.refine(st, "BPL", True)
        self.assertEqual(list(ir.bits(taken.x)), [4])
        st = ir.State(x=1)                                # X = 0
        st = ir.step(st, "DEX", "implicit", 0)           # X = $FF, negative
        self.assertEqual(ir.refine(st, "BPL", True).x, 0)
        self.assertEqual(list(ir.bits(ir.refine(st, "BPL", False).x)), [255])

    def test_cpx_bcc_bounds_the_index(self):
        st = ir.State(x=ir.FULL)
        st = ir.step(st, "CPX", "immediate", 4)
        self.assertEqual(list(ir.bits(ir.refine(st, "BCC", True).x)), [0, 1, 2, 3])

    def test_and_mask_then_two_shifts(self):
        st = ir.State(a=ir.FULL)
        st = ir.step(st, "AND", "immediate", 0x0F)
        st = ir.step(st, "LSR", "accumulator", 0)
        st = ir.step(st, "LSR", "accumulator", 0)
        self.assertEqual(list(ir.bits(st.a)), [0, 1, 2, 3])

    def test_unknown_load_is_any_value(self):
        st = ir.step(ir.State(x=1), "LDX", "absolute", 0x1234)
        self.assertEqual(st.x, ir.FULL)


if __name__ == "__main__":
    unittest.main()
