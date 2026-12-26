"""Generate the playable front end with the Copilot CLI and check it with the gate.

usage: python3 -m nesrecomp.frontend.generate [--out DIR] [--rounds 4] [--model M] [--effort E] [--context C] [--timeout S]
                                              [--install] [--dry-run] [--fake-from DIR]

1. Builds a work folder (default WORK/frontend) shaped like the output package: SPEC.md, include/, src/ and program/ (the
   lifted game), assets/pacman_chr.bin (cut from the ROM) and assets/palette.py, input/ (the replays), empty platform/ and web/.
2. `copilot -p` (non-interactive) writes platform/pacman_play.c, web/index.html, web/build_web.sh and the Makefile from SPEC.md.
3. frontend/check.py (the gate: builds, pictures against the golden digests, sound, command line) runs. On failure the report is
   written to gate_report.txt and the agent is asked again with the same session (--continue), up to --rounds.
4. With --install the passing files are copied into the output package (PKG/platform, PKG/web, PKG/Makefile, PKG/assets).

The agent runs with write access and a short list of allowed shell commands (compilers, make, python3, emcc, node, the test
binaries); no network tools.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

from nesrecomp import config

HERE = os.path.dirname(os.path.abspath(__file__))

ALLOW = ("write,shell(gcc:*),shell(cc:*),shell(clang:*),shell(make:*),shell(python3:*),shell(emcc:*),shell(node:*),"
         "shell(sdl2-config:*),shell(bash:*),shell(./pacman_play_headless:*),shell(./build/pp_headless:*)")
DENY = "shell(rm),shell(git),shell(gcloud),shell(ssh),shell(scp),shell(curl),shell(wget),shell(sudo)"


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def copytree(src, dst):
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("*.notes.md", "__pycache__"))


def make_workdir(wd):
    if os.path.exists(wd):
        shutil.rmtree(wd)
    for sub in ("include", "program", "assets", "input", "platform", "web", "build"):
        os.makedirs(os.path.join(wd, sub))
    shutil.copy(config.FRONTEND_SPEC, wd)
    for h in ("nes_io.h", "nes_platform.h", config.RAM_HEADER):
        shutil.copy(config.include_file(h), os.path.join(wd, "include", h))
    gen = os.path.join(config.WORK, "include_gen", "pacman_units.h")
    shutil.copy(gen if os.path.exists(gen) else os.path.join(config.PKG, "include", "pacman_units.h"),
                os.path.join(wd, "include", "pacman_units.h"))
    copytree(config.SRC, os.path.join(wd, "src"))
    for f in ("pacman_main.c", "main.h"):
        shutil.copy(os.path.join(config.PKG, "program", f), os.path.join(wd, "program", f))
    rom = open(config.ROM, "rb").read()
    open(os.path.join(wd, "assets", config.CHR_NAME), "wb").write(rom[16 + 0x4000:16 + 0x4000 + 0x2000])
    shutil.copy(os.path.join(HERE, "palette.py"), os.path.join(wd, "assets", "palette.py"))
    for f in (config.INPUT_NAME, config.MOVIE_NAME):
        shutil.copy(os.path.join(config.REPLAY_DIR, f), os.path.join(wd, "input", f))


def run_copilot(args, wd, prompt, cont):
    cmd = [args.cli, "-p", prompt, "--no-ask-user", "--no-color", "--no-auto-update", "--disable-builtin-mcps",
           "--allow-tool=" + ALLOW, "--deny-tool=" + DENY, "--log-dir", os.path.join(wd, "logs"),
           "--model", args.model, "--reasoning-effort", args.effort, "--context", args.context]
    if cont:
        cmd.append("--continue")
    if args.dry_run:
        log("DRY RUN in %s:\n  %s" % (wd, " ".join(c if len(c) < 70 else c[:67] + "..." for c in cmd)))
        return 0, "(dry run)"
    try:
        r = subprocess.run(cmd, cwd=wd, capture_output=True, text=True, timeout=args.timeout)
    except subprocess.TimeoutExpired:
        return 124, "copilot timed out after %d s" % args.timeout
    return r.returncode, (r.stdout + ("\n[stderr]\n" + r.stderr if r.returncode else "")).strip()


def gate(wd):
    r = subprocess.run(config.module_cmd("frontend.check", wd, "--report", os.path.join(wd, "gate_report.txt")),
                       capture_output=True, text=True, cwd=config.REPO, env=config.subprocess_env())
    return r.returncode == 0, r.stdout + r.stderr


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(config.WORK, "frontend"))
    ap.add_argument("--cli", default=os.environ.get("COPILOT", "copilot"))
    ap.add_argument("--model", default=os.environ.get("COPILOT_MODEL", getattr(config, "COPILOT_MODEL", "gemini-4-hydrogen")))
    ap.add_argument("--effort", default=os.environ.get("COPILOT_EFFORT", getattr(config, "COPILOT_EFFORT", "medium")))
    ap.add_argument("--context", default=os.environ.get("COPILOT_CONTEXT", getattr(config, "COPILOT_CONTEXT", "long_context")))
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--install", action="store_true", help="copy a passing result into the output package")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fake-from", default=None, help="copy platform/, web/ and Makefile from this package instead of calling copilot")
    args = ap.parse_args()
    wd = os.path.abspath(args.out)
    make_workdir(wd)
    prompt = open(os.path.join(config.FRONTEND_PROMPTS, "first.md")).read().replace("{GAME}", config.DISPLAY_NAME)
    repair = open(os.path.join(config.FRONTEND_PROMPTS, "repair.md")).read()
    ok = False
    for rnd in range(1, args.rounds + 1):
        if args.fake_from:
            for rel in ("platform/pacman_play.c", "web/index.html", "web/build_web.sh", "Makefile"):
                s = os.path.join(args.fake_from, rel)
                if os.path.exists(s):
                    os.makedirs(os.path.dirname(os.path.join(wd, rel)), exist_ok=True)
                    shutil.copy(s, os.path.join(wd, rel))
            rc, msg = 0, "(copied from %s)" % args.fake_from
        else:
            log("round %d: calling copilot" % rnd)
            p = prompt if rnd == 1 else repair.replace("{ROUND}", str(rnd)).replace("{MAX_ROUNDS}", str(args.rounds))
            rc, msg = run_copilot(args, wd, p, cont=rnd > 1)
        open(os.path.join(wd, "agent_round%d.txt" % rnd), "w").write(msg)
        if args.dry_run:
            return
        if not os.path.exists(os.path.join(wd, "platform", "pacman_play.c")):
            open(os.path.join(wd, "gate_report.txt"), "w").write("build: platform/pacman_play.c does not exist\nGATE: FAIL\n")
            log("round %d: no platform/pacman_play.c (agent exit %s)" % (rnd, rc))
            continue
        ok, text = gate(wd)
        log("round %d gate:\n%s" % (rnd, text))
        if ok:
            break
    if ok and args.install:
        pkg = config.PKG
        for rel in ("platform/pacman_play.c", "web/index.html", "web/build_web.sh", "Makefile", "assets/" + config.CHR_NAME):
            os.makedirs(os.path.dirname(os.path.join(pkg, rel)), exist_ok=True)
            shutil.copy(os.path.join(wd, rel), os.path.join(pkg, rel))
        for f in ("pacman_play.js", "pacman_play.wasm"):
            s = os.path.join(wd, "web", f)
            if os.path.exists(s):
                shutil.copy(s, os.path.join(pkg, "web", f))
        log("installed into %s" % pkg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
