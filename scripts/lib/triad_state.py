"""Shared constants, path guards, atomic state.json persistence, and subprocess runners for triad CLI."""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from .triad_compat import (
    file_lock, find_bash, is_link_or_reparse,
    kill_process_group_or_proc, prepare_verify_cmd, strip_trailing_sep,
)

LIB_DIR = os.path.dirname(os.path.realpath(__file__))
SCRIPT_DIR = os.path.dirname(LIB_DIR)
SKILL_DIR = os.path.dirname(SCRIPT_DIR)

INIT_SH = os.path.join(SCRIPT_DIR, "init-worktree.sh")
LIFECYCLE_SH = os.path.join(SCRIPT_DIR, "cr-lifecycle.sh")
HYGIENE_PY = os.path.join(SCRIPT_DIR, "diff-hygiene.py")
COMMIT_SH = os.path.join(SCRIPT_DIR, "commit-reviewed-tree.sh")
SNAPSHOT_PY = os.path.join(LIB_DIR, "snapshot.py")

LEDGER_HEADER = (
    "date\ttask\trepo\ttier\tcr_rounds\tcr_seats\tbreaker\t"
    "caught_blockers\trejected_ext_findings\tverify_status\tverify_artifact_type\t"
    "defect_classes\trefs_opened\tweeds_encoded\tescaped_or_reverted\tcommit_sha\tnotes\n"
)
HARD_HYGIENE_TEST_SMELLS = {"skipped_test", "vacuous_trivial_assert"}
HARD_HYGIENE_WEEDS = {"shortcut_missing_upgrade_when", "lint_suppression"}
MAX_AUTO_ROUNDS = 3
MAX_LOCAL_AUTO_ROUNDS = 5
LOCAL_CHECKPOINT_STEP = 5
REVIEW_EPHEMERAL_KEYS = (
    "ro_fp_before_file", "reviewed_tree", "ro_verified_tree",
    "input_full_dir", "input_focused_dir", "input_onto_dir", "input_ext_goal_dir",
    "human_e2e_skip_tree", "human_e2e_skip_ro_fp", "human_e2e_skip_reason",
)
BUILD_AND_REVIEW_EPHEMERAL_KEYS = (
    "tree_pre_build",
    "allow_no_verify_tree",
    "allow_no_e2e_tree",
    "e2e_policy",
    "e2e_policy_tree",
    "verified_fp_file",
    "verified_tree",
) + REVIEW_EPHEMERAL_KEYS

GIT_DROP_ENV_KEYS = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
}


def fail(msg, code=2):
    sys.stderr.write(f"ERROR: {msg}\n")
    sys.exit(code)


def require_uncommitted(st, action):
    if st.get("commit_sha"):
        fail(f"REVIEWED_TREE was already committed; refusing {action} on a committed ledger.")


def adopted_ext_reviewers(st, tree):
    """Return sorted reviewers who ever recorded ADOPTED for the exact given tree."""
    if not tree:
        return []
    raw = st.get("ext_reviews")
    if not isinstance(raw, list):
        return []
    return sorted({
        e.get("reviewer", "")
        for e in raw
        if isinstance(e, dict) and e.get("tree") == tree and e.get("verdict") == "CHANGES_REQUIRED" and e.get("disposition") == "ADOPTED" and e.get("reviewer")
    })


def active_adopted_ext_reviewers(st, tree=None):
    """Return sorted reviewers with unconsumed ADOPTED findings in the current ext_round."""
    cur_ext = st.get("ext_round", 1)
    raw = st.get("ext_reviews")
    if not isinstance(raw, list):
        return []
    return sorted({
        e.get("reviewer", "")
        for e in raw
        if isinstance(e, dict) and e.get("ext_round", 1) == cur_ext and (tree is None or e.get("tree") == tree) and e.get("verdict") == "CHANGES_REQUIRED" and e.get("disposition") == "ADOPTED" and e.get("reviewer")
    })


def require_no_active_adopted_ext(st, action):
    adopted = active_adopted_ext_reviewers(st)
    if adopted:
        fail(
            f"active ADOPTED external review finding(s) in ext_round {st.get('ext_round', 1)} ({', '.join(adopted)}); "
            f"use 'scripts/triad next-gpt-cycle --ledger <LEDGER_DIR>' before running '{action}'."
        )


def norm_rc(rc):
    return 128 - rc if rc < 0 else rc


def samefile_safe(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def require_bash():
    try:
        return find_bash()
    except RuntimeError as exc:
        fail(str(exc))


def path_inside(path, root):
    np = os.path.normcase(os.path.realpath(path))
    nr = os.path.normcase(os.path.realpath(root))
    prefix = nr if nr.endswith(os.sep) else nr + os.sep
    if np == nr or np.startswith(prefix):
        return True
    if os.path.exists(nr):
        cur = np
        while True:
            if os.path.exists(cur) and samefile_safe(cur, nr):
                return True
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent
    return False


def paths_overlap(a, b):
    return path_inside(a, b) or path_inside(b, a)


def clean_git_env():
    env = {k: v for k, v in os.environ.items() if k not in GIT_DROP_ENV_KEYS}
    env["TRIAD_PYTHON"] = sys.executable
    return env


def run_git(repo_dir, args, capture=True, quiet_stderr=False):
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-C", repo_dir] + list(args)
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE if capture else sys.stderr,
        stderr=subprocess.DEVNULL if quiet_stderr else None,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_git_env(),
    )


def resolve_ledger(arg_ledger):
    ledger = arg_ledger or os.environ.get("TRIAD_LEDGER", "")
    if not ledger:
        fail("missing --ledger <LEDGER_DIR> (or TRIAD_LEDGER env). Run 'scripts/triad init ...' first.")
    ledger_norm = strip_trailing_sep(ledger)
    if is_link_or_reparse(ledger_norm):
        fail(f"ledger directory must not be a symlink: {ledger}")
    if not os.path.isdir(ledger_norm):
        fail(f"ledger directory not found: {ledger}")
    return os.path.realpath(ledger_norm)


@contextlib.contextmanager
def ledger_lock(ledger_dir):
    with file_lock(os.path.join(ledger_dir, ".triad.lock")):
        yield


def state_path(ledger_dir):
    return os.path.join(ledger_dir, "state.json")


def read_state_unlocked(ledger_dir):
    sp = state_path(ledger_dir)
    if not os.path.isfile(sp) or os.path.islink(sp):
        fail(f"state.json missing or invalid in {ledger_dir}; initialize with 'scripts/triad init'.")
    try:
        with open(sp, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"failed to parse {sp}: {exc}")
    if not isinstance(data, dict) or data.get("version") != 1:
        fail(f"unsupported state.json schema in {sp}")
    return data


def write_state_unlocked(ledger_dir, data):
    sp = state_path(ledger_dir)
    fd, tmp = tempfile.mkstemp(dir=ledger_dir, prefix=".state.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, sp)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def load_state(ledger_dir):
    with ledger_lock(ledger_dir):
        return read_state_unlocked(ledger_dir)


def mutate_state(ledger_dir, fn):
    with ledger_lock(ledger_dir):
        data = read_state_unlocked(ledger_dir)
        fn(data)
        write_state_unlocked(ledger_dir, data)
        return data


def _fresh_candidates(directory, stem, ext):
    yield os.path.join(directory, f"{stem}{ext}")
    for idx in range(1, 26):
        yield os.path.join(directory, f"{stem}{chr(ord('a') + idx)}{ext}")
    for idx in range(2, 1000):
        yield os.path.join(directory, f"{stem}-{idx}{ext}")


def next_fresh_path(directory, stem, ext):
    for candidate in _fresh_candidates(directory, stem, ext):
        if not os.path.exists(candidate):
            return candidate
    fail(f"exhausted fresh report paths for {stem}{ext} in {directory}")


def reserve_fresh_path(directory, stem, ext):
    os.makedirs(directory, exist_ok=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    for candidate in _fresh_candidates(directory, stem, ext):
        try:
            fd = os.open(candidate, flags, 0o600)
        except FileExistsError:
            continue
        os.close(fd)
        return candidate
    fail(f"exhausted fresh report paths for {stem}{ext} in {directory}")


def allocate_post_build_paths(ledger_dir, b_pfx, rnd):
    with ledger_lock(ledger_dir):
        st = read_state_unlocked(ledger_dir)
        seq = st.get("post_build_seq", 0) + 1
        st["post_build_seq"] = seq
        write_state_unlocked(ledger_dir, st)
    tag = "" if seq == 1 else f"-{seq}"
    rep = next_fresh_path(ledger_dir, f"clean-post{b_pfx}-r{rnd}{tag}", ".md")
    vfp = reserve_fresh_path(ledger_dir, f"verified-fp{b_pfx}-r{rnd}{tag}", ".txt")
    return rep, vfp


def append_unique(lst, item):
    if item and item not in lst:
        lst.append(item)


def parse_kv_lines(text):
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            if re.match(r"^[A-Z0-9_]+$", k):
                out[k] = v.strip()
    return out


def emit_kv_or_json(data, as_json):
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for k, v in data.items():
            if v is not None:
                print(f"{k}={v}")


def validate_batch(batch):
    if batch and not re.fullmatch(r"[A-Za-z0-9_.-]+", batch):
        fail(f"invalid --batch tag (use alphanumeric/._- only): {batch}")
    return batch


def cycle_tag(batch, ext_round):
    parts = [p for p in (batch or "", f"g{ext_round}" if ext_round > 1 else "") if p]
    return "-".join(parts)


def cycle_prefix(batch, ext_round):
    tag = cycle_tag(batch, ext_round)
    return f"-{tag}" if tag else ""


def make_round_key(batch, ext_round, rnd):
    return f"{batch}:{rnd}" if ext_round <= 1 else f"{batch}:g{ext_round}:{rnd}"


def local_closing_limit(st):
    return max(MAX_LOCAL_AUTO_ROUNDS, int(st.get("local_closing_limit", MAX_LOCAL_AUTO_ROUNDS) or MAX_LOCAL_AUTO_ROUNDS))


def advance_local_closing(st, rnd, local_closing, allow_after):
    limit = local_closing_limit(st)
    if allow_after and rnd > limit:
        limit = limit + LOCAL_CHECKPOINT_STEP
    st["local_closing_limit"] = limit
    if MAX_AUTO_ROUNDS < rnd <= limit and (local_closing or allow_after or st.get("local_closing_round", 0) == rnd):
        st["local_closing_round"] = rnd
    else:
        st["local_closing_round"] = 0


def check_round_breaker(rnd, last_prep, st, allow_after, local_closing):
    if rnd <= MAX_AUTO_ROUNDS:
        return
    limit = local_closing_limit(st)
    if allow_after:
        if rnd > limit and last_prep < limit:
            fail(f"--allow-after-breaker beyond R{limit} requires reaching checkpoint R{limit} first (last_prepared_round={last_prep}).")
        if rnd > limit + LOCAL_CHECKPOINT_STEP:
            fail(f"--allow-after-breaker unlocks at most one {LOCAL_CHECKPOINT_STEP}-round checkpoint window (round {rnd} > {limit + LOCAL_CHECKPOINT_STEP}).")
        return
    if local_closing or st.get("local_closing_round", 0) == rnd:
        if last_prep < MAX_AUTO_ROUNDS:
            fail(f"--local-closing requires at least {MAX_AUTO_ROUNDS} prepared rounds (last_prepared_round={last_prep}).")
        if rnd <= limit:
            return
        next_lim = limit + LOCAL_CHECKPOINT_STEP
        fail(
            f"R{limit} local circuit-breaker reached (round {rnd} > {limit}; checkpoint every {LOCAL_CHECKPOINT_STEP} rounds). "
            f"Halt and remind user; pass --allow-after-breaker to unlock rounds {limit + 1}-{next_lim} "
            f"(next checkpoint at R{next_lim}), or reset via 'pre-build --round 1 --batch <tag>'."
        )
    fail(
        f"R3 circuit-breaker reached (round {rnd} > {MAX_AUTO_ROUNDS}). Halt and escalate to user for Class A/C; "
        f"pass --local-closing (<={limit}, checkpoints every {LOCAL_CHECKPOINT_STEP} rounds for Class B isolated fixes "
        "when architecture/goal is sound), --allow-after-breaker after explicit approval, "
        "or reset via 'pre-build --round 1 --batch <tag>'."
    )


def make_isolated_temp_dir(prefix, worktree_dir, ledger_dir):
    d = os.path.realpath(tempfile.mkdtemp(prefix=prefix))
    if (worktree_dir and paths_overlap(d, worktree_dir)) or (ledger_dir and paths_overlap(d, ledger_dir)):
        shutil.rmtree(d, ignore_errors=True)
        fail(f"temp dir ({d}) overlaps worktree or ledger; check TMPDIR")
    return d


def run_capture(cmd, env=None, input_text=None):
    return subprocess.run(
        cmd, input=input_text, stdout=subprocess.PIPE, stderr=None, text=True, encoding="utf-8", errors="replace", env=env,
    )


def active_e2e_policy(st, tree_sha):
    if tree_sha and st.get("e2e_policy_tree") == tree_sha:
        pol = st.get("e2e_policy", "")
        if pol in ("local_e2e", "deferred_qa", "waived"):
            return pol
    if tree_sha and st.get("allow_no_e2e_tree") == tree_sha:
        return "waived"
    return "local_e2e"


def resolve_e2e_policy(args, default="local_e2e"):
    waive = bool(getattr(args, "allow_no_e2e", False))
    defer = bool(getattr(args, "defer_e2e_to_qa", False))
    if waive and defer:
        fail("--allow-no-e2e and --defer-e2e-to-qa are mutually exclusive")
    return "waived" if waive else ("deferred_qa" if defer else default)


def same_regular_files(path_a, path_b):
    for p in (path_a, path_b):
        norm = strip_trailing_sep(p)
        if not p or is_link_or_reparse(norm) or not os.path.isfile(norm):
            return False
    try:
        with open(path_a, "rb") as fa, open(path_b, "rb") as fb:
            return fa.read() == fb.read()
    except OSError:
        return False


def check_frozen_ro_live(worktree_dir, ro_fp, capture=True):
    """Run live RO fingerprint verification; returns 0 on exact match, 3 on missing/invalid/drifted state."""
    wt_norm = strip_trailing_sep(worktree_dir)
    fp_norm = strip_trailing_sep(ro_fp)
    if not worktree_dir or is_link_or_reparse(wt_norm) or not os.path.isdir(wt_norm):
        return 3
    if not ro_fp or is_link_or_reparse(fp_norm) or not os.path.isfile(fp_norm) or os.path.getsize(fp_norm) == 0:
        return 3
    cmd = [require_bash(), LIFECYCLE_SH, "verify-ro", worktree_dir, ro_fp]
    res = run_capture(cmd, env=clean_git_env()) if capture else subprocess.run(cmd, env=clean_git_env())
    return norm_rc(res.returncode)


def check_submodules_clean(worktree_dir):
    wt_norm = strip_trailing_sep(worktree_dir)
    if not worktree_dir or is_link_or_reparse(wt_norm) or not os.path.isdir(wt_norm):
        return False
    return run_capture([require_bash(), LIFECYCLE_SH, "check-submodules", worktree_dir], env=clean_git_env()).returncode == 0


def check_pre_freeze_tree_drift(worktree_dir, tree_pre):
    snap = run_capture([sys.executable, "-B", SNAPSHOT_PY, "tree", worktree_dir], env=clean_git_env())
    if snap.returncode != 0 or not snap.stdout.strip():
        return "failed to snapshot worktree tree after verification"
    live_tree = snap.stdout.strip()
    if live_tree != tree_pre:
        return f"worktree mutated during verification ({live_tree[:12]} != {tree_pre[:12]})"
    if not check_submodules_clean(worktree_dir):
        return "dirty initialized submodule(s) detected after verification"
    return ""


def revoke_ro_if_drifted_unlocked(ledger_dir, cur_st):
    ro_fp = cur_st.get("ro_fp_before_file", "")
    if ro_fp and cur_st.get("ro_verified_tree") and check_frozen_ro_live(cur_st.get("worktree_dir", ""), ro_fp) != 0:
        cur_st["ro_verified_tree"] = ""
        write_state_unlocked(ledger_dir, cur_st)
        return True
    return False


def verify_pre_freeze_tree(worktree_dir, tree_pre):
    snap = run_capture([sys.executable, "-B", SNAPSHOT_PY, "tree", worktree_dir], env=clean_git_env())
    if snap.returncode != 0 or not snap.stdout.strip():
        fail("failed to snapshot worktree tree before verification")
    live_tree = snap.stdout.strip()
    if live_tree != tree_pre:
        fail(f"worktree drifted since pre-build ({live_tree[:12]} != {tree_pre[:12]}). Run 'scripts/triad pre-build --ledger <LEDGER_DIR>' before verifying.")
    if not check_submodules_clean(worktree_dir):
        fail("dirty initialized submodule(s) detected since pre-build; clean submodules and re-run 'scripts/triad pre-build --ledger <LEDGER_DIR>' before verifying.")


def check_candidate_live_consistent(st, tree_pre):
    """Verify live uncommitted worktree matches current candidate baseline (ro-fp, verified-fp, or tree_pre)."""
    wt = st.get("worktree_dir", "")
    wt_norm = strip_trailing_sep(wt)
    if not tree_pre or not wt or is_link_or_reparse(wt_norm) or not os.path.isdir(wt_norm):
        return False
    ro_fp = st.get("ro_fp_before_file", "")
    if ro_fp or st.get("reviewed_tree") == tree_pre:
        return check_frozen_ro_live(wt, ro_fp) == 0
    vfp = st.get("verified_fp_file", "")
    if vfp:
        return check_frozen_ro_live(wt, vfp) == 0
    snap = run_capture([sys.executable, "-B", SNAPSHOT_PY, "tree", wt], env=clean_git_env())
    return snap.returncode == 0 and snap.stdout.strip() == tree_pre and check_submodules_clean(wt)


def enforce_frozen_ro(ledger_dir, st, mark_verified=False, capture=True, revoke_any=False):
    """Verify frozen worktree RO fingerprint; revoke ro_verified_tree and exit 3 on any violation."""
    ro_fp = st.get("ro_fp_before_file", "")
    reviewed_tree = st.get("reviewed_tree", "")

    def _revoke(s):
        if revoke_any or not ro_fp or s.get("ro_fp_before_file") == ro_fp:
            s["ro_verified_tree"] = ""

    fp_norm = strip_trailing_sep(ro_fp)
    if not ro_fp or is_link_or_reparse(fp_norm) or not os.path.isfile(fp_norm) or os.path.getsize(fp_norm) == 0:
        mutate_state(ledger_dir, _revoke)
        fail(f"RO_FP_BEFORE_FILE missing or invalid: {ro_fp or '<unset>'}", code=3)
    rc = check_frozen_ro_live(st.get("worktree_dir", ""), ro_fp, capture=capture)
    if rc != 0:
        mutate_state(ledger_dir, _revoke)
        sys.exit(rc)
    if mark_verified and reviewed_tree:
        def _mark_ok(s):
            if s.get("ro_fp_before_file") == ro_fp and s.get("reviewed_tree") == reviewed_tree:
                s["ro_verified_tree"] = reviewed_tree
        mutate_state(ledger_dir, _mark_ok)
    return ro_fp
