"""The LLM agent of the pipeline: the Gemini CLI or the GitHub Copilot CLI, run non-interactively in a work directory.

Used by lift/lift.py (writing and repairing routines), check/triage.py --draft (reasons for verdict proposals) and
the lift stage. The rest of the pipeline never calls an LLM.

Backend: option --llm or environment variable NESRECOMP_LLM (default config.LLM_BACKEND).
  gemini   Gemini CLI (npm install -g @google/gemini-cli). Authentication: environment variable GEMINI_API_KEY (or
           ~/.gemini/.env). Never put the key into the repository, a prompt or a log.
  copilot  GitHub Copilot CLI (copilot login, or COPILOT_GITHUB_TOKEN).

Both backends get the same limits: the agent may read and write files in its work directory and run only the listed
programs (by default gcc, cc, clang, python3); every other shell command, the web tools and memory are denied; no MCP
servers. For the Gemini CLI (tested with 0.74) the limits are a Policy Engine file passed with --policy and kept outside
the work directory (so the agent cannot edit it): shell commands are denied unless they start with a listed program, and
--approval-mode yolo lets the allowed tools run without a human. A workspace settings file (<work dir>/.gemini/settings.json,
loaded with --skip-trust) selects API-key authentication and switches off telemetry and checkpointing. Repair rounds
use the repair models (--repair-model, a comma-separated cascade: round 2 the first, round 3 the second, ...); a model
may carry a thinking level ("gemini-4-carbon:high"): Copilot gets it as --reasoning-effort; for the Gemini CLI it is written
as a model-config override into the workspace settings, which the CLI 0.74 ignores in headless runs (see config.py).
Rounds continue the session of the work directory (--resume latest for Gemini, --continue for Copilot) only while the
model stays the same, so a change of model starts a new session.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import threading
import time

from nesrecomp import config

BACKENDS = ("gemini", "copilot")
DEFAULT_SHELL = ("gcc", "cc", "clang", "python3")
DENY_SHELL = ("rm", "git", "gcloud", "ssh", "scp", "curl", "wget", "sudo")
GEMINI_DENY_TOOLS = ("web_fetch", "google_web_search", "save_memory")


def backend_default():
    return os.environ.get("NESRECOMP_LLM") or config.LLM_BACKEND


def cli_default(backend):
    if backend == "gemini":
        return os.environ.get("GEMINI_CLI", "gemini")
    return os.environ.get("COPILOT", "copilot")


def model_default(backend):
    if backend == "gemini":
        return os.environ.get("GEMINI_MODEL", config.GEMINI_MODEL)
    return os.environ.get("COPILOT_MODEL", config.COPILOT_MODEL)


def repair_model_default(backend, model):
    if backend == "gemini":
        return os.environ.get("GEMINI_REPAIR_MODELS") or os.environ.get("GEMINI_REPAIR_MODEL") \
            or ",".join(config.GEMINI_REPAIR_MODELS)
    return os.environ.get("COPILOT_REPAIR_MODEL", model)


def model_for(args, repair_round):
    """The model of a call: repair_round 0 is the first attempt (args.model), 1 the first repair, 2 the second, ...
    (the cascade in args.repair_model; rounds past its end use its last model)."""
    if repair_round <= 0:
        return args.model
    chain = [m.strip() for m in (args.repair_model or "").split(",") if m.strip()] or [args.model]
    return chain[min(repair_round, len(chain)) - 1]


THINKING_LEVELS = ("low", "medium", "high")


def split_level(model):
    """("gemini-4-carbon", "high") for "gemini-4-carbon:high"; (model, None) without a level."""
    name, sep, level = model.partition(":")
    if sep and level.lower() in THINKING_LEVELS:
        return name, level.lower()
    return model, None


def add_arguments(ap):
    """The LLM options shared by every command that calls the agent."""
    ap.add_argument("--llm", choices=BACKENDS, default=backend_default(),
                    help="agent backend (default: %s; env NESRECOMP_LLM)" % backend_default())
    ap.add_argument("--cli", default=None, help="path of the agent CLI (default: gemini or copilot)")
    ap.add_argument("--model", default=None, help="model (default: %s for gemini, %s for copilot)"
                    % (config.GEMINI_MODEL, config.COPILOT_MODEL))
    ap.add_argument("--repair-model", default=None,
                    help="models of the repair rounds in order, comma separated, model[:low|medium|high] "
                         "(default: %s for gemini, the same model for copilot)" % ",".join(config.GEMINI_REPAIR_MODELS))
    ap.add_argument("--effort", default=os.environ.get("COPILOT_EFFORT", config.COPILOT_EFFORT),
                    help="copilot only: reasoning effort (default: %s)" % config.COPILOT_EFFORT)
    ap.add_argument("--context", default=os.environ.get("COPILOT_CONTEXT", config.COPILOT_CONTEXT),
                    help="copilot only: context window (default: %s)" % config.COPILOT_CONTEXT)


def finish_arguments(args):
    """Fill the backend-dependent defaults after parsing."""
    args.cli = args.cli or cli_default(args.llm)
    args.model = args.model or model_default(args.llm)
    args.repair_model = args.repair_model or repair_model_default(args.llm, args.model)
    return args


def forward(args):
    """The LLM options as command-line arguments for a child module."""
    return ["--llm", args.llm, "--cli", args.cli, "--model", args.model, "--repair-model", args.repair_model,
            "--effort", args.effort, "--context", args.context]


def gemini_env():
    """The environment for the Gemini CLI: GEMINI_API_KEY from the environment, else from ~/.gemini/.env (the CLI does not
    read that file for authentication in headless mode). The key goes only into the child's environment."""
    env = dict(os.environ)
    if not env.get("GEMINI_API_KEY"):
        path = os.path.expanduser("~/.gemini/.env")
        if os.path.exists(path):
            for line in open(path):
                name, sep, value = line.strip().partition("=")
                if sep and name.strip() == "GEMINI_API_KEY" and value.strip():
                    env["GEMINI_API_KEY"] = value.strip().strip('"').strip("'")
    return env


def problem(args):
    """Why the agent cannot run here (None when it can)."""
    if not shutil.which(args.cli) and not os.path.exists(args.cli):
        return "%s CLI not found (%s); install it or use --cli PATH" % (args.llm, args.cli)
    if args.llm == "gemini" and not gemini_env().get("GEMINI_API_KEY"):
        return "GEMINI_API_KEY is not set (environment variable, or a line GEMINI_API_KEY=... in ~/.gemini/.env)"
    return None


def gemini_settings(wd, shell, thinking=None):
    """Workspace settings and the policy file of the Gemini CLI for one work directory; returns the policy path.
    thinking: (model, level) written as a model-config override (modelConfigs.customOverrides) that sets the thinking
    level of that model's requests."""
    settings = {
        "security": {"auth": {"selectedType": "gemini-api-key"}},
        "tools": {"exclude": list(GEMINI_DENY_TOOLS)},
        "mcpServers": {},
        "privacy": {"usageStatisticsEnabled": False},
        "telemetry": {"enabled": False},
        "general": {"checkpointing": {"enabled": False}, "disableAutoUpdate": True},
    }
    if thinking:
        m, lv = thinking
        settings["modelConfigs"] = {"customOverrides": [
            {"match": {"model": m}, "modelConfig": {"generateContentConfig": {"thinkingConfig": {"thinkingLevel": lv.upper()}}}}]}
    os.makedirs(os.path.join(wd, ".gemini"), exist_ok=True)
    with open(os.path.join(wd, ".gemini", "settings.json"), "w") as fh:
        json.dump(settings, fh, indent=1)
    rules = ['# written by nesrecomp/llm.py for %s' % wd,
             '[[rule]]\ntoolName = "run_shell_command"\ndecision = "deny"\npriority = 100\n'
             'deny_message = "Only these programs may run: %s"' % ", ".join(shell)]
    if shell:
        rules.append('[[rule]]\ntoolName = "run_shell_command"\ncommandPrefix = [%s]\ndecision = "allow"\npriority = 200'
                     % ", ".join('"%s"' % t for t in shell))
    rules.append('[[rule]]\ntoolName = "run_shell_command"\ncommandPrefix = [%s]\ndecision = "deny"\npriority = 900'
                 % ", ".join('"%s"' % t for t in DENY_SHELL))
    for t in GEMINI_DENY_TOOLS:
        rules.append('[[rule]]\ntoolName = "%s"\ndecision = "deny"\npriority = 900' % t)
    policy = os.path.join(os.path.dirname(os.path.abspath(wd)), ".policy_%s.toml" % os.path.basename(os.path.abspath(wd)))
    with open(policy, "w") as fh:
        fh.write("\n\n".join(rules) + "\n")
    return policy


def parse_gemini(out):
    """The JSON object of `--output-format json` (the CLI may print warnings before it), or None."""
    start = out.find("{")
    try:
        d = json.loads(out[start:]) if start >= 0 else None
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def gemini_text(out):
    """The answer and the token use from `--output-format json`; the raw output if it is not JSON."""
    d = parse_gemini(out)
    if d is None:
        return out
    text = d.get("response") or ""
    stats = d.get("stats") or {}
    models = stats.get("models") or {}
    lines = []
    for name, m in models.items():
        t = m.get("tokens") or {}
        lines.append("usage %s: prompt %s, candidates %s, cached %s, total %s tokens" % (
            name, t.get("prompt"), t.get("candidates"), t.get("cached"), t.get("total")))
    if d.get("error"):
        lines.append("error: %s" % d["error"])
    return (text + "\n\n" + "\n".join(lines)).strip()


# --- the call log ----------------------------------------------------------------------------------------------------
_log_lock = threading.Lock()


def _redact(obj, key):
    """Replace the API key wherever it appears (it never should)."""
    if not key:
        return obj
    if isinstance(obj, str):
        return obj.replace(key, "<redacted>")
    if isinstance(obj, list):
        return [_redact(x, key) for x in obj]
    if isinstance(obj, dict):
        return {k: _redact(v, key) for k, v in obj.items()}
    return obj


def _copy_gemini_session(session_id, since):
    """Copy the Gemini CLI's own transcript of the session (every message and tool call) into config.LLM_SESSIONS."""
    if not session_id:
        return None
    for f in sorted(glob.glob(os.path.expanduser("~/.gemini/tmp/*/chats/*.json")), key=os.path.getmtime, reverse=True):
        if os.path.getmtime(f) < since - 5:
            break
        try:
            if session_id not in open(f, errors="replace").read():
                continue
        except OSError:
            continue
        os.makedirs(config.LLM_SESSIONS, exist_ok=True)
        dst = os.path.join(config.LLM_SESSIONS, "%s.json" % session_id)
        shutil.copy(f, dst)
        return dst
    return None


def log_call(record):
    """Append one call to the JSON-lines log config.LLM_LOG (thread safe; the key is redacted)."""
    record = _redact(record, gemini_env().get("GEMINI_API_KEY"))
    os.makedirs(os.path.dirname(config.LLM_LOG), exist_ok=True)
    line = json.dumps(record, ensure_ascii=False)
    with _log_lock:
        with open(config.LLM_LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def run_agent(args, wd, prompt, continue_session=False, shell=DEFAULT_SHELL, log_fn=print, repair=False, purpose="",
              meta=None, model=None):
    """Run the agent once in `wd` with `prompt`; return (exit code, its answer as text).

    continue_session: continue the previous session of this directory (Gemini --resume latest, Copilot --continue),
    but only when the previous round in this directory used the same model. When the model changes (first attempt ->
    repair model) a new session starts: the other model could not use the context cache of the old session anyway,
    and its history would be billed in full; the work directory holds everything the repair needs (the current C,
    failure.txt, the fact sheet). The last model is kept in <wd>/.agent_model.
    repair: a repair round; without `model` it uses the first repair model.
    model: the model of this call (llm.model_for), possibly with a thinking level ("gemini-4-carbon:high").
    purpose, meta: what the call is for (e.g. "lift", "repair", "triage-draft") and details (routine, round);
    both go into the call log config.LLM_LOG together with the prompt, the answer, the token statistics and the timing.
    """
    if model is None:
        model = model_for(args, 1 if repair else 0)
    name, level = split_level(model)
    marker = os.path.join(wd, ".agent_model")
    last = open(marker).read().strip() if os.path.exists(marker) else None
    if continue_session and last != model:
        log_fn("%s: model changes from %s to %s, starting a new session" % (os.path.basename(wd), last, model))
        continue_session = False
    if args.llm == "gemini":
        policy = gemini_settings(wd, shell, (name, level) if level else None)
        cmd = [args.cli, "-p", prompt, "--model", name, "--approval-mode", "yolo", "--policy", policy,
               "--skip-trust", "--output-format", "json"]
        if continue_session:
            cmd += ["--resume", "latest"]
    else:
        cmd = [args.cli, "-p", prompt, "--no-ask-user", "--no-color", "--no-auto-update", "--disable-builtin-mcps",
               "--allow-tool=write," + ",".join("shell(%s:*)" % t for t in shell),
               "--deny-tool=" + ",".join("shell(%s)" % t for t in DENY_SHELL),
               "--log-dir", os.path.join(wd, "logs"),
               "--model", name, "--reasoning-effort", level or args.effort, "--context", args.context]
        if getattr(args, "max_credits", None):
            cmd += ["--max-ai-credits", str(args.max_credits)]
        if continue_session:
            cmd += ["--continue"]
    with open(marker, "w") as fh:
        fh.write(model + "\n")
    if getattr(args, "dry_run", False):
        log_fn("DRY RUN: would run in %s:\n  %s" % (wd, " ".join(c if len(c) < 60 else c[:57] + "..." for c in cmd)))
        return 0, "(dry run)"
    timeout = getattr(args, "timeout", 1200)
    t0 = time.time()
    record = dict(kind="call", time=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)), game=config.GAME, purpose=purpose,
                  meta=meta or {}, backend=args.llm, model=model, repair=repair, continued_session=continue_session,
                  workdir=os.path.abspath(wd), shell_allowed=list(shell),
                  command=[c if c != prompt else "<prompt>" for c in cmd], prompt=prompt)
    raw_out, raw_err, rc = "", "", None
    try:
        r = subprocess.run(cmd, cwd=wd, capture_output=True, text=True, timeout=timeout,
                           env=gemini_env() if args.llm == "gemini" else None)
        raw_out, raw_err, rc = r.stdout, r.stderr, r.returncode
        out = gemini_text(r.stdout) if args.llm == "gemini" else r.stdout
        result = rc, (out + ("\n[stderr]\n" + r.stderr[-4000:] if rc else "")).strip()
    except subprocess.TimeoutExpired as e:
        raw_out = e.stdout if isinstance(e.stdout, str) else (e.stdout or b"").decode(errors="replace")
        rc = 124
        result = rc, "%s timed out after %ds" % (args.llm, timeout)
    except OSError as e:
        rc = 127
        result = rc, "cannot start %s: %s" % (args.cli, e)
    record.update(seconds=round(time.time() - t0, 1), exit=rc, answer=result[1])
    if args.llm == "gemini":
        d = parse_gemini(raw_out) or {}
        record.update(response=d.get("response"), stats=d.get("stats"), error=d.get("error"),
                      session_id=d.get("session_id"))
        record["session_file"] = _copy_gemini_session(d.get("session_id"), t0)
    record.update(stdout=raw_out[-200000:], stderr=raw_err[-20000:])
    try:
        log_call(record)
    except OSError as e:
        log_fn("warning: cannot write the LLM call log %s: %s" % (config.LLM_LOG, e))
    return result


# --- summary of the call log -------------------------------------------------------------------------------------------
def summary(path=None):
    """Calls, time and tokens per purpose and model, from the call log."""
    path = path or config.LLM_LOG
    if not os.path.exists(path):
        return "no LLM call log at %s" % path
    rows = {}
    for line in open(path, encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("kind") == "outcome":
            k = (r.get("purpose") or "-", r.get("model") or "-")
            a = rows.setdefault(k, dict(calls=0, failed=0, seconds=0.0, prompt=0, cached=0, output=0, passed=0))
            a["passed"] = a.get("passed", 0) + (r.get("result") == "pass")
            continue
        k = (r.get("purpose") or "-", r.get("model") or "-")
        a = rows.setdefault(k, dict(calls=0, failed=0, seconds=0.0, prompt=0, cached=0, output=0, passed=0))
        a["calls"] += 1
        a["failed"] += 1 if r.get("exit") else 0
        a["seconds"] += r.get("seconds") or 0
        for m in ((r.get("stats") or {}).get("models") or {}).values():
            t = m.get("tokens") or {}
            a["prompt"] += t.get("prompt") or 0
            a["cached"] += t.get("cached") or 0
            a["output"] += (t.get("total") or 0) - (t.get("prompt") or 0)
    out = ["%-14s %-20s %6s %6s %7s %9s %13s %13s %11s" % ("purpose", "model", "calls", "failed", "passed", "seconds",
                                                          "input tokens", "cached", "output")]
    for (p, m), a in sorted(rows.items()):
        out.append("%-14s %-20s %6d %6d %7d %9.0f %13d %13d %11d" % (p, m, a["calls"], a["failed"], a["passed"], a["seconds"],
                                                                    a["prompt"], a["cached"], a["output"]))
    out.append("(calls: agent calls; failed: the CLI exited with an error; passed: rounds whose C passed the harness)")
    return "\n".join(out)


if __name__ == "__main__":
    print(summary(sys.argv[1] if len(sys.argv) > 1 else None))

