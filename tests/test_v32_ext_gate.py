"""Tests for v3.2 L2 external review commit gate and 3 self-proving invariants."""

import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import time

from test_helpers import (
    FALSE_CMD, SKIP_HUMAN_E2E, TRIAD, TRUE_CMD,
    assert_eq, assert_true, fill_slots, git_commit, rm_dir_link, run,
)


def _make_repo(repo_dir):
    os.makedirs(repo_dir, exist_ok=True)
    assert_eq(run(["git", "init", "-b", "main"], cwd=repo_dir).returncode, 0, f"git init {os.path.basename(repo_dir)}")
    for k, v in (("user.email", "t@e.com"), ("user.name", "T"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
        run(["git", "config", k, v], cwd=repo_dir)
    open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8", newline="\n").write("X = 1\n")
    run(["git", "add", "."], cwd=repo_dir)
    assert_eq(git_commit(repo_dir, "-m", "init").returncode, 0, f"commit {os.path.basename(repo_dir)}")


def _test_ext_review_commit_gate(tmp_root):
    repo = os.path.join(tmp_root, "v32-ext-gate-repo")
    _make_repo(repo)
    init = json.loads(run([TRIAD, "init", repo, "v32-ext-gate", "--goal", "Verify L2 external review gate", "--json"]).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8", newline="\n").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("Y = 2\n")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "ext-gate R1 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "ext-gate R1 verify --e2e")
    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--json"]).stdout)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "ext-gate R1 verify-ro")

    r_unrev = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: unreviewed", *SKIP_HUMAN_E2E])
    assert_eq(r_unrev.returncode, 2, "triad commit blocks when no external review is recorded")
    assert_true("record-ext-review" in r_unrev.stderr and "--skip-external-review" in r_unrev.stderr, "commit block stderr instructs record-ext-review or --skip-external-review")
    r_ng_no_ad = run([TRIAD, "next-gpt-cycle", "--ledger", ledger])
    assert_eq(r_ng_no_ad.returncode, 2, "next-gpt-cycle blocks when no ADOPTED external review is recorded on REVIEWED_TREE")
    assert_true("ADOPTED" in r_ng_no_ad.stderr, "next-gpt-cycle block stderr explains ADOPTED requirement")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: missing reason", "--skip-external-review", *SKIP_HUMAN_E2E]).returncode, 2, "--skip-external-review requires non-empty --skip-reason")
    r_stray = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: stray reason", "--skip-reason", "just reason", *SKIP_HUMAN_E2E])
    assert_eq(r_stray.returncode, 2, "--skip-reason without --skip-external-review exits 2")
    assert_true("--skip-reason requires --skip-external-review" in r_stray.stderr, "--skip-reason stderr specifically names --skip-external-review requirement")
    r_nl_skip = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: nl skip", "--skip-external-review", "--skip-reason", "line1\nCOMMIT_SHA=fake", *SKIP_HUMAN_E2E])
    assert_true(r_nl_skip.returncode == 2 and "single-line" in r_nl_skip.stderr, "--skip-reason rejects embedded newlines to protect KV output")
    r_dry = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: dry skip", "--skip-external-review", "--skip-reason", "user approved waiver", *SKIP_HUMAN_E2E, "--json"])
    assert_eq(r_dry.returncode, 0, "dry-run commit succeeds with explicit --skip-external-review and --skip-reason")
    assert_eq(json.loads(r_dry.stdout)["EXT_REVIEW_GATE"]["skip_reason"], "user approved waiver", "commit emits recorded skip_reason in EXT_REVIEW_GATE")

    t1 = p1["REVIEWED_TREE"]
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 2, "record-ext-review requires --tree")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", "not-a-sha", "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 2, "record-ext-review rejects malformed --tree")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", "0" * 40, "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 2, "record-ext-review rejects mismatched --tree")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "APPROVED", "--disposition", "VETOED"]).returncode, 2, "record-ext-review rejects --disposition with APPROVED")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "CHANGES_REQUIRED"]).returncode, 2, "record-ext-review requires --disposition for CHANGES_REQUIRED")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "CHANGES_REQUIRED", "--disposition", "VETOED"]).returncode, 2, "record-ext-review requires --reason for CHANGES_REQUIRED")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "APPROVED", "--report", os.path.join(wt, "app.py")]).returncode, 2, "record-ext-review rejects --report inside worktree")

    ext_rep = os.path.join(tmp_root, "claude-r1.md")
    open(ext_rep, "w", encoding="utf-8").write("VERDICT: CHANGES_REQUIRED\n")
    r_bad_rep = run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "APPROVED", "--report", ext_rep])
    assert_true(r_bad_rep.returncode == 2 and "contradicts" in r_bad_rep.stderr, "record-ext-review rejects --report whose final VERDICT contradicts --verdict")
    rep_cases = (
        ("BOM single-line", b"\xef\xbb\xbfVERDICT: CHANGES_REQUIRED\n", "contradicts"),
        ("numbered bold", b"4. **VERDICT**: CHANGES_REQUIRED\n", "contradicts"),
        ("inline triple backtick", b"```foo``` note\nVERDICT: CHANGES_REQUIRED\n", "contradicts"),
        ("fenced spoof", b"VERDICT: CHANGES_REQUIRED\n```text\nVERDICT: APPROVED\n```\n", "contradicts"),
        ("missing verdict", b"looks good without token\n", "must contain"),
    )
    assert_eq(len(rep_cases), 5, "rep_cases non-empty")
    for rep_lbl, rep_bytes, expect_sub in rep_cases:
        p_rep = os.path.join(tmp_root, f"rep-{rep_lbl.replace(' ', '_')}.md")
        open(p_rep, "wb").write(rep_bytes)
        rr = run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "APPROVED", "--report", p_rep])
        assert_true(rr.returncode == 2 and expect_sub in rr.stderr, f"--report rejects {rep_lbl} ({expect_sub})")
    r_ad = json.loads(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "real P1 bug", "--report", ext_rep, "--json"]).stdout)
    assert_eq(r_ad["HAS_ADOPTED"], True, "record-ext-review records ADOPTED finding")
    assert_eq(r_ad["EXT_RE_REVIEW_REQUIRED"], True, "ADOPTED locks task-level EXT_RE_REVIEW_REQUIRED")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "codex", "--verdict", "APPROVED"]).returncode, 0, "record-ext-review records second reviewer APPROVED")
    st_mid = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_true("claude:CHANGES_REQUIRED/ADOPTED" in st_mid["EXT_REVIEWS"] and "codex:APPROVED" in st_mid["EXT_REVIEWS"], "triad status surfaces live EXT_REVIEWS summary")
    assert_eq(st_mid["EXT_RE_REVIEW_REQUIRED"], True, "triad status surfaces EXT_RE_REVIEW_REQUIRED=True")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 2, "snapshot-pre-fix refuses bypassing next-gpt-cycle while ADOPTED is active")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "post-build blocks while ADOPTED is unconsumed in current ext_round")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full"]).returncode, 2, "prepare-cr blocks while ADOPTED is unconsumed in current ext_round")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--goal", "bypass"]).returncode, 2, "prepare-cr --goal blocks while ADOPTED is unconsumed in current ext_round")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "2"]).returncode, 2, "pre-build --round 2 blocks while ADOPTED is unconsumed in current ext_round")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "bypass1"]).returncode, 2, "pre-build --round 1 --batch blocks while ADOPTED is unconsumed in current ext_round")
    r_blk = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: bypass adopted", *SKIP_HUMAN_E2E])
    assert_eq(r_blk.returncode, 2, "ADOPTED external finding hard-blocks commit even when another reviewer APPROVED")
    assert_true("next-gpt-cycle" in r_blk.stderr, "ADOPTED commit block directs to next-gpt-cycle")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: waive adopted", "--skip-external-review", "--skip-reason", "trying to waive", *SKIP_HUMAN_E2E]).returncode, 2, "--skip-external-review cannot bypass ADOPTED external finding")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 2, "cannot overwrite prior ADOPTED review with APPROVED on same REVIEWED_TREE")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "CHANGES_REQUIRED", "--disposition", "VETOED", "--reason", "changed mind"]).returncode, 2, "cannot overwrite prior ADOPTED review with VETOED on same REVIEWED_TREE")

    app_py = os.path.join(wt, "app.py")
    t1_bytes = open(app_py, "rb").read()
    open(app_py, "ab").write(b"EARLY = 1\n")
    r_v_blk = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD])
    assert_eq(r_v_blk.returncode, 2, "verify blocks while ADOPTED is active instead of revoking RO_VERIFIED_TREE")
    assert_true("next-gpt-cycle" in r_v_blk.stderr, "blocked verify directs to next-gpt-cycle")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], p1["REVIEWED_TREE"], "blocked verify preserves RO_VERIFIED_TREE")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 3, "verify-ro detects early edit and revokes RO_VERIFIED_TREE")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "verify-ro cleared RO_VERIFIED_TREE after early edit")
    os.unlink(p1["HANDOFF_ONTO"])
    assert_eq(run([TRIAD, "next-gpt-cycle", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "next-gpt-cycle --from-reviewed recovers from revoked RO and swept /tmp handoff without deadlock")
    open(app_py, "wb").write(t1_bytes)
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "zero-diff g2 pre-build on T1")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "zero-diff g2 verify on T1")
    p_noop = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--json"]).stdout)
    assert_eq(p_noop["REVIEWED_TREE"], p1["REVIEWED_TREE"], "zero-diff g2 yields unchanged T1")
    r_ng_stale = run([TRIAD, "next-gpt-cycle", "--ledger", ledger, "--from-reviewed"])
    assert_true(r_ng_stale.returncode == 2 and "RO integrity has not been verified" in r_ng_stale.stderr, "historic ADOPTED on T1 from g1 cannot bypass verify-ro for next-gpt-cycle --from-reviewed in g2")
    fill_slots(p_noop["HANDOFF_FOCUSED"], "noop")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "zero-diff g2 check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "zero-diff g2 verify-ro")
    r_hist_hint = run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "claude", "--verdict", "APPROVED"])
    assert_true(r_hist_hint.returncode == 2 and "snapshot-pre-fix" in r_hist_hint.stderr, "historic ADOPTED overwrite guidance directs to snapshot-pre-fix instead of next-gpt-cycle")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "codex", "--verdict", "APPROVED"]).returncode, 0, "record fresh codex APPROVED on zero-diff T1")
    r_z = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: zero-diff T1", *SKIP_HUMAN_E2E])
    assert_eq(r_z.returncode, 2, "zero-diff next-gpt-cycle cannot commit permanently tainted T1 even with fresh codex APPROVED")
    assert_true("ADOPTED" in r_z.stderr and "permanently blocked" in r_z.stderr and "snapshot-pre-fix" in r_z.stderr, "zero-diff T1 commit block names permanent ADOPTED taint and directs to snapshot-pre-fix")
    r_ng_g2 = run([TRIAD, "next-gpt-cycle", "--ledger", ledger])
    assert_true(r_ng_g2.returncode == 2 and "current ext_round" in r_ng_g2.stderr, "zero-diff T1 in g2 cannot consume another ext_round without current-cycle ADOPTED")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 0, "snapshot-pre-fix fixes zero-diff T1 inside g2 without burning ext_round=3")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("Z = 3\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "ext-gate g2 r2 pre-build on new T2")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "ext-gate g2 r2 verify --e2e")
    p2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--json"]).stdout)
    t2 = p2["REVIEWED_TREE"]
    fill_slots(p2["HANDOFF_FOCUSED"], "G1: verified fixed")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "ext-gate g2 r2 check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "ext-gate g2 r2 verify-ro")

    r_stale_t1 = run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t1, "--reviewer", "codex", "--verdict", "APPROVED"])
    assert_true(r_stale_t1.returncode == 2 and "does not match current frozen REVIEWED_TREE" in r_stale_t1.stderr, "late T1 APPROVED cannot clear frozen unreviewed T2")
    r_forgot = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: forgot re-review", *SKIP_HUMAN_E2E])
    assert_eq(r_forgot.returncode, 2, "after next-gpt-cycle fix, commit blocks until external review is re-run on T2")
    r_skip_after_ad = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: try skip on T2", "--skip-external-review", "--skip-reason", "trying to skip re-review", *SKIP_HUMAN_E2E])
    assert_eq(r_skip_after_ad.returncode, 2, "sticky EXT_RE_REVIEW_REQUIRED forbids --skip-external-review on T2 after prior ADOPTED")

    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t2, "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 0, "record g2 claude APPROVED on T2")
    open(os.path.join(wt, "drift_probe.tmp"), "w", encoding="utf-8").write("drift\n")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "post-build detects drift and clears ro_fp_before_file")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["EXT_REVIEWS"], "none", "cleared ro_fp fails closed and hides invalidated APPROVED in status")
    os.unlink(os.path.join(wt, "drift_probe.tmp"))
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "snapshot-pre-fix --from-reviewed succeeds in clean g2 round after drift probe")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "re-anchor pre-build after drift probe")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "re-verify core-e2e after drift probe")
    p2_reanchor = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--json"]).stdout)
    fill_slots(p2_reanchor["HANDOFF_FOCUSED"], "G1: verified fixed")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "reanchor check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "reanchor verify-ro")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t2, "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 0, "record g2 claude APPROVED after reanchor")
    p2_regoal = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--goal", "Updated goal requires fresh ext review", "--json"]).stdout)
    fill_slots(p2_regoal["HANDOFF_FOCUSED"], "G1: verified fixed")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "regoal check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "regoal verify-ro")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: stale approved after regoal", *SKIP_HUMAN_E2E]).returncode, 2, "prepare-cr --goal invalidates prior APPROVED via ro_fp binding")

    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t2, "--reviewer", "codex", "--verdict", "CHANGES_REQUIRED", "--disposition", "VETOED", "--reason", "low-ROI nit"]).returncode, 0, "record fresh codex VETOED with reason")
    r_miss_cl = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: only codex cleared", *SKIP_HUMAN_E2E])
    assert_true(r_miss_cl.returncode == 2 and "claude" in r_miss_cl.stderr and "prior ADOPTED reviewer" in r_miss_cl.stderr, "commit blocks when another reviewer cleared T2 but prior ADOPTED reviewer (claude) has not cleared T2")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t2, "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 0, "record fresh claude APPROVED after regoal")
    r_stray2 = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: stray reason after approved", "--skip-reason", "unexpected", *SKIP_HUMAN_E2E])
    assert_true(r_stray2.returncode == 2 and "--skip-reason requires --skip-external-review" in r_stray2.stderr, "stray --skip-reason still blocked even after APPROVED reviews")
    r_ok_kv = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: dry kv", *SKIP_HUMAN_E2E])
    assert_true(r_ok_kv.returncode == 0 and "EXT_REVIEW_GATE=cleared:claude,codex" in r_ok_kv.stdout, "non-JSON dry-run emits flat scalar EXT_REVIEW_GATE")

    scripts_dir = os.path.dirname(TRIAD)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import argparse
    from lib import triad_cleanup as _tc_mod
    from lib import triad_state as _ts
    st_path = os.path.join(ledger, "state.json")
    orig_st_bytes = open(st_path, "rb").read()
    orig_enforce = _tc_mod.enforce_frozen_ro
    injected = [False]
    def _inject_midflight(ldir, st_arg, *a, **kw):
        res = orig_enforce(ldir, st_arg, *a, **kw)
        if not injected[0]:
            injected[0] = True
            with _ts.ledger_lock(ldir):
                st_obj = _ts.read_state_unlocked(ldir)
                st_obj.setdefault("ext_reviews", []).append({"reviewer": "gpt", "tree": t2, "ro_fp": p2_regoal["RO_FP_BEFORE_FILE"], "ext_round": st_obj["ext_round"], "verdict": "CHANGES_REQUIRED", "disposition": "ADOPTED", "reason": "mid-flight adopted", "report": "", "recorded_at": "2026-01-01T00:00:00+00:00"})
                _ts.write_state_unlocked(ldir, st_obj)
        return res
    _tc_mod.enforce_frozen_ro = _inject_midflight
    err_buf = io.StringIO()
    try:
        with contextlib.redirect_stderr(err_buf):
            try:
                _tc_mod.cmd_commit(argparse.Namespace(ledger=ledger, message="feat: midflight race", skip_external_review=False, skip_reason="", skip_human_e2e="offline race test", dry_run=False, json=True))
                raise AssertionError("FAIL: cmd_commit should have blocked on mid-flight ADOPTED under ledger_lock")
            except SystemExit as exc:
                assert_eq(exc.code, 2, "mid-flight ADOPTED injected after load_state is caught by locked re-check in cmd_commit")
    finally:
        _tc_mod.enforce_frozen_ro = orig_enforce
        with _ts.ledger_lock(ledger):
            open(st_path, "wb").write(orig_st_bytes)
    assert_true(injected[0] and "ADOPTED" in err_buf.getvalue(), "mid-flight TOCTOU injector executed and locked re-check reported ADOPTED")
    assert_eq(run(["git", "-C", wt, "rev-parse", "HEAD"]).stdout.strip(), init["WORKTREE_BASE_SHA"], "blocked mid-flight race commit did not advance HEAD")

    c_hooks = os.path.join(tmp_root, "v32-commit-lock-hooks")
    os.makedirs(c_hooks, exist_ok=True)
    c_started, c_release = os.path.join(tmp_root, "v32-c-started"), os.path.join(tmp_root, "v32-c-release")
    pc_bar = os.path.join(c_hooks, "pre-commit")
    open(pc_bar, "w", encoding="utf-8", newline="\n").write(
        f"#!/bin/sh\necho 1 > {shlex.quote(c_started)}\ni=0\nwhile [ ! -f {shlex.quote(c_release)} ] && [ $i -lt 300 ]; do sleep 0.05; i=$((i+1)); done\n"
    )
    os.chmod(pc_bar, 0o755)
    assert_eq(run(["git", "-C", wt, "config", "core.hooksPath", c_hooks]).returncode, 0, "install pre-commit barrier hook for active-commit lock test")
    p_cm = p_late = None
    try:
        p_cm = subprocess.Popen([sys.executable, "-B", TRIAD, "commit", "--ledger", ledger, "-m", "feat: ext gate passed", *SKIP_HUMAN_E2E, "--json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(300):
            if os.path.exists(c_started):
                break
            time.sleep(0.05)
        assert_true(os.path.exists(c_started), "active commit reached pre-commit hook while holding ledger_lock")
        p_late = subprocess.Popen([sys.executable, "-B", TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t2, "--reviewer", "gpt", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "late race"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(1.5)
        assert_true(p_late.poll() is None, "concurrent record-ext-review blocks on ledger_lock while commit-reviewed-tree.sh is active")
        open(c_release, "w", encoding="utf-8").write("1")
        out_cm, err_cm = p_cm.communicate(timeout=30)
        _, err_late = p_late.communicate(timeout=30)
        assert_eq(p_cm.returncode, 0, f"commit succeeds cleanly after barrier release (stderr={err_cm})")
        assert_eq(json.loads(out_cm)["EXT_REVIEW_GATE"]["cleared"], ["claude", "codex"], "commit receipt records cleared external reviewers")
        assert_true(p_late.returncode == 2 and "already committed" in err_late, f"concurrent record-ext-review rejected as already committed once commit releases lock (rc={p_late.returncode}, err={err_late})")
    finally:
        if not os.path.exists(c_release):
            open(c_release, "w", encoding="utf-8").write("1")
        for proc in (p_cm, p_late):
            if proc is not None and proc.poll() is None:
                try:
                    proc.communicate(timeout=15)
                except Exception:
                    proc.kill()
        run(["git", "-C", wt, "config", "core.hooksPath", "/dev/null"])
    r_dup_c = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: dup commit"])
    assert_true(r_dup_c.returncode == 2 and "already committed" in r_dup_c.stderr, "duplicate commit refuses already-committed ledger with exit 2")
    r_pb_post = run([TRIAD, "post-build", "--ledger", ledger])
    assert_true(r_pb_post.returncode == 2 and "already committed" in r_pb_post.stderr, "post-build refuses mutating an already-committed ledger")
    r_snap_post = run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"])
    assert_true(r_snap_post.returncode == 2 and "already committed" in r_snap_post.stderr, "snapshot-pre-fix refuses mutating an already-committed ledger")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--skip-ledger", "--bind-branch", "feat/v32-ext-ok"]).returncode, 0, "cleanup ext-gate worktree")


def _test_verify_retry_and_bom_and_hook_rollback(tmp_root):
    repo = os.path.join(tmp_root, "v32-invariants-repo")
    _make_repo(repo)
    init = json.loads(run([TRIAD, "init", repo, "v32-invariants", "--goal", "Verify retry receipt, BOM, and hook rollback", "--json"]).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8", newline="\n").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("INV = 1\n")

    if os.name != "nt":
        open(allowed, "wb").write(b"\xef\xbb\xbfapp.py\n")
        r_bom = run([TRIAD, "pre-build", "--ledger", ledger])
        assert_eq(r_bom.returncode, 2, "POSIX pre-build rejects UTF-8 BOM allowlist fail-closed")
        assert_true("UTF-8 BOM" in r_bom.stderr, "POSIX BOM rejection explains UTF-8 BOM error")
        assert_true("INV = 1" in open(os.path.join(wt, "app.py"), encoding="utf-8").read(), "POSIX BOM fail-closed preserves modified app.py without reverting")
    bom_cases = (
        ("stray line-2 UTF-8 BOM", b"app.py\n\xef\xbb\xbfother.py\n", "stray UTF-8 BOM"),
        ("UTF-16 LE BOM", b"\xff\xfeapp.py\n", "UTF-16/UTF-32 BOM"),
        ("UTF-32 BE BOM", b"\x00\x00\xfe\xffapp.py\n", "UTF-16/UTF-32 BOM"),
    )
    assert_eq(len(bom_cases), 3, "bom_cases non-empty")
    for bad_label, bad_bytes, expect_tok in bom_cases:
        open(allowed, "wb").write(bad_bytes)
        r_bad = run([TRIAD, "pre-build", "--ledger", ledger])
        assert_eq(r_bad.returncode, 2, f"pre-build rejects {bad_label} fail-closed")
        assert_true(expect_tok in r_bad.stderr, f"pre-build {bad_label} stderr names {expect_tok}")
    open(allowed, "w", encoding="utf-8", newline="\n").write("app.py\n")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "invariants pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-keep", "--", *TRUE_CMD]).returncode, 0, "record separate unit-keep receipt")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "record initial VERIFIED core-e2e")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 0, "post-build passes with initial unit-keep + core-e2e")

    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-keep", "--", "nonexistent_triad_retry_cmd_xyz"]).returncode, 2, "retrying auxiliary unit-keep with bad launch exits 2")
    rcpts = json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read())
    uk = [r for r in rcpts if r.get("name") == "unit-keep"][-1]
    assert_eq((uk["status"], uk["exit_code"], uk["command"], uk["output_tail"]), ("INCONCLUSIVE", -1, "", ""), "downgraded retry receipt cleanly clears stale command and output_tail")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "failed retry of auxiliary unit-keep downgraded it to INCONCLUSIVE and blocked post-build despite green core-e2e")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-keep", "--", *TRUE_CMD]).returncode, 0, "re-verify unit-keep green")

    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-fail", "--", *FALSE_CMD]).returncode, 1, "record failing unit-fail NOT_VERIFIED receipt")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "unit-fail NOT_VERIFIED blocks post-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-fail", "--", "nonexistent_triad_retry_cmd_xyz"]).returncode, 2, "retrying failing unit-fail with bad launch exits 2")
    rcpts2 = json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read())
    uf = [r for r in rcpts2 if r.get("name") == "unit-fail"][-1]
    assert_eq((uf["status"], uf["exit_code"]), ("NOT_VERIFIED", 1), "bad-launch retry leaves prior NOT_VERIFIED receipt exit_code untouched")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "bad-launch retry never erases prior NOT_VERIFIED receipt")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-fail", "--", *TRUE_CMD]).returncode, 0, "resolve unit-fail cleanly")

    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", "nonexistent_triad_retry_cmd_xyz"]).returncode, 2, "retrying core-e2e with bad launch exits 2")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "failed same-name e2e retry downgraded prior VERIFIED core-e2e so post-build blocks")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "re-verify core-e2e cleanly")

    a_started, b_done = os.path.join(tmp_root, "v32-a-started"), os.path.join(tmp_root, "v32-b-done")
    wait_py = f"import os, time; open({a_started!r}, 'w').write('1'); [time.sleep(0.05) for _ in range(400) if not os.path.exists({b_done!r})]"
    p_old = subprocess.Popen([sys.executable, "-B", TRIAD, "verify", "--ledger", ledger, "--name", "unit-race", "--", sys.executable, "-c", wait_py], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(300):
        if os.path.exists(a_started):
            break
        time.sleep(0.05)
    assert_true(os.path.exists(a_started), "older overlapping verify attempt started before newer retry")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-race", "--", *FALSE_CMD]).returncode, 1, "newer overlapping retry fails with NOT_VERIFIED")
    open(b_done, "w", encoding="utf-8").write("1")
    _, err_old = p_old.communicate(timeout=30)
    assert_true(p_old.returncode == 2 and "superseded verification attempt" in err_old, f"late older VERIFIED completion rejected by attempt_id (rc={p_old.returncode}, err={err_old})")
    rcpts3 = json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read())
    ur = [r for r in rcpts3 if r.get("name") == "unit-race"][-1]
    assert_eq(ur["status"], "NOT_VERIFIED", "superseded older completion preserved newer NOT_VERIFIED receipt")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "preserved NOT_VERIFIED from newer retry still blocks post-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-race", "--", *TRUE_CMD]).returncode, 0, "resolve unit-race cleanly")

    a2_started, b2_done = os.path.join(tmp_root, "v32-a2-started"), os.path.join(tmp_root, "v32-b2-done")
    wait_py2 = f"import os, time; open({a2_started!r}, 'w').write('1'); [time.sleep(0.05) for _ in range(400) if not os.path.exists({b2_done!r})]"
    p_old2 = subprocess.Popen([sys.executable, "-B", TRIAD, "verify", "--ledger", ledger, "--name", "unit-race", "--", sys.executable, "-c", wait_py2], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(300):
        if os.path.exists(a2_started):
            break
        time.sleep(0.05)
    assert_true(os.path.exists(a2_started), "older overlapping verify attempt started before bad-launch retry")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-race", "--", "nonexistent_triad_retry_cmd_xyz"]).returncode, 2, "newer overlapping bad-launch retry exits 2 and downgrades prior VERIFIED")
    open(b2_done, "w", encoding="utf-8").write("1")
    _, err_old2 = p_old2.communicate(timeout=30)
    assert_true(p_old2.returncode == 2 and "superseded verification attempt" in err_old2, f"late older completion rejected after newer bad-launch retry (rc={p_old2.returncode}, err={err_old2})")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "downgraded INCONCLUSIVE from newer bad-launch retry still blocks post-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-race", "--", *TRUE_CMD]).returncode, 0, "re-verify unit-race cleanly after bad-launch overlap")

    p_inv = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--json"]).stdout)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "invariants verify-ro")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", p_inv["REVIEWED_TREE"], "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 0, "invariants record-ext-review")

    hooks_dir = os.path.join(tmp_root, "v32-snap-fail-hooks")
    os.makedirs(hooks_dir, exist_ok=True)
    pc_hook = os.path.join(hooks_dir, "pre-commit")
    if os.name == "nt":
        ext_tgt = os.path.join(tmp_root, "v32-hook-junc-tgt")
        os.makedirs(ext_tgt, exist_ok=True)
        hook_entry = os.path.join(wt, "hook_junc")
        open(pc_hook, "w", encoding="utf-8", newline="\n").write(
            f"#!/bin/sh\nset -e\nHK={shlex.quote(os.path.normpath(hook_entry))}\nTG={shlex.quote(os.path.normpath(ext_tgt))}\nMSYS_NO_PATHCONV=1 cmd.exe /c mklink /J \"$HK\" \"$TG\" >/dev/null\n"
        )
    else:
        hook_entry = os.path.join(wt, "hook_unborn_repo")
        open(pc_hook, "w", encoding="utf-8", newline="\n").write(
            f"#!/bin/sh\nset -e\nunset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE\ngit init -q {shlex.quote(hook_entry)}\n"
        )
    os.chmod(pc_hook, 0o755)
    assert_eq(run(["git", "-C", wt, "config", "core.hooksPath", hooks_dir]).returncode, 0, "install snapshot-failing pre-commit hook")
    try:
        r_hc = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: hook breaks post-commit snapshot", *SKIP_HUMAN_E2E])
        assert_true(os.path.lexists(hook_entry), "pre-commit hook created snapshot-blocking entry in worktree")
        assert_eq(r_hc.returncode, 4, "post-commit snapshot failure triggers guarded soft-reset and exits 4")
        assert_eq(run(["git", "-C", wt, "rev-parse", "HEAD"]).stdout.strip(), init["WORKTREE_BASE_SHA"], "post-commit snapshot failure soft-reset HEAD back to WORKTREE_BASE_SHA")
        assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "exit 4 rollback revoked RO_VERIFIED_TREE")
    finally:
        run(["git", "-C", wt, "config", "core.hooksPath", "/dev/null"])
        if os.name == "nt":
            if os.path.lexists(hook_entry):
                rm_dir_link(hook_entry)
        elif os.path.exists(hook_entry):
            shutil.rmtree(hook_entry, ignore_errors=True)
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--force"]).returncode, 0, "cleanup invariants worktree")


def _test_sha256_tree_binding(tmp_root):
    repo = os.path.join(tmp_root, "v32-sha256-repo")
    os.makedirs(repo, exist_ok=True)
    r_init = run(["git", "init", "--object-format=sha256", "-b", "main"], cwd=repo)
    if r_init.returncode != 0:
        return
    for k, v in (("user.email", "t@e.com"), ("user.name", "T"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
        run(["git", "config", k, v], cwd=repo)
    open(os.path.join(repo, "app.py"), "w", encoding="utf-8", newline="\n").write("S = 1\n")
    run(["git", "add", "."], cwd=repo)
    assert_eq(git_commit(repo, "-m", "init").returncode, 0, "commit sha256 repo")
    init = json.loads(run([TRIAD, "init", repo, "v32-sha256", "--goal", "Verify 64-char SHA-256 tree binding", "--json"]).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8", newline="\n").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("S2 = 2\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "sha256 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "sha256 verify --e2e")
    p = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--json"]).stdout)
    t64 = p["REVIEWED_TREE"]
    assert_eq(len(t64), 64, "sha256 repo produces 64-char REVIEWED_TREE")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "sha256 verify-ro")
    assert_eq(run([TRIAD, "verify", "--qa", "--record-only", "--ledger", ledger, "--tree", t64, "--name", "ext-qa", "--status", "VERIFIED", "--summary", "sha256 qa ok"]).returncode, 0, "verify --qa accepts 64-char SHA-256 --tree")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t64, "--reviewer", "claude", "--verdict", "APPROVED"]).returncode, 0, "record-ext-review accepts 64-char SHA-256 --tree")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: sha256 commit", *SKIP_HUMAN_E2E]).returncode, 0, "commit succeeds on SHA-256 repo with 64-char --tree receipts")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--skip-ledger", "--bind-branch", "feat/v32-sha256"]).returncode, 0, "cleanup sha256 worktree")


def _test_drift_invalidation_and_path_shadow_guards(tmp_root):
    scripts_dir = os.path.dirname(TRIAD)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from lib import triad_compat as _tc, triad_receipts as _tr, triad_state as _ts, triad_verify as _tv

    ld = os.path.join(tmp_root, "v32-drift-guard-ledger")
    os.makedirs(ld, exist_ok=True)
    tree_sha = "a" * 40
    base_state = {
        "version": 1, "tree_pre_build": tree_sha, "pre_build_gen": 2,
        "reviewed_tree": tree_sha, "ro_fp_before_file": "/tmp/ro-fp-cur",
        "verified_fp_file": "/tmp/vfp-cur", "input_onto_dir": "/tmp/onto-cur",
        "ext_round": 1, "ext_reviews": [], "commit_sha": "",
    }
    base_rcpt = [{"name": "core-e2e", "kind": "e2e", "tree": tree_sha, "pre_build_gen": 2, "status": "VERIFIED"}]

    def _seed(overrides):
        st = dict(base_state, **overrides)
        open(os.path.join(ld, "state.json"), "w", encoding="utf-8").write(json.dumps(st))
        _tr.save_receipts(ld, list(base_rcpt))

    _seed({"commit_sha": "b" * 40})
    _tv._invalidate_post_build_drift(ld, tree_sha, 2, ro_fp_before="/tmp/ro-fp-cur", vfp_before="/tmp/vfp-cur")
    st_c = _ts.load_state(ld)
    assert_eq((st_c["pre_build_gen"], st_c["input_onto_dir"], len(_tr.load_receipts(ld))), (2, "/tmp/onto-cur", 1), "drift invalidation preserves committed ledger state and receipts")

    _seed({"ext_reviews": [{"reviewer": "codex", "tree": tree_sha, "ext_round": 1, "verdict": "CHANGES_REQUIRED", "disposition": "ADOPTED"}]})
    _tv._invalidate_post_build_drift(ld, tree_sha, 2, ro_fp_before="/tmp/ro-fp-cur", vfp_before="/tmp/vfp-cur")
    st_a = _ts.load_state(ld)
    assert_eq((st_a["pre_build_gen"], st_a["input_onto_dir"], len(_tr.load_receipts(ld))), (2, "/tmp/onto-cur", 1), "drift invalidation preserves active ADOPTED state without deadlocking next-gpt-cycle")

    _seed({"ro_fp_before_file": "", "verified_fp_file": "", "worktree_dir": ld, "worktree_base_sha": tree_sha, "allowed_files_file": os.path.join(ld, "allow"), "round": 1, "batch": ""})
    orig_rc = _tv.run_capture
    def _race_commit(*_a, **_kw):
        _ts.mutate_state(ld, lambda s: s.__setitem__("commit_sha", "c" * 40))
        return subprocess.CompletedProcess([], 2, "", "")
    _tv.run_capture = _race_commit
    try:
        try:
            _tv.execute_post_build(ld, _ts.load_state(ld))
            raise AssertionError("FAIL: raced execute_post_build should exit 2")
        except SystemExit as exc:
            assert_eq(exc.code, 2, "raced execute_post_build exits 2 on failed post-build")
    finally:
        _tv.run_capture = orig_rc
    st_r = _ts.load_state(ld)
    assert_eq((st_r["commit_sha"], st_r["pre_build_gen"], st_r["input_onto_dir"], len(_tr.load_receipts(ld))), ("c" * 40, 2, "/tmp/onto-cur", 1), "raced execute_post_build leaves concurrent commit state and receipts intact")

    _seed({})
    _tv._invalidate_post_build_drift(ld, tree_sha, 2, ro_fp_before="/tmp/ro-fp-stale", vfp_before="/tmp/vfp-cur")
    _tv._invalidate_post_build_drift(ld, tree_sha, 2, ro_fp_before="/tmp/ro-fp-cur", vfp_before="/tmp/vfp-stale")
    st_s = _ts.load_state(ld)
    assert_eq((st_s["pre_build_gen"], st_s["ro_fp_before_file"], len(_tr.load_receipts(ld))), (2, "/tmp/ro-fp-cur", 1), "drift invalidation ignores stale ro_fp/vfp identities")

    _tv._invalidate_post_build_drift(ld, tree_sha, 2, ro_fp_before="/tmp/ro-fp-cur", vfp_before="/tmp/vfp-cur")
    st_d = _ts.load_state(ld)
    assert_eq((st_d["pre_build_gen"], st_d["ro_fp_before_file"], st_d["input_onto_dir"], st_d["reviewed_tree"]), (3, "", "", tree_sha), "matching live drift invalidates ephemeral keys while preserving reviewed_tree")
    assert_eq(_tr.load_receipts(ld), [], "matching live drift clears stale pre-build receipts")

    sh_root = os.path.join(tmp_root, "v32-path-shadow")
    wt_d, bin_d = os.path.join(sh_root, "wt"), os.path.join(sh_root, "bin")
    os.makedirs(wt_d, exist_ok=True)
    os.makedirs(bin_d, exist_ok=True)
    wt_tool, bin_tool = os.path.join(wt_d, "tool.CMD"), os.path.join(bin_d, "tool.CMD")
    wt_only = os.path.join(wt_d, "only_local.CMD")
    for fp in (wt_tool, bin_tool, wt_only):
        open(fp, "w", encoding="utf-8", newline="\r\n").write("@exit /b 0\n")
    path_val = bin_d if os.name == "nt" else os.path.relpath(bin_d, wt_d)
    old_win = _tc.IS_WIN
    _tc.IS_WIN = True
    try:
        hit_path = _tc.resolve_executable("tool", env={"PATH": path_val}, cwd=wt_d)
        hit_rel = _tc.resolve_executable("./tool", env={"PATH": path_val}, cwd=wt_d)
        hit_local = _tc.resolve_executable("only_local", env={"PATH": path_val}, cwd=wt_d)
        assert_true(os.path.samefile(hit_path, bin_tool) and os.path.basename(hit_path) == "tool.CMD", "resolve_executable prioritizes PATH over worktree shadow .CMD")
        assert_true(os.path.samefile(hit_rel, wt_tool) and os.path.basename(hit_rel) == "tool.CMD", "resolve_executable allows explicit ./tool to invoke worktree .CMD")
        assert_true(os.path.samefile(hit_local, wt_only) and os.path.basename(hit_local) == "only_local.CMD", "resolve_executable falls back to worktree cwd when bare command is absent from PATH")
    finally:
        _tc.IS_WIN = old_win


def run_v32_ext_gate_tests(tmp_root):
    _test_ext_review_commit_gate(tmp_root)
    _test_verify_retry_and_bom_and_hook_rollback(tmp_root)
    _test_sha256_tree_binding(tmp_root)
    _test_drift_invalidation_and_path_shadow_guards(tmp_root)
