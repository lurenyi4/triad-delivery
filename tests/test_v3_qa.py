"""Unit and E2E tests for v3 External QA peer delegation, 3-state E2E policy, and frozen RO lock."""

import json
import os
import sys
import tempfile

from test_helpers import CAN_SYMLINK, FALSE_CMD, REAL_SKILL, SCRIPTS, TRIAD, TRUE_CMD, assert_eq, assert_true, fill_slots, git_commit, make_dir_link, rm_dir_link, run
from test_v3_hardening import run_v3_hardening_tests


def _qa_verify(ledger, tree, status, summary, name="qa-staging", extra=()):
    return run([
        TRIAD, "verify", "--ledger", ledger, "--qa", "--record-only", "--tree", tree,
        "--name", name, "--status", status, "--summary", summary,
    ] + list(extra))


def _make_repo(repo_dir):
    os.makedirs(repo_dir)
    assert_eq(run(["git", "init", "-b", "main"], cwd=repo_dir).returncode, 0, f"git init {os.path.basename(repo_dir)}")
    run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir)
    run(["git", "config", "user.name", "Test User"], cwd=repo_dir)
    run(["git", "config", "commit.gpgsign", "false"], cwd=repo_dir)
    run(["git", "config", "core.hooksPath", "/dev/null"], cwd=repo_dir)
    with open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("def add(a, b):\n    return a + b\n")
    run(["git", "add", "."], cwd=repo_dir)
    assert_eq(git_commit(repo_dir, "-m", "init").returncode, 0, f"initial commit {os.path.basename(repo_dir)}")


def _test_qa_discovery_and_evidence_unit(triad_mod, tmp_root):
    fake_home = os.path.join(tmp_root, "fake-home")
    os.makedirs(fake_home)
    old_env = {k: os.environ.get(k) for k in ("HOME", "TRIAD_QA_SKILL")}
    try:
        os.environ["HOME"] = fake_home
        os.environ.pop("TRIAD_QA_SKILL", None)
        assert_eq(triad_mod._detect_qa_skill(), "none", "unset TRIAD_QA_SKILL returns 'none'")

        os.environ["TRIAD_QA_SKILL"] = "../escape"
        assert_eq(triad_mod._detect_qa_skill(), "none", "traversal TRIAD_QA_SKILL rejected as 'none'")

        os.environ["TRIAD_QA_SKILL"] = "ext-qa-peer"
        assert_eq(triad_mod._detect_qa_skill(), "missing", "missing configured TRIAD_QA_SKILL returns 'missing'")

        if CAN_SYMLINK:
            evil_secret = os.path.join(tmp_root, "not-a-skill.txt")
            open(evil_secret, "w", encoding="utf-8").write("secret\n")
            bad_dir = os.path.join(fake_home, ".claude", "skills", "ext-qa-peer")
            os.makedirs(bad_dir)
            os.symlink(evil_secret, os.path.join(bad_dir, "SKILL.md"))
            assert_eq(triad_mod._detect_qa_skill(), "missing", "symlinked SKILL.md pointing to non-SKILL.md file is rejected")
            os.unlink(os.path.join(bad_dir, "SKILL.md"))

        agents_qa = os.path.join(fake_home, ".agents", "skills", "ext-qa-peer")
        os.makedirs(agents_qa)
        open(os.path.join(agents_qa, "SKILL.md"), "w", encoding="utf-8").write("# ext-qa\n")
        assert_eq(triad_mod._detect_qa_skill(), os.path.realpath(agents_qa), "detects ~/.agents/skills/<TRIAD_QA_SKILL>")

        gemini_skills = os.path.join(fake_home, ".gemini", "config", "skills")
        os.makedirs(gemini_skills)
        gemini_qa_link = os.path.join(gemini_skills, "ext-qa-peer")
        make_dir_link(agents_qa, gemini_qa_link)
        try:
            assert_eq(triad_mod._detect_qa_skill(), os.path.realpath(agents_qa), "resolves linked ~/.gemini/config/skills/<TRIAD_QA_SKILL>")
        finally:
            rm_dir_link(gemini_qa_link)
        wt_a = os.path.join(tmp_root, "ws-wt-a")
        os.makedirs(wt_a)
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    from lib import triad_receipts as tr_mod
    with tempfile.TemporaryDirectory() as ev_tmp:
        ev_out = tr_mod.write_sanitized_evidence(ev_tmp, [{"name": "qa-staging", "kind": "qa", "status": "VERIFIED", "mode": "record-only", "summary": "req-1 pass=2"}], "/tmp/fake-ledger", {"worktree_dir": wt_a})
        assert_true("### `qa-staging` [QA] - `VERIFIED`" in open(ev_out, encoding="utf-8").read(), "verify-summary.md tags [QA] receipt")
        t1, t2 = "1" * 40, "2" * 40
        tr_mod.save_receipts(ev_tmp, [
            {"name": "unit", "kind": "check", "tree": t1, "pre_build_gen": 1, "status": "VERIFIED", "mode": "command", "exit_code": 0},
            {"name": "qa-a", "kind": "qa", "tree": t1, "pre_build_gen": 1, "status": "NOT_VERIFIED", "mode": "record-only"},
            {"name": "qa-a", "kind": "qa", "tree": t1, "pre_build_gen": 2, "status": "VERIFIED", "mode": "record-only"},
            {"name": "e2e", "kind": "e2e", "tree": t2, "pre_build_gen": 2, "status": "VERIFIED", "mode": "command", "exit_code": 0},
        ])
        tr_mod.invalidate_receipts_for_tree(ev_tmp, t1, pre_build_gen=1)
        kept = tr_mod.load_receipts(ev_tmp)
        assert_true(not any(r["name"] == "unit" for r in kept), "invalidate_receipts_for_tree drops non-qa receipt")
        assert_eq(sum(1 for r in kept if r.get("kind") == "qa"), 2, "invalidate_receipts_for_tree preserves all qa history")
        _, bad_t1, st_t1 = tr_mod.classify_receipts(ev_tmp, t1, stage="final", pre_build_gen=2, qa_required=True)
        assert_eq(st_t1, "INCONCLUSIVE", "cross-gen qa NOT_VERIFIED on same tree blocks later gen VERIFIED")
        assert_eq(len(bad_t1), 1, "cross-gen qa NOT_VERIFIED is reported in bad receipts")
        _, _, st_t2 = tr_mod.classify_receipts(ev_tmp, t2, stage="final", pre_build_gen=2, qa_required=False)
        assert_eq(st_t2, "PENDING", "qa receipt history enforces qa obligation even if state flag is False")


def _test_qa_delegation_and_ro_lock_e2e(tmp_root):
    fake_home = os.path.join(tmp_root, "e2e-qa-home")
    qa_dir = os.path.join(fake_home, ".agents", "skills", "ext-qa-peer")
    os.makedirs(qa_dir)
    open(os.path.join(qa_dir, "SKILL.md"), "w", encoding="utf-8").write("# ext-qa-peer\n")

    repo = os.path.join(tmp_root, "v3-qa-repo")
    _make_repo(repo)
    with open(os.path.join(repo, ".git", "info", "exclude"), "a", encoding="utf-8") as fh:
        fh.write("\n/.ext-qa-test/\n")

    ext_tsv = os.path.join(tmp_root, "v3-qa-ledger.tsv")
    bad_skill_env = {"HOME": fake_home, "TRIAD_LEDGER_FILE": ext_tsv, "TRIAD_QA_SKILL": "../escape"}
    assert_eq(run([TRIAD, "init", repo, "v3-bad-qa-skill", "--tier", "standard"], env=bad_skill_env).returncode, 2, "triad init rejects invalid traversal TRIAD_QA_SKILL")
    init_env = {"HOME": fake_home, "TRIAD_LEDGER_FILE": ext_tsv, "TRIAD_QA_SKILL": "ext-qa-peer"}
    init = json.loads(run([TRIAD, "init", repo, "v3-qa-flow", "--tier", "standard", "--json"], env=init_env).stdout)
    assert_eq(init["QA_SKILL"], os.path.realpath(qa_dir), "triad init detects installed QA_SKILL via TRIAD_QA_SKILL")
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef sub(a, b):\n    return a - b\n")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "v3 pre-build")
    dummy_tree = "a" * 40
    bad_arg_cases = (
        (["--qa", "--repro", "--tree", dummy_tree, "--name", "x", "--", *FALSE_CMD], "--qa rejects --repro"),
        (["--qa", "--e2e", "--record-only", "--tree", dummy_tree, "--name", "x", "--status", "VERIFIED", "--summary", "ok"], "--qa rejects --e2e"),
        (["--qa", "--tree", dummy_tree, "--name", "x", "--", *TRUE_CMD], "--qa requires --record-only"),
        (["--qa", "--record-only", "--tree", dummy_tree, "--name", "x", "--status", "VERIFIED", "--summary", "ok", "--", *TRUE_CMD], "--qa rejects trailing cmd"),
        (["--qa", "--record-only", "--tree", dummy_tree, "--name", "x", "--status", "VERIFIED"], "--qa requires --summary"),
        (["--qa", "--record-only", "--name", "x", "--status", "VERIFIED", "--summary", "ok"], "--qa requires --tree"),
        (["--qa", "--record-only", "--tree", "abc123", "--name", "x", "--status", "VERIFIED", "--summary", "ok"], "--qa rejects non-40-char --tree"),
        (["--name", "x", "--tree", dummy_tree, "--", *TRUE_CMD], "--tree rejected without --qa"),
    )
    assert_eq(len(bad_arg_cases), 8, "bad_arg_cases non-empty")
    for bad_args, desc in bad_arg_cases:
        assert_eq(run([TRIAD, "verify", "--ledger", ledger] + bad_args).returncode, 2, desc)

    r_pre_qa = run([TRIAD, "verify", "--ledger", ledger, "--qa", "--record-only", "--tree", dummy_tree, "--name", "early", "--status", "VERIFIED", "--summary", "too early"])
    assert_eq(r_pre_qa.returncode, 2, "pre-CR verify --qa is hard-blocked before prepare-cr")
    assert_true("frozen post-CR tree" in r_pre_qa.stderr, "pre-CR --qa stderr names frozen post-CR tree requirement")

    assert_eq(run([TRIAD, "post-build", "--ledger", ledger, "--allow-no-e2e", "--defer-e2e-to-qa"]).returncode, 2, "post-build rejects mutually exclusive --allow-no-e2e and --defer-e2e-to-qa")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--allow-no-e2e", "--defer-e2e-to-qa"]).returncode, 2, "prepare-cr rejects mutually exclusive --allow-no-e2e and --defer-e2e-to-qa")

    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit", "--", *TRUE_CMD]).returncode, 0, "Step 2 L1 unit check")
    pb_def = json.loads(run([TRIAD, "post-build", "--ledger", ledger, "--defer-e2e-to-qa", "--json"]).stdout)
    assert_eq(pb_def["E2E_POLICY"], "deferred_qa", "post-build --defer-e2e-to-qa sets E2E_POLICY=deferred_qa")
    assert_eq(pb_def["QA_REQUIRED"], True, "post-build --defer-e2e-to-qa locks QA_REQUIRED=True")
    pb_keep = json.loads(run([TRIAD, "post-build", "--ledger", ledger, "--json"]).stdout)
    assert_eq(pb_keep["E2E_POLICY"], "deferred_qa", "bare post-build rerun preserves persisted deferred_qa policy")

    cross_script = (
        f"import subprocess, sys; "
        f"subprocess.run([sys.executable, '-B', {TRIAD!r}, 'prepare-cr', '--ledger', {ledger!r}], check=True); "
        f"subprocess.run([sys.executable, '-B', {TRIAD!r}, 'verify-ro', '--ledger', {ledger!r}], check=True); "
        f"open('app.py', 'a', encoding='utf-8').write('\\n# cross-phase\\n')"
    )
    r_cross = run([TRIAD, "verify", "--ledger", ledger, "--name", "cross-phase", "--", sys.executable, "-c", cross_script])
    assert_eq(r_cross.returncode, 2, "pre-freeze verify that finishes after prepare-cr is rejected and discarded")
    assert_true("RO state changed during verification" in r_cross.stderr, "cross-phase verify stderr names RO state change")
    st_cross = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(st_cross["RO_VERIFIED_TREE"], "", "cross-phase verify revokes RO_VERIFIED_TREE")
    recs_cross = json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read())
    assert_true(not any(r.get("name") == "cross-phase" for r in recs_cross), "cross-phase verify receipt is discarded")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")

    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--defer-e2e-to-qa", "--json"]).stdout)
    r1_tree = p1["REVIEWED_TREE"]
    assert_eq(p1["E2E_POLICY"], "deferred_qa", "prepare-cr --defer-e2e-to-qa persists E2E_POLICY=deferred_qa")
    assert_eq(p1["QA_REQUIRED"], True, "prepare-cr reports QA_REQUIRED=True")
    assert_eq(p1["E2E_RECEIPTS"], 0, "deferred_qa pre-CR reports E2E_RECEIPTS=0")
    assert_eq(p1["QA_RECEIPTS"], 0, "deferred_qa pre-CR reports QA_RECEIPTS=0")

    r_unver_qa = run([TRIAD, "verify", "--ledger", ledger, "--qa", "--record-only", "--tree", r1_tree, "--name", "qa-early", "--status", "VERIFIED", "--summary", "before verify-ro"])
    assert_eq(r_unver_qa.returncode, 2, "verify --qa blocks before verify-ro locks RO_VERIFIED_TREE")
    assert_true("verify-ro" in r_unver_qa.stderr, "pre-verify-ro --qa stderr names verify-ro")

    if CAN_SYMLINK:
        sp = os.path.join(ledger, "state.json")
        ro_orig = p1["RO_FP_BEFORE_FILE"]
        ro_sym = os.path.join(ledger, "ro-fp-sym.before")
        os.symlink(ro_orig, ro_sym)
        st_raw = json.loads(open(sp, encoding="utf-8").read())
        st_raw["ro_fp_before_file"] = ro_sym
        open(sp, "w", encoding="utf-8").write(json.dumps(st_raw))
        assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 3, "verify-ro exits 3 when ro_fp_before_file is a symlink")
        st_raw["ro_fp_before_file"] = ro_orig
        open(sp, "w", encoding="utf-8").write(json.dumps(st_raw))
        os.unlink(ro_sym)

    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "Step 3 verify-ro locks reviewed tree")

    r_skip_commit = run([TRIAD, "commit", "--ledger", ledger, "-m", "should block without qa"])
    assert_eq(r_skip_commit.returncode, 2, "deferred_qa hard-blocks commit when Step 4 external QA receipt is skipped")
    assert_true("deferred external QA acceptance incomplete" in r_skip_commit.stderr, "deferred_qa commit stderr names missing external QA acceptance")
    r_skip_led = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"])
    assert_eq(r_skip_led.returncode, 2, "deferred_qa blocks VERIFIED ledger claim when QA receipt is absent")
    assert_true("derives PENDING" in r_skip_led.stderr, "deferred_qa ledger stderr proves PENDING derivation")

    r_ro_cmd = json.loads(run([TRIAD, "verify", "--ledger", ledger, "--name", "ro-smoke", "--json", "--", *TRUE_CMD]).stdout)
    assert_eq(r_ro_cmd["RO_INTEGRITY"], "OK", "frozen-tree read-only command verify passes with RO_INTEGRITY=OK")

    r_mut_cmd = run([TRIAD, "verify", "--ledger", ledger, "--name", "mut-smoke", "--", sys.executable, "-c", "open('app.py','a').write('\\n# dirty\\n')"])
    assert_eq(r_mut_cmd.returncode, 3, "frozen-tree command mutating worktree exits 3 (RO taint)")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "mutating frozen command revokes RO_VERIFIED_TREE")
    recs_after_mut = json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read())
    assert_true(not any(r.get("name") == "mut-smoke" for r in recs_after_mut), "mutating frozen command receipt is discarded")

    r_non_qa_taint = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--record-only", "--name", "spoof", "--status", "VERIFIED", "--summary", "tampered"])
    assert_eq(r_non_qa_taint.returncode, 3, "frozen-tree non-qa verify catches existing tamper with exit 3")

    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro restores RO_VERIFIED_TREE after reverting accidental mutation")

    run(["git", "-C", wt, "add", "app.py"])
    r_idx_taint = run([TRIAD, "verify", "--ledger", ledger, "--name", "idx-check", "--record-only", "--status", "VERIFIED", "--summary", "staged"])
    assert_eq(r_idx_taint.returncode, 3, "frozen-tree non-qa verify catches staged index drift with exit 3")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "staged index drift revokes RO_VERIFIED_TREE")
    run(["git", "-C", wt, "reset", "HEAD", "--", "app.py"])
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro restores RO_VERIFIED_TREE after unstaging index")

    wt_qa_run = os.path.join(wt, ".ext-qa-test", "requirements", "req-1")
    os.makedirs(wt_qa_run)
    open(os.path.join(wt_qa_run, "run.json"), "w", encoding="utf-8").write('{"runKey":"run-1"}\n')

    r_fail = _qa_verify(ledger, r1_tree, "NOT_VERIFIED", "req-1 run-1 failed=1 product bug", extra=("--json",))
    assert_eq(r_fail.returncode, 0, f"post-CR verify --qa records NOT_VERIFIED with excluded .ext-qa-test/ (stderr={r_fail.stderr.strip()})")
    fail_out = json.loads(r_fail.stdout)
    assert_eq(fail_out["VERIFY_KIND"], "qa", "verify --qa emits VERIFY_KIND=qa")
    assert_eq(fail_out["RO_INTEGRITY"], "OK", "verify --qa confirms RO_INTEGRITY=OK despite .ext-qa-test/")
    r_qa_c1 = run([TRIAD, "commit", "--ledger", ledger, "-m", "should block", "--skip-external-review", "--skip-reason", "offline qa test"])
    assert_true(r_qa_c1.returncode == 2 and "blocking verification receipt(s) not VERIFIED" in r_qa_c1.stderr, "QA NOT_VERIFIED hard-blocks commit")
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"]).returncode, 2, "QA NOT_VERIFIED blocks VERIFIED ledger claim")

    r_overwrite = _qa_verify(ledger, r1_tree, "VERIFIED", "same-tree green attempt cannot erase product bug")
    assert_eq(r_overwrite.returncode, 0, "append-only same-tree green QA receipt records without deleting failure")
    qa_hist = [r for r in json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read()) if r.get("kind") == "qa" and r.get("tree") == r1_tree]
    assert_eq(len(qa_hist), 2, "both NOT_VERIFIED and subsequent VERIFIED QA attempts are preserved on same tree")
    r_qa_c2 = run([TRIAD, "commit", "--ledger", ledger, "-m", "still blocked", "--skip-external-review", "--skip-reason", "offline qa test"])
    assert_true(r_qa_c2.returncode == 2 and "blocking verification receipt(s) not VERIFIED" in r_qa_c2.stderr, "same-tree green QA receipt never clears prior NOT_VERIFIED for commit")
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"]).returncode, 2, "same-tree green QA receipt never clears prior NOT_VERIFIED for ledger")

    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\n# silent patch during qa\n")
    r_tamper = _qa_verify(ledger, r1_tree, "VERIFIED", "req-1 run-1 silently patched")
    assert_eq(r_tamper.returncode, 3, "verify --qa exits 3 (RO taint) when source code was silently modified")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "tampered verify --qa revokes RO_VERIFIED_TREE")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "R2 snapshot-pre-fix after QA product bug")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n\ndef fixed():\n    return 1\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "R2 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit", "--", *TRUE_CMD]).returncode, 0, "R2 unit verify")
    p2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--defer-e2e-to-qa", "--json"]).stdout)
    r2_tree = p2["REVIEWED_TREE"]
    assert_eq(p2["E2E_POLICY"], "deferred_qa", "R2 prepare-cr sets E2E_POLICY=deferred_qa")
    assert_eq(p2["QA_REQUIRED"], True, "R2 prepare-cr keeps QA_REQUIRED=True")
    assert_eq(p2["E2E_RECEIPTS"], 0, "R2 prepare-cr keeps E2E_RECEIPTS=0")
    assert_eq(p2["QA_RECEIPTS"], 0, "R2 prepare-cr keeps QA_RECEIPTS=0 before Step 4 retest")
    fill_slots(p2["HANDOFF_FOCUSED"], "QA1: fixed product bug")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "R2 check-handoff passes")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "R2 verify-ro passes")

    r_stale_tree = _qa_verify(ledger, r1_tree, "VERIFIED", "late result for old candidate A")
    assert_eq(r_stale_tree.returncode, 2, "verify --qa rejects late candidate A tree on frozen candidate B")
    assert_true("does not match current frozen REVIEWED_TREE" in r_stale_tree.stderr, "mismatched --tree stderr explains candidate mismatch")

    r_qa_c3 = run([TRIAD, "commit", "--ledger", ledger, "-m", "block before retest", "--skip-external-review", "--skip-reason", "offline qa test"])
    assert_true(r_qa_c3.returncode == 2 and "deferred external QA acceptance incomplete" in r_qa_c3.stderr, "R2 deferred_qa still blocks commit before QA retest")
    r_inc = _qa_verify(ledger, r2_tree, "INCONCLUSIVE", "req-1 run-2 env timeout")
    assert_eq(r_inc.returncode, 0, "R2 INCONCLUSIVE QA receipt records cleanly")
    r_qa_c4 = run([TRIAD, "commit", "--ledger", ledger, "-m", "block on inconclusive", "--skip-external-review", "--skip-reason", "offline qa test"])
    assert_true(r_qa_c4.returncode == 2 and "blocking verification receipt(s) not VERIFIED" in r_qa_c4.stderr, "INCONCLUSIVE QA receipt blocks commit")

    open(os.path.join(wt_qa_run, "retest.json"), "w", encoding="utf-8").write('{"runKey":"run-3"}\n')
    r_ok = _qa_verify(ledger, r2_tree, "VERIFIED", "req-1 run-3 retest pass=2 fail=0", extra=("--json",))
    assert_eq(r_ok.returncode, 0, f"post-CR verify --qa VERIFIED passes (stderr={r_ok.stderr.strip()})")
    assert_eq(json.loads(r_ok.stdout)["RO_INTEGRITY"], "OK", "post-CR verify --qa VERIFIED confirms RO_INTEGRITY=OK")
    r2_qa_hist = [r for r in json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read()) if r.get("kind") == "qa" and r.get("tree") == r2_tree]
    assert_eq(len(r2_qa_hist), 2, "R2 retains INCONCLUSIVE attempt alongside subsequent VERIFIED recovery")

    assert_eq(run(["git", "-C", wt, "checkout", "-b", "decoy-branch"]).returncode, 0, "switch to decoy branch at same commit SHA")
    r_branch_drift = run([TRIAD, "commit", "--ledger", ledger, "-m", "must not commit to decoy branch"])
    assert_eq(r_branch_drift.returncode, 3, "commit exits 3 on branch-ref drift even when tree and HEAD SHA match")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "branch-drift commit revokes RO_VERIFIED_TREE")
    r_unver_led = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"])
    assert_eq(r_unver_led.returncode, 2, "uncommitted record-ledger rejects VERIFIED once RO_VERIFIED_TREE is revoked")
    assert_true("derives INCONCLUSIVE" in r_unver_led.stderr, "revoked RO record-ledger derives INCONCLUSIVE")
    r_inc_led = json.loads(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--json"]).stdout)
    assert_eq(r_inc_led["VERIFY_STATUS"], "INCONCLUSIVE", "uncommitted record-ledger auto-derives INCONCLUSIVE when RO revoked")
    assert_eq(run(["git", "-C", wt, "checkout", "--detach", "HEAD"]).returncode, 0, "restore detached HEAD matching frozen ro-fp")
    assert_eq(run(["git", "-C", wt, "branch", "-D", "decoy-branch"]).returncode, 0, "remove decoy branch")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "re-verify RO after restoring original ref")

    c_res = json.loads(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: qa verified", "--skip-external-review", "--skip-reason", "offline qa test", "--json"]).stdout)
    tree_ls = run(["git", "-C", wt, "ls-tree", "-r", "--name-only", c_res["COMMIT_SHA"]]).stdout
    assert_true(".ext-qa-test" not in tree_ls, "committed git tree never includes .ext-qa-test/")
    r_led = json.loads(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-artifact", "unit+qa", "--json"]).stdout)
    assert_eq(r_led["VERIFY_STATUS"], "VERIFIED", "record-ledger derives VERIFIED with unit+qa")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--bind-branch", "feat/v3-qa-ok"]).returncode, 0, "cleanup removes worktree cleanly with .ext-qa-test/ present")
    assert_true(not os.path.exists(wt) and not os.path.exists(ledger), "cleanup removed v3 worktree and ledger")


def _test_qa_retest_persists_across_local_e2e_repair(tmp_root):
    repo = os.path.join(tmp_root, "v3-qa-persist-repo")
    _make_repo(repo)
    ext_tsv = os.path.join(tmp_root, "v3-qa-persist-ledger.tsv")
    init = json.loads(run([TRIAD, "init", repo, "v3-qa-persist", "--tier", "standard", "--json"], env={"TRIAD_LEDGER_FILE": ext_tsv}).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef mul(a, b):\n    return a * b\n")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "persist R1 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "persist R1 local E2E")
    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(p1["QA_REQUIRED"], False, "local_e2e task starts with QA_REQUIRED=False")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "persist R1 verify-ro")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--qa", "--record-only", "--tree", p1["REVIEWED_TREE"], "--name", "ext-qa", "--status", "NOT_VERIFIED", "--summary", "product bug on edge"]).returncode, 0, "persist R1 QA NOT_VERIFIED")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["QA_REQUIRED"], True, "recording QA receipt locks task-level QA_REQUIRED=True")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "persist R2 snapshot-pre-fix")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef div(a, b):\n    return a / b\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "persist R2 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "persist R2 local E2E")
    p2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(p2["E2E_POLICY"], "local_e2e", "persist R2 keeps local_e2e pre-CR policy")
    assert_eq(p2["QA_REQUIRED"], True, "persist R2 retains task-level QA_REQUIRED=True across repair round")
    fill_slots(p2["HANDOFF_FOCUSED"], "QA1: fixed")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "persist R2 check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "persist R2 verify-ro")

    r_blk = run([TRIAD, "commit", "--ledger", ledger, "-m", "skip qa retest"])
    assert_eq(r_blk.returncode, 2, "R2 local_e2e cannot bypass task-level QA_REQUIRED on commit")
    assert_true("required external QA retest/acceptance incomplete" in r_blk.stderr, "commit stderr names required external QA retest")
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"]).returncode, 2, "record-ledger blocks VERIFIED while QA retest is open")

    p2_waive = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--allow-no-e2e", "--json"]).stdout)
    assert_eq(p2_waive["QA_REQUIRED"], True, "--allow-no-e2e never clears task-level QA_REQUIRED")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "persist R2 waive verify-ro")
    r_qa_c5 = run([TRIAD, "commit", "--ledger", ledger, "-m", "waive cannot bypass qa", "--skip-external-review", "--skip-reason", "offline qa test"])
    assert_true(r_qa_c5.returncode == 2 and "required external QA retest/acceptance incomplete" in r_qa_c5.stderr, "--allow-no-e2e cannot bypass task-level QA_REQUIRED")

    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--qa", "--record-only", "--tree", p2_waive["REVIEWED_TREE"], "--name", "ext-qa", "--status", "VERIFIED", "--summary", "retest passed"]).returncode, 0, "persist R2 QA retest VERIFIED")

    hooks_dir = os.path.join(tmp_root, "commit-hooks")
    os.makedirs(hooks_dir)
    cm_hook = os.path.join(hooks_dir, "commit-msg")
    open(cm_hook, "w", encoding="utf-8", newline="\n").write("#!/bin/sh\ngrep -q '^feat:' \"$1\" || { echo 'bad msg' >&2; exit 1; }\n")
    os.chmod(cm_hook, 0o755)
    assert_eq(run(["git", "-C", wt, "config", "core.hooksPath", hooks_dir]).returncode, 0, "enable test commit-msg hook")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "bad message", "--skip-external-review", "--skip-reason", "offline hook test"]).returncode, 1, "commit-msg hook rejection returns rc=1")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], p2_waive["REVIEWED_TREE"], "clean commit-msg rejection preserves RO_VERIFIED_TREE and restores index")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: retry passes", "--skip-external-review", "--skip-reason", "offline hook test"]).returncode, 0, "retrying commit after clean commit-msg rejection passes enforce_frozen_ro")

    os.unlink(cm_hook)
    pc_hook = os.path.join(hooks_dir, "pre-commit")
    open(pc_hook, "w", encoding="utf-8", newline="\n").write("#!/bin/sh\necho '# hook edit' >> app.py\ngit add app.py\n")
    os.chmod(pc_hook, 0o755)
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: hook rewrites", "--skip-external-review", "--skip-reason", "offline hook test"]).returncode, 4, "mutating pre-commit hook soft-resets and exits 4")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "exit 4 hook mutation revokes RO_VERIFIED_TREE")
    r_hook_led = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"])
    assert_eq(r_hook_led.returncode, 2, "uncommitted record-ledger rejects VERIFIED after exit 4 hook mutation")
    assert_true("derives INCONCLUSIVE" in r_hook_led.stderr, "exit 4 hook mutation derives INCONCLUSIVE in record-ledger")
    assert_eq(run(["git", "-C", wt, "config", "core.hooksPath", "/dev/null"]).returncode, 0, "disable test hooks")
    assert_eq(run(["git", "-C", wt, "reset", "HEAD", "--", "app.py"]).returncode, 0, "unstage hook edit")
    app_lines = open(os.path.join(wt, "app.py"), encoding="utf-8").read().splitlines()
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write("\n".join(ln for ln in app_lines if ln != "# hook edit") + "\n")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "restore clean RO state after hook rollback")

    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: closed qa retest", "--skip-external-review", "--skip-reason", "offline qa test"]).returncode, 0, "commit succeeds after R2 QA retest VERIFIED")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--skip-ledger", "--bind-branch", "feat/v3-qa-persist-ok"]).returncode, 0, "cleanup persist worktree")


def _test_stripped_exec_bits_end_to_end(tmp_root):
    import shutil
    skill_copy = os.path.join(tmp_root, "skill-no-exec")
    shutil.copytree(os.path.join(REAL_SKILL, "scripts"), os.path.join(skill_copy, "scripts"))
    for dp, _, fns in os.walk(os.path.join(skill_copy, "scripts")):
        for fn in fns:
            os.chmod(os.path.join(dp, fn), 0o644)
    triad_no_exec = os.path.join(skill_copy, "scripts", "triad")
    if os.name != "nt":
        assert_true(not os.access(triad_no_exec, os.X_OK), "copied triad script has +x stripped")
        assert_true(not os.access(os.path.join(skill_copy, "scripts", "init-worktree.sh"), os.X_OK), "copied init-worktree.sh has +x stripped")

    repo = os.path.join(tmp_root, "no-exec-repo")
    _make_repo(repo)

    cli = [sys.executable, "-B", triad_no_exec]
    init = json.loads(run(cli + ["init", repo, "no-exec-task", "--goal", "Verify stripped exec bits", "--json"]).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write("x = 2\n")
    assert_eq(run(cli + ["pre-build", "--ledger", ledger]).returncode, 0, "no-exec pre-build succeeds")
    assert_eq(run(cli + ["verify", "--ledger", ledger, "--e2e", "--name", "e2e", "--", *TRUE_CMD]).returncode, 0, "no-exec verify --e2e succeeds")
    assert_eq(run(cli + ["post-build", "--ledger", ledger]).returncode, 0, "no-exec post-build succeeds")
    assert_eq(run(cli + ["prepare-cr", "--ledger", ledger, "--scope", "full"]).returncode, 0, "no-exec prepare-cr succeeds")
    assert_eq(run(cli + ["check-handoff", "--ledger", ledger]).returncode, 0, "no-exec check-handoff succeeds")
    assert_eq(run(cli + ["verify-ro", "--ledger", ledger]).returncode, 0, "no-exec verify-ro succeeds")
    assert_eq(run(cli + ["commit", "--ledger", ledger, "-m", "feat: works without +x", "--skip-external-review", "--skip-reason", "offline no-exec test"]).returncode, 0, "no-exec commit succeeds")
    assert_eq(run(cli + ["cleanup", "--ledger", ledger, "--skip-ledger", "--bind-branch", "feat/no-exec-ok"]).returncode, 0, "no-exec cleanup succeeds")


def _test_v3_doc_subtraction():
    guard_txt = open(os.path.join(REAL_SKILL, "references", "guardrails.md"), encoding="utf-8").read()
    assert_true("TRIAD_QA_SKILL" in guard_txt and "--defer-e2e-to-qa" in guard_txt, "guardrails.md documents TRIAD_QA_SKILL and --defer-e2e-to-qa")
    assert_true("`launch`/`doctor`/`drive`/`evidence`/`cleanup`" not in guard_txt, "custom verification CLI manual removed from guardrails.md")


def run_v3_qa_tests(triad_mod, tmp_root):
    _test_qa_discovery_and_evidence_unit(triad_mod, tmp_root)
    _test_qa_delegation_and_ro_lock_e2e(tmp_root)
    _test_qa_retest_persists_across_local_e2e_repair(tmp_root)
    _test_stripped_exec_bits_end_to_end(tmp_root)
    run_v3_hardening_tests(tmp_root)
    _test_v3_doc_subtraction()
