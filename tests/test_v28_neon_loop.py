"""Behavioral E2E tests for v2.8 Neon self-review loop, check-handoff, next-gpt-cycle, plan RO, and cleanup -uall."""

import json
import os
import tempfile

from test_helpers import FALSE_CMD, TRIAD, TRUE_CMD, assert_eq, assert_true, fill_slots, git_commit, run


def _make_git_repo(repo_dir):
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


def _test_cleanup_uall(tmp_root):
    repo = os.path.join(tmp_root, "v28-cleanup-uall")
    _make_git_repo(repo)
    run(["git", "config", "status.showUntrackedFiles", "no"], cwd=repo)
    init = json.loads(run([TRIAD, "init", repo, "uall-guard", "--json"]).stdout)
    wt, ledger = init["WORKTREE_DIR"], init["LEDGER_DIR"]
    untracked = os.path.join(wt, "untracked_secret.txt")
    with open(untracked, "w", encoding="utf-8") as fh:
        fh.write("keep me\n")
    r_blk = run([TRIAD, "cleanup", "--ledger", ledger])
    assert_eq(r_blk.returncode, 2, "cleanup blocks untracked file even when status.showUntrackedFiles=no")
    assert_true(os.path.isfile(untracked), "blocked cleanup preserves untracked file on disk")
    os.unlink(untracked)
    run(["git", "-C", wt, "update-index", "--assume-unchanged", "app.py"])
    with open(os.path.join(wt, "app.py"), "a", encoding="utf-8") as fh:
        fh.write("\nHIDDEN_EDIT = 1\n")
    r_hid = run([TRIAD, "cleanup", "--ledger", ledger])
    assert_eq(r_hid.returncode, 2, "cleanup blocks modified file hidden by assume-unchanged index flag")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--force"]).returncode, 0, "cleanup --force removes dirty worktree")


def _test_ontology_handoff_and_ledger(tmp_root):
    import handoffs as hf_mod

    fake_wt = os.path.join(tmp_root, "fake-wt-onto")
    os.makedirs(fake_wt, exist_ok=True)
    onto_md = hf_mod.render_ontology_handoff(fake_wt)
    assert_true(
        "(ONTOLOGY_AUDIT)" in onto_md and f"repo={fake_wt}" in onto_md
        and "Ultimate Goal" in onto_md and "Goal-Alignment & Proxy-Gap Ontology" in onto_md
        and "Fresh blank-context read-only auditor" in onto_md
        and "Orchestrate an audit of my codebase. Enumerate all the places we have code to work around an underlying ontological issue." in onto_md
        and "NEVER adds meta-tests for test scripts" in onto_md
        and "Simplified Chinese" in onto_md and "<!-- FILL:" not in onto_md and "master_base_sha" not in onto_md,
        "render_ontology_handoff emits fresh blank-context Goal-First + Orchestrate template with E2E boundary guard in Simplified Chinese",
    )
    assert_true(not hasattr(hf_mod, "render_ontology_resume_prompt"), "render_ontology_resume_prompt removed (zero ontology context inheritance)")
    onto_goal_md = hf_mod.render_ontology_handoff(fake_wt, goal_ref="refs/concept.png")
    assert_true("refs/concept.png" in onto_goal_md, "render_ontology_handoff includes optional goal_ref")
    ext_md = hf_mod.render_external_goal_handoff(fake_wt, "refs/concept.png")
    assert_true(
        "(EXTERNAL_GOAL_AUDIT)" in ext_md and "Ultimate Goal" in ext_md and "refs/concept.png" in ext_md and fake_wt in ext_md
        and "VERDICT: APPROVED" in ext_md and "VERDICT: CHANGES_REQUIRED" in ext_md
        and "VERIFIED_FIXED" not in ext_md and "fix-delta.patch" not in ext_md,
        "render_external_goal_handoff emits minimalist zero-anchor English goal prompt with unified verdict tokens",
    )
    full_md = hf_mod.render_full_handoff("INITIAL_FULL", fake_wt)
    foc_md = hf_mod.render_focused_handoff(fake_wt, ["app.py"], "/tmp/fix-delta.patch")
    assert_true(
        "NEVER write tests for test scripts" in full_md and "complement unit tests" in full_md
        and "NEVER request meta-tests for test scripts" in foc_md,
        "full and focused handoffs encode E2E/unit complementarity and zero meta-test boundary",
    )

    with tempfile.TemporaryDirectory() as td:
        p_onto = os.path.join(td, "handoff.md")
        p_ext = os.path.join(td, "ext.md")
        open(p_onto, "w", encoding="utf-8").write(onto_md)
        open(p_ext, "w", encoding="utf-8").write(ext_md)
        assert_eq(hf_mod.scan_handoff(p_onto, "ontology", worktree_dir=fake_wt), [], "clean ontology handoff passes scan_handoff")
        assert_eq(hf_mod.scan_handoff(p_ext, "external_goal", worktree_dir=fake_wt), [], "clean external_goal handoff passes scan_handoff")
        for kind, path, poison, tok in (
            ("ontology", p_onto, "\nSee full.patch\n", "full.patch"),
            ("ontology", p_onto, "\nSee fix-delta.patch\n", "fix-delta.patch"),
            ("ontology", p_onto, "\n上轮STILL_PRESENT，复核\n", "VERIFIED_FIXED/STILL_PRESENT"),
            ("ontology", p_onto, "\nRef: decision-history.md\n", "decision-history.md"),
            ("external_goal", p_ext, "\nPrior: VERIFIED_FIXED\n", "VERIFIED_FIXED/STILL_PRESENT"),
        ):
            orig = open(path, encoding="utf-8").read()
            open(path, "w", encoding="utf-8").write(orig + poison)
            errs = hf_mod.scan_handoff(path, kind, worktree_dir=fake_wt)
            assert_true(any(tok in e for e in errs), f"scan_handoff({kind}) blocks {tok}")
            open(path, "w", encoding="utf-8").write(orig)

    lf = os.path.join(tmp_root, "v28-onto-ledger.tsv")
    r_rec = run([
        TRIAD, "record-ledger", "--ledger-file", lf,
        "--task", "onto-1", "--repo", "demo", "--tier", "high-rigor",
        "--cr-rounds", "2", "--cr-seats", "6", "--breaker", "r5_local", "--verify-status", "VERIFIED",
        "--caught", "gpt_r1_onto=1,neon_onto=2,gpt_r1_full=1",
        "--rejected", "gpt_r2_onto=3,neon_onto=1",
        "--defects", "ontology-gap", "--refs-opened", "principles",
    ])
    assert_eq(r_rec.returncode, 0, "record-ledger accepts gpt/neon onto stage keys and r5_local breaker")
    st = json.loads(run([TRIAD, "stats", "--ledger-file", lf, "--json"]).stdout)
    assert_eq(st["seat_catch_counts_v2"], {"gpt": 2, "neon": 2}, "stats rolls up gpt/neon onto catches into base models")
    assert_eq(st["stage_catch_counts_v2"]["gpt_r1_onto"], 1, "stats tracks gpt_r1_onto catches")
    assert_eq(st["stage_rejected_counts_v2"]["gpt_r2_onto"], 3, "stats tracks gpt_r2_onto rejections")


def _test_neon_loop_and_gpt_cycle_e2e(tmp_root):
    repo = os.path.join(tmp_root, "v28-neon-loop")
    _make_git_repo(repo)
    init = json.loads(run([TRIAD, "init", repo, "t2-neon-loop", "--tier", "high-rigor", "--json"]).stdout)
    assert_eq(init["ONTOLOGY_ENABLED"], True, "Track 2 init defaults ONTOLOGY_ENABLED=True")
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef sub(a, b):\n    return a - b\n")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "Cycle 1 R1 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "ok1", "--", *TRUE_CMD]).returncode, 0, "Cycle 1 R1 verify --e2e")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--no-ontology"]).returncode, 2, "prepare-cr rejects removed --no-ontology flag")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["ONTOLOGY_ENABLED"], True, "status always reports ONTOLOGY_ENABLED=True")

    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--json"]).stdout)
    assert_eq(p1["EXT_ROUND"], 1, "Cycle 1 R1 EXT_ROUND == 1")
    assert_eq(p1["ONTOLOGY_ENABLED"], True, "subsequent prepare-cr re-enables ontology")
    assert_eq(p1["REVIEW_MODE"], "R1_2WAY_FULL_ONTO", "Cycle 1 R1 reports REVIEW_MODE=R1_2WAY_FULL_ONTO")
    assert_true(os.path.isfile(p1["HANDOFF_ONTO"]) and "RESUME_ONTO" not in p1 and "ONTOLOGY_CONTINUOUS" not in p1, "prepare-cr emits fresh HANDOFF_ONTO without RESUME_ONTO inheritance")
    assert_true(os.path.isfile(p1["HANDOFF_EXTERNAL_GOAL"]), "prepare-cr always emits HANDOFF_EXTERNAL_GOAL")

    p1_repeat = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--json"]).stdout)
    assert_true(os.path.isfile(p1_repeat["HANDOFF_ONTO"]) and "RESUME_ONTO" not in p1_repeat, "repeated R1 prepare-cr emits fresh HANDOFF_ONTO")

    planted_full = os.path.join(p1_repeat["INPUT_FULL_DIR"], "full.patch")
    open(planted_full, "w", encoding="utf-8").write("diff\n")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 2, "check-handoff blocks planted full.patch in INPUT_FULL_DIR")
    os.unlink(planted_full)

    planted_onto = os.path.join(p1_repeat["INPUT_ONTO_DIR"], "fix-delta.patch")
    open(planted_onto, "w", encoding="utf-8").write("diff\n")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 2, "check-handoff blocks planted fix-delta.patch in INPUT_ONTO_DIR")
    os.unlink(planted_onto)

    drift_f = os.path.join(wt, "pre_drift.txt")
    open(drift_f, "w", encoding="utf-8").write("drift\n")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 3, "check-handoff exits 3 on pre-launch worktree drift")
    os.unlink(drift_f)

    chk1 = json.loads(run([TRIAD, "check-handoff", "--ledger", ledger, "--json"]).stdout)
    assert_eq(chk1["HANDOFF_CHECK"], "OK", "Cycle 1 R1 clean check-handoff succeeds")
    assert_true("RESUME_ONTO" not in chk1 and "ONTOLOGY_CONTINUOUS" not in chk1, "Cycle 1 R1 check-handoff omits legacy continuity fields")

    r_ng_ro = run([TRIAD, "next-gpt-cycle", "--ledger", ledger])
    assert_true(r_ng_ro.returncode == 2 and "RO integrity has not been verified" in r_ng_ro.stderr, "next-gpt-cycle blocks before verify-ro passes")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "Cycle 1 R1 verify-ro passes")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 0, "Cycle 1 R2 snapshot-pre-fix")
    r_skip_r2 = run([TRIAD, "prepare-cr", "--ledger", ledger])
    assert_eq(r_skip_r2.returncode, 2, "prepare-cr immediately after snapshot-pre-fix blocks until R2 pre-build runs")
    assert_true("TREE_PRE_BUILD" in r_skip_r2.stderr, "post-snapshot premature prepare-cr names unset TREE_PRE_BUILD")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef mul(a, b):\n    return a * b\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "Cycle 1 R2 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "ok2", "--", *TRUE_CMD]).returncode, 0, "Cycle 1 R2 verify --e2e")
    p2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(p2["SCOPE"], "dual", "Cycle 1 R2 prepare-cr defaults to dual")
    assert_eq(p2["REVIEW_MODE"], "R2_3WAY_FOCUSED_FULL_ONTO", "Cycle 1 R2 reports REVIEW_MODE=R2_3WAY_FOCUSED_FULL_ONTO")
    assert_true("[E2E]" in open(p2["EVIDENCE_FOCUSED"], encoding="utf-8").read(), "focused verify-summary.md tags [E2E] receipt")
    assert_true(os.path.isfile(p2["HANDOFF_ONTO"]) and "RESUME_ONTO" not in p2, "Cycle 1 R2 prepare-cr emits fresh blank-context HANDOFF_ONTO")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 2, "Cycle 1 R2 check-handoff blocks unfilled FILL slots")
    fill_slots(p2["HANDOFF_FOCUSED"], "N1: app.py:1 fixed")
    chk2 = json.loads(run([TRIAD, "check-handoff", "--ledger", ledger, "--json"]).stdout)
    assert_eq(chk2["HANDOFF_CHECK"], "OK", "Cycle 1 R2 check-handoff passes with fresh HANDOFF_ONTO")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "Cycle 1 R2 verify-ro passes")
    c1_tree = p2["REVIEWED_TREE"]
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", c1_tree, "--reviewer", "gpt", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "c1 fix"]).returncode, 0, "Cycle 1 record ADOPTED before next-gpt-cycle")

    g2 = json.loads(run([TRIAD, "next-gpt-cycle", "--ledger", ledger, "--json"]).stdout)
    assert_eq(g2["EXT_ROUND"], 2, "next-gpt-cycle advances EXT_ROUND to 2")
    assert_eq(g2["ROUND"], 1, "next-gpt-cycle resets internal ROUND to 1")
    assert_eq(g2["BATCH"], "", "next-gpt-cycle keeps Controlled Reset BATCH orthogonal (empty)")
    assert_eq(g2["CYCLE_TAG"], "g2", "next-gpt-cycle derives CYCLE_TAG=g2")
    assert_eq(g2["GPT_BASE_TREE"], c1_tree, "next-gpt-cycle locks GPT_BASE_TREE to Cycle 1 REVIEWED_TREE")
    assert_eq(g2["PRE_FIX_TREE"], c1_tree, "next-gpt-cycle locks PRE_FIX_TREE to Cycle 1 REVIEWED_TREE")

    r_premature_cr = run([TRIAD, "prepare-cr", "--ledger", ledger])
    assert_eq(r_premature_cr.returncode, 2, "prepare-cr after next-gpt-cycle blocks until new pre-build runs")
    assert_true("TREE_PRE_BUILD" in r_premature_cr.stderr, "premature prepare-cr names unset TREE_PRE_BUILD")

    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef div(a, b):\n    return a / b\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1"]).returncode, 0, "Cycle 2 R1 explicit pre-build --round 1 succeeds")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef mod(a, b):\n    return a % b\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "Cycle 2 R1 repeated pre-build succeeds")
    st_g2 = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(st_g2["PRE_FIX_TREE"], c1_tree, "Cycle 2 R1 explicit --round 1 & repeated pre-build preserve PRE_FIX_TREE")
    assert_eq(st_g2["GPT_BASE_TREE"], c1_tree, "Cycle 2 R1 explicit --round 1 & repeated pre-build preserve GPT_BASE_TREE")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "g2r1", "--", *TRUE_CMD]).returncode, 0, "Cycle 2 R1 verify --e2e")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full"]).returncode, 2, "Cycle 2 R1 rejects --scope full because GPT PRE_FIX_TREE is active")
    p_g2r1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(p_g2r1["SCOPE"], "dual", "Cycle 2 R1 defaults to dual focused+full")
    assert_true(os.path.isfile(p_g2r1["HANDOFF_ONTO"]) and "RESUME_ONTO" not in p_g2r1, "Cycle 2 R1 emits fresh blank-context HANDOFF_ONTO")
    assert_true(p_g2r1["RO_FP_BEFORE_FILE"].endswith("ro-fp-g2-r1.before"), "Cycle 2 R1 uses g2 cycle prefix for ro-fp")
    st_g2_raw = json.loads(open(os.path.join(ledger, "state.json"), encoding="utf-8").read())
    assert_true(":g2:1" in st_g2_raw["prepared_rounds"], "Cycle 2 R1 records collision-free ':g2:1' round key")
    delta_txt = open(os.path.join(p_g2r1["INPUT_FOCUSED_DIR"], "fix-delta.patch"), encoding="utf-8").read()
    assert_true("def div" in delta_txt and "def mod" in delta_txt, "Cycle 2 R1 fix-delta.patch captures all changes since GPT_BASE_TREE")
    fill_slots(p_g2r1["HANDOFF_FOCUSED"], "G1: app.py div/mod added")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "Cycle 2 R1 check-handoff passes")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "Cycle 2 R1 verify-ro passes")

    drift_post_ro = os.path.join(wt, "post_ro_drift.txt")
    open(drift_post_ro, "w", encoding="utf-8").write("drift\n")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 3, "check-handoff exits 3 on drift after verify-ro")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "failed check-handoff revokes RO_VERIFIED_TREE")
    os.unlink(drift_post_ro)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro restores RO_VERIFIED_TREE after removing drift")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--round", "1"]).returncode, 2, "snapshot-pre-fix rejects backward --round <= last_prepared_round")
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 0, "Cycle 2 R2 snapshot-pre-fix")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1"]).returncode, 2, "Cycle 2 R2 blocks pre-build --round 1 without fresh reset --batch")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef pow2(a):\n    return a * a\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "Cycle 2 R2 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "g2r2", "--", *TRUE_CMD]).returncode, 0, "Cycle 2 R2 verify --e2e")
    p_g2r2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    fill_slots(p_g2r2["HANDOFF_FOCUSED"], "N2: pow2 fix")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "Cycle 2 R2 check-handoff passes")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "Cycle 2 R2 verify-ro passes")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["GPT_BASE_TREE"], c1_tree, "internal R2 keeps GPT_BASE_TREE pinned to Cycle 1 tree")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", p_g2r2["REVIEWED_TREE"], "--reviewer", "gpt", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "c2 fix"]).returncode, 0, "Cycle 2 record ADOPTED before next-gpt-cycle")

    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\nEARLY_EDIT = 1\n")
    assert_eq(run([TRIAD, "next-gpt-cycle", "--ledger", ledger]).returncode, 2, "next-gpt-cycle without --from-reviewed rejects already-mutated worktree")
    g3 = json.loads(run([TRIAD, "next-gpt-cycle", "--ledger", ledger, "--from-reviewed", "--json"]).stdout)
    assert_eq(g3["EXT_ROUND"], 3, "next-gpt-cycle --from-reviewed advances EXT_ROUND to 3")
    assert_eq(g3["BATCH"], "", "Cycle 3 keeps BATCH empty")
    assert_eq(g3["CYCLE_TAG"], "g3", "Cycle 3 derives CYCLE_TAG=g3 without chaining g2-g3")
    assert_eq(g3["GPT_BASE_TREE"], p_g2r2["REVIEWED_TREE"], "Cycle 3 GPT_BASE_TREE anchored to Cycle 2 converged REVIEWED_TREE")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "Cycle 3 R1 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "g3r1", "--", *TRUE_CMD]).returncode, 0, "Cycle 3 R1 verify --e2e")
    p_g3 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    fill_slots(p_g3["HANDOFF_FOCUSED"], "G2: early edit")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "Cycle 3 R1 check-handoff passes")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "Cycle 3 R1 verify-ro passes")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", p_g3["REVIEWED_TREE"], "--reviewer", "gpt", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "c3 fix"]).returncode, 0, "Cycle 3 record ADOPTED before breaker test")

    r_g4_blk = run([TRIAD, "next-gpt-cycle", "--ledger", ledger])
    assert_eq(r_g4_blk.returncode, 2, "next-gpt-cycle enforces external cycle breaker at ext_round > 3")
    assert_true("breaker" in r_g4_blk.stderr, "external cycle breaker stderr names breaker")
    g4 = json.loads(run([TRIAD, "next-gpt-cycle", "--ledger", ledger, "--allow-after-breaker", "--json"]).stdout)
    assert_eq(g4["EXT_ROUND"], 4, "next-gpt-cycle --allow-after-breaker advances to EXT_ROUND=4")
    assert_eq(g4["CYCLE_TAG"], "g4", "next-gpt-cycle --allow-after-breaker derives CYCLE_TAG=g4")

    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\nC4 = 4\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "tag-g2"]).returncode, 0, "Controlled Reset pre-build with tag-g2 succeeds")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["GPT_BASE_TREE"], "", "Controlled Reset clears stale GPT_BASE_TREE")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "rst", "--", *TRUE_CMD]).returncode, 0, "Controlled Reset verify --e2e")
    p_rst = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(p_rst["SCOPE"], "full", "Controlled Reset clears PRE_FIX_TREE and defaults prepare-cr to full")
    assert_true(os.path.isfile(p_rst["HANDOFF_ONTO"]) and "RESUME_ONTO" not in p_rst, "Controlled Reset emits fresh HANDOFF_ONTO")
    assert_true(p_rst["RO_FP_BEFORE_FILE"].endswith("ro-fp-tag-g2-g4-r1.before"), "Controlled Reset preserves user batch tag ending in g2 orthogonally from ext_round")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "tag-g2"]).returncode, 2, "reusing already-prepared reset batch is blocked")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "Controlled Reset verify-ro passes")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", p_rst["REVIEWED_TREE"], "--reviewer", "gpt", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "c4 fix"]).returncode, 0, "Cycle 4 record ADOPTED before g5")
    g5 = json.loads(run([TRIAD, "next-gpt-cycle", "--ledger", ledger, "--allow-after-breaker", "--json"]).stdout)
    assert_eq(g5["BATCH"], "tag-g2", "next-gpt-cycle never truncates user batch ending in g2")
    assert_eq(g5["CYCLE_TAG"], "tag-g2-g5", "next-gpt-cycle derives CYCLE_TAG=tag-g2-g5")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "tag-g2"]).returncode, 2, "Cycle 5 R1 (last_prepared_round=0) blocks reused --batch tag-g2")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", ""]).returncode, 2, "Cycle 5 R1 blocks empty --batch ''")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--batch", "tag"]).returncode, 2, "Cycle 5 R1 blocks changing --batch without --round 1")
    st_g5_guard = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(st_g5_guard["GPT_BASE_TREE"], g5["GPT_BASE_TREE"], "blocked batch attempts preserve GPT_BASE_TREE")

    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\nC5 = 5\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "g2"]).returncode, 0, "Controlled Reset --batch g2 does not collide with ':g2:1'")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "rst-g2", "--", *TRUE_CMD]).returncode, 0, "g2 batch verify --e2e")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger]).returncode, 0, "g2 batch prepare-cr")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "tag"]).returncode, 0, "Controlled Reset --batch tag is not falsely blocked by tag-g2")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "rst-tag", "--", *TRUE_CMD]).returncode, 0, "tag batch verify --e2e")
    p_tag = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "tag batch verify-ro")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", p_tag["REVIEWED_TREE"], "--reviewer", "gpt", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "c5 fix"]).returncode, 0, "Cycle 5 record ADOPTED before g6")

    g6 = json.loads(run([TRIAD, "next-gpt-cycle", "--ledger", ledger, "--allow-after-breaker", "--json"]).stdout)
    assert_eq(g6["EXT_ROUND"], 6, "next-gpt-cycle advances to EXT_ROUND=6")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--batch", "p-g6"]).returncode, 2, "Cycle 6 R1 blocks pre-build --batch p-g6 omitting --round 1")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["GPT_BASE_TREE"], g6["GPT_BASE_TREE"], "blocked pending-batch pre-build preserves GPT_BASE_TREE")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "p-g6"]).returncode, 0, "Cycle 6 R1 pre-build --round 1 --batch p-g6 triggers Controlled Reset")
    st_g6_rst = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(st_g6_rst["GPT_BASE_TREE"], "", "inherited Controlled Reset in Cycle 6 R1 clears GPT_BASE_TREE")
    assert_eq(st_g6_rst["PRE_FIX_TREE"], "", "inherited Controlled Reset in Cycle 6 R1 clears PRE_FIX_TREE")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "g6-rst", "--", *TRUE_CMD]).returncode, 0, "Cycle 6 inherited reset verify --e2e")
    p_g6_rst = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(p_g6_rst["SCOPE"], "full", "Cycle 6 inherited reset defaults prepare-cr to full")
    assert_true(os.path.isfile(p_g6_rst["HANDOFF_ONTO"]) and "RESUME_ONTO" not in p_g6_rst, "Cycle 6 inherited reset emits fresh HANDOFF_ONTO")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "4", "--local-closing"]).returncode, 2, "--local-closing rejected before 3 prepared rounds")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 0, "R2 snapshot-pre-fix")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\nR2_STEP = 2\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "R2 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "r2-ok", "--", *TRUE_CMD]).returncode, 0, "R2 verify --e2e")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger]).returncode, 0, "R2 prepare-cr")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 0, "R3 snapshot-pre-fix")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\nR3_STEP = 3\n")
    r_eq_down = run([TRIAD, "pre-build", "--ledger", ledger, "--round", "2"])
    assert_eq(r_eq_down.returncode, 2, "pre-build --round 2 after R2->R3 snapshot-pre-fix blocks downgrading back to last_prepared_round=2")
    assert_true("last_prepared_round" in r_eq_down.stderr, "equal-round downgrade stderr names last_prepared_round")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "R3 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "r3-ok", "--", *TRUE_CMD]).returncode, 0, "R3 verify --e2e")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger]).returncode, 0, "R3 prepare-cr")

    r_down = run([TRIAD, "pre-build", "--ledger", ledger, "--round", "2"])
    assert_eq(r_down.returncode, 2, "pre-build --round 2 after R3 prepare-cr blocks round downgrade on unchanged tree")
    assert_true("last_prepared_round" in r_down.stderr, "round downgrade stderr names last_prepared_round")
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 2, "R3 global circuit-breaker blocks bare snapshot-pre-fix")

    for r_loc in (4, 5):
        s_loc = json.loads(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--local-closing", "--json"]).stdout)
        assert_eq(s_loc["ROUND"], r_loc, f"snapshot-pre-fix --local-closing advances to R{r_loc}")
        assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["LOCAL_CLOSING_ROUND"], r_loc, f"LOCAL_CLOSING_ROUND locked to {r_loc}")
        open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write(f"\nR{r_loc}_LOC = {r_loc}\n")
        assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, f"R{r_loc} plain pre-build honors LOCAL_CLOSING_ROUND={r_loc}")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", f"r{r_loc}-ok", "--", *TRUE_CMD]).returncode, 0, f"R{r_loc} verify --e2e")
        assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger]).returncode, 0, f"R{r_loc} prepare-cr")
        assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["LOCAL_CLOSING_ROUND"], 0, f"R{r_loc} prepare-cr consumes LOCAL_CLOSING_ROUND")
        if r_loc == 4:
            assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 2, "bare snapshot-pre-fix after R4 requires fresh --local-closing for R5")

    r_r6_loc = run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--local-closing"])
    assert_eq(r_r6_loc.returncode, 2, "R5 local circuit-breaker hard-blocks round 6 even with --local-closing")
    assert_true("R5 local circuit-breaker" in r_r6_loc.stderr, "R5 local breaker stderr names R5 local circuit-breaker")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "6", "--local-closing"]).returncode, 2, "pre-build --round 6 --local-closing blocked by R5 local breaker")
    r_jump = run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--round", "11", "--allow-after-breaker"])
    assert_eq(r_jump.returncode, 2, "--allow-after-breaker at R5 cannot skip R10 checkpoint by jumping to R11")
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--allow-after-breaker"]).returncode, 0, "snapshot-pre-fix --allow-after-breaker overrides R5 local breaker and unlocks R6-R10")
    st_r6 = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(st_r6["LOCAL_CLOSING_LIMIT"], 10, "approving R5 checkpoint unlocks LOCAL_CLOSING_LIMIT=10 (next checkpoint at R10)")
    assert_eq(st_r6["LOCAL_CLOSING_ROUND"], 6, "snapshot-pre-fix --allow-after-breaker locks LOCAL_CLOSING_ROUND=6")
    for r_loc2 in (6, 7, 10):
        if r_loc2 > 6:
            extra_r = ["--round", str(r_loc2)] if r_loc2 == 10 else []
            assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, *extra_r]).returncode, 2, f"bare snapshot-pre-fix before R{r_loc2} still requires --local-closing")
            s_loc2 = json.loads(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--local-closing", *extra_r, "--json"]).stdout)
            assert_eq(s_loc2["ROUND"], r_loc2, f"R{r_loc2} auto-continues via --local-closing within unlocked R6-R10 window")
        open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write(f"\nR{r_loc2}_WIN = {r_loc2}\n")
        assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, f"R{r_loc2} plain pre-build honors unlocked local-closing window")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", f"r{r_loc2}-ok", "--", *TRUE_CMD]).returncode, 0, f"R{r_loc2} verify --e2e")
        assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger]).returncode, 0, f"R{r_loc2} prepare-cr")
    r_r11_loc = run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--local-closing"])
    assert_eq(r_r11_loc.returncode, 2, "R10 local circuit-breaker pauses at 10-round checkpoint (blocks round 11)")
    assert_true("R10 local circuit-breaker" in r_r11_loc.stderr, "R10 local breaker stderr names R10 local circuit-breaker")
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--round", "16", "--allow-after-breaker"]).returncode, 2, "--allow-after-breaker at R10 cannot jump to R16 past R15 checkpoint")
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--allow-after-breaker"]).returncode, 0, "snapshot-pre-fix --allow-after-breaker unlocks R11-R15 after R10 checkpoint")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["LOCAL_CLOSING_LIMIT"], 15, "approving R10 checkpoint unlocks LOCAL_CLOSING_LIMIT=15")
    assert_eq(run([TRIAD, "record-ledger", "--ledger-file", os.path.join(tmp_root, "r15-ledger.tsv"), "--task", "t15", "--repo", "r15", "--breaker", "r15_local", "--verify-status", "PENDING"]).returncode, 0, "record-ledger accepts dynamic r15_local breaker")
    assert_eq(run([TRIAD, "record-ledger", "--ledger-file", os.path.join(tmp_root, "r15-ledger.tsv"), "--task", "t6", "--repo", "r15", "--breaker", "r6_local", "--verify-status", "PENDING"]).returncode, 2, "record-ledger rejects non-multiple-of-5 r6_local breaker")

    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--skip-ledger", "--force"]).returncode, 0, "cleanup neon-loop worktree")
    assert_true(not os.path.exists(wt) and not os.path.exists(ledger), "cleanup removed neon-loop worktree and ledger")


def _test_v29_e2e_gate_and_always_on_ontology(tmp_root):
    repo = os.path.join(tmp_root, "v29-e2e-gate")
    _make_git_repo(repo)
    init = json.loads(run([TRIAD, "init", repo, "std-e2e-gate", "--tier", "standard", "--json"]).stdout)
    assert_eq(init["ONTOLOGY_ENABLED"], True, "v2.9 standard init defaults ONTOLOGY_ENABLED=True")
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef inc(x):\n    return x + 1\n")

    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--repro", "--e2e", "--name", "bad-mix", "--", *FALSE_CMD]).returncode, 2, "verify rejects --repro combined with --e2e")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "v2.9 R1 pre-build")
    v_unit = json.loads(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit", "--json", "--", *TRUE_CMD]).stdout)
    assert_eq(v_unit["VERIFY_KIND"], "check", "plain verify records VERIFY_KIND=check")

    r_no_e2e = run([TRIAD, "post-build", "--ledger", ledger])
    assert_eq(r_no_e2e.returncode, 2, "post-build hard-blocks when only unit/check receipt exists (no E2E)")
    assert_true("no VERIFIED E2E receipt" in r_no_e2e.stderr, "post-build stderr names missing VERIFIED E2E receipt")
    r_no_e2e_nv = run([TRIAD, "post-build", "--ledger", ledger, "--allow-no-verify"])
    assert_eq(r_no_e2e_nv.returncode, 2, "--allow-no-verify does not bypass missing E2E when check receipt exists")
    r_cr_blk = run([TRIAD, "prepare-cr", "--ledger", ledger])
    assert_eq(r_cr_blk.returncode, 2, "prepare-cr hard-blocks without VERIFIED E2E receipt")
    assert_true("no VERIFIED E2E receipt" in r_cr_blk.stderr, "prepare-cr stderr names missing VERIFIED E2E receipt")
    v29_tsv = os.path.join(tmp_root, "v29-e2e-ledger.tsv")
    r_led_blk = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", v29_tsv, "--verify-status", "VERIFIED"])
    assert_eq(r_led_blk.returncode, 2, "record-ledger rejects VERIFIED on unit-only tree without E2E or --allow-no-e2e")
    assert_true("derives PENDING" in r_led_blk.stderr, "unit-only record-ledger stderr names derives PENDING")

    rp = os.path.join(ledger, "verify-receipts.json")
    recs = json.loads(open(rp, encoding="utf-8").read())
    recs[0].pop("kind", None)
    open(rp, "w", encoding="utf-8").write(json.dumps(recs))
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "legacy receipt without kind field treated as non-E2E check")

    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "shared", "--", *FALSE_CMD]).returncode, 1, "failing unit check with shared name")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "shared", "--", *TRUE_CMD]).returncode, 0, "passing E2E with same name")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "passing E2E does NOT overwrite failing check receipt of the same name")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "re-pre-build before failed-E2E check")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *FALSE_CMD]).returncode, 1, "failing --e2e verify exits non-zero")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger, "--allow-no-e2e"]).returncode, 2, "--allow-no-e2e never bypasses failed E2E receipt")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "re-pre-build clears failed receipt generation")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger, "--allow-no-verify"]).returncode, 0, "0-receipt post-build --allow-no-verify locks vfp")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-only", "--", *TRUE_CMD]).returncode, 0, "add unit-only receipt after vfp")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger]).returncode, 2, "prepare-cr blocks unit-only receipt after allow-no-verify vfp")
    p_ex = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--allow-no-e2e", "--json"]).stdout)
    assert_eq(p_ex["AUTO_POST_BUILT"], True, "prepare-cr --allow-no-e2e re-runs execute_post_build when exemption not yet persisted")
    assert_eq(p_ex["E2E_RECEIPTS"], 0, "prepare-cr --allow-no-e2e succeeds with E2E_RECEIPTS=0")
    assert_eq(p_ex["REVIEW_MODE"], "R1_2WAY_FULL_ONTO", "standard prepare-cr honors allow_no_e2e_tree and R1 2-way mode")
    chk_ex = json.loads(run([TRIAD, "check-handoff", "--ledger", ledger, "--json"]).stdout)
    assert_eq(chk_ex["REVIEW_MODE"], "R1_2WAY_FULL_ONTO", "check-handoff emits REVIEW_MODE=R1_2WAY_FULL_ONTO")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "allow-no-e2e verify-ro passes")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "chore: allow-no-e2e dry-run", "--skip-external-review", "--skip-reason", "offline e2e test"]).returncode, 0, "commit honors persisted allow_no_e2e_tree")
    r_led_ex = json.loads(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", v29_tsv, "--json"]).stdout)
    assert_eq(r_led_ex["VERIFY_STATUS"], "VERIFIED", "record-ledger derives VERIFIED when allow_no_e2e_tree is persisted")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "e2e-check"]).returncode, 0, "reset pre-build clears allow_no_e2e_tree")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "shared", "--", *TRUE_CMD]).returncode, 0, "shared unit check verify")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "cleared allow_no_e2e_tree blocks post-build until E2E runs")
    v_e2e = json.loads(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "shared", "--json", "--", *TRUE_CMD]).stdout)
    assert_eq(v_e2e["VERIFY_KIND"], "e2e", "verify --e2e emits VERIFY_KIND=e2e")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "shared", "--", *TRUE_CMD]).returncode, 0, "re-running check with same name preserves E2E receipt")
    pb_ok = json.loads(run([TRIAD, "post-build", "--ledger", ledger, "--json"]).stdout)
    assert_eq(pb_ok["E2E_RECEIPTS"], 1, "post-build preserves VERIFIED E2E receipt alongside same-named check")
    assert_eq(pb_ok["VERIFY_RECEIPTS"], 2, "post-build counts both check and e2e receipts with same name")
    p_ok = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(p_ok["E2E_RECEIPTS"], 1, "prepare-cr counts VERIFIED E2E receipt")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "core-e2e verify-ro passes")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: verified with core e2e", "--skip-external-review", "--skip-reason", "offline e2e test"]).returncode, 0, "commit succeeds after VERIFIED E2E receipt")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--skip-ledger", "--bind-branch", "feat/v29-e2e-ok"]).returncode, 0, "cleanup v29-e2e-gate worktree")


def run_v28_neon_loop_tests(triad_mod, tmp_root):
    _test_cleanup_uall(tmp_root)
    _test_ontology_handoff_and_ledger(tmp_root)
    _test_neon_loop_and_gpt_cycle_e2e(tmp_root)
    _test_v29_e2e_gate_and_always_on_ontology(tmp_root)
