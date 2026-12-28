"""Shared offline regression test helpers for triad-delivery."""

import os
import re
import subprocess
import sys

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

REAL_SKILL = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SCRIPTS = os.path.join(REAL_SKILL, "scripts")
TRIAD = os.path.join(SCRIPTS, "triad")


def run(cmd, cwd=None, env=None):
    merged = os.environ.copy()
    merged["PYTHONDONTWRITEBYTECODE"] = "1"
    merged.setdefault("PYTHONUTF8", "1")
    if env:
        merged.update(env)
    if cmd and isinstance(cmd[0], str):
        if cmd[0] == TRIAD or cmd[0].endswith(".py") or (os.path.basename(cmd[0]) == "triad" and os.path.isfile(cmd[0])):
            cmd = [sys.executable, "-B", *cmd]
        elif cmd[0].endswith(".sh"):
            cmd = ["bash", *cmd]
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
