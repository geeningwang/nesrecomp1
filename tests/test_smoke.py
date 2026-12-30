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
        for stage in ("prepare", "tests", "lift", "check", "package"):
            self.assertIn(stage, r.stdout)

    def test_old_stage_names_explained(self):
        r = subprocess.run([sys.executable, "-m", "nesrecomp", "fuzz"], cwd=REPO, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("now part of: tests", r.stderr)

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

    def test_reference_frames(self):
        with open(config.REFERENCE_FRAMES) as fh:
            g = json.load(fh)
        self.assertEqual(len(g["frames"]), 120)
        for frame, digest in g["frames"].items():
            self.assertTrue(frame.isdigit())
            self.assertRegex(digest, r"^[0-9A-Fa-f]{16}$")

    def test_prompt_files_exist(self):
        for path in (os.path.join(config.PROMPTS, "lift_routine.md"), os.path.join(config.PROMPTS, "repair_routine.md"),
                     os.path.join(config.PROMPTS, "triage_reason.md"),
                     config.STYLE):
            with self.subTest(path=path):
                self.assertTrue(os.path.isfile(path))
                self.assertGreater(os.path.getsize(path), 100)

    def test_package_templates(self):
        """The CMake project and game entry that package writes for the shared runtime (D10)."""
        from nesrecomp import package
        cm = package.CMAKE % dict(name="Pac-Man", slug="pacman", rom="../source/rom/game.nes", main="pacman_main.c")
        self.assertIn("include(${NRT_RUNTIME}/platform/lifted/lifted_game.cmake)", cm)
        ge = package.GAME_ENTRY % dict(run="pacman_run")
        self.assertIn("nrt_lifted_game_entry", ge)
        self.assertIn("nrt_lifted_game_ram", ge)
        self.assertFalse(os.path.exists(os.path.join(REPO, "nesrecomp", "frontend")))

    def test_one_emulator(self):
        """Decision D8: all 6502 emulation is nes1's; only the opcode table stays in Python."""
        from nesrecomp.machine.opcodes import OPCODES
        from nesrecomp.vectors.record import EFF
        self.assertEqual(len(OPCODES), 151)
        self.assertEqual(set(EFF), set(OPCODES))
        for gone in ("cpu6502", "nes_lite"):
            self.assertFalse(os.path.exists(os.path.join(REPO, "nesrecomp", "machine", gone + ".py")))
        self.assertTrue(config.NES1_RUN.endswith(("nes1-run", "nes1-run.exe")) or os.environ.get("NESRECOMP_NES1_RUN"))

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


class LlmTest(unittest.TestCase):
    """The agent backends: defaults, and the Gemini CLI's policy (no CLI or key needed)."""

    def test_defaults_and_forwarding(self):
        import argparse
        from nesrecomp import llm
        ap = argparse.ArgumentParser()
        llm.add_arguments(ap)
        a = llm.finish_arguments(ap.parse_args(["--llm", "gemini"]))
        self.assertEqual(a.model, os.environ.get("GEMINI_MODEL", config.GEMINI_MODEL))
        self.assertIn("--llm", llm.forward(a))
        if not os.environ.get("GEMINI_REPAIR_MODELS") and not os.environ.get("GEMINI_REPAIR_MODEL"):
            self.assertEqual(a.repair_model, ",".join(config.GEMINI_REPAIR_MODELS))
        self.assertIn("--repair-model", llm.forward(a))
        b = llm.finish_arguments(ap.parse_args(["--llm", "copilot"]))
        self.assertEqual(b.model, os.environ.get("COPILOT_MODEL", config.COPILOT_MODEL))
        self.assertEqual(b.repair_model, os.environ.get("COPILOT_REPAIR_MODEL", b.model))

    def test_repair_cascade_and_thinking_level(self):
        import argparse, json, tempfile
        from nesrecomp import llm
        a = argparse.Namespace(llm="gemini", cli="gemini", model="m-first", repair_model="m-two, m-three:high",
                               effort="", context="", dry_run=True)
        self.assertEqual([llm.model_for(a, r) for r in range(5)], ["m-first", "m-two", "m-three:high", "m-three:high",
                                                                  "m-three:high"])
        self.assertEqual(llm.split_level("m-three:high"), ("m-three", "high"))
        self.assertEqual(llm.split_level("m-two"), ("m-two", None))
        with tempfile.TemporaryDirectory() as d:
            wd = os.path.join(d, "w")
            os.makedirs(wd)
            llm.run_agent(a, wd, "p", repair=True, model="m-three:high", log_fn=lambda *x: None)
            st = json.load(open(os.path.join(wd, ".gemini", "settings.json")))
            ov = st["modelConfigs"]["customOverrides"][0]
            self.assertEqual(ov["match"]["model"], "m-three")
            self.assertEqual(ov["modelConfig"]["generateContentConfig"]["thinkingConfig"]["thinkingLevel"], "HIGH")

    def test_model_change_starts_new_session(self):
        import argparse, tempfile
        from nesrecomp import llm
        a = argparse.Namespace(llm="gemini", cli="gemini", model="m-first", repair_model="m-repair", effort="", context="",
                               dry_run=True, timeout=10)
        msgs = []
        with tempfile.TemporaryDirectory() as d:
            wd = os.path.join(d, "sub_X")
            os.makedirs(wd)
            llm.run_agent(a, wd, "p", continue_session=False, log_fn=msgs.append)                 # round 1
            llm.run_agent(a, wd, "p", continue_session=True, repair=True, log_fn=msgs.append)     # round 2: new model
            llm.run_agent(a, wd, "p", continue_session=True, repair=True, log_fn=msgs.append)     # round 3: same model
        self.assertNotIn("--resume", msgs[0])
        self.assertIn("starting a new session", msgs[1])
        self.assertNotIn("--resume", msgs[2])
        self.assertIn("--model m-repair", msgs[2])
        self.assertIn("--resume", msgs[3])

    def test_every_call_is_logged(self):
        import argparse, stat, tempfile
        from nesrecomp import llm
        with tempfile.TemporaryDirectory() as d:
            cli = os.path.join(d, "fake-gemini")
            with open(cli, "w") as fh:     # prints a warning, then the JSON of `--output-format json`
                fh.write('#!/bin/sh\necho "Warning: something"\n'
                         'echo \'{"session_id": "s-1", "response": "done", "stats": {"models": {"m": {"tokens": '
                         '{"prompt": 100, "candidates": 5, "cached": 80, "total": 120}}}}}\'\n')
            os.chmod(cli, os.stat(cli).st_mode | stat.S_IEXEC)
            wd = os.path.join(d, "sub_X")
            os.makedirs(wd)
            old = config.LLM_LOG, os.environ.get("GEMINI_API_KEY")
            config.LLM_LOG = os.path.join(d, "llm", "calls.jsonl")
            os.environ["GEMINI_API_KEY"] = "secret-key-123"
            try:
                a = argparse.Namespace(llm="gemini", cli=cli, model="m", repair_model="m2", effort="", context="",
                                       dry_run=False, timeout=30)
                rc, text = llm.run_agent(a, wd, "write the C; secret-key-123 must not be logged", purpose="lift",
                                         meta=dict(routine="sub_X", round=1))
                self.assertEqual(rc, 0)
                self.assertTrue(text.startswith("done"))
                rec = json.loads(open(config.LLM_LOG).read().splitlines()[-1])
                self.assertEqual((rec["kind"], rec["purpose"], rec["model"], rec["response"], rec["session_id"]),
                                 ("call", "lift", "m", "done", "s-1"))
                self.assertEqual(rec["meta"]["routine"], "sub_X")
                self.assertEqual(rec["stats"]["models"]["m"]["tokens"]["cached"], 80)
                self.assertNotIn("secret-key-123", open(config.LLM_LOG).read())
                self.assertIn("purpose", llm.summary(config.LLM_LOG))
            finally:
                config.LLM_LOG = old[0]
                if old[1] is None:
                    os.environ.pop("GEMINI_API_KEY", None)
                else:
                    os.environ["GEMINI_API_KEY"] = old[1]

    def test_gemini_policy(self):
        import tempfile
        from nesrecomp import llm
        with tempfile.TemporaryDirectory() as d:
            wd = os.path.join(d, "sub_C821")
            os.makedirs(wd)
            policy = llm.gemini_settings(wd, ("gcc", "python3"))
            text = open(policy).read()
            self.assertFalse(policy.startswith(wd + os.sep), "the policy must lie outside the work directory")
            self.assertIn('commandPrefix = ["gcc", "python3"]\ndecision = "allow"', text)
            self.assertIn('decision = "deny"\npriority = 100', text)          # every other shell command
            self.assertIn('toolName = "web_fetch"\ndecision = "deny"', text)
            settings = json.load(open(os.path.join(wd, ".gemini", "settings.json")))
            self.assertEqual(settings["security"]["auth"]["selectedType"], "gemini-api-key")
            self.assertFalse(settings["telemetry"]["enabled"])


class TriageTest(unittest.TestCase):
    """The triage verdicts on synthetic calls (no ROM needed: the inputs of each call are given directly)."""

    def setUp(self):
        from nesrecomp.check import triage
        self.triage = triage
        self._inputs, self._unit = triage.call_inputs, triage.Unit
        triage.call_inputs = lambda prg, unit, rec: (rec["reads"], [], "given")
        triage.Unit = lambda asm, entry: None

    def tearDown(self):
        self.triage.call_inputs, self.triage.Unit = self._inputs, self._unit

    @staticmethod
    def rec(index, generated, value, reads=(0x89,)):
        ram = bytearray(2048)
        ram[0x89] = value
        return dict(index=index, fid=0, generated=generated, in_m=0, regs=bytes(4), ram_in=bytes(ram), events=[],
                    reads=list(reads))

    def run_triage(self, bad, verdicts=()):
        records = [self.rec(0, False, 0), self.rec(1, False, 3), self.rec(2, True, 0x37), self.rec(3, True, 3)]
        rows = [dict(label="sub_C821", status="fuzz-only", bad=bad, note="")]
        funcs = [dict(id=0, label="sub_C821", addr="C821")]
        return self.triage.triage(rows, records, funcs, b"", None, list(verdicts))

    def test_values_and_inputs(self):
        self.assertEqual(config.parse_values("0-3"), frozenset(range(4)))
        self.assertEqual(config.parse_values("$00,$02,$04-$05"), frozenset({0, 2, 4, 5}))
        self.assertEqual(config.parse_input("$0089"), ("ram", 0x89))
        self.assertEqual(config.parse_input("x"), ("reg", 1))
        self.assertEqual(self.triage.fmt_values({0, 1, 2, 3, 8}), "$00-$03,$08")

    def test_unobserved_value_needs_a_verdict(self):
        tri, props = self.run_triage([[2, "fuzz", "crash"]])
        call = tri["routines"]["sub_C821"]["calls"][0]
        self.assertEqual(call["verdict"], "unobserved")
        self.assertFalse(tri["routines"]["sub_C821"]["passes"])
        self.assertEqual(props[0]["input"], "$0089")
        self.assertEqual(props[0]["values"], "$00,$03")
        self.assertFalse(props[0]["reviewed"])

    def test_conditional_verdict(self):
        """A verdict with "when" holds only for calls whose entry values match; call 2 has $0089=$37 and $001A=0."""
        def v(when):
            return dict(routine="sub_C821", input="$0089", values="0-3", reason="r", reviewed=True, kind="ram",
                        where=0x89, allowed=config.parse_values("0-3"),
                        when_parsed=[config.parse_input(k) + (config.parse_values(w),) for k, w in when.items()])
        tri, _ = self.run_triage([[2, "fuzz", "crash"]], [v({"$001A": "$01-$7F"})])
        self.assertNotEqual(tri["routines"]["sub_C821"]["calls"][0]["verdict"], "impossible")
        tri, _ = self.run_triage([[2, "fuzz", "crash"]], [v({"$001A": "$00"})])
        self.assertEqual(tri["routines"]["sub_C821"]["calls"][0]["verdict"], "impossible")

    def test_reviewed_verdict_makes_it_impossible(self):
        v = dict(routine="sub_C821", input="$0089", values="0-3", reason="$C6F2 sets it to 0; four ghosts", reviewed=True,
                 kind="ram", where=0x89, allowed=config.parse_values("0-3"))
        tri, props = self.run_triage([[2, "fuzz", "crash"]], [v])
        self.assertEqual(tri["routines"]["sub_C821"]["calls"][0]["verdict"], "impossible")
        self.assertTrue(tri["routines"]["sub_C821"]["passes"])

    def test_observed_values_mean_probably_real(self):
        tri, _ = self.run_triage([[3, "fuzz", "mismatch"]])
        self.assertEqual(tri["routines"]["sub_C821"]["calls"][0]["verdict"], "probably-real")
        self.assertFalse(tri["routines"]["sub_C821"]["passes"])

    def test_real_failure_never_passes(self):
        tri, _ = self.run_triage([[0, "real", "mismatch"]])
        self.assertEqual(tri["routines"]["sub_C821"]["calls"][0]["verdict"], "real-failure")
        self.assertFalse(tri["routines"]["sub_C821"]["passes"])


if __name__ == "__main__":
    unittest.main()
