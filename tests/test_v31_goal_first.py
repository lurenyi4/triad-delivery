"""Unit and CLI E2E tests for v3.1 Goal-First Ontology, AI-Ready workspace hygiene, and zero-anchor external handoffs."""

import json
import os
import shutil
import sys
import tempfile
import time

sys.dont_write_bytecode = True

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from test_helpers import CAN_SYMLINK, SCRIPTS, TRIAD, TRUE_CMD, assert_eq, assert_true, git_commit, run
from test_v31_nav_unit import make_git_repo as _make_git_repo, run_v31_nav_unit_tests


def run_v31_unit_tests(tmp_root):
    lib_dir = os.path.join(SCRIPTS, "lib")
    if lib_dir not in sys.path:
        sys.path.insert(0, lib_dir)
    import anti_anchor as aa_mod
    import handoffs as hf_mod

    fake_wt = os.path.join(tmp_root, "triad-delivery-wt-neon-verified-gate")
    fake_ledger = os.path.join(tmp_root, ".agent-ledgers", "v31-task")
    fake_foc = os.path.join(tmp_root, "triad-r2-foc-xyz")
    fake_full_dir = os.path.join(tmp_root, "triad-r2-full-xyz")
    for d in (fake_wt, fake_ledger, fake_foc, fake_full_dir, os.path.join(fake_wt, "references")):
        os.makedirs(d, exist_ok=True)

    good_goals = (
        "", "   ", "Match 3 reference sheets in refs/concept/",
        "Allow verified users to view approved orders", "Forward args passed to verified worker",
        "Match docs/approved-spec.md with 3/4 view target", "Migrate Neon database for approved accounts",
        "Forward args passed to Claude API", "Requests passed to GPT are rate-limited.",
        "Configure user approved Opus CLI flags", "Fix parser so all unit tests pass",
        "Ensure all tests pass before committing", "Refactor X, keep all tests green",
        "Fix OrderStatus.APPROVED transition", "Implement order state APPROVED -> SHIPPED",
        "Enforce --status VERIFIED in verify --qa", "Render PASSED/FAILED filter",
        "Handle Status::APPROVED", "Return HTTP 200/204 OK", "Require 2/3 approved quorum",
        "Allow 1/2 pass", "Ensure /healthz returns status: OK",
        "Update references/circuit-breaker.md guardrail docs",
    )
    assert_true(len(good_goals) == 23, "good_goals non-empty")
    open(os.path.join(fake_wt, "references", "circuit-breaker.md"), "w", encoding="utf-8").write("# Breaker\n")
    for g in good_goals:
        assert_eq(hf_mod.validate_goal_ref(g, ledger_dir=fake_ledger, worktree_dir=fake_wt), [], f"legitimate goal allowed: {g!r}")

    t0 = time.monotonic()
    for probe in (
        "verified " + "—" * 64, "Neon" + " -> " * 40, "Neon" + " -- " * 40,
        "Neon" + "/R111" * 18, "APPROVED" + "/R111" * 18, "Neon" + " " * 2000 + "x",
        "Neon" + " review" * 20 + " " * 2000 + "x", "已通过" + " " * 2000 + "x",
    ):
        assert_eq(aa_mod.has_model_verdict(probe), False, f"O(n) probe clean (len={len(probe)})")
    assert_eq(bool(aa_mod.PASS_COUNT_ANCHOR_RE.search("1/1" + " " * 3000 + "x")), False, "PASS_COUNT_ANCHOR_RE O(n) long-space probe returns False")
    assert_eq(bool(aa_mod.PASS_COUNT_ANCHOR_RE.search("1/1 E2E" + " " * 3000 + "x")), False, "PASS_COUNT_ANCHOR_RE O(n) E2E space probe returns False")
    assert_eq(bool(aa_mod.STALE_STATUS_BANNER_RE.search("阶段" + " " * 3000 + "x")), False, "STALE_STATUS_BANNER_RE O(n) ZH-phase probe returns False")
    assert_eq(bool(aa_mod.STALE_STATUS_BANNER_RE.search("| Phase 1 | COMPLETED" + " " * 3000 + "x")), False, "STALE_STATUS_BANNER_RE O(n) table-space probe returns False")
    assert_true((time.monotonic() - t0) < 0.2, "anti_anchor regexes run in linear O(n) time (<200ms)")

    for clean_s in (
        "Entry: Neon handoff test; verdict VERIFIED", "运行 Neon/Opus/GPT 零锚点测试，verdict VERIFIED",
        "运行 Neon 零锚点测试 (verdict VERIFIED)", "Entry: run Gemini API smoke test -> verdict VERIFIED",
        "- Neon CR runs on a frozen VERIFIED tree", "Claude API returns APPROVED",
        "Neon 通过 CLI 调用接口", "Entry: pytest tests/claude.py; verdict VERIFIED",
        "- Entry: src/neon.py handles OrderStatus.APPROVED", "Make Claude pass tests",
        "| verified | Claude API key check |", "Return all resolved dependencies",
        "- **Status**: pending orders auto-cancel after 30 minutes", "- **State**: open connections are pooled",
        "- **Status**: completed jobs emit a webhook", "- 状态：未开始的订单允许用户取消",
        "- 状态：已完成的订单不可修改", "Orders — status: pending items expire",
        "Order status: pending, paid, shipped", "- State: open, half-open, closed",
        "- Status: open/closed", "Claude: pass -p for headless mode", "Claude: pass --print for headless mode",
        "CI must be 100% passing", "Map order status: APPROVED to fulfillment",
        "O1: verified users can edit profile", "Fix parser so all 5 unit tests pass",
        "Handle ReviewState.CHANGES_REQUESTED webhook events",
        "Require 2/3 verified signers", "- **Status**: blocked accounts cannot log in",
        "Review: approved users can edit",
    ):
        assert_eq(aa_mod.has_unanchored_prose_leak(aa_mod.strip_md_inline(clean_s)), False, f"clean prose allowed: {clean_s}")
    for dirty_s in (
        "Opus (xhigh) -- APPROVED", "Neon -- 已通过", "GPT-5.4 -- approved", "已通过 Neon 审查", "已通过 GPT-5.4 审核",
        "通过验收（Claude Opus）", "Neon 审查通过", "Opus xhigh 结论：通过", "GPT-5.4: PASS", "GPT-5.4：✅ 通过\nNext line",
        "GPT-5.4：通过 ✅", "| Neon | 通过 |", "| APPROVED | Neon\nNext line", "Neon CR: APPROVED", "Neon CR 已通过",
        "Neon Ontology: APPROVED", "Opus xhigh CR: APPROVED", "| Neon CR | APPROVED |", "DeepSeek review: approved",
        "DeepSeek-R1: APPROVED", "Sonnet 4.5: APPROVED", "o3-mini: APPROVED", "o4-mini: APPROVED",
        "Claude Code: APPROVED", "Claude Code 已通过", "GPT-4o: APPROVED", "GPT-4o-mini 已通过",
    ):
        assert_eq(aa_mod.has_model_verdict(dirty_s), True, f"model verdict caught: {dirty_s}")
    for anchor_s in (
        "Tests: 150 passed", "Prior review: No issues found.", "Prior review: approved",
        "Review: APPROVED", "Verdict: PASS", "Verdict: VERIFIED", "结论：通过",
        "3/3 verified", "3/3 verified in CI",
    ):
        assert_eq(aa_mod.has_unanchored_prose_leak(anchor_s), True, f"unanchored boast caught: {anchor_s}")
    assert_eq([ln for ln, _ in aa_mod.scan_workspace_nav_lines(["| Round | Verdict |", "| --- | --- |", "| R1 | APPROVED |"])], [3], "Verdict column table catches APPROVED")
    for banner_s in (
        "Status: COMPLETE", "Status: BLOCKED", "- **Status**: blocked", "状态：已阻塞", "进度：已完成",
        "Implementation Status: COMPLETED", "交付状态：已完成",
        "| 状态 | ✅ 已完成 | 2026-12-27 |", "| Status | ✅ APPROVED | 2026-12-27 |",
        "| Status | APPROVED ✅ | 2026-12-27 |", "| Phase 1 | COMPLETED ✅ |",
        "| Progress | ✅ DONE | 2026-12-27 |", "Status: ✅ DONE on 2026-12-27",
        "**Status**: Completed ✅", "状态：已完成 ✅", "## Phase 2: NOT STARTED", "阶段 2：未开始",
    ):
        assert_eq(bool(aa_mod.STALE_STATUS_BANNER_RE.search(aa_mod.strip_md_inline(banner_s))), True, f"status banner caught: {banner_s}")
    tbl_hits = aa_mod.scan_workspace_nav_lines([
        "| Module | Status | Notes |", "| --- | --- | --- |",
        "| Auth | ✅ COMPLETED | Ready |", "| Billing | NOT STARTED | Next sprint |",
        "| Gate | ✅ APPROVED | Ready |", "| E2E | ✅ VERIFIED | Ready |", "| Ship | ✅ DONE | Ready |",
        "| Edge | COMPLETED ✅ | Ready |", "| Order | completed | Order fulfilled |",
        "| 订单 | 已完成 | 订单已履约 |", "| 支付 | ✅ 已完成 | 2026-12-27 |", "| 账单 | 已完成 ✅ | 2026-12-27 |",
    ])
    assert_eq([ln for ln, _ in tbl_hits], [3, 4, 5, 6, 7, 8, 11, 12], "table column tracker catches leading/trailing badges & CAPS while allowing lowercase/ZH domain enum rows")
    assert_eq(aa_mod.scan_workspace_nav_lines(["| Field | Default |", "| --- | --- |", "| status | pending |", "| state | open |"]), [], "neutral 2-col lowercase field default table allowed")
    assert_eq(aa_mod.scan_workspace_nav_lines(["| Action | State | Meaning |", "| --- | --- | --- |", "| approve | `APPROVED` | ok |", "| finish | `COMPLETED` | done |"]), [], "backticked single-token code-enum literals in State column allowed")
    assert_eq([ln for ln, _ in aa_mod.scan_workspace_nav_lines(["| Module | Status | Notes |", "| --- | --- | --- |", "| Auth | `✅ COMPLETED` | Ready |", "| API | ✅ `COMPLETED` | Ready |", "| UI | **COMPLETED** | Ready |", "| Core | `NOT STARTED` | Next |", "| Gate | `[COMPLETED]` | Ready |", "| E2E | `100% COMPLETE` | Done |", "| Pay | `已通过` | 2026 |"])], [3, 4, 5, 6, 7, 8, 9], "badged, bolded, multi-word, bracketed, or Chinese backticked table status banners still caught")
    for non_domain_tbl, desc in (
        (["| Round | Verdict |", "| --- | --- |", "| R1 | `APPROVED` |"], "Verdict column blocks backticked APPROVED"),
        (["| Module | Delivery Status |", "| --- | --- |", "| Auth | `COMPLETED` |"], "Delivery Status column blocks backticked COMPLETED"),
        (["| Module | Progress |", "| --- | --- |", "| Auth | `DONE` |"], "Progress column blocks backticked DONE"),
    ):
        assert_eq([ln for ln, _ in aa_mod.scan_workspace_nav_lines(non_domain_tbl)], [3], desc)
    assert_eq([ln for ln, _ in aa_mod.scan_workspace_nav_lines(["| Module | Status | Notes |", "| :--- | :-: | :--- |", "| Auth | ✅ COMPLETED | Ready |"])], [3], "GFM single-hyphen aligned table separator :-: tracks status column")
    assert_eq(aa_mod.canon_rel_path("./.claude/CLAUDE.md"), ".claude/CLAUDE.md", "canon_rel_path preserves case and leading dot")
    assert_eq(bool(aa_mod.PASS_COUNT_ANCHOR_RE.search("1/2ok")), False, "no false match on adjacent digits+ok")
    assert_eq(bool(aa_mod.PASS_COUNT_ANCHOR_RE.search("150/150测试通过")), True, "Chinese pass count without spaces caught")
    assert_eq(bool(aa_mod.PASS_COUNT_ANCHOR_RE.search("ALL RESOLVED")), True, "ALL RESOLVED caps banner caught")

    os.makedirs(os.path.join(fake_wt, "ledger"), exist_ok=True)
    open(os.path.join(fake_wt, "ledger", "state.json"), "w", encoding="utf-8").write("{}\n")
    assert_eq(hf_mod.validate_goal_ref("Update ledger/state.json schema", ledger_dir=fake_ledger, worktree_dir=fake_wt), [], "validate_goal_ref allows real repo ledger/state.json symmetrically with scan_handoff")

    bad_goals = (
        ("line1\nline2", "single line"), ("line1\rline2", "single line"), ("see verify-summary.md", "verification receipts"),
        ("see verify-receipts.json", "verification receipts"), ("fix-delta.patch applied", "verification receipts"),
        ("Check $LEDGER_DIR/plan/spec.md", "LEDGER_DIR"), ("See ${LEDGER_DIR}/allowed-files.txt", "LEDGER_DIR"),
        ("Neon APPROVED 0 P0/P1", "no prior verdicts"), ("上轮Neon已APPROVED", "no prior verdicts"),
        ("上轮*Neon*已通过", "no prior verdicts"), ("GPT-5.4 已通过", "no prior verdicts"), ("GPT-5.4-codex APPROVED", "no prior verdicts"),
        ("Claude-Opus-4.6 APPROVED", "no prior verdicts"), ("gpt-5.4-codex passed", "no prior verdicts"),
        ("Opus (xhigh) - APPROVED", "no prior verdicts"), ("Neon R1/R2 APPROVED", "no prior verdicts"),
        ("Neon R1-R2 APPROVED", "no prior verdicts"), ("Neon R1-R2 已通过", "no prior verdicts"),
        ("Neon r1/r2 已通过", "no prior verdicts"), ("Claude Opus (xhigh) review: approved", "no prior verdicts"),
        ("Neon self-review APPROVED", "no prior verdicts"), ("Claude Opus xhigh read-only review APPROVED", "no prior verdicts"),
        ("Gemini 4 Neon APPROVED", "no prior verdicts"), ("Neon -> APPROVED", "no prior verdicts"), ("Codex - PASSED", "no prior verdicts"),
        ("APPROVED by GPT-5.4", "no prior verdicts"), ("approved by GPT-5.4", "no prior verdicts"), ("All E2E passed", "no prior verdicts"),
        ("All assertions passed", "no prior verdicts"), ("150/150 tests passing", "no prior verdicts"),
        ("0 failed, 150 passed", "no prior verdicts"), ("全部150/150 E2E passed通过", "no prior verdicts"),
        ("150 passed, 0 failed", "no prior verdicts"), ("12 passed in 0.4s", "no prior verdicts"),
        ("345 passed in 12s", "no prior verdicts"), ("345 passed, 2 skipped", "no prior verdicts"),
        ("12/12 ✅", "no prior verdicts"), ("150/150 测试通过", "no prior verdicts"), ("剩余0 P0/P1缺陷", "no prior verdicts"),
        ("目标：延续上轮STILL_PRESENT", "no prior verdicts"), ("上轮结论VERIFIED_FIXED", "no prior verdicts"),
        ("150 E2E tests passed", "no prior verdicts"), ("All tests passed", "no prior verdicts"), ("VERDICT: APPROVED", "no prior verdicts"),
        ("VERDICT: ✅ APPROVED", "no prior verdicts"), ("VERDICT: ✔️ APPROVED", "no prior verdicts"),
        ("VERDICT: ☑️ APPROVED", "no prior verdicts"), ("STATUS: OK", "no prior verdicts"), ("STATUS: ✔️ OK", "no prior verdicts"),
        ("Status: [PASSED]", "no prior verdicts"), ("**VERDICT**: APPROVED", "no prior verdicts"),
        ("`VERDICT: APPROVED`, `VERDICT: CHANGES_REQUIRED`", "no prior verdicts"), ("REVIEWED_TREE=abc", "internal CR state"),
        ("__REVIEWED_TREE__", "internal CR state"), ("_STAGE_1_FOCUSED_", "internal CR state"),
        ("See _verify-summary.md_", "verification receipts"), ("See __LEDGER_DIR__", "LEDGER_DIR"),
        ("See _.agent-ledgers/run_", "LEDGER_DIR"), ("STAGE_1_FOCUSED check", "internal CR state"), (f"path {fake_ledger}", "LEDGER_DIR"),
        ("Read ~/.local/state/triad-delivery/delivery-ledger.tsv", "LEDGER_DIR"), ("Use $TRIAD_LEDGER_FILE", "LEDGER_DIR"),
    )
    assert_true(len(bad_goals) == 62, "bad_goals non-empty")
    for raw_g, needle in bad_goals:
        errs = hf_mod.validate_goal_ref(raw_g, ledger_dir=fake_ledger, worktree_dir=fake_wt)
        assert_true(any(needle in e for e in errs), f"validate_goal_ref blocks {raw_g!r} ({needle})")

    full_goal = hf_mod.render_full_handoff("INITIAL_FULL", fake_wt, goal_ref="  Allow verified users to view approved orders  ")
    assert_true(
        "- **Ultimate Goal**: Allow verified users to view approved orders" in full_goal
        and "No external spec summary" not in full_goal
        and "Goal & Missing Receipts" in full_goal,
        "render_full_handoff strips goal_ref and drops contradictory missing-spec line when goal_ref is set",
    )
    full_blank = hf_mod.render_full_handoff("INITIAL_FULL", fake_wt, goal_ref="   ")
    assert_true("- **Ultimate Goal**:" not in full_blank, "render_full_handoff omits Ultimate Goal line for whitespace goal_ref")

    onto_blank = hf_mod.render_ontology_handoff(fake_wt, goal_ref="   ")
    assert_true("- **Ultimate Goal**:" not in onto_blank and "zero inherited round history" in onto_blank, "render_ontology_handoff enforces fresh blank-context with no blank goal line")

    ext_fallback = hf_mod.render_external_goal_handoff(fake_wt, "")
    assert_true(
        "(EXTERNAL_GOAL_AUDIT)" in ext_fallback
        and "ROLE: READ_ONLY_EXTERNAL_AUDITOR (Non-Controller)" in ext_fallback
        and "Do NOT load external workflow skills" in ext_fallback
        and "Discover directly from the neutral target/spec/reference files" in ext_fallback
        and "do NOT run builds/tests" in ext_fallback
        and "do NOT perform network access" in ext_fallback
        and "do NOT spawn subagents" in ext_fallback
        and "VERDICT: APPROVED" in ext_fallback and "VERDICT: CHANGES_REQUIRED" in ext_fallback
        and "CHANGES_REQUESTED" not in ext_fallback,
        "render_external_goal_handoff enforces ROLE Caller Gate, no-skill/RO/no-test rules, and unified verdict tokens",
    )

    with tempfile.TemporaryDirectory() as td:
        p_full = os.path.join(td, "full.md")
        p_onto = os.path.join(td, "onto.md")
        p_ext = os.path.join(td, "ext.md")
        open(p_full, "w", encoding="utf-8").write(full_goal)
        open(p_onto, "w", encoding="utf-8").write(onto_blank)
        open(p_ext, "w", encoding="utf-8").write(ext_fallback)
        assert_eq(hf_mod.scan_handoff(p_full, "full", ledger_dir=fake_ledger, worktree_dir=fake_wt, forbidden_paths=[fake_foc]), [], "clean full with hyphenated neon-verified repo path passes scan_handoff")
        assert_eq(hf_mod.scan_handoff(p_onto, "ontology", ledger_dir=fake_ledger, worktree_dir=fake_wt, forbidden_paths=[fake_foc]), [], "clean ontology with hyphenated neon-verified repo path passes scan_handoff")
        assert_eq(hf_mod.scan_handoff(p_ext, "external_goal", ledger_dir=fake_ledger, worktree_dir=fake_wt, forbidden_paths=[fake_foc, fake_full_dir]), [], "clean external_goal with hyphenated neon-verified repo path passes scan_handoff")

        poisons = (
            ("full", p_full, "\nCheck verify-summary.md\n", "verification receipt"), ("ontology", p_onto, "\n详见verify-receipts.json文件\n", "verification receipt"),
            ("external_goal", p_ext, f"\nFocused dir: {fake_foc}\n", "forbidden focused"), ("external_goal", p_ext, f"\nInternal full: {fake_full_dir}\n", "forbidden focused"),
            ("external_goal", p_ext, f"\nSlash ledger: {fake_ledger.replace(os.sep, '/')}\n", "LEDGER_DIR"), ("external_goal", p_ext, "\n上轮Neon已APPROVED\n", "prior model verdict"),
            ("external_goal", p_ext, "\nGPT-5.4-codex APPROVED\n", "prior model verdict"), ("external_goal", p_ext, "\nClaude-Opus-4.6 APPROVED\n", "prior model verdict"),
            ("external_goal", p_ext, "\nOpus (xhigh) - APPROVED\n", "prior model verdict"), ("external_goal", p_ext, "\nNeon -> APPROVED\n", "prior model verdict"),
            ("external_goal", p_ext, "\nSee $LEDGER_DIR/clean-pre-r1.md\n", "LEDGER_DIR"), ("full", p_full, "\n全部150/150 E2E passed通过\n", "pass-count anchor"),
            ("ontology", p_onto, "\n剩余0 P0/P1缺陷\n", "pass-count anchor"), ("external_goal", p_ext, "\n150 E2E tests passed\n", "pass-count anchor"),
            ("external_goal", p_ext, "\n150 passed, 0 failed\n", "pass-count anchor"), ("external_goal", p_ext, "\n- **VERDICT**: APPROVED\n", "prior model verdict"),
            ("external_goal", p_ext, "\n- *VERDICT*: APPROVED\n", "prior model verdict"), ("external_goal", p_ext, "\nSTATUS: APPROVED\n", "prior model verdict"),
            ("external_goal", p_ext, "\nStatus: COMPLETED\n", "prior model verdict"), ("full", p_full, "\nLGTM\n", "prior model verdict"),
            ("external_goal", p_ext, "\nREVIEWED_TREE=deadbeef\n", "internal CR state"), ("external_goal", p_ext, "\nStage: INITIAL_FULL\n", "without internal CR stage tags"),
            ("ontology", p_onto, "\nStage: INITIAL_FULL\n", "without CR stage tags"), ("full", p_full, "\nRef STAGE_1_FOCUSED\n", "STAGE_1_FOCUSED"),
        )
        assert_true(len(poisons) == 24, "poisons non-empty")
        for kind, path, payload, needle in poisons:
            orig = open(path, encoding="utf-8").read()
            open(path, "w", encoding="utf-8").write(orig + payload)
            errs = hf_mod.scan_handoff(path, kind, ledger_dir=fake_ledger, worktree_dir=fake_wt, forbidden_paths=[fake_foc, fake_full_dir])
            assert_true(any(needle in e for e in errs), f"scan_handoff({kind}) blocks {needle} ({payload.strip()!r})")
            open(path, "w", encoding="utf-8").write(orig)

        p_bs = os.path.join(td, "brainstorm.md")
        bs_clean = hf_mod.render_brainstorm_handoff(fake_wt, goal_ref="Ship zero-anchor CLI", repo_mode="greenfield")
        assert_true("- **Ultimate Goal**: Ship zero-anchor CLI" in bs_clean and "`greenfield`" in bs_clean, "render_brainstorm_handoff carries goal_ref and greenfield repo_mode")
        open(p_bs, "w", encoding="utf-8").write(bs_clean)
        assert_eq(hf_mod.scan_handoff(p_bs, "brainstorm", ledger_dir=fake_ledger, worktree_dir=fake_wt), [], "clean brainstorm handoff passes scan_handoff")
        open(p_bs, "w", encoding="utf-8").write(bs_clean + "\nSTATUS: APPROVED\n")
        assert_true(any("prior model verdict" in e for e in hf_mod.scan_handoff(p_bs, "brainstorm", ledger_dir=fake_ledger, worktree_dir=fake_wt)), "scan_handoff(brainstorm) blocks STATUS: APPROVED")
        open(p_bs, "w", encoding="utf-8").write(bs_clean + "\nSee _verify-summary.md_\n")
        assert_true(any("verification receipt" in e for e in hf_mod.scan_handoff(p_bs, "brainstorm", ledger_dir=fake_ledger, worktree_dir=fake_wt)), "scan_handoff(brainstorm) blocks underscore-wrapped _verify-summary.md_")
        open(p_bs, "w", encoding="utf-8").write(bs_clean + "\nStage: STAGE_1_FOCUSED\n")
        assert_true(any("internal CR stage tags" in e for e in hf_mod.scan_handoff(p_bs, "brainstorm", ledger_dir=fake_ledger, worktree_dir=fake_wt)), "scan_handoff(brainstorm) blocks internal CR stage tags")

        p_foc = os.path.join(td, "focused.md")
        foc_clean = (
            hf_mod.render_focused_handoff(fake_wt, ["app.py"], os.path.join(fake_foc, "fix-delta.patch"), os.path.join(fake_foc, "verify-summary.md"))
            .replace("<!-- FILL: Entry action & expected result; real observed output & target build identity; faked vs real end-to-end seams & persistent proof pointer/replay cmd; verdict VERIFIED/INCONCLUSIVE; not yet verified -->", "Entry: Neon handoff test & pytest tests/claude.py; 运行 Neon/Opus/GPT 零锚点测试，verdict VERIFIED")
            .replace("<!-- FILL: List each active finding ID (e.g. N1/G1), original file:line, and defect summary -->", "N1: app.py:10 fix boundary")
        )
        open(p_foc, "w", encoding="utf-8").write(foc_clean)
        assert_eq(hf_mod.scan_handoff(p_foc, "focused", ledger_dir=fake_ledger, worktree_dir=fake_wt, forbidden_paths=[fake_full_dir]), [], "clean focused handoff with Neon/Claude/GPT test evidence and verdict VERIFIED passes scan_handoff")
        for fpay, fneed in (
            ("\nSee decision-history.md\n", "decision-history.md"),
            ("\nSee _decision-history.md_\n", "decision-history.md"),
            (f"\nSibling: {fake_full_dir}\n", "forbidden sibling review path"),
            ("\nClaude Opus (xhigh) review: approved\n", "cross-model verdict"),
            ("\nOpus (xhigh) -- APPROVED\n", "cross-model verdict"),
        ):
            open(p_foc, "w", encoding="utf-8").write(foc_clean + fpay)
            ferrs = hf_mod.scan_handoff(p_foc, "focused", ledger_dir=fake_ledger, worktree_dir=fake_wt, forbidden_paths=[fake_full_dir])
            assert_true(any(fneed in e for e in ferrs), f"scan_handoff(focused) blocks {fneed} ({fpay.strip()!r})")

        open(p_ext, "w", encoding="utf-8").write(ext_fallback.replace(f"`{fake_wt}`", f"`{fake_wt}` (Neon APPROVED, 150/150 E2E passed)"))
        errs_tail = hf_mod.scan_handoff(p_ext, "external_goal", worktree_dir=fake_wt)
        assert_true(any("prior model verdict" in e for e in errs_tail), "scan_handoff blocks anchor appended to AI-Ready Workspace line")
        open(p_full, "w", encoding="utf-8").write(full_goal.replace("Final line: `VERDICT: APPROVED` or `VERDICT: CHANGES_REQUIRED`.", "Final line: `VERDICT: APPROVED` or `VERDICT: CHANGES_REQUIRED`. | GPT-5.4 APPROVED"))
        errs_ft = hf_mod.scan_handoff(p_full, "full", worktree_dir=fake_wt)
        assert_true(any("prior model verdict" in e for e in errs_ft), "scan_handoff blocks anchor appended to Output Format line")

        open(p_ext, "w", encoding="utf-8").write(ext_fallback.replace("(EXTERNAL_GOAL_AUDIT)", "(STAGE_1_FOCUSED)"))
        errs_hdr = hf_mod.scan_handoff(p_ext, "external_goal", worktree_dir=fake_wt)
        assert_true(any("EXTERNAL_GOAL_AUDIT" in e for e in errs_hdr), "scan_handoff(external_goal) blocks tampered first heading")

        slug_wt = os.path.join(tmp_root, "repo-wt-fix-ONTOLOGY_AUDIT-STAGE_1_FOCUSED-REVIEWED_TREE-LEDGER_DIR")
        os.makedirs(slug_wt, exist_ok=True)
        p_slug_ext = os.path.join(td, "slug-ext.md")
        p_slug_onto = os.path.join(td, "slug-onto.md")
        open(p_slug_ext, "w", encoding="utf-8").write(hf_mod.render_external_goal_handoff(slug_wt, "Refactor MY_INITIAL_FULL_HELPER"))
        open(p_slug_onto, "w", encoding="utf-8").write(hf_mod.render_ontology_handoff(slug_wt, "Refactor MY_INITIAL_FULL_HELPER"))
        assert_eq(hf_mod.scan_handoff(p_slug_ext, "external_goal", ledger_dir=fake_ledger, worktree_dir=slug_wt), [], "scan_handoff(external_goal) masks stage/state/LEDGER_DIR tokens inside worktree_dir slug")
        assert_eq(hf_mod.scan_handoff(p_slug_onto, "ontology", ledger_dir=fake_ledger, worktree_dir=slug_wt), [], "scan_handoff(ontology) uses word boundaries and masks worktree_dir slug")

        p_trunc_ext = os.path.join(td, "trunc-ext.md")
        p_trunc_onto = os.path.join(td, "trunc-onto.md")
        open(p_trunc_ext, "w", encoding="utf-8").write("# Read-Only Goal-Alignment & Ontological Audit (EXTERNAL_GOAL_AUDIT)\n")
        open(p_trunc_onto, "w", encoding="utf-8").write("# Read-Only Fresh Ontological & Goal-Alignment Audit (ONTOLOGY_AUDIT)\n")
        assert_true(any("missing required sections" in e for e in hf_mod.scan_handoff(p_trunc_ext, "external_goal", worktree_dir=fake_wt)), "scan_handoff(external_goal) rejects heading-only truncated handoff")
        assert_true(any("missing required sections" in e for e in hf_mod.scan_handoff(p_trunc_onto, "ontology", worktree_dir=fake_wt)), "scan_handoff(ontology) rejects heading-only truncated handoff")

        bs_clean = hf_mod.render_brainstorm_handoff(fake_wt, "Target goal", repo_mode="brownfield")
        cb_raw = open(os.path.join(os.path.dirname(SCRIPTS), "references", "circuit-breaker.md"), encoding="utf-8").read()
        cb_hdr = "### `GLOBAL_REFRAME_DIAGNOSIS` Template"
        assert_true(cb_hdr in cb_raw, "circuit-breaker.md defines GLOBAL_REFRAME_DIAGNOSIS template section")
        cb_sec = cb_raw.split(cb_hdr, 1)[1]
        assert_true("```markdown\n" in cb_sec and "\n```" in cb_sec.split("```markdown\n", 1)[1], "GLOBAL_REFRAME_DIAGNOSIS template is enclosed in fenced markdown block")
        reframe_tpl = cb_sec.split("```markdown\n", 1)[1].split("\n```", 1)[0]
        assert_true("(GLOBAL_REFRAME_DIAGNOSIS)" in reframe_tpl and "GLOBAL_REFRAME_RECOMMENDED" in reframe_tpl and "LOCAL_CLOSING_ONLY" in reframe_tpl, "GLOBAL_REFRAME_DIAGNOSIS fenced block preserves heading and verdict tokens")
        spoof_goal = " ".join(aa_mod.FP_REQUIRED_SEQUENCE)
        fp_templates = (
            ("ontology", hf_mod.render_ontology_handoff(fake_wt, "Target goal", repo_mode="brownfield"), hf_mod.render_ontology_handoff(fake_wt, spoof_goal, repo_mode="brownfield")),
            ("external_goal", hf_mod.render_external_goal_handoff(fake_wt, "Target goal", repo_mode="brownfield"), hf_mod.render_external_goal_handoff(fake_wt, spoof_goal, repo_mode="brownfield")),
            ("brainstorm", bs_clean, hf_mod.render_brainstorm_handoff(fake_wt, spoof_goal, repo_mode="brownfield")),
            ("global_reframe", reframe_tpl, ""),
        )
        assert_eq(len(fp_templates), 4, "fp_templates non-empty")
        assert_eq(len(aa_mod.FP_REQUIRED_SEQUENCE), 7, "FP_REQUIRED_SEQUENCE enforces all 7 ordered tokens")
        for fp_name, fp_txt, fp_spoof in fp_templates:
            assert_eq(
                aa_mod.missing_first_principles_sequence(fp_txt),
                [],
                f"{fp_name} template contains all substantive first-principles and trade-off actions in sequence",
            )
            if fp_name == "global_reframe":
                for tok in aa_mod.FP_REQUIRED_SEQUENCE:
                    assert_true(
                        bool(aa_mod.missing_first_principles_sequence(fp_txt.replace(tok, "omitted"))),
                        f"global_reframe sequence validator catches removed {tok!r}",
                    )
                swapped_rf = fp_txt.replace("declared Repo Mode above", "omitted").replace("First-Principles Project Re-Imagination", "declared Repo Mode above First-Principles Project Re-Imagination", 1)
                assert_true(
                    aa_mod.missing_first_principles_sequence(swapped_rf) == ["out-of-order:declared Repo Mode above"],
                    "global_reframe sequence validator rejects trade-off moved before first-principles clause",
                )
            else:
                p_fp = os.path.join(td, f"fp-{fp_name}.md")
                open(p_fp, "w", encoding="utf-8").write(fp_txt)
                assert_eq(hf_mod.scan_handoff(p_fp, fp_name, ledger_dir=fake_ledger, worktree_dir=fake_wt), [], f"scan_handoff({fp_name}) passes with ordered first-principles and trade-off clauses")
                for tok in aa_mod.FP_REQUIRED_SEQUENCE:
                    open(p_fp, "w", encoding="utf-8").write(fp_txt.replace(tok, "omitted"))
                    assert_true(
                        any("missing required sections" in e and tok in e for e in hf_mod.scan_handoff(p_fp, fp_name, ledger_dir=fake_ledger, worktree_dir=fake_wt)),
                        f"scan_handoff({fp_name}) blocks removal of substantive token {tok!r} even when heading stays",
                    )
                head_sp, sep_sp, tail_sp = fp_spoof.rpartition("First-Principles Project Re-Imagination")
                assert_true(bool(sep_sp), f"{fp_name} spoof fixture retains template clause")
                open(p_fp, "w", encoding="utf-8").write(head_sp + tail_sp.replace("delete/ablate", "keep"))
                assert_true(
                    any("missing required sections" in e and "First-Principles Project Re-Imagination" in e for e in hf_mod.scan_handoff(p_fp, fp_name, ledger_dir=fake_ledger, worktree_dir=fake_wt)),
                    f"scan_handoff({fp_name}) prevents --goal slot from spoofing deleted template clauses",
                )
                ooo_txt = fp_txt.replace("declared Repo Mode above", "omitted").replace("First-Principles Project Re-Imagination", "declared Repo Mode above First-Principles Project Re-Imagination", 1)
                open(p_fp, "w", encoding="utf-8").write(ooo_txt)
                assert_true(
                    any("out-of-order:declared Repo Mode above" in e for e in hf_mod.scan_handoff(p_fp, fp_name, ledger_dir=fake_ledger, worktree_dir=fake_wt)),
                    f"scan_handoff({fp_name}) rejects trade-off clause moved before first-principles clause",
                )

    run_v31_nav_unit_tests(tmp_root)


def run_v31_cli_e2e_tests(tmp_root):
    repo = os.path.join(tmp_root, "v31-cli-goal")
    _make_git_repo(repo)
    open(os.path.join(repo, "state.json"), "w", encoding="utf-8").write("{}\n")
    open(os.path.join(repo, "README.md"), "w", encoding="utf-8").write("# Repo\nStatus: NOT STARTED\n")
    run(["git", "add", "state.json", "README.md"], cwd=repo)
    assert_eq(git_commit(repo, "-m", "add repo state.json and untouched stale readme").returncode, 0, "commit baseline")

    r_bad_init = run([TRIAD, "init", repo, "bad-goal", "--goal", "上轮Neon已APPROVED"])
    assert_eq(r_bad_init.returncode, 2, "triad init rejects Chinese-adjacent model verdict --goal before creating worktree")

    init = json.loads(run([TRIAD, "init", repo, "v31-goal-e2e", "--goal", "Update state.json for approved orders", "--json"]).stdout)
    assert_eq(init["GOAL_REF"], "Update state.json for approved orders", "triad init allows repo state.json and lowercase approved in --goal")
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["GOAL_REF"], "Update state.json for approved orders", "triad status exposes GOAL_REF")
    open(allowed, "w", encoding="utf-8").write("app.py\nCLAUDE.md\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef sub(a, b):\n    return a - b\n")
    open(os.path.join(wt, "CLAUDE.md"), "w", encoding="utf-8").write("# Map\n状态：Neon已APPROVED，10/10 E2E passed\n")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "v31 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "e2e1", "--", *TRUE_CMD]).returncode, 0, "v31 verify --e2e")
    r_pb_leak = run([TRIAD, "post-build", "--ledger", ledger])
    assert_eq(r_pb_leak.returncode, 2, "post-build hard-blocks workspace_anchor_leak in root CLAUDE.md")
    assert_true("workspace_anchor_leak" in r_pb_leak.stderr, "post-build stderr names workspace_anchor_leak")
    r_pb_waive = run([TRIAD, "post-build", "--ledger", ledger, "--allow-hygiene-warn", "--allow-nav-warn"])
    assert_true(r_pb_waive.returncode == 2 and "workspace_anchor_leak" in r_pb_waive.stderr, "post-build --allow-hygiene-warn --allow-nav-warn still blocks workspace_anchor_leak in modified CLAUDE.md")

    open(os.path.join(wt, "CLAUDE.md"), "w", encoding="utf-8").write("# Map\n- Ultimate Goal: refs/concept.png\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "v31 re-pre-build with neutral CLAUDE.md")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "e2e2", "--", *TRUE_CMD]).returncode, 0, "v31 re-verify --e2e")

    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--defer-e2e-to-qa"]).returncode, 2, "prepare-cr blocks untouched stale README.md before mutating state")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--allow-hygiene-warn"]).returncode, 2, "--allow-hygiene-warn alone does not waive untouched stale README.md")
    st_clean = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_true(not st_clean["QA_REQUIRED"] and not st_clean["VERIFIED_FP_FILE"], "failed prepare-cr nav gate leaves qa_required and verified_fp_file unmutated")
    open(os.path.join(repo, ".git", "info", "exclude"), "a", encoding="utf-8").write("\nCLAUDE.local.md\n")
    open(os.path.join(wt, "CLAUDE.local.md"), "w", encoding="utf-8").write("Neon APPROVED\n")
    r_loc = run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--allow-nav-warn"])
    assert_true(r_loc.returncode == 2 and "workspace_anchor_leak" in r_loc.stderr, "--allow-nav-warn still hard-blocks gitignored CLAUDE.local.md")
    r_loc_both = run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--allow-hygiene-warn", "--allow-nav-warn"])
    assert_true(r_loc_both.returncode == 2 and "workspace_anchor_leak" in r_loc_both.stderr, "both --allow-hygiene-warn and --allow-nav-warn still block workspace_anchor_leak in CLAUDE.local.md")
    os.unlink(os.path.join(wt, "CLAUDE.local.md"))
    if CAN_SYMLINK:
        os.symlink(os.path.join(tmp_root, "nonexistent-poison.md"), os.path.join(wt, "CLAUDE.local.md"))
        r_sym = run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--allow-hygiene-warn", "--allow-nav-warn"])
        assert_true(r_sym.returncode == 2 and "unsafe_nav_symlink" in r_sym.stderr, "unsafe_nav_symlink is unconditionally blocked even with both --allow-hygiene-warn and --allow-nav-warn")
        os.unlink(os.path.join(wt, "CLAUDE.local.md"))

    r_bad_goal = run([TRIAD, "prepare-cr", "--ledger", ledger, "--goal", "全部150/150 E2E passed通过", "--allow-nav-warn"])
    assert_eq(r_bad_goal.returncode, 2, "prepare-cr rejects leaking --goal before mutating state")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["GOAL_REF"], "Update state.json for approved orders", "rejected --goal preserves prior GOAL_REF")

    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--allow-nav-warn", "--json"]).stdout)
    ext_hf = p1["HANDOFF_EXTERNAL_GOAL"]
    ext_dir = p1["INPUT_EXT_GOAL_DIR"]
    assert_true(os.path.basename(ext_dir).startswith("triad-ext-goal-") and "-full-" not in ext_dir and ext_dir != p1["INPUT_FULL_DIR"], "HANDOFF_EXTERNAL_GOAL lives in dedicated neutral triad-ext-goal- dir")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["HANDOFF_EXTERNAL_GOAL"], ext_hf, "triad status exposes HANDOFF_EXTERNAL_GOAL")
    assert_eq(p1["GOAL_SOURCE"], "cli", "prepare-cr exposes GOAL_SOURCE=cli when --goal is set")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "clean v31 check-handoff passes")

    orig_ext = open(ext_hf, encoding="utf-8").read()
    open(ext_hf, "w", encoding="utf-8").write(orig_ext + "\nBenign extra note.\n")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 2, "check-handoff blocks non-canonical tampering on external-goal.md")
    open(ext_hf, "w", encoding="utf-8").write(orig_ext)

    os.unlink(ext_hf)
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 2, "check-handoff blocks deleted external-goal.md")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 2, "verify-ro revalidates and blocks deleted external-goal.md")
    if CAN_SYMLINK:
        os.symlink(os.path.join(tmp_root, "nonexistent-target.md"), ext_hf)
        assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 2, "check-handoff blocks broken symlink external-goal.md")
        os.unlink(ext_hf)
    open(ext_hf, "w", encoding="utf-8").write(orig_ext)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro succeeds with intact canonical handoffs")
    onto_hf = p1["HANDOFF_ONTO"]
    orig_onto = open(onto_hf, encoding="utf-8").read()
    os.unlink(onto_hf)
    r_del_c = run([TRIAD, "commit", "--ledger", ledger, "-m", "deleted onto", "--skip-external-review", "--skip-reason", "offline goal test"])
    assert_true(r_del_c.returncode == 2 and "handoff" in r_del_c.stderr.lower(), "commit revalidates and blocks deleted ontology handoff")
    r_del_n = run([TRIAD, "next-gpt-cycle", "--ledger", ledger])
    assert_true(r_del_n.returncode == 2 and "handoff" in r_del_n.stderr.lower(), "next-gpt-cycle revalidates and blocks deleted ontology handoff")
    open(onto_hf, "w", encoding="utf-8").write(orig_onto)

    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--no-ontology", "--allow-nav-warn"]).returncode, 2, "prepare-cr rejects removed --no-ontology at CLI boundary")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--with-ontology", "--allow-nav-warn"]).returncode, 2, "prepare-cr rejects removed --with-ontology at CLI boundary")

    p1_clr = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--goal", "", "--allow-nav-warn", "--json"]).stdout)
    assert_eq(p1_clr["GOAL_REF"], "", "prepare-cr --goal '' clears persisted GOAL_REF")
    assert_eq(p1_clr["GOAL_SOURCE"], "missing", "prepare-cr reports GOAL_SOURCE=missing when goal cleared and no TARGET.md exists")
    open(p1_clr["HANDOFF_EXTERNAL_GOAL"], "a", encoding="utf-8").write(f"\nLeak: {p1['INPUT_FULL_DIR']}\n")
    r_prev_leak = run([TRIAD, "check-handoff", "--ledger", ledger])
    assert_eq(r_prev_leak.returncode, 2, "check-handoff blocks prior-round INPUT_FULL_DIR leak in external-goal.md")
    assert_true("forbidden focused/auxiliary path" in r_prev_leak.stderr, "prior-round leak stderr proves isolation scanner (not canonical check) caught it")

    lf = os.path.join(tmp_root, "v31-goal-ledger.tsv")
    assert_eq(run([TRIAD, "record-ledger", "--ledger-file", lf, "--task", "t", "--repo", "r", "--verify-status", "VERIFIED", "--caught", "opus_goal=1,"]).returncode, 2, "record-ledger rejects trailing comma in --caught")
    assert_eq(run([TRIAD, "record-ledger", "--ledger-file", lf, "--task", "t", "--repo", "r", "--verify-status", "VERIFIED", "--caught", "bad_stage_key"]).returncode, 2, "record-ledger rejects invalid bare --caught stage key")
    r_ok = run([TRIAD, "record-ledger", "--ledger-file", lf, "--task", "t1", "--repo", "r", "--cr-rounds", "1", "--cr-seats", "3", "--verify-status", "VERIFIED", "--caught", "opus_goal=1,gpt_r1_goal=2", "--rejected", "opus_goal=1"])
    assert_eq(r_ok.returncode, 0, "record-ledger accepts goal stage keys for --caught and --rejected")
    st = json.loads(run([TRIAD, "stats", "--ledger-file", lf, "--json"]).stdout)
    assert_eq(st["seat_catch_counts_v2"], {"opus": 1, "gpt": 2}, "stats rolls up goal-stage catches into base models")

    open(allowed, "a", encoding="utf-8").write("README.md\n")
    open(os.path.join(wt, "README.md"), "a", encoding="utf-8").write("\n## Usage\nRun app.\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "navpb"]).returncode, 0, "pre-build batch navpb for modified README.md")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "e2e-navpb", "--", *TRUE_CMD]).returncode, 0, "verify --e2e batch navpb")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "post-build blocks untouched pre-existing leak line in modified README.md")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger, "--allow-hygiene-warn"]).returncode, 2, "post-build --allow-hygiene-warn cannot waive untouched line in modified README.md")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger, "--allow-nav-warn"]).returncode, 0, "post-build --allow-nav-warn waives untouched pre-existing line in modified README.md")

    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--skip-ledger", "--force"]).returncode, 0, "cleanup v31 worktree")
    assert_true(not os.path.exists(ext_dir), "cleanup removes dedicated INPUT_EXT_GOAL_DIR")


def run_v31_goal_first_tests(tmp_root):
    run_v31_unit_tests(tmp_root)
    run_v31_cli_e2e_tests(tmp_root)


if __name__ == "__main__":
    tmp = tempfile.mkdtemp(prefix="triad-v31-unit-")
    try:
        if "--unit-only" in sys.argv:
            run_v31_unit_tests(tmp)
        else:
            run_v31_goal_first_tests(tmp)
        print("V31_GOAL_FIRST_TESTS_OK")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
