"""Unit and CLI E2E tests for v3.3 Blank-Context Human-E2E gate, report contract, and anti-spoofing rules."""

import contextlib
import io
import json
import os
import sys

from test_helpers import (
    CAN_SYMLINK, SCRIPTS, SKIP_BOTH, SKIP_HUMAN_E2E, TRIAD, TRUE_CMD,
    assert_eq, assert_true, fill_slots, git_commit, run, write_human_e2e_report,
)


def _make_repo(repo_dir):
    os.makedirs(repo_dir, exist_ok=True)
    assert_eq(run(["git", "init", "-b", "main"], cwd=repo_dir).returncode, 0, f"git init {os.path.basename(repo_dir)}")
    for k, v in (("user.email", "t@e.com"), ("user.name", "T"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
        run(["git", "config", k, v], cwd=repo_dir)
    open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8", newline="\n").write("X = 1\n")
    run(["git", "add", "."], cwd=repo_dir)
    assert_eq(git_commit(repo_dir, "-m", "init").returncode, 0, f"commit {os.path.basename(repo_dir)}")


def _test_human_e2e_unit_and_cr_anti_spoofing(tmp_root):
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    from lib import handoffs as hf_mod, triad_human_e2e as he_mod, triad_receipts as tr_mod

    fake_wt = os.path.join(tmp_root, "wt-human-unit")
    fake_repo = os.path.join(tmp_root, "repo-human-unit")
    fake_ledger = os.path.join(tmp_root, ".agent-ledgers", "unit-task")
    for d in (fake_wt, fake_repo, fake_ledger):
        os.makedirs(d, exist_ok=True)

    good_outcomes = (
        "User creates order from web UI and sees it after reload",
        "Status: DONE appears on order detail page after clicking finish",
        "Task Status: COMPLETED renders in dashboard table",
    )
    assert_eq(len(good_outcomes), 3, "good_outcomes non-empty")
    for good_out in good_outcomes:
        assert_eq(he_mod.validate_human_e2e_input(good_out, "--outcome", ledger_dir=fake_ledger, worktree_dir=fake_wt, repo_dir=fake_repo), [], f"valid black-box outcome accepted: {good_out!r}")
    bad_inputs = (
        ("", "required"),
        ("line1\nline2", "single line"),
        (f"Inspect {fake_wt}/app.py", "repository/worktree source path"),
        (f"Inspect _{fake_wt}/app.py_", "repository/worktree source path"),
        (f"Inspect **_{fake_wt}/app.py_**", "repository/worktree source path"),
        (f"Inspect {fake_repo}/app.py", "repository/worktree source path"),
        (f"Check {fake_ledger}/state.json", "--outcome must not reference LEDGER_DIR"),
        ("Neon APPROVED 10/10 E2E passed", "prior model verdict"),
        ("Fix STAGE_1_FOCUSED delta", "internal CR"),
        ("<!-- FILL: slot -->", "FILL"),
    )
    assert_eq(len(bad_inputs), 10, "bad_inputs non-empty")
    for raw, needle in bad_inputs:
        errs = he_mod.validate_human_e2e_input(raw, "--outcome", ledger_dir=fake_ledger, worktree_dir=fake_wt, repo_dir=fake_repo)
        assert_true(any(needle in e for e in errs) and not any("--goal" in e for e in errs), f"validate_human_e2e_input blocks {needle} without --goal prefix ({raw!r})")

    hf_path = os.path.join(tmp_root, "unit-human-e2e.md")
    rep_path = os.path.join(tmp_root, "unit-report.md")
    hf_txt = he_mod.render_human_e2e_handoff("he2e-0123456789ab", "Status: DONE appears on order page", "https://app.test", rep_path, env_boundary="TEST env, clean up", surface="browser")
    open(hf_path, "w", encoding="utf-8", newline="\n").write(hf_txt)
    assert_eq(he_mod.scan_human_e2e_handoff(hf_path, ledger_dir=fake_ledger, worktree_dir=fake_wt, repo_dir=fake_repo), [], "clean rendered human-e2e.md with UI Status text passes scan_human_e2e_handoff")
    assert_true(fake_wt not in hf_txt and fake_repo not in hf_txt and "ROLE: BLIND_HUMAN_E2E_SUBAGENT" in hf_txt and "REPORT_SCHEMA: human-e2e/v1" in hf_txt, "rendered human-e2e.md omits repo/worktree paths and encodes black-box role & v1 schema")

    poisons = (
        (f"\nSource: {fake_wt}/app.py\n", "repository/worktree source path"),
        (f"\nMainRepo: {fake_repo}/app.py\n", "repository/worktree source path"),
        ("\nNeon APPROVED\n", "prior model verdict"),
        ("\nSee verify-summary.md\n", "internal CR state"),
        ("\nSee .agent-ledgers/run/state.json\n", ".agent-ledgers"),
    )
    assert_eq(len(poisons), 5, "poisons non-empty")
    for poison, needle in poisons:
        open(hf_path, "w", encoding="utf-8").write(hf_txt + poison)
        errs = he_mod.scan_human_e2e_handoff(hf_path, ledger_dir=fake_ledger, worktree_dir=fake_wt, repo_dir=fake_repo)
        assert_true(any(needle in e for e in errs), f"scan_human_e2e_handoff blocks {needle}")
    open(hf_path, "w", encoding="utf-8").write(hf_txt)

    full_md = hf_mod.render_full_handoff("INITIAL_FULL", fake_wt)
    foc_md = hf_mod.render_focused_handoff(fake_wt, ["app.py"], "/tmp/d.patch", evidence_summary_path="/tmp/ev.md")
    onto_md = hf_mod.render_ontology_handoff(fake_wt)
    assert_true("internal APIs bypassing public user surfaces" in full_md and "mislabel unit-only test suites as E2E" in full_md, "INITIAL_FULL embeds static anti-spoofing E2E CR rule")
    assert_true("[E2E]` commands in `verify-summary.md`" in foc_md and "bypass public user surfaces" in foc_md, "STAGE_1_FOCUSED embeds verify-summary [E2E] anti-spoofing rule")
    assert_true("bypass public user entrypoints via internal API shortcuts" in onto_md, "ONTOLOGY_AUDIT embeds anti-spoofing E2E rule")

    prefix_repo = os.path.join(tmp_root, "triad")
    os.makedirs(prefix_repo, exist_ok=True)
    sibling_launcher = f"{fake_repo}-bin/mycli --help"
    assert_eq(he_mod.validate_human_e2e_input(sibling_launcher, "--entry", ledger_dir=fake_ledger, worktree_dir=fake_wt, repo_dir=fake_repo), [], "boundary matcher allows sibling launcher directory (<repo>-bin)")
    pref_rep = os.path.join(tmp_root, "triad-human-e2e-abc123", "report.md")
    pref_hf = os.path.join(tmp_root, "pref-human-e2e.md")
    open(pref_hf, "w", encoding="utf-8", newline="\n").write(he_mod.render_human_e2e_handoff("he2e-abcdef012345", "Run CLI", sibling_launcher, pref_rep, surface="cli"))
    assert_eq(he_mod.scan_human_e2e_handoff(pref_hf, ledger_dir=fake_ledger, worktree_dir=fake_wt, repo_dir=prefix_repo), [], "boundary matcher allows prefix repo (<TMPDIR>/triad) with triad-human-e2e-* REPORT_PATH")

    qa_gap_dir = os.path.join(tmp_root, "qa-passed-he2e-missing")
    os.makedirs(qa_gap_dir, exist_ok=True)
    tr_mod.save_receipts(qa_gap_dir, [
        tr_mod.make_receipt("qa-smoke", "record-only", "a" * 40, 1, "VERIFIED", 0, 0.1, kind="qa", gen=1),
    ])
    g_qa = tr_mod.evaluate_final_commit_gate(qa_gap_dir, "a" * 40, reviewed_tree="a" * 40, pre_build_gen=1, qa_required=True, ro_fp="fp1")
    assert_eq((g_qa["ok"], g_qa["block_code"], g_qa["ledger_status"]), (False, "human_e2e_missing", "PENDING"), "passed QA + missing Human-E2E attributes block to human_e2e_missing (not QA)")

    he_only_dir = os.path.join(tmp_root, "he2e-only-pass")
    os.makedirs(he_only_dir, exist_ok=True)
    tr_mod.save_receipts(he_only_dir, [
        {"kind": "human_e2e", "tree": "a" * 40, "ro_fp": "fp1", "journey_id": "he2e-111111111111", "surface": "cli", "status": "VERIFIED"},
    ])
    g_he_only = tr_mod.evaluate_final_commit_gate(he_only_dir, "a" * 40, reviewed_tree="a" * 40, allow_no_verify=False, pre_build_gen=1, ro_fp="fp1")
    assert_eq((g_he_only["ok"], g_he_only["ledger_status"]), (True, "VERIFIED"), "evaluate_final_commit_gate allows empty cur with matching VERIFIED Human-E2E")

    t_inc, t_inc2 = "b" * 40, "c" * 40
    inc_items = [
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000001", "surface": "browser", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000002", "surface": "cli", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000001", "surface": "browser", "status": "INCONCLUSIVE"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000002", "surface": "cli", "status": "INCONCLUSIVE"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000003", "retest_of": "he2e-000000000002", "surface": "cli", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000003", "retest_of": "he2e-000000000002", "surface": "cli", "status": "VERIFIED"},
    ]
    he_cross = tr_mod.evaluate_human_e2e(inc_items, t_inc, ro_fp="fp1")
    assert_eq(he_cross["unresolved_inconclusive"]["journey_id"], "he2e-000000000001", "cli VERIFIED retry never clears unresolved browser INCONCLUSIVE")
    inc_ms = inc_items + [
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000009", "surface": "multi-surface", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000009", "surface": "multi-surface", "status": "VERIFIED"},
    ]
    assert_eq(tr_mod.evaluate_human_e2e(inc_ms, t_inc, ro_fp="fp1")["unresolved_inconclusive"]["journey_id"], "he2e-000000000001", "default multi-surface VERIFIED never wildcard-clears browser INCONCLUSIVE")
    he_t2_inc = tr_mod.evaluate_human_e2e(inc_items, t_inc2, ro_fp="fp2")
    assert_eq([r["journey_id"] for r in he_t2_inc["unmet_obligations"]], ["he2e-000000000001", "he2e-000000000002"], "prior INCONCLUSIVE obligations on T1 stay sticky on new tree T2 until verified on final candidate")
    inc_items.extend([
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000004", "retest_of": "he2e-000000000001", "surface": "browser", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-000000000004", "retest_of": "he2e-000000000001", "surface": "browser", "status": "VERIFIED"},
    ])
    he_regoal = tr_mod.evaluate_human_e2e(inc_items, t_inc, ro_fp="fp2")
    assert_eq(
        ([r["journey_id"] for r in he_regoal["unmet_obligations"]], he_regoal["verified"]),
        (["he2e-000000000001", "he2e-000000000002"], []),
        "prior INCONCLUSIVE obligations stay required on new candidate ro_fp until verified on final epoch",
    )

    par_sib = [
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-aaaaaaaaaaa1", "surface": "browser", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-aaaaaaaaaaa2", "surface": "browser", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp1", "journey_id": "he2e-aaaaaaaaaaa2", "surface": "browser", "status": "VERIFIED"},
    ]
    assert_eq([r["journey_id"] for r in tr_mod.evaluate_human_e2e(par_sib, t_inc, ro_fp="fp2")["unmet_obligations"]], ["he2e-aaaaaaaaaaa1"], "same-epoch sibling VERIFIED never supersedes unclosed DISPATCHED after ro_fp refresh")
    par_sib_cli = par_sib + [
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp2", "journey_id": "he2e-aaaaaaaaaaa3", "surface": "cli", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": t_inc, "ro_fp": "fp2", "journey_id": "he2e-aaaaaaaaaaa3", "surface": "cli", "status": "VERIFIED"},
    ]
    he_sw = tr_mod.evaluate_human_e2e(par_sib_cli, t_inc, ro_fp="fp2")
    assert_eq(([r["journey_id"] for r in he_sw["unmet_obligations"]], he_sw["verified"]), (["he2e-aaaaaaaaaaa1"], []), "switching surface to cli VERIFIED after ro_fp refresh never clears unclosed browser DISPATCHED")

    def _expect_fail_stderr(fn):
        buf = io.StringIO()
        code = ""
        with contextlib.redirect_stderr(buf):
            try:
                fn()
            except SystemExit as exc:
                code = str(exc)
        return code, buf.getvalue()

    custom_ledger = os.path.join(tmp_root, "custom-state-box")
    os.makedirs(custom_ledger, exist_ok=True)
    led_entry_rep = os.path.join(tmp_root, "custom-ledger-entry.md")
    open(led_entry_rep, "w", encoding="utf-8").write(
        f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-abcdef012345\nSURFACE: cli\nENTRYPOINT: https://app.test\n- _{custom_ledger}/run_\n"
        "BUILD_OR_ENV: TEST\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n"
    )
    c1, e1 = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(led_entry_rep, [], "he2e-abcdef012345", expected_surface="cli", ledger_dir=custom_ledger))
    assert_true(c1 == "2" and "not a repository/worktree/ledger path" in e1, "validate_human_e2e_report blocks custom ledger_dir underlined ENTRYPOINT continuation")

    in_custom_rep = os.path.join(custom_ledger, "valid-rep.md")
    write_human_e2e_report(in_custom_rep, "he2e-abcdef012345", verdict="VERIFIED", surface="cli")
    c2, e2 = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(in_custom_rep, [], "he2e-abcdef012345", expected_surface="cli", ledger_dir=custom_ledger))
    assert_true(c2 == "2" and "outside repository/worktree/ledger" in e2, "validate_human_e2e_report rejects report file inside custom ledger_dir")

    fenced_entry_rep = os.path.join(tmp_root, "fenced-entry.md")
    open(fenced_entry_rep, "w", encoding="utf-8").write(
        f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-abcdef012345\nSURFACE: cli\nENTRYPOINT:\n```text\n**_{fake_wt}/app.py_**\n```\n"
        "BUILD_OR_ENV: TEST\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n"
    )
    c3, e3 = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(fenced_entry_rep, [fake_wt], "he2e-abcdef012345", expected_surface="cli"))
    assert_true(c3 == "2" and "not a repository/worktree/ledger path" in e3, "validate_human_e2e_report blocks fenced nested-emphasis worktree ENTRYPOINT")


def _test_human_e2e_cli_lifecycle_and_gates(tmp_root):
    repo = os.path.join(tmp_root, "v33-human-e2e-repo")
    _make_repo(repo)
    ext_tsv = os.path.join(tmp_root, "v33-human-e2e-ledger.tsv")
    init = json.loads(run([TRIAD, "init", repo, "v33-he2e", "--goal", "Verify blank-context Human-E2E gate", "--json"], env={"TRIAD_LEDGER_FILE": ext_tsv}).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8", newline="\n").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("Y = 2\n")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "v33 R1 pre-build")
    r_e2e_rec = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--record-only", "--name", "fake-e2e", "--status", "VERIFIED", "--summary", "spoofed"])
    assert_true(r_e2e_rec.returncode == 2 and "cannot combine --e2e with --record-only" in r_e2e_rec.stderr, "verify mechanically bans --e2e --record-only loophole")

    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "v33 R1 real command verify --e2e")
    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--json"]).stdout)
    t1 = p1["REVIEWED_TREE"]

    r_pre_ro = run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--outcome", "User sees result", "--entry", "https://app.test"])
    assert_true(r_pre_ro.returncode == 2 and "verify-ro" in r_pre_ro.stderr, "prepare-human-e2e requires verify-ro first")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "v33 R1 verify-ro")

    r_no_he2e = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: missing human e2e", "--skip-external-review", "--skip-reason", "test"])
    assert_true(r_no_he2e.returncode == 2 and "prepare-human-e2e" in r_no_he2e.stderr, "commit hard-blocks when blank-context Human-E2E has not been recorded")
    r_led_no_he2e = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"])
    assert_true(r_led_no_he2e.returncode == 2 and "derives PENDING" in r_led_no_he2e.stderr, "record-ledger blocks VERIFIED without Human-E2E or committed waiver")
    r_empty_skip = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: empty skip", "--skip-external-review", "--skip-reason", "test", "--skip-human-e2e", "   "])
    assert_true(r_empty_skip.returncode == 2 and "non-empty single-line reason" in r_empty_skip.stderr, "--skip-human-e2e rejects whitespace-only reason")
    r_nl_skip = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: nl skip", "--skip-external-review", "--skip-reason", "test", "--skip-human-e2e", "line1\nline2"])
    assert_true(r_nl_skip.returncode == 2 and "single-line" in r_nl_skip.stderr, "--skip-human-e2e rejects embedded newlines")
    r_dry_skip = json.loads(run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: dry waiver", *SKIP_BOTH, "--json"]).stdout)
    assert_eq(r_dry_skip["HUMAN_E2E_GATE"]["skipped"], True, "dry-run commit accepts valid --skip-human-e2e waiver when untainted")

    r_leak_out = run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--outcome", f"Open {wt}/app.py", "--entry", "https://app.test"])
    assert_true(r_leak_out.returncode == 2 and "repository/worktree source path" in r_leak_out.stderr, "prepare-human-e2e blocks worktree path leak in --outcome")
    r_leak_repo = run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--outcome", "Verify CLI", "--entry", f"python3 {repo}/app.py"])
    assert_true(r_leak_repo.returncode == 2 and "repository/worktree source path" in r_leak_repo.stderr, "prepare-human-e2e blocks main repo_dir path leak in --entry")
    r_rec_no_disp = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1])
    assert_true(r_rec_no_disp.returncode == 2 and "no active prepare-human-e2e dispatch" in r_rec_no_disp.stderr, "record-human-e2e blocks without active prepare-human-e2e dispatch")

    h1 = json.loads(run([
        TRIAD, "prepare-human-e2e", "--ledger", ledger, "--surface", "browser",
        "--outcome", "Status: DONE appears after submitting order and reloading",
        "--entry", "https://portal.example.test", "--env", "TEST env; clean up created record", "--json",
    ]).stdout)
    jid1, rep1, hdir1, hf1_path = h1["JOURNEY_ID"], h1["REPORT_PATH"], h1["INPUT_HUMAN_E2E_DIR"], h1["HANDOFF_HUMAN_E2E"]
    orig_hf1 = open(hf1_path, encoding="utf-8").read()
    assert_true(jid1.startswith("he2e-") and os.path.isfile(hf1_path), "prepare-human-e2e creates isolated handoff and one-use JOURNEY_ID")
    assert_true(wt not in orig_hf1 and repo not in orig_hf1, "generated human-e2e.md never exposes worktree_dir or repo_dir")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["HUMAN_E2E_STATUS"], f"DISPATCHED:{jid1}", "status surfaces DISPATCHED journey id")

    r_pend_skip = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: skip active dispatch", *SKIP_BOTH])
    assert_true(r_pend_skip.returncode == 2 and "active Human-E2E dispatch" in r_pend_skip.stderr, "active pending Human-E2E dispatch blocks commit even with --skip-human-e2e")

    open(hf1_path, "w", encoding="utf-8").write(orig_hf1 + "\nTampered shortcut\n")
    write_human_e2e_report(rep1, jid1, verdict="VERIFIED", surface="browser")
    assert_true(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode == 2, "verify-ro catches tampered active human-e2e.md")
    assert_true(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode == 2, "check-handoff catches tampered active human-e2e.md")
    r_tamper_c = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: tampered handoff", *SKIP_BOTH])
    assert_true(r_tamper_c.returncode == 2 and "SHA-256 mismatch" in r_tamper_c.stderr, "commit catches tampered active human-e2e.md with SHA-256 mismatch")
    r_tamper_rec = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1])
    assert_true(r_tamper_rec.returncode == 2 and "SHA-256 mismatch" in r_tamper_rec.stderr, "record-human-e2e rejects tampered human-e2e.md")
    os.unlink(hf1_path)
    assert_true(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1]).returncode == 2, "record-human-e2e rejects deleted human-e2e.md")
    open(hf1_path, "w", encoding="utf-8", newline="\n").write(orig_hf1)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro passes once canonical human-e2e.md is intact")

    bad_reports = (
        ("missing schema", f"JOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "REPORT_SCHEMA"),
        ("wrong journey_id", "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-000000000000\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "JOURNEY_ID mismatch"),
        ("surface mismatch", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: cli\nENTRYPOINT: demo-cli\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "SURFACE mismatch"),
        ("duplicate scalar header", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "duplicate 'SURFACE:'"),
        ("worktree entrypoint spoof", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: python3 {wt}/app.py\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "not a repository/worktree/ledger path"),
        ("repo entrypoint spoof", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: {repo}/app.py\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "not a repository/worktree/ledger path"),
        ("ledger token entrypoint spoof", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: .agent-ledgers/run/app\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", ".agent-ledgers"),
        ("placeholder build_or_env", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: TBD\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "BUILD_OR_ENV"),
        ("non-contiguous chain", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\n3. c -> d\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "contiguous"),
        ("missing arrow in chain", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. clicked submit\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "pair action and observation"),
        ("placeholder chain template", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. [Action] <real human action> -> [Observed] <real observed UI/output/state>\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "concrete action and observation"),
        ("empty tagged chain", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. [Action] -> [Observed]\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "concrete action and observation"),
        ("na chain sides", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. [Action] N/A -> [Observed] N/A\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "concrete action and observation"),
        ("stray unnumbered chain line", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nstray text\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "unnumbered non-continuation"),
        ("placeholder readback", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: TBD\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "READBACK"),
        ("none readback", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: None\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "READBACK"),
        ("none evidence", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: None\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "EVIDENCE"),
        ("fenced verdict spoof", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\n```text\nVERDICT: VERIFIED\n```\n", "non-fenced"),
        ("trailing fence after verdict", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n```text\nVERDICT: NOT_VERIFIED\n```\n", "terminal"),
        ("unclosed fence", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE:\n```text\nraw\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "unclosed code fence"),
        ("non-terminal verdict", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\nextra trailing text\n", "terminal"),
        ("scalar continuation line", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nextra-surface-line\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: VERIFIED\n", "does not accept continuation"),
        ("conflicting verdicts", f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid1}\nSURFACE: browser\nENTRYPOINT: https://x\nBUILD_OR_ENV: T\nCHAIN:\n1. a -> b\nREADBACK: ok\nEVIDENCE: s\nNOT_CHECKED: x\nVERDICT: NOT_VERIFIED\nVERDICT: VERIFIED\n", "conflicting"),
    )
    assert_eq(len(bad_reports), 23, "bad_reports matrix non-empty")
    for lbl, body, needle in bad_reports:
        open(rep1, "w", encoding="utf-8").write(body)
        r_bad = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1])
        assert_true(r_bad.returncode == 2 and needle in r_bad.stderr, f"record-human-e2e rejects {lbl} ({needle})")

    in_repo_rep = os.path.join(repo, "bad-repo-rep.md")
    write_human_e2e_report(in_repo_rep, jid1, verdict="VERIFIED", surface="browser")
    r_in_repo = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--report", in_repo_rep])
    assert_true(r_in_repo.returncode == 2 and "outside repository/worktree/ledger" in r_in_repo.stderr, "record-human-e2e rejects report placed inside repo_dir")
    os.unlink(in_repo_rep)
    in_led_rep = os.path.join(ledger, "bad-led-rep.md")
    write_human_e2e_report(in_led_rep, jid1, verdict="VERIFIED", surface="browser")
    r_in_led = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--report", in_led_rep])
    assert_true(r_in_led.returncode == 2 and "outside repository/worktree/ledger" in r_in_led.stderr, "record-human-e2e rejects report placed inside ledger_dir")
    os.unlink(in_led_rep)

    in_wt_rep = os.path.join(wt, "bad-rep.md")
    write_human_e2e_report(in_wt_rep, jid1, verdict="VERIFIED", surface="browser")
    r_in_wt = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--report", in_wt_rep])
    assert_eq(r_in_wt.returncode, 3, "report placed inside frozen worktree trips RO exit 3")
    os.unlink(in_wt_rep)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "restore RO after removing stray report")

    if CAN_SYMLINK:
        sym_rep = os.path.join(tmp_root, "sym-report.md")
        write_human_e2e_report(rep1, jid1, verdict="VERIFIED", surface="browser")
        os.symlink(rep1, sym_rep)
        r_sym = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--report", sym_rep])
        assert_true(r_sym.returncode == 2 and "symlink" in r_sym.stderr, "record-human-e2e rejects symlinked --report")
        os.unlink(sym_rep)

    write_human_e2e_report(rep1, jid1, verdict="INCONCLUSIVE", surface="browser")
    r_contra = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--status", "VERIFIED"])
    assert_true(r_contra.returncode == 2 and "contradicts" in r_contra.stderr, "record-human-e2e rejects --status contradicting report VERDICT")
    r_inc = json.loads(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--json"]).stdout)
    assert_eq((r_inc["VERIFY_KIND"], r_inc["VERIFY_STATUS"], r_inc["HUMAN_E2E_REQUIRED"]), ("human_e2e", "INCONCLUSIVE", False), "INCONCLUSIVE Human-E2E records cleanly without setting sticky fail")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1]).returncode, 2, "consumed JOURNEY_ID cannot be re-recorded without fresh prepare-human-e2e")
    r_inc_c = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: block on inc", *SKIP_BOTH])
    assert_true(r_inc_c.returncode == 2 and "INCONCLUSIVE" in r_inc_c.stderr, "INCONCLUSIVE Human-E2E blocks commit even with --skip-human-e2e")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full"]).returncode, 0, "same-tree prepare-cr refresh after INCONCLUSIVE")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro after same-tree refresh")
    r_inc_bypass = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: bypass inc via ro_fp refresh", *SKIP_BOTH])
    assert_true(r_inc_bypass.returncode == 2 and "INCONCLUSIVE" in r_inc_bypass.stderr, "same-tree prepare-cr refresh CANNOT erase unresolved INCONCLUSIVE into --skip-human-e2e")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["HUMAN_E2E_STATUS"], "INCONCLUSIVE", "status preserves INCONCLUSIVE across same-tree ro_fp refresh")

    h2 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", jid1, "--json"]).stdout)
    jid2 = h2["JOURNEY_ID"]
    assert_true(jid2 != jid1 and h2.get("RETEST_OF") == jid1, "fresh prepare-human-e2e --retest issues distinct JOURNEY_ID with lineage")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["HUMAN_E2E_STATUS"], f"DISPATCHED:{jid2}", "retry dispatch after INCONCLUSIVE surfaces DISPATCHED in status")
    open(h2["REPORT_PATH"], "w", encoding="utf-8", newline="\n").write(
        f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {jid2}\nSURFACE: browser\nENTRYPOINT: https://portal.example.test\n"
        "BUILD_OR_ENV: TEST\nCHAIN:\n1. [Action] Open portal\n   -> [Observed] HTTP 502 error page\n"
        "READBACK: N/A\nEVIDENCE:\n- screenshot: /tmp/fail.png\n- console: 502 Bad Gateway\nNOT_CHECKED: Post-login flows\nVERDICT: NOT_VERIFIED\n"
    )
    r_fail = json.loads(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--json"]).stdout)
    assert_eq((r_fail["VERIFY_STATUS"], r_fail["HUMAN_E2E_REQUIRED"]), ("NOT_VERIFIED", True), "NOT_VERIFIED locks sticky HUMAN_E2E_REQUIRED=True")
    fail_sum = json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read())[-1].get("summary", "")
    assert_true("HTTP 502" in fail_sum and not fail_sum.endswith(": N/A"), "NOT_VERIFIED with READBACK: N/A uses failing CHAIN step in default summary")
    r_fail_c = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: tainted", *SKIP_BOTH])
    assert_true(r_fail_c.returncode == 2 and "permanently taints" in r_fail_c.stderr, "NOT_VERIFIED permanently taints T1 and blocks commit + waiver")
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"]).returncode, 2, "NOT_VERIFIED blocks VERIFIED ledger claim")

    h3 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--surface", "browser", "--outcome", "Washout attempt", "--entry", "https://portal.example.test", "--json"]).stdout)
    write_human_e2e_report(h3["REPORT_PATH"], h3["JOURNEY_ID"], verdict="VERIFIED", surface="browser")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1]).returncode, 0, "same-tree VERIFIED records append-only history without erasing NOT_VERIFIED")
    r_wash = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: washout", *SKIP_BOTH])
    assert_true(r_wash.returncode == 2 and "permanently taints" in r_wash.stderr, "same-tree VERIFIED never washes out prior NOT_VERIFIED on T1")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "R2 snapshot-pre-fix after Human-E2E bug")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("FIXED = 1\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "R2 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-r2", "--", *TRUE_CMD]).returncode, 0, "R2 unit-r2")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core-e2e", "--", *TRUE_CMD]).returncode, 0, "R2 core-e2e")
    p2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--json"]).stdout)
    t2 = p2["REVIEWED_TREE"]
    fill_slots(p2["HANDOFF_FOCUSED"], "HE1: fixed broken chain")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "R2 check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "R2 verify-ro")

    r_ban_skip = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: try skip after fail", *SKIP_BOTH])
    assert_true(r_ban_skip.returncode == 2 and "--skip-human-e2e is forbidden" in r_ban_skip.stderr, "sticky HUMAN_E2E_REQUIRED permanently forbids --skip-human-e2e on T2")
    r_stale_t1 = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1])
    assert_true(r_stale_t1.returncode == 2 and "does not match current frozen REVIEWED_TREE" in r_stale_t1.stderr, "stale T1 --tree rejected on frozen T2")

    h4 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", jid2, "--json"]).stdout)
    write_human_e2e_report(h4["REPORT_PATH"], h4["JOURNEY_ID"], verdict="VERIFIED", surface="browser")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t2]).returncode, 0, "R2 record-human-e2e VERIFIED on T2")

    p2_regoal = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--goal", "Updated goal requires fresh human-e2e", "--json"]).stdout)
    fill_slots(p2_regoal["HANDOFF_FOCUSED"], "HE1: fixed")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "regoal check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "regoal verify-ro")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["HUMAN_E2E_STATUS"], "RETEST_REQUIRED:browser", "prepare-cr --goal refreshes ro_fp and requires final-epoch retest of prior NOT_VERIFIED obligation")
    r_regoal_blk = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: stale he2e after regoal", "--skip-external-review", "--skip-reason", "test"])
    assert_eq(r_regoal_blk.returncode, 2, "prepare-cr --goal invalidates prior Human-E2E VERIFIED via ro_fp binding")

    h5 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", h4["JOURNEY_ID"], "--json"]).stdout)
    h6 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--surface", "cli", "--outcome", "Second surface CLI readback", "--entry", "portal-cli list", "--json"]).stdout)
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["HUMAN_E2E_STATUS"], f"DISPATCHED:{h5['JOURNEY_ID']},{h6['JOURNEY_ID']}", "parallel multi-surface dispatches are both tracked in status")
    r_ambig = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t2])
    assert_true(r_ambig.returncode == 2 and "multiple active Human-E2E dispatches" in r_ambig.stderr, "ambiguous record-human-e2e without --report rejected when parallel dispatches open")
    open(h5["REPORT_PATH"], "w", encoding="utf-8", newline="\n").write(
        f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {h5['JOURNEY_ID']}\nSURFACE: browser\nENTRYPOINT:\n- https://portal.example.test\n"
        "BUILD_OR_ENV:\n- staging-build-42\nCHAIN: 1. [Action] Submit form -> [Observed] Order row persisted\n"
        "READBACK:\n```cmd``` reloaded page shows persisted order #42\n"
        "EVIDENCE:\n```json\n{\"VERDICT\": \"NOT_VERIFIED\", \"SURFACE\": \"cli\", \"order\": 42}\n```\n"
        "NOT_CHECKED: Mobile Safari viewport\nVERDICT: VERIFIED\n"
    )
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t2, "--report", h5["REPORT_PATH"]]).returncode, 0, "record-human-e2e claims first parallel dispatch by JOURNEY_ID with multiline ENTRYPOINT/BUILD_OR_ENV, fenced EVIDENCE & inline CHAIN")
    rec_items = json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read())
    assert_eq(rec_items[-1].get("build_or_env"), "- staging-build-42", "record-human-e2e persists multiline build_or_env in verify-receipts.json")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["HUMAN_E2E_STATUS"], f"DISPATCHED:{h6['JOURNEY_ID']}", "remaining open parallel dispatch stays DISPATCHED after first closes")
    r_j2_blk = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: commit while j2 open", "--skip-external-review", "--skip-reason", "test"])
    assert_true(r_j2_blk.returncode == 2 and h6["JOURNEY_ID"] in r_j2_blk.stderr, "remaining open parallel dispatch blocks commit until recorded")
    write_human_e2e_report(h6["REPORT_PATH"], h6["JOURNEY_ID"], verdict="VERIFIED", surface="cli")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t2]).returncode, 0, "close second parallel Human-E2E journey VERIFIED")

    c_ok = json.loads(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: human e2e verified", "--skip-external-review", "--skip-reason", "offline v33 test", "--json"]).stdout)
    assert_eq(c_ok["HUMAN_E2E_GATE"]["cleared"], [h5["JOURNEY_ID"], h6["JOURNEY_ID"]], "commit clears HUMAN_E2E_GATE with all VERIFIED JOURNEY_IDs")
    r_led_ok = json.loads(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-artifact", "unit+e2e+human-e2e", "--json"]).stdout)
    assert_eq(r_led_ok["VERIFY_STATUS"], "VERIFIED", "record-ledger derives VERIFIED after Human-E2E closure")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--bind-branch", "feat/v33-he2e-ok"]).returncode, 0, "cleanup succeeds and removes human-e2e temp dirs")
    assert_true(not os.path.exists(hdir1) and not os.path.exists(h5["INPUT_HUMAN_E2E_DIR"]), "cleanup removed all isolated human-e2e temp directories")

    init_w = json.loads(run([TRIAD, "init", repo, "v33-waived", "--goal", "Doc-only update", "--json"], env={"TRIAD_LEDGER_FILE": ext_tsv}).stdout)
    lw, wtw, aw = init_w["LEDGER_DIR"], init_w["WORKTREE_DIR"], init_w["ALLOWED_FILES_FILE"]
    open(aw, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wtw, "app.py"), "a", encoding="utf-8").write("DOC = 1\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", lw]).returncode, 0, "waived pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", lw, "--name", "unit", "--", *TRUE_CMD]).returncode, 0, "waived unit")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", lw, "--scope", "full", "--allow-no-e2e"]).returncode, 0, "waived prepare-cr --allow-no-e2e")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", lw]).returncode, 0, "waived verify-ro")
    assert_eq(run([TRIAD, "commit", "--ledger", lw, "-m", "docs: allow-no-e2e does not waive human-e2e", "--skip-external-review", "--skip-reason", "test"]).returncode, 2, "--allow-no-e2e never implicitly waives Step 4 Human-E2E")
    c_w = json.loads(run([TRIAD, "commit", "--ledger", lw, "-m", "docs: explicit waiver", *SKIP_BOTH, "--json"]).stdout)
    assert_eq(c_w["HUMAN_E2E_GATE"]["skipped"], True, "explicit --skip-human-e2e clears non-interactive commit")
    r_lw = json.loads(run([TRIAD, "record-ledger", "--ledger", lw, "--ledger-file", ext_tsv, "--json"]).stdout)
    assert_eq((r_lw["VERIFY_STATUS"], r_lw["VERIFY_ARTIFACT"]), ("VERIFIED", "unit+e2e:waived+human-e2e:waived"), "record-ledger derives honest waived artifact on --skip-human-e2e + --allow-no-e2e")
    assert_eq(run([TRIAD, "cleanup", "--ledger", lw, "--bind-branch", "feat/v33-waived-ok"]).returncode, 0, "cleanup waived worktree")

    init_nv = json.loads(run([TRIAD, "init", repo, "v33-anv", "--goal", "Allow-no-verify isolation", "--json"], env={"TRIAD_LEDGER_FILE": ext_tsv}).stdout)
    lnv, wtnv, anv = init_nv["LEDGER_DIR"], init_nv["WORKTREE_DIR"], init_nv["ALLOWED_FILES_FILE"]
    open(anv, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wtnv, "app.py"), "a", encoding="utf-8").write("NV = 1\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", lnv]).returncode, 0, "anv pre-build")
    assert_eq(run([TRIAD, "post-build", "--ledger", lnv, "--allow-no-verify"]).returncode, 0, "anv post-build --allow-no-verify")
    p_nv1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", lnv, "--scope", "full", "--json"]).stdout)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", lnv]).returncode, 0, "anv verify-ro 1")
    h_nv = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", lnv, "--surface", "cli", "--outcome", "Check CLI", "--entry", "demo-cli", "--json"]).stdout)
    write_human_e2e_report(h_nv["REPORT_PATH"], h_nv["JOURNEY_ID"], verdict="VERIFIED", surface="cli")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", lnv, "--tree", p_nv1["REVIEWED_TREE"]]).returncode, 0, "anv record human-e2e VERIFIED")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", lnv, "--scope", "full", "--goal", "Updated docs goal"]).returncode, 0, "anv prepare-cr --goal refresh")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", lnv]).returncode, 0, "anv verify-ro 2")
    assert_eq(run([TRIAD, "commit", "--ledger", lnv, "--dry-run", "-m", "docs: clean waiver after regoal", *SKIP_BOTH]).returncode, 0, "allow-no-verify task with old ro_fp human_e2e does not false-deadlock on waiver")
    assert_eq(run([TRIAD, "verify", "--ledger", lnv, "--name", "ro-smoke", "--", *TRUE_CMD]).returncode, 0, "anv frozen RO check receipt (non-empty cur, no --e2e)")
    h_nv2 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", lnv, "--surface", "cli", "--outcome", "Check CLI after RO smoke", "--entry", "demo-cli", "--json"]).stdout)
    write_human_e2e_report(h_nv2["REPORT_PATH"], h_nv2["JOURNEY_ID"], verdict="VERIFIED", surface="cli")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", lnv, "--tree", p_nv1["REVIEWED_TREE"]]).returncode, 0, "anv record human-e2e VERIFIED after RO smoke")
    assert_eq(run([TRIAD, "commit", "--ledger", lnv, "--dry-run", "-m", "feat: allow-no-verify + ro-smoke + human-e2e", "--skip-external-review", "--skip-reason", "test"]).returncode, 0, "allow-no-verify + frozen RO check + Human-E2E VERIFIED does not deadlock commit")
    h_open = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", lnv, "--surface", "cli", "--outcome", "Unclosed dispatch", "--entry", "demo-cli", "--json"]).stdout)
    r_open_pb = run([TRIAD, "post-build", "--ledger", lnv, "--allow-no-verify"])
    assert_true(r_open_pb.returncode == 2 and h_open["JOURNEY_ID"] in r_open_pb.stderr, "same-tree post-build refuses to orphan an active open Human-E2E dispatch")
    r_open_cr = run([TRIAD, "prepare-cr", "--ledger", lnv, "--scope", "full", "--allow-no-e2e"])
    assert_true(r_open_cr.returncode == 2 and h_open["JOURNEY_ID"] in r_open_cr.stderr, "same-tree prepare-cr refuses to orphan an active open Human-E2E dispatch")
    r_open_e2e = run([TRIAD, "verify", "--ledger", lnv, "--e2e", "--name", "e2e-open", "--", *TRUE_CMD])
    assert_true(r_open_e2e.returncode == 2 and h_open["JOURNEY_ID"] in r_open_e2e.stderr, "post-CR verify --e2e refuses while an active open Human-E2E dispatch exists")
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", lnv, "--from-reviewed"]).returncode, 0, "snapshot-pre-fix to new tree while prior dispatch unclosed")
    open(os.path.join(wtnv, "app.py"), "a", encoding="utf-8").write("NV2 = 2\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", lnv]).returncode, 0, "anv R2 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", lnv, "--e2e", "--name", "e2e-r2", "--", *TRUE_CMD]).returncode, 0, "anv R2 e2e")
    p_nv2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", lnv, "--scope", "dual", "--json"]).stdout)
    fill_slots(p_nv2["HANDOFF_FOCUSED"], "ANV1: tree bump test")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", lnv]).returncode, 0, "anv R2 verify-ro")
    st_xt = json.loads(run([TRIAD, "status", "--ledger", lnv, "--json"]).stdout)
    assert_eq((st_xt["HUMAN_E2E_STATUS"], st_xt["HUMAN_E2E_REQUIRED"]), ("RETEST_REQUIRED:cli", True), "status surfaces RETEST_REQUIRED and HUMAN_E2E_REQUIRED=True across trees")
    r_xt_skip = run([TRIAD, "commit", "--ledger", lnv, "--dry-run", "-m", "feat: bypass unclosed dispatch via new tree", *SKIP_BOTH])
    assert_true(r_xt_skip.returncode == 2 and h_open["JOURNEY_ID"] in r_xt_skip.stderr and "--skip-human-e2e is forbidden" in r_xt_skip.stderr, "1-byte edit to new tree CANNOT erase unclosed Human-E2E dispatch into --skip-human-e2e")
    h_close = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", lnv, "--retest", h_open["JOURNEY_ID"], "--json"]).stdout)
    write_human_e2e_report(h_close["REPORT_PATH"], h_close["JOURNEY_ID"], verdict="VERIFIED", surface="cli")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", lnv, "--tree", p_nv2["REVIEWED_TREE"]]).returncode, 0, "fresh VERIFIED closes new tree after cross-tree unclosed dispatch")
    assert_eq(run([TRIAD, "commit", "--ledger", lnv, "--dry-run", "-m", "feat: closed on new tree", "--skip-external-review", "--skip-reason", "test"]).returncode, 0, "fresh VERIFIED on new tree clears commit after cross-tree unclosed dispatch")
    p_nv3 = json.loads(run([TRIAD, "prepare-cr", "--ledger", lnv, "--scope", "dual", "--goal", "Verify ADOPTED priority", "--json"]).stdout)
    fill_slots(p_nv3["HANDOFF_FOCUSED"], "ANV2: ext adopted priority")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", lnv]).returncode, 0, "anv R2 regoal verify-ro")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", lnv, "--tree", p_nv3["REVIEWED_TREE"], "--reviewer", "codex", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "real bug"]).returncode, 0, "record ADOPTED ext review before Human-E2E")
    r_ad_prio = run([TRIAD, "commit", "--ledger", lnv, "--dry-run", "-m", "feat: adopted before he2e"])
    assert_true(r_ad_prio.returncode == 2 and "next-gpt-cycle" in r_ad_prio.stderr, "ADOPTED external review taint takes priority over missing Human-E2E in commit")
    assert_eq(run([TRIAD, "cleanup", "--ledger", lnv, "--force"]).returncode, 0, "cleanup anv worktree")


def run_v33_human_e2e_tests(tmp_root):
    _test_human_e2e_unit_and_cr_anti_spoofing(tmp_root)
    _test_human_e2e_cli_lifecycle_and_gates(tmp_root)
