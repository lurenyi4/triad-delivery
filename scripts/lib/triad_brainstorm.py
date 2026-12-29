"""Single-pass zero-anchor direction brainstorm command (pre-init --repo or post-init --ledger)."""

import os
import shutil
import sys

from . import anti_anchor, handoffs
from .triad_compat import is_link_or_reparse, strip_trailing_sep
from .triad_review import _other_review_dirs, enforce_handoff_clean
from .triad_state import (
    append_unique,
    clean_git_env,
    emit_kv_or_json,
    fail,
    ledger_lock,
    load_state,
    make_isolated_temp_dir,
    read_state_unlocked,
    resolve_ledger,
    run_capture,
    write_state_unlocked,
)
from .triad_verify import run_hygiene_gate

_GIT_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _repo_base_sha(wt):
    if not os.path.lexists(os.path.join(wt, ".git")):
        return ""
    res = run_capture(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", wt, "--no-optional-locks", "rev-parse", "--verify", "--quiet", "HEAD^{commit}"],
        env=clean_git_env(),
    )
    return "HEAD" if res.returncode == 0 else _GIT_EMPTY_TREE


def _check_nongit_brainstorm_nav(wt, ledger_dir=""):
    unsafe, leaks = [], []
    for item in anti_anchor.scan_worktree_nav_docs(wt, include_local=True, ledger_dir=ledger_dir, include_stems=True):
        if item.get("unsafe_symlink"):
            unsafe.append(f"[unsafe_nav_symlink] {item['file']}:{item['line']}")
        else:
            leaks.append(f"[workspace_anchor_leak] {item['file']}:{item['line']}")
    if unsafe:
        fail("brainstorm nav gate unconditionally blocked unsafe/dangling nav symlink(s): " + "; ".join(unsafe[:8]))
    if leaks:
        fail("brainstorm nav gate unconditionally blocked workspace anchor leak(s): " + "; ".join(leaks[:8]))


def _validate_dir(raw_path, label):
    norm = strip_trailing_sep(raw_path)
    if not raw_path or is_link_or_reparse(norm) or not os.path.isdir(norm):
        fail(f"{label} must be an existing non-symlink directory: {raw_path or '<empty>'}")
    return os.path.realpath(norm)


def cmd_prepare_brainstorm(args):
    repo_arg = getattr(args, "repo", None)
    raw_ledger = (getattr(args, "ledger", "") or "").strip()
    if repo_arg is not None and raw_ledger:
        fail("--repo and --ledger are mutually exclusive")
    goal_arg = getattr(args, "goal", None)
    mode_arg = getattr(args, "repo_mode", None)
    allow_nav_warn = bool(getattr(args, "allow_nav_warn", False))

    if repo_arg is not None:
        wt = _validate_dir(repo_arg.strip(), "--repo")
        ledger_dir, mode_tag = "", "pre_init"
        check_ledger_dir = os.environ.get("AGENT_LEDGER_DIR", "")
        raw_goal = goal_arg or ""
        repo_mode = handoffs.normalize_repo_mode(mode_arg or "brownfield")
        forbidden = []
        base_sha = _repo_base_sha(wt)
        inspect_cmd = f"python3 -B scripts/diff-hygiene.py --scan-workspace-nav {wt} {base_sha}" if base_sha else ""
    else:
        ledger_dir = resolve_ledger(raw_ledger)
        st = load_state(ledger_dir)
        wt = _validate_dir((st.get("worktree_dir") or "").strip(), "ledger worktree_dir")
        mode_tag = "ledger"
        check_ledger_dir = ledger_dir
        raw_goal = goal_arg if goal_arg is not None else st.get("goal_ref", "")
        repo_mode = handoffs.normalize_repo_mode(mode_arg if mode_arg is not None else st.get("repo_mode", "brownfield"))
        forbidden = _other_review_dirs(st, [], "")
        base_sha = st["master_base_sha"]
        inspect_cmd = f"python3 -B scripts/triad hygiene --scan-workspace-nav --ledger {ledger_dir}"

    goal_errs = handoffs.validate_goal_ref(raw_goal, ledger_dir=check_ledger_dir, worktree_dir=wt)
    if goal_errs:
        fail(f"invalid --goal: {'; '.join(goal_errs)}")
    goal_ref = raw_goal.strip()

    if base_sha:
        run_hygiene_gate(
            wt, base_sha, check_ledger_dir,
            scan_workspace_nav=True, allow_nav_warn=allow_nav_warn, nav_only=True,
            context="brainstorm", inspect_cmd=inspect_cmd,
        )
    else:
        _check_nongit_brainstorm_nav(wt, ledger_dir=check_ledger_dir)

    g_src = anti_anchor.goal_source(wt, goal_ref, ledger_dir=check_ledger_dir)
    if g_src == "missing":
        sys.stderr.write("WARN: --goal is empty and no non-empty neutral goal truth doc (TARGET.md/GOAL.md) found; pass --goal or add a neutral TARGET.md/GOAL.md.\n")

    in_dir = make_isolated_temp_dir("triad-brainstorm-", wt, check_ledger_dir)
    published = False
    try:
        hf = os.path.join(in_dir, "brainstorm-direction.md")
        with open(hf, "w", encoding="utf-8") as fh:
            fh.write(handoffs.render_brainstorm_handoff(wt, goal_ref=goal_ref, repo_mode=repo_mode))
        enforce_handoff_clean(hf, "brainstorm", check_ledger_dir, wt, forbidden_paths=forbidden)
        if ledger_dir:
            with ledger_lock(ledger_dir):
                cur_st = read_state_unlocked(ledger_dir)
                cur_st["input_brainstorm_dir"] = in_dir
                append_unique(cur_st.setdefault("temp_dirs", []), in_dir)
                write_state_unlocked(ledger_dir, cur_st)
        published = True
    finally:
        if not published:
            shutil.rmtree(in_dir, ignore_errors=True)
    emit_kv_or_json(
        {
            "MODE": mode_tag,
            "INPUT_BRAINSTORM_DIR": in_dir,
            "HANDOFF_BRAINSTORM": hf,
            "REPO_MODE": repo_mode,
            "GOAL_REF": goal_ref,
            "GOAL_SOURCE": g_src,
        },
        args.json,
    )
