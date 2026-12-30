"""Shared offline regression test helpers for triad-delivery."""

import importlib.util
import os
import re
import subprocess
import sys
import tempfile

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

REAL_SKILL = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SCRIPTS = os.path.join(REAL_SKILL, "scripts")
TRIAD = os.path.join(SCRIPTS, "triad")

_COMPAT_SPEC = importlib.util.spec_from_file_location("_triad_test_compat", os.path.join(SCRIPTS, "lib", "triad_compat.py"))
_COMPAT = importlib.util.module_from_spec(_COMPAT_SPEC)
_COMPAT_SPEC.loader.exec_module(_COMPAT)

IS_LINK_OR_REPARSE = _COMPAT.is_link_or_reparse
TRUE_CMD = [sys.executable, "-c", "pass"]
FALSE_CMD = [sys.executable, "-c", "raise SystemExit(1)"]
SKIP_HUMAN_E2E = ("--skip-human-e2e", "offline test")
SKIP_BOTH = ("--skip-external-review", "--skip-reason", "offline test", "--skip-human-e2e", "offline test")
_BASH_CACHE = None


def get_bash():
    global _BASH_CACHE
    if _BASH_CACHE is None:
        _BASH_CACHE = _COMPAT.find_bash()
    return _BASH_CACHE


def _probe_symlink_support():
    if os.name != "nt":
        return True
    with tempfile.TemporaryDirectory(prefix="triad-sym-probe-") as td:
        src = os.path.join(td, "src.txt")
        dst = os.path.join(td, "dst.txt")
        open(src, "w", encoding="utf-8").write("x\n")
        try:
            os.symlink(src, dst)
            return True
        except OSError:
            return False


CAN_SYMLINK = _probe_symlink_support()


def make_dir_link(target, link_path):
    """Create a directory link (POSIX symlink or unprivileged Windows NTFS junction)."""
    if os.name == "nt":
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", os.path.normpath(link_path), os.path.normpath(target)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        )
        if res.returncode != 0:
            raise OSError(f"mklink /J failed: {res.stderr.strip() or res.stdout.strip()}")
    else:
        os.symlink(target, link_path, target_is_directory=True)


def rm_dir_link(link_path):
    """Remove a directory link safely without touching its target contents."""
    if os.name == "nt":
        os.rmdir(link_path)
    else:
        os.unlink(link_path)


def run(cmd, cwd=None, env=None):
    merged = os.environ.copy()
    merged["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        merged.update(env)
    if cmd and isinstance(cmd[0], str):
        if cmd[0] == TRIAD or cmd[0].endswith(".py") or (os.path.basename(cmd[0]) == "triad" and os.path.isfile(cmd[0])):
            cmd = [sys.executable, "-B", *cmd]
        elif cmd[0].endswith(".sh"):
            cmd = [get_bash(), *cmd]
    return subprocess.run(
        cmd, cwd=cwd, env=merged, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
    )


def git_commit(repo_dir, *extra_args):
    return run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C", repo_dir, "commit", *extra_args])


def assert_eq(a, b, msg):
    if a != b:
        raise AssertionError(f"FAIL: {msg}: got {a!r}, expected {b!r}")
    print(f"PASS: {msg}")


def assert_true(cond, msg):
    if not cond:
        raise AssertionError(f"FAIL: {msg}")
    print(f"PASS: {msg}")


def fill_slots(
    path,
    replacement="Verified clean unit+cli on target build with List<String>, fixtures/state.json, src/ledger/state.json, billing_ledger/state.json.",
):
    with open(path, encoding="utf-8") as fh:
        txt = fh.read()
    txt = re.sub(r"<!--\s*FILL:.*?-->", replacement, txt, flags=re.S)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(txt)


def write_human_e2e_report(path, journey_id, verdict="VERIFIED", surface="cli", entry="demo-cli --help"):
    txt = (
        "REPORT_SCHEMA: human-e2e/v1\n"
        f"JOURNEY_ID: {journey_id}\n"
        f"SURFACE: {surface}\n"
        f"ENTRYPOINT: {entry}\n"
        "BUILD_OR_ENV: local-test\n"
        "CHAIN:\n"
        "1. [Action] Invoke public entrypoint cold -> [Observed] Help and ready state rendered\n"
        "2. [Action] Run primary user flow -> [Observed] Expected end-state created\n"
        "READBACK: Re-queried public surface and observed persisted end-state\n"
        "EVIDENCE: stdout captured status=OK\n"
        "NOT_CHECKED: Extreme concurrency and network outages\n"
        f"VERDICT: {verdict}\n"
    )
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(txt)
    return path


def complete_human_e2e(ledger, tree, surface="cli", entry="demo-cli", outcome="Complete public user flow end to end"):
    import json
    p = run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--outcome", outcome, "--entry", entry, "--surface", surface, "--json"])
    assert_eq(p.returncode, 0, f"prepare-human-e2e succeeds (stderr={p.stderr.strip()})")
    pdata = json.loads(p.stdout)
    write_human_e2e_report(pdata["REPORT_PATH"], pdata["JOURNEY_ID"], verdict="VERIFIED", surface=surface, entry=entry)
    r = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", tree, "--json"])
    assert_eq(r.returncode, 0, f"record-human-e2e VERIFIED succeeds (stderr={r.stderr.strip()})")
    return pdata, json.loads(r.stdout)
