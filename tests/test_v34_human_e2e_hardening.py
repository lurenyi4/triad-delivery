#!/usr/bin/env python3
"""v3.4 Opus P1-A/B/C & Human-E2E hardening tests: retest lineage, final-tree closure, ledger honesty, R1 neutral E2E commands, abandon, and path/anchor guards."""

import contextlib, io, json, os, sys

from test_helpers import SCRIPTS, SKIP_BOTH, TRIAD, TRUE_CMD, assert_eq, assert_true, fill_slots, git_commit, run, write_human_e2e_report


def _expect_fail_stderr(fn):
    buf = io.StringIO()
    code = ""
    with contextlib.redirect_stderr(buf):
        try:
            fn()
        except SystemExit as exc:
            code = str(exc)
    return code, buf.getvalue()


def _test_v34_unit_contracts(tmp_root):
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    from lib import handoffs as hf_mod, human_e2e_contract as he_mod, triad_evidence as ev_mod

    fake_wt, fake_repo, fake_ledger = os.path.join(tmp_root, "v34-wt"), os.path.join(tmp_root, "v34-repo"), os.path.join(tmp_root, "custom-ledger-v34")
    for d in (fake_wt, fake_repo, fake_ledger):
        os.makedirs(d, exist_ok=True)

    bad_verdicts = (
        "Prior VERDICT: NOT_VERIFIED on checkout", "Previous run VERDICT: INCONCLUSIVE",
        "Prior VERDICT: [NOT_VERIFIED]", "Prior VERDICT: ❌ INCONCLUSIVE",
        "Previous Human-E2E run was NOT_VERIFIED at the coupon step", "Human-E2E: INCONCLUSIVE",
        "prior Human-E2E run NOT_VERIFIED at coupon step", "Human-E2E NOT_VERIFIED on checkout",
        "The Human-E2E run returned INCONCLUSIVE", "Previous journey: ❌ NOT_VERIFIED",
        "HUMAN_E2E_STATUS=INCONCLUSIVE", "HUMAN_E2E_STATUS=FAILED", "VERIFY_STATUS=NOT_VERIFIED",
        "controller status: NOT_VERIFIED", "结论：NOT_VERIFIED", "验证登录页面（结论：未通过）",
        "结论: 不通过，需要复测", "验证登录页面（结论：未验证）", "验证登录页面（结论：失败）",
        "上次测试结论：未通过", "结果: NOT_VERIFIED", "登录流程（结论：unconfirmed）",
        "审查结论：未通过（发现 2 个 P1）", "测试结果：失败 (HTTP 500)", "盲审结论：不通过 — 需修复", "复审结论：未通过",
    )
    assert_eq(len(bad_verdicts), 26, "bad_verdicts non-empty")
    for bad_txt in bad_verdicts:
        errs = he_mod.validate_human_e2e_input(bad_txt, "--outcome", ledger_dir=fake_ledger, worktree_dir=fake_wt, repo_dir=fake_repo)
        assert_true(bool(errs), f"validate_human_e2e_input rejects negative/inconclusive verdict anchor: {bad_txt!r}")
    assert_true(bool(hf_mod.validate_goal_ref("Fix VERDICT: NOT_VERIFIED")), "validate_goal_ref rejects VERDICT: NOT_VERIFIED via shared VERDICT_BANNER_RE")
    ok_ui_txts = (
        "Status: APPROVED appears after manager approves", "Health endpoint renders STATUS: OK",
        "Email status: NOT_VERIFIED renders on unconfirmed account", "预期结果：失败时弹出错误提示",
        "邮箱认证结果：未验证时展示激活按钮", "支付结果：FAILED 时自动重试", "审核结果：不通过时发送通知",
    )
    assert_eq(len(ok_ui_txts), 7, "ok_ui_txts non-empty")
    for ok_txt in ok_ui_txts:
        errs = he_mod.validate_human_e2e_input(ok_txt, "--outcome", ledger_dir=fake_ledger, worktree_dir=fake_wt, repo_dir=fake_repo)
        assert_eq(errs, [], f"validate_human_e2e_input allows real UI status copy: {ok_txt!r}")

    hf_txt = he_mod.render_human_e2e_handoff("he2e-123456789abc", "Run public CLI", "/tmp/bin/triad-cli", os.path.join(tmp_root, "r.md"), surface="cli")
    assert_true("invoke `triad` CLI" not in hf_txt and "controller ledger commands" in hf_txt and bool(he_mod._has_blackbox_anchor_leak("- **User Outcome**: 测试结果：失败\n- **Public Entrypoint(s)**: /tmp/bin/cli")), "human-e2e.md header is self-dogfoodable and multi-line non-final ZH verdict triggers re.M")

    rep_wt_act = os.path.join(tmp_root, "rep-wt-act.md")
    open(rep_wt_act, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. [Action] python3 {fake_wt}/app.py -> [Observed] ok\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile viewport\nVERDICT: VERIFIED\n"
    )
    c_wt, e_wt = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_wt_act, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_wt == "2" and "CHAIN step 1 action" in e_wt, "validate_human_e2e_report rejects worktree path in CHAIN action side")

    rep_led_act = os.path.join(tmp_root, "rep-led-act.md")
    open(rep_led_act, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. [Action] cat {fake_ledger}/state.json -> [Observed] ok\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile viewport\nVERDICT: VERIFIED\n"
    )
    c_led, e_led = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_led_act, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_led == "2" and "CHAIN step 1 action" in e_led, "validate_human_e2e_report rejects controller ledger_dir in CHAIN action side")

    rep_obs_trace = os.path.join(tmp_root, "rep-obs-trace.md")
    open(rep_obs_trace, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/triad-cli\n"
        "BUILD_OR_ENV: local\nCHAIN:\n"
        "1. [Action] /tmp/bin/triad-cli status --ledger /tmp/dogfood/.agent-ledgers/demo -> [Observed] status printed\n"
        f"2. [Action] /tmp/bin/triad-cli run -> [Observed] Redirect A -> B at {fake_wt}/app.py:12\n"
        "READBACK: N/A\nEVIDENCE: traceback captured\nNOT_CHECKED: win\nVERDICT: NOT_VERIFIED\n"
    )
    parsed_obs = he_mod.validate_human_e2e_report(rep_obs_trace, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger)
    assert_eq((parsed_obs["verdict"], parsed_obs["steps_count"]), ("NOT_VERIFIED", 2), "validate_human_e2e_report allows scratch .agent-ledgers in dogfood action and repo stack trace + arrow in observed side")

    rep_multi_arr = os.path.join(tmp_root, "rep-multi-arrow.md")
    open(rep_multi_arr, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. [Action] Open Menu -> python3 {fake_wt}/app.py -> [Observed] ok\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile\nVERDICT: VERIFIED\n"
    )
    c_ma, e_ma = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_multi_arr, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_ma == "2" and "CHAIN step 1 action" in e_ma, "validate_human_e2e_report catches repo path after leading arrow in CHAIN action")

    under_wt = os.path.join(tmp_root, "v34__under_wt")
    os.makedirs(under_wt, exist_ok=True)
    rep_under = os.path.join(tmp_root, "rep-under-wt.md")
    open(rep_under, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. [Action] python3 {under_wt}/app.py -> [Observed] ok\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile\nVERDICT: VERIFIED\n"
    )
    c_un, e_un = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_under, [under_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_un == "2" and "CHAIN step 1 action" in e_un, "validate_human_e2e_report catches double-underscore worktree path in raw CHAIN action")

    rep_fence_act = os.path.join(tmp_root, "rep-fence-act.md")
    open(rep_fence_act, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. [Action] Run CLI\n```bash\npython3 {fake_wt}/app.py\n```\n   -> [Observed] ok\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile\nVERDICT: VERIFIED\n"
    )
    c_fa, e_fa = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_fence_act, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_fa == "2" and "CHAIN step 1 action" in e_fa, "validate_human_e2e_report catches worktree path inside fenced CHAIN action block")

    rep_bold_obs = os.path.join(tmp_root, "rep-bold-obs.md")
    open(rep_bold_obs, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. **[Action]** /tmp/bin/demo-cli run -> **[Observed]** Traceback at {fake_wt}/app.py:12 -> exit 1\n"
        f"2. [Action] /tmp/bin/demo-cli retry -> [**Observed**] Traceback at {fake_wt}/app.py:14\n"
        "READBACK: N/A\nEVIDENCE: stderr log\nNOT_CHECKED: mobile\nVERDICT: NOT_VERIFIED\n"
    )
    assert_eq(he_mod.validate_human_e2e_report(rep_bold_obs, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger)["verdict"], "NOT_VERIFIED", "bold **[Observed]** and [**Observed**] with observed traceback are not false-rejected")

    rep_md_arr = os.path.join(tmp_root, "rep-md-arrow.md")
    open(rep_md_arr, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. [Action] python3 {under_wt}/app.py -**> [Observed] ok\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile\nVERDICT: VERIFIED\n"
    )
    c_mda, e_mda = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_md_arr, [under_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_mda == "2" and "CHAIN step 1 action" in e_mda, "markdown-split arrow -**> still catches raw double-underscore worktree path")

    rep_combo_arr = os.path.join(tmp_root, "rep-combo-arr.md")
    open(rep_combo_arr, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. [Action] Open Menu -> python3 {under_wt}/app.py -**> [Observed] ok\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile\nVERDICT: VERIFIED\n"
    )
    c_cmb, e_cmb = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_combo_arr, [under_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_cmb == "2" and "CHAIN step 1 action" in e_cmb, "leading arrow + markdown-split -**> [Observed] still catches raw double-underscore path")

    rep_dup_obs = os.path.join(tmp_root, "rep-dup-obs.md")
    open(rep_dup_obs, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        f"BUILD_OR_ENV: local\nCHAIN:\n1. [Action] echo '-> [Observed] x' && python3 {fake_wt}/app.py -> [Observed] ok\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile\nVERDICT: VERIFIED\n"
    )
    c_do, e_do = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_dup_obs, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_do == "2" and "ambiguous" in e_do, "duplicate -> [Observed] markers in a single CHAIN step are rejected")

    rep_ambig_arr = os.path.join(tmp_root, "rep-ambig-arr.md")
    open(rep_ambig_arr, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        "BUILD_OR_ENV: local\nCHAIN:\n1. Open Menu -> Click Buy -> Order saved\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile\nVERDICT: VERIFIED\n"
    )
    c_am, e_am = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_ambig_arr, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_am == "2" and "[Observed]" in e_am, "ambiguous multi-arrow CHAIN step without [Observed] marker is rejected cleanly")

    rep_ws_obs = os.path.join(tmp_root, "rep-ws-obs.md")
    open(rep_ws_obs, "w", encoding="utf-8", newline="\n").write(
        "REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: he2e-123456789abc\nSURFACE: cli\nENTRYPOINT: /tmp/bin/demo-cli\n"
        "BUILD_OR_ENV: local\nCHAIN:\n1. [ Action ] click -> [ Observed ]\n"
        "READBACK: ok\nEVIDENCE: ok\nNOT_CHECKED: mobile\nVERDICT: VERIFIED\n"
    )
    c_wso, e_wso = _expect_fail_stderr(lambda: he_mod.validate_human_e2e_report(rep_ws_obs, [fake_wt, fake_repo], "he2e-123456789abc", expected_surface="cli", ledger_dir=fake_ledger))
    assert_true(c_wso == "2" and "concrete action and observation" in e_wso, "padded [ Observed ] with empty observation is rejected")

    mid_env = " ".join(f"VAR{i}=abcdef0123456789" for i in range(12))
    huge_env = " ".join(f"H{i}=0123456789abcdef" for i in range(70))
    cmds = ev_mod.extract_neutral_e2e_commands(
        [
            {"kind": "check", "command": "pytest tests/unit", "status": "VERIFIED"},
            {"kind": "e2e", "command": f"env TRIAD_LEDGER_FILE=/tmp/x.tsv python3 -B {fake_wt}/tests/e2e.py --ledger {fake_ledger} -- Status: DONE _VERIFIED_FIXED_ __state.json__ **ledger**/state.json {fake_wt}.bak/keep.py", "status": "VERIFIED"},
            {"kind": "e2e", "command": f"env TRIAD_LEDGER_FILE=/tmp/x.tsv python3 -B {fake_wt}/tests/e2e.py --ledger {fake_ledger} -- Status: DONE _VERIFIED_FIXED_ __state.json__ **ledger**/state.json {fake_wt}.bak/keep.py", "status": "VERIFIED"},
            {"kind": "e2e", "command": f"sh -c '{mid_env}; exit 0 # pytest tests/real_e2e.py'", "status": "VERIFIED"},
            {"kind": "e2e", "command": f"env {huge_env} pytest tests/unit_only.py", "status": "VERIFIED"},
        ],
        worktree_dir=fake_wt,
        ledger_dir=fake_ledger,
    )
    assert_eq(len(cmds), 3, "extract_neutral_e2e_commands deduplicates and keeps only e2e receipts")
    assert_true(
        "<repo>/tests/e2e.py" in cmds[0] and f"{fake_wt}.bak/keep.py" in cmds[0]
        and "TRIAD_LEDGER_FILE" not in cmds[0] and "Status: DONE" not in cmds[0]
        and "VERIFIED_FIXED" not in cmds[0] and "state.json" not in cmds[0],
        "extract_neutral_e2e_commands scrubs TRIAD_LEDGER_FILE, Status: DONE, md-hidden ledger/state.json anchors, and preserves <wt>.bak boundary",
    )
    assert_true("; exit 0 #" in cmds[1] and "tests/real_e2e.py" in cmds[1], "medium 300-char command is preserved in full without hiding middle short-circuit")
    assert_true("[TRUNCATED]" in cmds[2] and "tests/unit_only.py" in cmds[2], "huge >1024-char command emits explicit [TRUNCATED] marker and preserves trailing test path")

    full_with_cmd = hf_mod.render_full_handoff("INITIAL_FULL", fake_wt, e2e_commands=cmds)
    assert_true("Recorded E2E Command(s)" in full_with_cmd and "<repo>/tests/e2e.py" in full_with_cmd and "VERIFIED" not in full_with_cmd and "EXIT_CODE" not in full_with_cmd, "render_full_handoff injects neutral status-free E2E command list")
    hf_file = os.path.join(tmp_root, "v34-full-handoff.md")
    open(hf_file, "w", encoding="utf-8", newline="\n").write(full_with_cmd)
    assert_eq(hf_mod.scan_handoff(hf_file, "full", ledger_dir=fake_ledger, worktree_dir=fake_wt), [], "full handoff with sanitized TRIAD_LEDGER_FILE + Status: DONE + ledger/state.json + long E2E commands passes scan_handoff")

    from lib import triad_receipts as tr_mod
    taint_dir = os.path.join(tmp_root, "taint-artifact-check")
    os.makedirs(taint_dir, exist_ok=True)
    tr_mod.save_receipts(taint_dir, [
        {"name": "unit-bad", "kind": "check", "tree": "a" * 40, "pre_build_gen": 2, "status": "NOT_VERIFIED", "mode": "command", "exit_code": 1},
        {"name": "qa-1", "kind": "qa", "tree": "a" * 40, "pre_build_gen": 1, "status": "NOT_VERIFIED", "mode": "record-only"},
        {"name": "qa-1", "kind": "qa", "tree": "a" * 40, "pre_build_gen": 2, "status": "VERIFIED", "mode": "record-only"},
        {"name": "e2e-1", "kind": "e2e", "tree": "a" * 40, "pre_build_gen": 2, "status": "VERIFIED", "mode": "command", "exit_code": 0},
        {"name": "e2e-2", "kind": "e2e", "tree": "a" * 40, "pre_build_gen": 2, "status": "NOT_VERIFIED", "mode": "command", "exit_code": 1},
    ])
    t_art, _, _ = ev_mod.resolve_ledger_artifact_and_notes(taint_dir, {"qa_required": True}, "a" * 40, "waived", 2, "fp1", False, "", "")
    assert_eq(t_art, "none", "resolve_ledger_artifact_and_notes never marks tainted unit/qa/e2e dimensions or failed waived e2e as valid")
    bad_t_claims = ("qa", "unit", "e2e:waived", "human-e2e:waived", "browser-e2e", "foo:waived", "cli")
    assert_eq(len(bad_t_claims), 7, "bad_t_claims non-empty")
    for bad_t in bad_t_claims:
        c_te, _ = _expect_fail_stderr(lambda bt=bad_t: ev_mod.resolve_ledger_artifact_and_notes(taint_dir, {"qa_required": True}, "a" * 40, "waived", 2, "fp1", False, bt, ""))
        assert_eq(c_te, "2", f"resolve_ledger_artifact_and_notes rejects forged/tainted/none claim {bad_t!r}")
    drift_art, _, _ = ev_mod.resolve_ledger_artifact_and_notes(taint_dir, {}, "a" * 40, "local_e2e", 2, "fp1", False, "", "", live_inconsistent=True)
    assert_eq(drift_art, "ro-drifted", "resolve_ledger_artifact_and_notes reports ro-drifted on uncommitted RO drift")
    c_dr_cli, _ = _expect_fail_stderr(lambda: ev_mod.resolve_ledger_artifact_and_notes(taint_dir, {}, "a" * 40, "local_e2e", 2, "fp1", False, "cli", "", live_inconsistent=True))
    assert_eq(c_dr_cli, "2", "resolve_ledger_artifact_and_notes rejects positive claim 'cli' on ro-drifted tree")
    clean_def_dir = os.path.join(tmp_root, "clean-deferred-check")
    os.makedirs(clean_def_dir, exist_ok=True)
    tr_mod.save_receipts(clean_def_dir, [{"name": "unit-ok", "kind": "check", "tree": "b" * 40, "pre_build_gen": 1, "status": "VERIFIED", "mode": "command", "exit_code": 0}])
    d_def, _, _ = ev_mod.resolve_ledger_artifact_and_notes(clean_def_dir, {}, "b" * 40, "deferred_qa", 1, "fp1", False, "", "")
    assert_eq(d_def, "unit+e2e:deferred", "default deferred_qa tree derives unit+e2e:deferred before QA")
    d_ok, _, _ = ev_mod.resolve_ledger_artifact_and_notes(clean_def_dir, {}, "b" * 40, "deferred_qa", 1, "fp1", False, "unit+e2e:deferred", "")
    assert_eq(d_ok, "unit+e2e:deferred", "clean deferred_qa tree accepts unit+e2e:deferred")
    tr_mod.save_receipts(clean_def_dir, [
        {"name": "unit-ok", "kind": "check", "tree": "b" * 40, "pre_build_gen": 1, "status": "VERIFIED", "mode": "command", "exit_code": 0},
        {"name": "qa-ok", "kind": "qa", "tree": "b" * 40, "pre_build_gen": 1, "status": "VERIFIED", "mode": "record-only"},
    ])
    d_after_qa, _, _ = ev_mod.resolve_ledger_artifact_and_notes(clean_def_dir, {}, "b" * 40, "deferred_qa", 1, "fp1", False, "", "")
    assert_eq(d_after_qa, "unit+qa", "deferred_qa tree clears e2e:deferred once QA is VERIFIED")
    c_def_after_qa, _ = _expect_fail_stderr(lambda: ev_mod.resolve_ledger_artifact_and_notes(clean_def_dir, {}, "b" * 40, "deferred_qa", 1, "fp1", False, "unit+e2e:deferred", ""))
    assert_eq(c_def_after_qa, "2", "e2e:deferred is rejected once QA is VERIFIED")
    c_def_drift, e_def_drift = _expect_fail_stderr(lambda: ev_mod.resolve_ledger_artifact_and_notes(clean_def_dir, {}, "b" * 40, "deferred_qa", 1, "fp1", False, "e2e:deferred", "", live_inconsistent=True))
    assert_true(c_def_drift == "2" and "ro-drifted" in e_def_drift, "clean deferred_qa tree rejects e2e:deferred when live_inconsistent=True")
    c_def_fail, _ = _expect_fail_stderr(lambda: ev_mod.resolve_ledger_artifact_and_notes(taint_dir, {}, "a" * 40, "deferred_qa", 2, "fp1", False, "e2e:deferred", ""))
    assert_eq(c_def_fail, "2", "e2e:deferred is rejected when a failing e2e receipt exists on tree")

    waive_only_dir = os.path.join(tmp_root, "waive-only-check")
    os.makedirs(waive_only_dir, exist_ok=True)
    tr_mod.save_receipts(waive_only_dir, [{"name": "unit-fail", "kind": "check", "tree": "c" * 40, "pre_build_gen": 1, "status": "NOT_VERIFIED", "mode": "command", "exit_code": 1}])
    wo_art, _, _ = ev_mod.resolve_ledger_artifact_and_notes(waive_only_dir, {"human_e2e_skip_reason": "docs only"}, "c" * 40, "waived", 1, "fp1", True, "", "")
    assert_eq(wo_art, "e2e:waived+human-e2e:waived", "waiver-only tree with failed unit derives only active waivers")
    wo_bad = ("cli", "http-trace", "browser", "unit", "e2e", "human-e2e")
    assert_eq(len(wo_bad), 6, "wo_bad non-empty")
    for tok in wo_bad:
        c_wb, _ = _expect_fail_stderr(lambda t=tok: ev_mod.resolve_ledger_artifact_and_notes(waive_only_dir, {"human_e2e_skip_reason": "docs only"}, "c" * 40, "waived", 1, "fp1", True, t, ""))
        assert_eq(c_wb, "2", f"waiver-only tree rejects unbacked artifact token {tok!r}")
    wo_sub, _, _ = ev_mod.resolve_ledger_artifact_and_notes(waive_only_dir, {"human_e2e_skip_reason": "docs only"}, "c" * 40, "waived", 1, "fp1", True, "e2e:waived", "")
    assert_eq(wo_sub, "e2e:waived+human-e2e:waived", "waiver-only tree preserves all active waivers")

    att_dir = os.path.join(tmp_root, "attested-check")
    os.makedirs(att_dir, exist_ok=True)
    tr_mod.save_receipts(att_dir, [{"name": "eyeball", "kind": "check", "tree": "d" * 40, "pre_build_gen": 1, "status": "VERIFIED", "mode": "record-only"}])
    assert_eq(ev_mod.resolve_ledger_artifact_and_notes(att_dir, {}, "d" * 40, "waived", 1, "fp1", True, "", "")[0], "check:attested+e2e:waived+human-e2e:waived", "record-only check derives check:attested instead of unit")
    assert_eq(_expect_fail_stderr(lambda: ev_mod.resolve_ledger_artifact_and_notes(att_dir, {}, "d" * 40, "waived", 1, "fp1", True, "unit", ""))[0], "2", "record-only check rejects --verify-artifact unit")
    assert_true(he_mod.report_has_nonfenced_not_verified("```txt\nVERDICT: ❌ NOT_VERIFIED\n".encode("utf-8")) and not he_mod.report_has_nonfenced_not_verified(b"```txt\nVERDICT: NOT_VERIFIED\n```\nVERDICT: VERIFIED\n"), "report_has_nonfenced_not_verified handles unclosed crash tail with deco and ignores closed fenced verdicts")
    he_no_ro = tr_mod.evaluate_human_e2e([
        {"kind": "human_e2e", "tree": "1" * 40, "ro_fp": "fp1", "journey_id": "he2e-000000000001", "surface": "browser", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": "1" * 40, "ro_fp": "fp1", "journey_id": "he2e-000000000001", "surface": "browser", "status": "NOT_VERIFIED"},
        {"kind": "human_e2e", "tree": "2" * 40, "ro_fp": "fp2", "journey_id": "he2e-000000000002", "retest_of": "he2e-000000000001", "surface": "browser", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": "2" * 40, "ro_fp": "fp2", "journey_id": "he2e-000000000002", "retest_of": "he2e-000000000001", "surface": "browser", "status": "VERIFIED"},
    ], "2" * 40, ro_fp="")
    assert_eq([r["journey_id"] for r in he_no_ro["unmet_obligations"]], ["he2e-000000000001"], "evaluate_human_e2e keeps NOT_VERIFIED unmet when ro_fp is empty")
    he_orph_same = tr_mod.evaluate_human_e2e([
        {"kind": "human_e2e", "tree": "1" * 40, "ro_fp": "fp1", "journey_id": "he2e-000000000011", "surface": "browser", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": "1" * 40, "ro_fp": "fp2", "journey_id": "he2e-000000000012", "retest_of": "he2e-000000000011", "surface": "browser", "status": "DISPATCHED"},
        {"kind": "human_e2e", "tree": "1" * 40, "ro_fp": "fp2", "journey_id": "he2e-000000000012", "retest_of": "he2e-000000000011", "surface": "browser", "status": "VERIFIED"},
    ], "1" * 40, ro_fp="fp2")
    assert_eq(([r["journey_id"] for r in he_orph_same["unmet_obligations"]], [r["journey_id"] for r in he_orph_same["tainted"]]), (["he2e-000000000011"], ["he2e-000000000011"]), "orphaned unclosed DISPATCHED taints the same tree and cannot close via ro_fp rotation")
    orph_dir = os.path.join(tmp_root, "orph-taint-check")
    os.makedirs(orph_dir, exist_ok=True)
    tr_mod.save_receipts(orph_dir, [{"kind": "human_e2e", "tree": "1" * 40, "ro_fp": "fp1", "journey_id": "he2e-000000000011", "surface": "browser", "status": "DISPATCHED"}])
    g_orph = tr_mod.evaluate_final_commit_gate(orph_dir, "1" * 40, ro_fp="fp2", pre_build_gen=1)
    assert_true((not g_orph["ok"]) and g_orph["block_code"] == "human_e2e_tainted" and "producing a new tree" in g_orph["block_message"], "same-tree orphaned DISPATCHED reports human_e2e_tainted directing a new tree")
    emp_id_dir = os.path.join(tmp_root, "emp-jid-check")
    os.makedirs(emp_id_dir, exist_ok=True)
    tr_mod.save_receipts(emp_id_dir, [{"kind": "human_e2e", "tree": "1" * 40, "ro_fp": "fp1", "journey_id": "", "surface": "browser", "status": "NOT_VERIFIED"}])
    g_emp = tr_mod.evaluate_final_commit_gate(emp_id_dir, "2" * 40, ro_fp="fp2", pre_build_gen=1)
    assert_true(not g_emp["ok"] and "--retest <JOURNEY_ID>" in g_emp["block_message"], "empty journey_id in unmet obligation falls back cleanly to <JOURNEY_ID>")


def _test_v34_cli_lineage_abandon_ledger_r1(tmp_root):
    repo = os.path.join(tmp_root, "v34-hardening-repo")
    ext_tsv = os.path.join(tmp_root, "v34-ledger.tsv")
    os.makedirs(repo)
    assert_eq(run(["git", "init", "-b", "main"], cwd=repo).returncode, 0, "git init v34 repo")
    for k, v in [("user.email", "t@example.com"), ("user.name", "T"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")]:
        run(["git", "config", k, v], cwd=repo)
    open(os.path.join(repo, "app.py"), "w", encoding="utf-8", newline="\n").write("V = 1\n")
    run(["git", "add", "."], cwd=repo)
    assert_eq(git_commit(repo, "-m", "init").returncode, 0, "commit v34 repo")

    init = json.loads(run([TRIAD, "init", repo, "v34-lineage", "--goal", "Verify retest lineage and final tree closure", "--json"], env={"TRIAD_LEDGER_FILE": ext_tsv}).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    open(allowed, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("V = 2\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "v34 R1 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-check", "--", *TRUE_CMD]).returncode, 0, "v34 R1 unit")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "e2e-check", "--", *TRUE_CMD]).returncode, 0, "v34 R1 e2e")
    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--json"]).stdout)
    t1 = p1["REVIEWED_TREE"]
    hf1_txt = open(p1["HANDOFF_FULL"], encoding="utf-8").read()
    assert_true("Recorded E2E Command(s)" in hf1_txt and "-c pass" in hf1_txt and "VERIFIED" not in hf1_txt, "R1 INITIAL_FULL exposes neutral E2E command string without status")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "v34 R1 check-handoff clean")
    open(p1["HANDOFF_FULL"], "w", encoding="utf-8", newline="\n").write(hf1_txt.replace("-c pass", "pytest tests/e2e"))
    r_tamper = run([TRIAD, "check-handoff", "--ledger", ledger])
    assert_true(r_tamper.returncode == 2 and "canonical rendering" in r_tamper.stderr, "tampering with neutral E2E command list in HANDOFF_FULL fails canonical check")
    open(p1["HANDOFF_FULL"], "w", encoding="utf-8", newline="\n").write(hf1_txt)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "v34 R1 verify-ro")

    j_par1 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--surface", "browser", "--outcome", "User submits order end-to-end", "--entry", "https://shop.example.test/order", "--json"]).stdout)
    j_par2 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--surface", "cli", "--outcome", "CLI lists created orders", "--entry", "shop-cli list", "--json"]).stdout)
    r_retest_open = run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", j_par1["JOURNEY_ID"]])
    assert_true(r_retest_open.returncode == 2 and "active open" in r_retest_open.stderr, "prepare-human-e2e --retest rejects active open dispatch")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon"]).returncode, 2, "--abandon requires concrete --reason")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--reason", "N/A"]).returncode, 2, "--abandon rejects N/A placeholder reason")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--reason", "crashed", "--report", j_par1["REPORT_PATH"]]).returncode, 2, "--abandon forbids --report")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--reason", "crashed", "--status", "VERIFIED"]).returncode, 2, "--abandon forbids --status VERIFIED")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--reason", "crashed", "--status", "INCONCLUSIVE"]).returncode, 2, "--abandon forbids --status INCONCLUSIVE")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--reason", "orphan"]).returncode, 2, "--reason rejected without --abandon")
    r_ambig_ab = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--reason", "browser subagent timed out"])
    assert_true(r_ambig_ab.returncode == 2 and "--journey" in r_ambig_ab.stderr, "--abandon requires --journey when multiple dispatches are open")
    j_par3 = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--surface", "cli", "--outcome", "CLI secondary smoke", "--entry", "shop-cli info", "--json"]).stdout)
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("CRASH_DIRT = 1\n")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 3, "transient dirty write revokes ro_verified_tree")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8", newline="\n").write("V = 1\nV = 2\n")
    os.unlink(j_par2["HANDOFF_HUMAN_E2E"])
    os.unlink(j_par3["HANDOFF_HUMAN_E2E"])
    open(j_par2["REPORT_PATH"], "w", encoding="utf-8", newline="\n").write(f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {j_par2['JOURNEY_ID']}\nCHAIN:\n1. [Action] started cli")
    r_ab = json.loads(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--journey", j_par2["JOURNEY_ID"], "--reason", "cli subagent crashed mid-report", "--json"]).stdout)
    assert_eq((r_ab["VERIFY_STATUS"], r_ab["ABANDONED"], r_ab["STEPS_COUNT"]), ("INCONCLUSIVE", True, 0), "--abandon recovers truncated report even when sibling handoff also missing")
    r_ab3 = json.loads(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--journey", j_par3["JOURNEY_ID"], "--reason", "second cli tester crashed before writing report", "--json"]).stdout)
    assert_eq((r_ab3["VERIFY_STATUS"], r_ab3["ABANDONED"]), ("INCONCLUSIVE", True), "second parallel crash --abandon with missing report and missing handoff avoids mutual deadlock")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro cleanly re-locks RO once both crashed dispatches are abandoned")
    ab_rec = [r for r in json.loads(open(os.path.join(ledger, "verify-receipts.json"), encoding="utf-8").read()) if r.get("journey_id") == j_par2["JOURNEY_ID"] and r.get("abandoned")][-1]
    assert_true(bool(ab_rec.get("partial_report_sha256")) and ab_rec.get("partial_report_path") == os.path.realpath(j_par2["REPORT_PATH"]), "--abandon preserves partial_report_path and partial_report_sha256 for crash forensics")

    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("INC_DRIFT = 1\n")
    r_inc_dr = json.loads(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", os.path.join(tmp_root, "v34-inc-drift.tsv"), "--json"]).stdout)
    assert_eq((r_inc_dr["VERIFY_STATUS"], r_inc_dr["VERIFY_ARTIFACT"]), ("INCONCLUSIVE", "ro-drifted"), "INCONCLUSIVE tree with live RO drift derives ro-drifted artifact")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "INCONCLUSIVE live drift revokes ro_verified_tree")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8", newline="\n").write("V = 1\nV = 2\n")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "restore clean T1 after INCONCLUSIVE live drift test")

    write_human_e2e_report(j_par1["REPORT_PATH"], j_par1["JOURNEY_ID"], verdict="NOT_VERIFIED", surface="browser")
    r_ab_done = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--journey", j_par1["JOURNEY_ID"], "--reason", "pretend crash"])
    assert_true(r_ab_done.returncode == 2 and "completed report with VERDICT: NOT_VERIFIED already exists" in r_ab_done.stderr, "--abandon refuses to discard an existing completed NOT_VERIFIED report on disk")
    r_cr_open = run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full"])
    assert_true(r_cr_open.returncode == 2 and j_par1["JOURNEY_ID"] in r_cr_open.stderr, "same-tree prepare-cr refuses to orphan active dispatch with completed NOT_VERIFIED report")
    r_pb_open = run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "p9"])
    assert_true(r_pb_open.returncode == 2 and j_par1["JOURNEY_ID"] in r_pb_open.stderr, "pre-build refuses to orphan active dispatch on frozen tree")
    open(j_par1["REPORT_PATH"], "w", encoding="utf-8", newline="\n").write(f"REPORT_SCHEMA: human-e2e/v1\nJOURNEY_ID: {j_par1['JOURNEY_ID']}\nSURFACE: browser\nENTRYPOINT: https://shop.example.test\nBUILD_OR_ENV: local\nCHAIN:\n1. Open cart -> click Pay -> HTTP 500\nREADBACK: N/A\nEVIDENCE: 500\nNOT_CHECKED: mobile\nVERDICT: NOT_VERIFIED\n")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1]).returncode, 2, "normal record-human-e2e rejects malformed multi-arrow NOT_VERIFIED report")
    r_ab_nv = run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t1, "--abandon", "--journey", j_par1["JOURNEY_ID"], "--reason", "tester wrote multi-arrow step", "--json"])
    assert_true(r_ab_nv.returncode == 0 and "WARN:" in r_ab_nv.stderr and "[Observed]" in r_ab_nv.stderr, "abandoning malformed NOT_VERIFIED report prints swallowed schema error warning")
    ab_nv_out = json.loads(r_ab_nv.stdout)
    assert_eq((ab_nv_out["VERIFY_STATUS"], ab_nv_out["ABANDONED"], ab_nv_out["HUMAN_E2E_REQUIRED"], bool(ab_nv_out.get("PARTIAL_REPORT_SHA256"))), ("NOT_VERIFIED", True, True, True), "--abandon preserves NOT_VERIFIED taint and partial digest on malformed negative report")
    r_same_taint_re = run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", j_par1["JOURNEY_ID"]])
    assert_true(r_same_taint_re.returncode == 2 and "tainted REVIEWED_TREE" in r_same_taint_re.stderr, "--retest fast-fails on already tainted REVIEWED_TREE")
    def _retest_ok(tree_sha, parent_jid, surface):
        rj = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", parent_jid, "--json"]).stdout)
        write_human_e2e_report(rj["REPORT_PATH"], rj["JOURNEY_ID"], verdict="VERIFIED", surface=surface)
        assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", tree_sha]).returncode, 0, f"retest {parent_jid} VERIFIED on {tree_sha[:8]}")
        return rj

    r_ab_cli_retest = _retest_ok(t1, j_par2["JOURNEY_ID"], "cli")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "v34 R2 snapshot-pre-fix")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("V = 3\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "v34 R2 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-r2", "--", *TRUE_CMD]).returncode, 0, "v34 R2 unit")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "e2e-r2", "--", *TRUE_CMD]).returncode, 0, "v34 R2 e2e")
    p2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--json"]).stdout)
    t2 = p2["REVIEWED_TREE"]
    fill_slots(p2["HANDOFF_FOCUSED"], "P1A: fixed order submit bug")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "v34 R2 check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "v34 R2 verify-ro")

    r_bad_surf = run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", j_par1["JOURNEY_ID"], "--surface", "cli"])
    assert_true(r_bad_surf.returncode == 2 and "inherits surface" in r_bad_surf.stderr, "--retest forbids switching surface")
    r_bad_out = run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", j_par1["JOURNEY_ID"], "--outcome", "Home page loads"])
    assert_true(r_bad_out.returncode == 2 and "inherits original outcome" in r_bad_out.stderr, "--retest forbids weakening outcome")

    j_easy = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--surface", "browser", "--outcome", "Home page loads", "--entry", "https://shop.example.test", "--json"]).stdout)
    write_human_e2e_report(j_easy["REPORT_PATH"], j_easy["JOURNEY_ID"], verdict="VERIFIED", surface="browser")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t2]).returncode, 0, "record unrelated lighter browser journey on T2")
    r_easy_blk = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: easier journey swap", "--skip-external-review", "--skip-reason", "test"])
    assert_true(r_easy_blk.returncode == 2 and j_par1["JOURNEY_ID"] in r_easy_blk.stderr and "--retest" in r_easy_blk.stderr, "unrelated lighter same-surface journey CANNOT clear failed NOT_VERIFIED obligation")

    j_t2_retest = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--retest", j_par1["JOURNEY_ID"], "--json"]).stdout)
    assert_eq((j_t2_retest["SURFACE"], j_t2_retest["RETEST_OF"]), ("browser", j_par1["JOURNEY_ID"]), "--retest inherits surface and records RETEST_OF")
    write_human_e2e_report(j_t2_retest["REPORT_PATH"], j_t2_retest["JOURNEY_ID"], verdict="VERIFIED", surface="browser")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t2]).returncode, 0, "record T2 browser retest VERIFIED")
    r_t2_inc_blk = run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: stale inconclusive pass", "--skip-external-review", "--skip-reason", "test"])
    assert_true(r_t2_inc_blk.returncode == 2 and j_par2["JOURNEY_ID"] in r_t2_inc_blk.stderr, "T1 INCONCLUSIVE passed only on T1 still requires final-candidate closure on T2")
    j_t2_cli = _retest_ok(t2, r_ab_cli_retest["JOURNEY_ID"], "cli")
    j_t2_cli3 = _retest_ok(t2, j_par3["JOURNEY_ID"], "cli")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "--dry-run", "-m", "feat: t2 ok", "--skip-external-review", "--skip-reason", "test"]).returncode, 0, "T2 commit clears after all failed/inconclusive lineages verify on T2")

    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t2, "--reviewer", "opus", "--verdict", "CHANGES_REQUIRED", "--disposition", "ADOPTED", "--reason", "real edge bug"]).returncode, 0, "record ADOPTED ext review on T2")
    assert_eq(run([TRIAD, "next-gpt-cycle", "--ledger", ledger]).returncode, 0, "start ext cycle 2 producing T3")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8", newline="\n").write("V = 4\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "v34 T3 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "unit-t3", "--", *TRUE_CMD]).returncode, 0, "v34 T3 unit")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "e2e-t3", "--", *TRUE_CMD]).returncode, 0, "v34 T3 e2e")
    p3 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--json"]).stdout)
    t3 = p3["REVIEWED_TREE"]
    fill_slots(p3["HANDOFF_FOCUSED"], "G1: fixed opus edge bug")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "v34 T3 check-handoff")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "v34 T3 verify-ro")

    j_t3_cli = json.loads(run([TRIAD, "prepare-human-e2e", "--ledger", ledger, "--surface", "cli", "--outcome", "CLI smoke only", "--entry", "shop-cli --version", "--json"]).stdout)
    write_human_e2e_report(j_t3_cli["REPORT_PATH"], j_t3_cli["JOURNEY_ID"], verdict="VERIFIED", surface="cli")
    assert_eq(run([TRIAD, "record-human-e2e", "--ledger", ledger, "--tree", t3]).returncode, 0, "record T3 cli-only VERIFIED")
    assert_eq(run([TRIAD, "record-ext-review", "--ledger", ledger, "--tree", t3, "--reviewer", "opus", "--verdict", "APPROVED"]).returncode, 0, "opus APPROVED on T3")
    st_t3 = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(st_t3["HUMAN_E2E_STATUS"], "RETEST_REQUIRED:browser,cli", "stale T2 passes do NOT clear T1 browser/cli obligations on T3")
    r_stale_t3 = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: stale tree bypass"])
    assert_true(r_stale_t3.returncode == 2 and j_par1["JOURNEY_ID"] in r_stale_t3.stderr, "T3 commit BLOCKED when prior browser NOT_VERIFIED was only verified on abandoned T2")

    _retest_ok(t3, j_t2_retest["JOURNEY_ID"], "browser")
    _retest_ok(t3, j_t2_cli["JOURNEY_ID"], "cli")
    _retest_ok(t3, j_t2_cli3["JOURNEY_ID"], "cli")
    c_zero = json.loads(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: zero-waiver full gate commit", "--json"]).stdout)
    assert_eq((c_zero["EXT_REVIEW_GATE"]["skipped"], c_zero["HUMAN_E2E_GATE"]["skipped"]), (False, False), "zero-waiver bare commit succeeds with both Human-E2E and ext review genuinely cleared")
    r_late_v = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "late-e2e", "--", *TRUE_CMD])
    assert_true(r_late_v.returncode == 2 and "already committed" in r_late_v.stderr, "verify refuses late receipt writes after commit")
    sealed_cmds = ("pre-build", "prepare-cr", "next-gpt-cycle")
    assert_eq(len(sealed_cmds), 3, "sealed_cmds non-empty")
    for sub in sealed_cmds:
        r_seal = run([TRIAD, sub, "--ledger", ledger])
        assert_true(r_seal.returncode == 2 and "already committed" in r_seal.stderr, f"{sub} refuses mutation on already committed ledger")
    r_led_cli = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-artifact", "cli"])
    assert_true(r_led_cli.returncode == 2 and "not backed" in r_led_cli.stderr, "full verified ledger rejects free-text 'cli' artifact override")
    r_led_full = json.loads(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--json"]).stdout)
    assert_eq((r_led_full["VERIFY_STATUS"], r_led_full["VERIFY_ARTIFACT"]), ("VERIFIED", "unit+e2e+human-e2e"), "record-ledger auto-derives unit+e2e+human-e2e from real receipts")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--bind-branch", "feat/v34-lineage-ok"]).returncode, 0, "cleanup v34 lineage worktree")

    init_w = json.loads(run([TRIAD, "init", repo, "v34-waive-audit", "--goal", "Docs waiver honesty", "--json"], env={"TRIAD_LEDGER_FILE": ext_tsv}).stdout)
    lw, wtw, aw = init_w["LEDGER_DIR"], init_w["WORKTREE_DIR"], init_w["ALLOWED_FILES_FILE"]
    open(aw, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wtw, "app.py"), "a", encoding="utf-8", newline="\n").write("W = 1\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", lw]).returncode, 0, "v34 waiver pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", lw, "--name", "unit", "--", *TRUE_CMD]).returncode, 0, "v34 waiver unit")
    pw = json.loads(run([TRIAD, "prepare-cr", "--ledger", lw, "--scope", "full", "--allow-no-e2e", "--json"]).stdout)
    assert_true("(none recorded)" in open(pw["HANDOFF_FULL"], encoding="utf-8").read(), "prepare-cr --allow-no-e2e renders neutral (none recorded) in HANDOFF_FULL")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", lw]).returncode, 0, "v34 waiver verify-ro")
    assert_eq(run([TRIAD, "verify", "--ledger", lw, "--e2e", "--name", "post-cr-spoof", "--", *TRUE_CMD]).returncode, 0, "post-cr verify --e2e records receipt")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", lw, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "post-cr verify --e2e revokes ro_verified_tree")
    r_post_e2e_ro = run([TRIAD, "verify-ro", "--ledger", lw])
    assert_true(r_post_e2e_ro.returncode == 2 and "canonical rendering" in r_post_e2e_ro.stderr, "post-cr verify --e2e blocks verify-ro until prepare-cr refreshes HANDOFF_FULL")
    r_post_e2e_led = json.loads(run([TRIAD, "record-ledger", "--ledger", lw, "--ledger-file", os.path.join(tmp_root, "v34-post-e2e.tsv"), "--json"]).stdout)
    assert_eq((r_post_e2e_led["VERIFY_STATUS"], r_post_e2e_led["VERIFY_ARTIFACT"]), ("INCONCLUSIVE", "ro-drifted"), "post-cr unreviewed verify --e2e cannot smuggle e2e artifact or erase e2e:waived")
    pw_ref = json.loads(run([TRIAD, "prepare-cr", "--ledger", lw, "--scope", "full", "--json"]).stdout)
    assert_true("-c pass" in open(pw_ref["HANDOFF_FULL"], encoding="utf-8").read(), "refreshed prepare-cr exposes post-cr verify --e2e command in HANDOFF_FULL")
    assert_eq(run([TRIAD, "pre-build", "--ledger", lw, "--round", "1", "--batch", "p1"]).returncode, 0, "v34 waiver controlled reset pre-build after post-cr e2e check")
    assert_eq(run([TRIAD, "verify", "--ledger", lw, "--name", "unit", "--", *TRUE_CMD]).returncode, 0, "v34 waiver unit after fresh pre-build")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", lw, "--scope", "full", "--allow-no-e2e"]).returncode, 0, "v34 waiver prepare-cr after fresh pre-build")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", lw]).returncode, 0, "v34 waiver verify-ro after fresh pre-build")
    open(os.path.join(wtw, "app.py"), "a", encoding="utf-8", newline="\n").write("DRIFT = 1\n")
    head_sha = run(["git", "-C", repo, "rev-parse", "HEAD"]).stdout.strip()
    r_drift_sha = run([TRIAD, "record-ledger", "--ledger", lw, "--ledger-file", ext_tsv, "--commit-sha", head_sha, "--verify-artifact", "unit"])
    assert_eq(r_drift_sha.returncode, 2, "manual --commit-sha on uncommitted drifted task still enforces live RO drift and rejects unit")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", lw, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "record-ledger revokes ro_verified_tree on live drift even with manual --commit-sha")
    open(os.path.join(wtw, "app.py"), "w", encoding="utf-8", newline="\n").write("V = 1\nW = 1\n")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", lw]).returncode, 0, "restore clean worktree and re-verify RO")
    assert_eq(run([TRIAD, "commit", "--ledger", lw, "-m", "docs: waived", "--skip-external-review", "--skip-reason", "offline", "--skip-human-e2e", "Pure docs refactor approved by user"]).returncode, 0, "v34 waived commit")
    bad_arts = (
        ("unit+e2e", "not backed"), ("unit,e2e", "invalid --verify-artifact"), ("unit/human_e2e", "invalid --verify-artifact"),
        ("unit+e2e=verified", "invalid --verify-artifact"), ("e2e:verified", "not backed"), ("unit+human-e2e", "not backed"),
        ("unit+qa", "not backed"), ("unit+browser-e2e", "not backed"), ("unit+foo:waived", "not backed"),
        ("unit+none", "not backed"), ("unit+cli", "not backed"), ("unit+browser", "not backed"),
        ("unit+ui-screenshot", "not backed"), ("unit+humane2e", "not backed"), ("unit+he2e", "not backed"),
    )
    assert_eq(len(bad_arts), 15, "bad_arts non-empty")
    for bad_art, tok in bad_arts:
        r_ba = run([TRIAD, "record-ledger", "--ledger", lw, "--ledger-file", ext_tsv, "--verify-artifact", bad_art])
        assert_true(r_ba.returncode == 2 and tok in r_ba.stderr, f"record-ledger rejects contradictory --verify-artifact {bad_art!r}")
    r_lw_exp = json.loads(run([TRIAD, "record-ledger", "--ledger", lw, "--ledger-file", os.path.join(tmp_root, "v34-exp-waive.tsv"), "--verify-artifact", "unit", "--json"]).stdout)
    assert_eq(r_lw_exp["VERIFY_ARTIFACT"], "unit+e2e:waived+human-e2e:waived", "explicit --verify-artifact unit preserves active :waived markers")
    r_lw_skip_alias = json.loads(run([TRIAD, "record-ledger", "--ledger", lw, "--ledger-file", os.path.join(tmp_root, "v34-exp-waive.tsv"), "--verify-artifact", "unit+e2e:skipped+human-e2e:skipped", "--json"]).stdout)
    assert_eq(r_lw_skip_alias["VERIFY_ARTIFACT"], "unit+e2e:waived+human-e2e:waived", "explicit :skipped waiver aliases normalize cleanly without duplicating :waived")
    r_lw = json.loads(run([TRIAD, "record-ledger", "--ledger", lw, "--ledger-file", ext_tsv, "--notes", "docs update", "--json"]).stdout)
    assert_eq((r_lw["VERIFY_STATUS"], r_lw["VERIFY_ARTIFACT"]), ("VERIFIED", "unit+e2e:waived+human-e2e:waived"), "record-ledger auto-derives waived artifact honestly")
    assert_eq(run([TRIAD, "cleanup", "--ledger", lw, "--bind-branch", "feat/v34-waive-ok"]).returncode, 0, "cleanup v34 waiver worktree")
    tsv_rows = [ln.rstrip("\n").split("\t") for ln in open(ext_tsv, encoding="utf-8").readlines()]
    assert_eq(len(tsv_rows), 3, "two ledger rows written after header")
    assert_eq(tsv_rows[2][10], "unit+e2e:waived+human-e2e:waived", "TSV persists waived verify_artifact")
    assert_true("human_e2e_waived=Pure docs refactor approved by user" in tsv_rows[2][16], "TSV notes persist Human-E2E waiver reason after cleanup deletes state.json")

    r_t0 = json.loads(run([TRIAD, "record-ledger", "--ledger-file", ext_tsv, "--task", "t0-audit", "--repo", "v34-hardening-repo", "--tier", "read-only", "--verify-status", "VERIFIED", "--verify-artifact", "readonly-trace", "--json"], env={"TRIAD_LEDGER": lw}).stdout)
    assert_eq((r_t0["VERIFY_STATUS"], r_t0["VERIFY_ARTIFACT"]), ("VERIFIED", "readonly-trace"), "Track 0 standalone record-ledger without --ledger remains intact")


def run_v34_human_e2e_hardening_tests(tmp_root):
    _test_v34_unit_contracts(tmp_root)
    _test_v34_cli_lineage_abandon_ledger_r1(tmp_root)
