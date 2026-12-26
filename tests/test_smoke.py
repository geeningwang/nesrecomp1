"""Smoke tests of the nesrecomp package (stdlib unittest, no game files needed).

    python3 -m unittest tests.test_smoke        (from the repository root)
"""
import importlib
import json
import os
import re
import subprocess
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from nesrecomp import config  # noqa: E402


def module_names():
    root = os.path.join(REPO, "nesrecomp")
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for f in filenames:
            if f.endswith(".py"):
                rel = os.path.relpath(os.path.join(dirpath, f[:-3]), REPO)
                name = rel.replace(os.sep, ".")
                yield name[:-len(".__init__")] if name.endswith(".__init__") else name


class SmokeTest(unittest.TestCase):
    def test_every_module_imports(self):
        names = sorted(module_names())
        self.assertGreater(len(names), 20)
        for name in names:
            with self.subTest(module=name):
                importlib.import_module(name)

    def test_cli_help(self):
        r = subprocess.run([sys.executable, "-m", "nesrecomp", "--help"], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        for stage in ("prepare", "check", "record", "fuzz", "units", "facts", "lift", "verify", "mutate", "trace",
                      "package", "platform"):
            self.assertIn(stage, r.stdout)

    def test_config_exposes_profile(self):
        self.assertTrue(os.path.isfile(config.PROFILE))
        self.assertEqual(os.path.dirname(config.PROFILE), config.GAME_DIR)
        for name in ("SLUG", "DISPLAY_NAME", "DISASSEMBLY_DIR", "LABELS", "DOMAIN", "LOCAL_DOMAIN", "SOUND_ROM",
                     "POINTER_ROM", "SIZES", "SUBFIELDS", "NOTES", "RESET_LABEL", "NMI_LABEL", "IRQ_LABEL",
                     "LOOP_HEAD_LABELS", "SHARED_TAIL_LABELS", "SPLIT_TABLES", "SCRATCH_TOP"):
            self.assertTrue(hasattr(config, name), name)
        self.assertIn(config.RESET_LABEL, config.LABELS)
        self.assertIn(config.NMI_LABEL, config.LABELS)
        self.assertEqual(len(set(config.LABELS)), len(config.LABELS))
        self.assertTrue(os.path.isfile(config.include_file(config.RAM_HEADER)))
        self.assertTrue(os.path.isfile(config.include_file("nes_io.h")))
        self.assertTrue(os.path.isfile(config.include_file("nes_platform.h")))
        self.assertTrue(config.PKG.startswith(config.OUT))
        self.assertTrue(config.ASM.startswith(os.path.join(config.OUT, "source", "disassembly")))

    def test_golden_frames(self):
        with open(config.FRONTEND_GOLDEN) as fh:
            g = json.load(fh)
        self.assertEqual(len(g["frames"]), 120)
        for frame, digest in g["frames"].items():
            self.assertTrue(frame.isdigit())
            self.assertRegex(digest, r"^[0-9A-Fa-f]{16}$")

    def test_palette(self):
        from nesrecomp.frontend.palette import PALETTE
        self.assertEqual(len(PALETTE), 64)
        self.assertTrue(all(0 <= c <= 0xFFFFFF for c in PALETTE))

    def test_prompt_files_exist(self):
        for path in (os.path.join(config.PROMPTS, "lift_routine.md"), os.path.join(config.PROMPTS, "repair_routine.md"),
                     config.STYLE, config.FRONTEND_SPEC, os.path.join(config.FRONTEND_PROMPTS, "first.md"),
                     os.path.join(config.FRONTEND_PROMPTS, "repair.md")):
            with self.subTest(path=path):
                self.assertTrue(os.path.isfile(path))
                self.assertGreater(os.path.getsize(path), 100)

    def test_no_stale_names(self):
        stale = re.compile("ti" + "er", re.I)
        for top in ("nesrecomp", os.path.join("games", config.GAME)):
            for dirpath, dirnames, filenames in os.walk(os.path.join(REPO, top)):
                dirnames[:] = [d for d in dirnames if d != "__pycache__"]
                for f in filenames:
                    if f.endswith((".py", ".md", ".c", ".h", ".json")):
                        with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                            text = fh.read()
                        with self.subTest(file=os.path.join(dirpath, f)):
                            self.assertIsNone(stale.search(text))


if __name__ == "__main__":
    unittest.main()
