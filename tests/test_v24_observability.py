"""Behavioral tests for v2.4 observability, verify-infra detection, and CR noise cap."""

import json
import os
import sys
import tempfile

from test_helpers import CAN_SYMLINK, SCRIPTS, TRIAD, TRUE_CMD, assert_eq, assert_true, fill_slots, git_commit, make_dir_link, rm_dir_link, run


def run_v24_observability_tests(triad_mod, tmp_root):
    import handoffs as hf_mod

    inf_repo = os.path.join(tmp_root, "v24-infra-repo")
    os.makedirs(inf_repo)
    assert_eq(run(["git", "init", "-b", "main"], cwd=inf_repo).returncode, 0, "git init v24-infra-repo")
    run(["git", "config", "user.email", "test@example.com"], cwd=inf_repo)
    run(["git", "config", "user.name", "Test User"], cwd=inf_repo)
    run(["git", "config", "commit.gpgsign", "false"], cwd=inf_repo)
    run(["git", "config", "core.hooksPath", "/dev/null"], cwd=inf_repo)

    for rel_dir in (
        ".cursor/skills/verify-ui",
        ".agents/skills/verify-cli",
        ".gemini/skills/verify_api",
        ".claude/skills/verify-web",
        "scripts",
        "features",
    ):
        os.makedirs(os.path.join(inf_repo, rel_dir), exist_ok=True)
    with open(os.path.join(inf_repo, ".agents/skills/verify-cli/SKILL.md"), "w", encoding="utf-8") as fh:
        fh.write("# verify-cli\n")
    with open(os.path.join(inf_repo, "scripts/verify_smoke.sh"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("#!/bin/sh\necho ok\n")
    with open(os.path.join(inf_repo, "features/README.md"), "w", encoding="utf-8") as fh:
        fh.write("# Feature Map\n")

    outside_dir = os.path.join(tmp_root, "v24-outside")
    os.makedirs(outside_dir)
    with open(os.path.join(outside_dir, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("# escaped\n")
    esc_dir_link = os.path.join(inf_repo, ".agents/skills/verify-symlink-escape")
    esc_file_link = os.path.join(inf_repo, "verify-root-symlink")
    make_dir_link(outside_dir, esc_dir_link)
    if CAN_SYMLINK:
        os.symlink(os.path.join(outside_dir, "README.md"), esc_file_link)
    try:
        found = triad_mod._detect_verify_infra(inf_repo)
        expected_found = [
            ".agents/skills/verify-cli",
            ".claude/skills/verify-web",
            ".cursor/skills/verify-ui",
            ".gemini/skills/verify_api",
            "features/README.md",
            "scripts/verify_smoke.sh",
        ]
        assert_eq(found, expected_found, "detect_verify_infra finds all skill dirs + features/README.md and skips symlinks/junctions")
    finally:
        rm_dir_link(esc_dir_link)
        if CAN_SYMLINK and os.path.lexists(esc_file_link):
            os.unlink(esc_file_link)

    sym_parent_repo = os.path.join(tmp_root, "v24-sym-parent")
    os.makedirs(os.path.join(sym_parent_repo, ".agents"))
    sp_cur = os.path.join(sym_parent_repo, ".cursor")
    sp_feat = os.path.join(sym_parent_repo, "features")
    sp_skills = os.path.join(sym_parent_repo, ".agents/skills")
    make_dir_link(os.path.join(inf_repo, ".cursor"), sp_cur)
    make_dir_link(os.path.join(inf_repo, "features"), sp_feat)
    make_dir_link(os.path.join(inf_repo, ".agents/skills"), sp_skills)
    try:
        assert_eq(triad_mod._detect_verify_infra(sym_parent_repo), [], "detect_verify_infra rejects symlinked/junctioned ancestor dirs (.cursor, .agents/skills, features)")
    finally:
        rm_dir_link(sp_cur)
        rm_dir_link(sp_feat)
        rm_dir_link(sp_skills)

    run(["git", "add", ".cursor", ".agents/skills/verify-cli", ".gemini", ".claude", "scripts", "features"], cwd=inf_repo)
    assert_eq(git_commit(inf_repo, "-m", "add verify infra").returncode, 0, "commit v24 verify infra")
    r_init = run([TRIAD, "init", inf_repo, "v24-infra-check", "--json"])
    assert_eq(r_init.returncode, 0, "triad init succeeds on repo with skill-based verify infra")
    init_data = json.loads(r_init.stdout)
    assert_true(
        ".agents/skills/verify-cli" in init_data["VERIFY_INFRA"]
        and "features/README.md" in init_data["VERIFY_INFRA"],
        "triad init emits skill-based VERIFY_INFRA and features/README.md",
    )
    assert_eq(run([TRIAD, "cleanup", "--ledger", init_data["LEDGER_DIR"]]).returncode, 0, "cleanup v24-infra-check")

    v24_ledger = os.path.join(tmp_root, "v24-ledger.tsv")
    r_dog = run([
        TRIAD, "record-ledger", "--ledger-file", v24_ledger,
        "--task", "dogfood-1", "--repo", "triad-delivery", "--tier", "high-rigor",
        "--cr-rounds", "3", "--cr-seats", "10", "--verify-status", "VERIFIED",
        "--caught", "codex_r1_full=2,codex_r2_full=1,neon_r1_full=1,codex_foc=0",
        "--rejected", "codex_r1_full=3,codex_r2_full=4,neon_r1_full=1",
        "--defects", "symlink-path-escape", "--refs-opened", "guardrails",
    ])
    assert_eq(r_dog.returncode, 0, "record-ledger accepts r1_full/r2_full stages and per-seat --rejected")

    r_biz1 = run([
        TRIAD, "record-ledger", "--ledger-file", v24_ledger,
        "--task", "biz-1", "--repo", "payments-service", "--tier", "standard",
        "--cr-rounds", "2", "--cr-seats", "4", "--verify-status", "VERIFIED",
        "--caught", "codex_r1_full=1,neon_r1_full=1,codex_foc=1",
        "--rejected", "codex=2,neon=0",
        "--defects", "primary-read-after-write", "--refs-opened", "guardrails",
    ])
    assert_eq(r_biz1.returncode, 0, "record-ledger accepts base-model per-seat --rejected")

    r_biz2 = run([
        TRIAD, "record-ledger", "--ledger-file", v24_ledger,
        "--task", "biz-2", "--repo", "billing-api", "--tier", "standard",
        "--cr-rounds", "1", "--cr-seats", "2", "--verify-status", "VERIFIED",
        "--caught", "none", "--rejected", "codex=0,neon=0",
        "--defects", "none", "--refs-opened", "principles",
    ])
    assert_eq(r_biz2.returncode, 0, "record-ledger accepts all-zero per-seat --rejected")

    for bad_rej in ("codex=-1", "codex=1,", ",neon=2", "not_a_count", "codex_r0_full=1", "codex_weird=1"):
        r_bad = run([
            TRIAD, "record-ledger", "--ledger-file", v24_ledger,
            "--task", "bad", "--repo", "r", "--verify-status", "VERIFIED",
            "--rejected", bad_rej,
        ])
        assert_eq(r_bad.returncode, 2, f"record-ledger rejects malformed --rejected: {bad_rej}")

    st_all = json.loads(run([TRIAD, "stats", "--ledger-file", v24_ledger, "--json"]).stdout)
    assert_eq(st_all["total_runs"], 3, "v24 stats all total_runs == 3")
    assert_eq(st_all["seat_catch_counts_v2"], {"codex": 5, "neon": 2}, "v24 stats rolls up r1_full/r2_full into base model counts")
    assert_eq(
        st_all["stage_catch_counts_v2"],
        {"codex_r1_full": 3, "neon_r1_full": 2, "codex_r2_full": 1, "codex_foc": 1},
        "v24 stats distinguishes r1_full vs r2_full vs foc catches",
    )
    assert_eq(st_all["seat_rejected_counts_v2"], {"codex": 9, "neon": 1}, "v24 stats aggregates per-seat rejected counts")
    assert_eq(
        st_all["stage_rejected_counts_v2"],
        {"codex_r2_full": 4, "codex_r1_full": 3, "neon_r1_full": 1},
        "v24 stats aggregates per-stage rejected counts",
    )
    assert_eq(st_all["total_rejected_ext_findings"], 10, "v24 stats sums per-seat rejected into total_rejected_ext_findings")
    assert_eq(st_all["rejected_unknown_runs"], 0, "v24 stats counts all-zero per-seat rejected as known (not unknown)")
    assert_eq(st_all["avg_rejected_per_cr_run"], 3.333, "v24 stats computes avg_rejected_per_cr_run across all 3 known runs")

    st_ex = json.loads(run([TRIAD, "stats", "--ledger-file", v24_ledger, "--exclude-repo", "triad-delivery", "--json"]).stdout)
    assert_eq(st_ex["total_runs"], 2, "stats --exclude-repo drops dogfood repo rows")
    assert_eq(st_ex["excluded_repos"], ["triad-delivery"], "stats records excluded_repos")
    assert_eq(st_ex["seat_rejected_counts_v2"], {"codex": 2}, "stats --exclude-repo recomputes per-seat rejected without dogfood")
    st_ex2 = json.loads(run([TRIAD, "stats", "--ledger-file", v24_ledger, "--exclude-repo", "triad-delivery,billing-api", "--json"]).stdout)
    assert_eq(st_ex2["total_runs"], 1, "stats --exclude-repo supports comma-separated repos")
    r_human = run([TRIAD, "stats", "--ledger-file", v24_ledger, "--exclude-repo", "triad-delivery"])
    assert_eq(r_human.returncode, 0, "v24 stats human output with --exclude-repo succeeds")
    assert_true("exclude=triad-delivery" in r_human.stdout and "seat_rejected_counts_v2=" in r_human.stdout, "human stats shows exclude filter and seat_rejected_counts_v2")

    full_md = hf_mod.render_full_handoff("INITIAL_FULL", inf_repo, "BASE_SHOULD_NOT_APPEAR", "/tmp/full.patch", evidence_summary_path="/tmp/ev.md")
    foc_md = hf_mod.render_focused_handoff(inf_repo, ["a.py"], "/tmp/fix-delta.patch", evidence_summary_path="/tmp/ev.md")
    bs_md = hf_mod.render_brainstorm_handoff(inf_repo, repo_mode="greenfield")
    assert_true(
        f"repo={inf_repo}" in full_md and "BASE_SHOULD_NOT_APPEAR" not in full_md and "git status -uall" in full_md
        and "Self-Discovery & Anti-Anchoring Protocol" in full_md and "Review Focus" in full_md and "Simplified Chinese" in full_md
        and "<!-- FILL:" not in full_md and "diff_patch=" not in full_md and "verify-summary.md" not in full_md,
        "render_full_handoff is pure repo-only with self-discovery protocol and Simplified Chinese output",
    )
    assert_true(
        "cap comment/style cleanup suggestions" in foc_md and "primary runtime evidence" in foc_md and "Simplified Chinese" in foc_md,
        "render_focused_handoff encodes CR noise cap, verify-summary.md priority, and Simplified Chinese output",
    )
    assert_true(
        "(DIRECTION_BRAINSTORM)" in bs_md and "`greenfield`" in bs_md and "Greenfield Ideal" in bs_md,
        "render_brainstorm_handoff encodes single-pass direction brainstorm and greenfield repo_mode",
    )
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "references", "circuit-breaker.md"), encoding="utf-8") as fh:
        cb_txt = fh.read()
    diag_tpl = cb_txt.split("### `GLOBAL_REFRAME_DIAGNOSIS` Template", 1)[1]
    assert_true(
        "repo=<abs path>" in diag_tpl and "master_base_sha" not in diag_tpl
        and "Orchestrate an audit of my codebase." in diag_tpl
        and "git status -uall" in diag_tpl and "Simplified Chinese" in diag_tpl
        and "diff_patch=" not in diag_tpl and "focus_files=" not in diag_tpl,
        "GLOBAL_REFRAME_DIAGNOSIS template is repo-only with Orchestrate ontological framing",
    )
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    from lib import triad_receipts as tr_mod
    with tempfile.TemporaryDirectory() as ev_tmp:
        ev_out = tr_mod.write_sanitized_evidence(
            ev_tmp,
            [{"name": "VERIFIED_FIXED", "status": "VERIFIED", "mode": "command", "exit_code": 0, "duration_s": 0.1, "command": "true", "output_tail": "OK_PROOF"}],
            "/tmp/fake-ledger",
            {"worktree_dir": inf_repo},
            full_isolation=True,
            repros=[{"name": "repro", "status": "REPRO_CONFIRMED", "mode": "repro", "exit_code": 1, "duration_s": 0.1, "command": "false", "output_tail": "REPRO_BEFORE"}],
        )
        ev_txt = open(ev_out, encoding="utf-8").read()
        assert_true(
            "## Before (Repro Confirmed)" in ev_txt and "## After (Target Build Receipts)" in ev_txt
            and "OK_PROOF" in ev_txt and "REPRO_BEFORE" in ev_txt
            and "VERIFIED_FIXED" not in ev_txt and "<REDACTED_STATUS>" in ev_txt,
            "write_sanitized_evidence pairs repro/after outputs and redacts status tokens in receipt titles",
        )
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
        tf.write(full_md)
        tmp_hf = tf.name
    try:
        assert_eq(hf_mod.scan_handoff(tmp_hf, "full", worktree_dir=inf_repo), [], "v27 rendered full handoff passes scan_handoff cleanly")
        sanitized_zh = hf_mod.sanitize_evidence_text("上轮结论为VERIFIED_FIXED。下轮STILL_PRESENT，注意 MY_VERIFIED_FIXED_VAR VERIFIED_FIXED2", full_isolation=True)
        assert_true(
            "VERIFIED_FIXED。" not in sanitized_zh and "STILL_PRESENT，" not in sanitized_zh
            and sanitized_zh.count("<REDACTED_STATUS>") == 2
            and "MY_VERIFIED_FIXED_VAR" in sanitized_zh and "VERIFIED_FIXED2" in sanitized_zh,
            "sanitize_evidence_text redacts status tokens adjacent to Chinese without touching identifier substrings",
        )
        with open(tmp_hf, "a", encoding="utf-8") as af:
            af.write("\n上轮为STILL_PRESENT，需复核\n")
        assert_true(
            any("VERIFIED_FIXED/STILL_PRESENT" in e for e in hf_mod.scan_handoff(tmp_hf, "full", worktree_dir=inf_repo)),
            "scan_handoff blocks STILL_PRESENT adjacent to Chinese in full handoff",
        )
    finally:
        os.unlink(tmp_hf)

    g_init = json.loads(run([TRIAD, "init", inf_repo, "v251-snap-guards", "--json"]).stdout)
    g_ledger = g_init["LEDGER_DIR"]
    g_wt = g_init["WORKTREE_DIR"]
    with open(g_init["ALLOWED_FILES_FILE"], "w", encoding="utf-8") as fh:
        fh.write("svc.py\n")
    with open(os.path.join(g_wt, "svc.py"), "w", encoding="utf-8") as fh:
        fh.write("V = 1\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", g_ledger]).returncode, 0, "guard test R1 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", g_ledger, "--e2e", "--name", "r1", "--", *TRUE_CMD]).returncode, 0, "guard test R1 verify --e2e")
    g_p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", g_ledger, "--scope", "full", "--json"]).stdout)
    with open(os.path.join(g_wt, "svc.py"), "a", encoding="utf-8") as fh:
        fh.write("V = 2\n")
    r_stay_r1 = run([TRIAD, "pre-build", "--ledger", g_ledger])
    assert_true(r_stay_r1.returncode == 2 and "snapshot-pre-fix" in r_stay_r1.stderr, "pre-build blocks staying on round 1 after prepare-cr without reset")
    st_after_blk = json.loads(open(os.path.join(g_ledger, "state.json"), encoding="utf-8").read())
    assert_eq(st_after_blk["last_prepared_round"], 1, "blocked round-1 pre-build preserves last_prepared_round")
    assert_eq(st_after_blk["reviewed_tree"], g_p1["REVIEWED_TREE"], "blocked round-1 pre-build preserves reviewed_tree")
    assert_eq(run([TRIAD, "pre-build", "--ledger", g_ledger, "--round", "2"]).returncode, 0, "explicit round 2 pre-build without snapshot succeeds")
    st_r2 = json.loads(open(os.path.join(g_ledger, "state.json"), encoding="utf-8").read())
    assert_eq(st_r2["reviewed_tree"], "", "round 2 pre-build clears active reviewed_tree")
    assert_eq(st_r2["last_reviewed_tree"], g_p1["REVIEWED_TREE"], "round 2 pre-build preserves last_reviewed_tree")
    r_rec = json.loads(run([TRIAD, "snapshot-pre-fix", "--ledger", g_ledger, "--from-reviewed", "--json"]).stdout)
    assert_eq(r_rec["PRE_FIX_TREE"], g_p1["REVIEWED_TREE"], "snapshot-pre-fix --from-reviewed recovers R1 tree via last_reviewed_tree")
    assert_eq(r_rec["ROUND"], 2, "recovered snapshot keeps ROUND=2")
    assert_eq(run([TRIAD, "verify", "--ledger", g_ledger, "--e2e", "--name", "r2", "--", *TRUE_CMD]).returncode, 0, "guard test R2 verify --e2e")
    g_p2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", g_ledger, "--scope", "dual", "--json"]).stdout)
    with open(os.path.join(g_p2["INPUT_FOCUSED_DIR"], "fix-delta.patch"), encoding="utf-8") as fh:
        assert_true("V = 2" in fh.read(), "recovered R2 dual fix-delta.patch captures 'V = 2'")
    assert_eq(run([TRIAD, "cleanup", "--ledger", g_ledger, "--force"]).returncode, 0, "cleanup v251-snap-guards")
