"""Unit tests for v3.1 AI-Ready workspace discovery, unified symlink invariant, and diff-hygiene."""

import json
import os
import shutil
import sys

sys.dont_write_bytecode = True

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from test_helpers import SCRIPTS, assert_eq, assert_true, git_commit, run


def make_git_repo(repo_dir):
    os.makedirs(repo_dir)
    assert_eq(run(["git", "init", "-b", "main"], cwd=repo_dir).returncode, 0, f"git init {os.path.basename(repo_dir)}")
    for k, v in (("user.email", "test@example.com"), ("user.name", "Test User"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
        run(["git", "config", k, v], cwd=repo_dir)
    with open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("def add(a, b):\n    return a + b\n")
    run(["git", "add", "."], cwd=repo_dir)
    assert_eq(git_commit(repo_dir, "-m", "init").returncode, 0, f"initial commit {os.path.basename(repo_dir)}")


def run_v31_nav_unit_tests(tmp_root):
    lib_dir = os.path.join(SCRIPTS, "lib")
    if lib_dir not in sys.path:
        sys.path.insert(0, lib_dir)
    import anti_anchor as aa_mod
    import snapshot as snap_mod

    for nav_ok in (
        ".claude/CLAUDE.md", "./.claude/CLAUDE.md", ".gemini/GEMINI.md", "workspace-map.md",
        "STATUS.md", "docs/STATUS.md", "docs/WORKSPACE_MAP.md", "packages/api/CLAUDE.md",
        "services/auth/AGENTS.md", "DELIVERY_SUMMARY.md", "PROJECT_STATUS.md",
        "R1_HANDOFF.md", "AUDIT_REPORT.md", "REPORT.md", "AUDIT.md",
        "CLAUDE.local.md", "AGENTS.override.md", "docs/delivery-summary.md",
    ):
        assert_true(aa_mod.is_ai_ready_nav_doc(nav_ok), f"is_ai_ready_nav_doc matches {nav_ok}")
    for nav_no in (".README.md", "docs/adr/README.md", "tests/fixtures/README.md", "SKILL.md", "references/circuit-breaker.md"):
        assert_true(not aa_mod.is_ai_ready_nav_doc(nav_no), f"is_ai_ready_nav_doc rejects {nav_no}")

    truth_wt = os.path.join(tmp_root, "v31-goal-truth-wt")
    os.makedirs(os.path.join(truth_wt, "docs"), exist_ok=True)
    open(os.path.join(truth_wt, "README.md"), "w", encoding="utf-8").write("# Generic Readme\n")
    assert_eq(aa_mod.has_goal_truth_doc(truth_wt), False, "has_goal_truth_doc returns False for generic README.md only")
    open(os.path.join(truth_wt, "docs", "TARGET.md"), "w", encoding="utf-8").write("   \n\t\n")
    assert_eq(aa_mod.has_goal_truth_doc(truth_wt), False, "has_goal_truth_doc rejects whitespace-only TARGET.md")
    assert_eq(aa_mod.goal_source(truth_wt, ""), "missing", "goal_source reports missing for empty TARGET.md")
    open(os.path.join(truth_wt, "docs", "TARGET.md"), "w", encoding="utf-8").write("# Goal\nNeon APPROVED\n")
    assert_eq(aa_mod.has_goal_truth_doc(truth_wt), False, "has_goal_truth_doc rejects anchor-contaminated TARGET.md")
    assert_true(len(aa_mod.scan_worktree_nav_docs(truth_wt)) == 1, "scan_worktree_nav_docs detects untouched contaminated TARGET.md")
    open(os.path.join(truth_wt, "docs", "TARGET.md"), "w", encoding="utf-8").write(
        "# Goal\n验收标准：核心用例全部通过，零 P0/P1 缺陷。\n"
        "- **Status**: pending orders auto-cancel after 30 minutes\n"
        "| status | completed | Order fulfilled |\n| 状态 | 已完成 | 订单已履约 |\n"
    )
    assert_eq(aa_mod.has_goal_truth_doc(truth_wt), True, "has_goal_truth_doc allows future acceptance criteria and neutral domain rules in TARGET.md")
    assert_eq(aa_mod.goal_source(truth_wt, ""), "workspace_doc", "goal_source reports workspace_doc for clean TARGET.md")
    assert_eq(aa_mod.goal_source(truth_wt, "Explicit CLI goal"), "cli", "goal_source reports cli when goal_ref is set")
    assert_eq(aa_mod.scan_worktree_nav_docs(truth_wt), [], "scan_worktree_nav_docs is clean after fixing TARGET.md")

    git_nav_repo = os.path.join(tmp_root, "v31-git-nav-ignore")
    make_git_repo(git_nav_repo)
    open(os.path.join(git_nav_repo, ".gitignore"), "w", encoding="utf-8").write(".venv/\nbuild/\ncustom_ignored/\n")
    open(os.path.join(git_nav_repo, ".git", "info", "exclude"), "a", encoding="utf-8").write("\n.ext-qa-test/\nlocal_excluded/\nCLAUDE.local.md\n")
    for sub, fn in ((".venv", "README.md"), ("build", "STATUS.md"), (".ext-qa-test", "SUMMARY.md"), ("custom_ignored", "README.md"), ("local_excluded", "STATUS.md"), ("dep", "README.md"), ("docs", "coverage-report.md")):
        os.makedirs(os.path.join(git_nav_repo, sub), exist_ok=True)
        open(os.path.join(git_nav_repo, sub, fn), "w", encoding="utf-8").write("Neon APPROVED 10/10 passed\nStatus: WIP\n")
    open(os.path.join(git_nav_repo, ".ext-qa-test", "runner.py"), "w", encoding="utf-8").write("# TODO: temporary QA artifact\nx = 1\n")
    open(os.path.join(git_nav_repo, "dep", ".git"), "w", encoding="utf-8").write("gitdir: ../.git/modules/dep\n")
    run(["git", "add", ".gitignore", "docs/coverage-report.md"], cwd=git_nav_repo)
    assert_eq(git_commit(git_nav_repo, "-m", "add gitignore and untouched report").returncode, 0, "commit gitignore and untouched report")
    assert_eq(aa_mod.scan_worktree_nav_docs(git_nav_repo), [], "scan_worktree_nav_docs ignores gitignored/excluded QA artifacts, submodules, and untouched docs/coverage-report.md")
    hyg_cmd = [sys.executable, "-B", os.path.join(SCRIPTS, "diff-hygiene.py"), git_nav_repo, "HEAD", "--json"]
    assert_true(json.loads(run(hyg_cmd).stdout)["clean"], "diff-hygiene excludes gitignored QA artifact dir via Git ignore SSOT")

    os.makedirs(os.path.join(git_nav_repo, ".claude"), exist_ok=True)
    os.makedirs(os.path.join(git_nav_repo, "claude"), exist_ok=True)
    open(os.path.join(git_nav_repo, ".claude", "CLAUDE.md"), "w", encoding="utf-8").write("Status: WIP\n")
    open(os.path.join(git_nav_repo, "claude", "CLAUDE.md"), "w", encoding="utf-8").write("Status: WIP\n")
    ex_dot = aa_mod.scan_worktree_nav_docs(git_nav_repo, exclude_files=[".claude/CLAUDE.md"])
    assert_eq([x["file"] for x in ex_dot], ["claude/CLAUDE.md"], "scan_worktree_nav_docs exclude preserves leading dot on .claude/CLAUDE.md")
    os.unlink(os.path.join(git_nav_repo, ".claude", "CLAUDE.md"))
    os.unlink(os.path.join(git_nav_repo, "claude", "CLAUDE.md"))
    os.rmdir(os.path.join(git_nav_repo, ".claude"))
    os.rmdir(os.path.join(git_nav_repo, "claude"))

    open(os.path.join(git_nav_repo, "PROJECT_STATUS.md"), "w", encoding="utf-8").write(
        "| Phase 1 | COMPLETED | 2026-12-27 |\n| 阶段 1 | 已完成 | 备注 |\n| Status | COMPLETED | 2026-12-27 |\n"
        "| status | completed | Order fulfilled |\n| 状态 | 已完成 | 订单已履约 |\n"
    )
    run(["git", "add", "PROJECT_STATUS.md"], cwd=git_nav_repo)
    assert_eq(git_commit(git_nav_repo, "-m", "commit untouched active status stem").returncode, 0, "commit untouched PROJECT_STATUS.md")
    ps_leaks = [x for x in aa_mod.scan_worktree_nav_docs(git_nav_repo) if x["file"] == "PROJECT_STATUS.md"]
    assert_eq([x["line"] for x in ps_leaks], [1, 2, 3], "untouched PROJECT_STATUS.md catches phase/ZH/CAPS rows while allowing lowercase/ZH API enum rows")
    os.unlink(os.path.join(git_nav_repo, "PROJECT_STATUS.md"))
    run(["git", "rm", "-q", "PROJECT_STATUS.md"], cwd=git_nav_repo)
    assert_eq(git_commit(git_nav_repo, "-m", "rm status stem").returncode, 0, "remove PROJECT_STATUS.md")

    os.makedirs(os.path.join(git_nav_repo, "packages", "api", "tests"), exist_ok=True)
    open(os.path.join(git_nav_repo, "packages", "api", "svc.py"), "w", encoding="utf-8").write("x = 1\n")
    open(os.path.join(git_nav_repo, "packages", "api", "tests", "test_svc.py"), "w", encoding="utf-8").write("assert True\n")
    run(["git", "add", "packages/api/svc.py", "packages/api/tests/test_svc.py"], cwd=git_nav_repo)
    assert_eq(git_commit(git_nav_repo, "-m", "add monorepo pkg").returncode, 0, "commit monorepo pkg")
    fp_before_loc = snap_mod.snapshot_ro_fp(git_nav_repo)
    open(os.path.join(git_nav_repo, ".git", "info", "exclude"), "a", encoding="utf-8").write("CLAUDE.md\nAGENTS.override.md\npackages/api/CLAUDE.local.md\npackages/api/.claude/\npackages/api/tests/AGENTS.override.md\n")
    hyg_py = os.path.join(SCRIPTS, "diff-hygiene.py")
    head_nav = run(["git", "rev-parse", "HEAD"], cwd=git_nav_repo).stdout.strip()
    for loc_rel in (".gemini/GEMINI.local.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "packages/api/CLAUDE.local.md", "packages/api/.claude/CLAUDE.md", "packages/api/tests/AGENTS.override.md"):
        loc_p = os.path.join(git_nav_repo, *loc_rel.split("/"))
        os.makedirs(os.path.dirname(loc_p), exist_ok=True)
        open(loc_p, "w", encoding="utf-8").write("Neon APPROVED 150/150 E2E passed\n")
        assert_true(any(x["file"] == loc_rel for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), f"scan_worktree_nav_docs catches {loc_rel}")
        assert_true(snap_mod.snapshot_ro_fp(git_nav_repo) != fp_before_loc, f"snapshot_ro_fp freezes {loc_rel} in ===LOCAL_NAV===")
        if loc_rel in ("CLAUDE.local.md", "packages/api/CLAUDE.local.md", "packages/api/.claude/CLAUDE.md", "packages/api/tests/AGENTS.override.md"):
            j_loc = json.loads(run([sys.executable, "-B", hyg_py, "--json", git_nav_repo, head_nav]).stdout)
            assert_true(not j_loc["clean"] and any(a["kind"] == "workspace_anchor_leak" and a["file"] == loc_rel for a in j_loc["workspace_anchor_leaks"]), f"default diff-hygiene catches gitignored {loc_rel}")
        os.unlink(loc_p)
    custom_ledger = os.path.join(tmp_root, "custom-external-ledger-xyz")
    open(os.path.join(git_nav_repo, "CLAUDE.local.md"), "w", encoding="utf-8").write(f"# Map\nSee {custom_ledger}/notes.md\n")
    j_led = json.loads(run([sys.executable, "-B", hyg_py, "--json", "--ledger-dir", custom_ledger, git_nav_repo, head_nav]).stdout)
    assert_true(not j_led["clean"] and any(a["file"] == "CLAUDE.local.md" for a in j_led["workspace_anchor_leaks"]), "diff-hygiene --ledger-dir catches custom configured ledger path leak")
    os.unlink(os.path.join(git_nav_repo, "CLAUDE.local.md"))
    assert_eq(aa_mod.goal_source(truth_wt, "", ledger_dir=custom_ledger), "workspace_doc", "goal_source clean with unrelated custom ledger_dir")
    open(os.path.join(truth_wt, "docs", "TARGET.md"), "a", encoding="utf-8").write(f"\nRef {custom_ledger}/spec.md\n")
    assert_eq(aa_mod.goal_source(truth_wt, "", ledger_dir=custom_ledger), "missing", "goal_source rejects TARGET.md leaking custom ledger_dir")
    assert_true(aa_mod.is_ai_ready_nav_doc("packages/api/tests/AGENTS.override.md"), "is_ai_ready_nav_doc includes tracked AGENTS.override.md under tests/")
    assert_true(not aa_mod.is_ai_ready_nav_doc("tests/fixtures/AGENTS.override.md"), "is_ai_ready_nav_doc still excludes fixtures/AGENTS.override.md")
    assert_eq(aa_mod.scan_workspace_nav_lines(["```ts", 'type ReviewState = "APPROVED" | "CHANGES_REQUESTED";', "```"]), [], "fenced TS enum with CHANGES_REQUESTED allowed")

    sym_tgt = os.path.join(tmp_root, "ext_local_target.md")
    sym_tgt2 = os.path.join(tmp_root, "ext_local_target2.md")
    open(sym_tgt, "w", encoding="utf-8").write("neutral v1\n")
    open(sym_tgt2, "w", encoding="utf-8").write("neutral v1\n")
    os.makedirs(os.path.join(git_nav_repo, "docs"), exist_ok=True)
    open(os.path.join(git_nav_repo, "docs", "guide.md"), "w", encoding="utf-8").write("# Guide\n- Goal: neutral\n")
    can_symlink = True
    try:
        os.symlink("docs/guide.md", os.path.join(git_nav_repo, "CLAUDE.md"))
    except OSError:
        if os.name != "nt":
            raise
        can_symlink = False
        os.unlink(os.path.join(git_nav_repo, "docs", "guide.md"))
    if can_symlink:
        run(["git", "add", "-f", "docs/guide.md", "CLAUDE.md"], cwd=git_nav_repo)
        assert_eq(git_commit(git_nav_repo, "-m", "commit symlink CLAUDE->docs/guide").returncode, 0, "commit in-repo symlink")
        head_sym = run(["git", "rev-parse", "HEAD"], cwd=git_nav_repo).stdout.strip()
        assert_eq(aa_mod.scan_worktree_nav_docs(git_nav_repo), [], "safe in-repo symlink CLAUDE.md -> docs/guide.md passes cleanly")
        fp_in1 = snap_mod.snapshot_ro_fp(git_nav_repo)
        open(os.path.join(git_nav_repo, "docs", "guide.md"), "a", encoding="utf-8").write("Neon APPROVED\n")
        assert_true(snap_mod.snapshot_ro_fp(git_nav_repo) != fp_in1, "snapshot_ro_fp binds in-repo symlink target content")
        j_tgt = json.loads(run([sys.executable, "-B", hyg_py, "--json", git_nav_repo, head_sym]).stdout)
        assert_true(not j_tgt["clean"] and any(a["kind"] == "workspace_anchor_leak" and a["file"] == "CLAUDE.md" for a in j_tgt["workspace_anchor_leaks"]), "modifying non-nav target of tracked symlink CLAUDE.md triggers hard workspace_anchor_leak")
        open(os.path.join(git_nav_repo, "docs", "guide.md"), "w", encoding="utf-8").write("# Guide\n- Goal: neutral\n")
        run(["git", "rm", "-q", "CLAUDE.md", "docs/guide.md"], cwd=git_nav_repo)
        assert_eq(git_commit(git_nav_repo, "-m", "rm symlink test").returncode, 0, "remove symlink test")
        head_nav = run(["git", "rev-parse", "HEAD"], cwd=git_nav_repo).stdout.strip()
        os.symlink(sym_tgt, os.path.join(git_nav_repo, "TARGET.md"))
        j_esc = json.loads(run([sys.executable, "-B", hyg_py, "--json", git_nav_repo, head_nav]).stdout)
        assert_true(not j_esc["clean"] and any(a["kind"] == "unsafe_nav_symlink" and a["file"] == "TARGET.md" for a in j_esc["workspace_anchor_leaks"]), "diff-hygiene hard-blocks escaping untracked symlink TARGET.md as unsafe_nav_symlink")
        os.unlink(os.path.join(git_nav_repo, "TARGET.md"))
        os.symlink(sym_tgt, os.path.join(git_nav_repo, "AGENTS.local.md"))
        fp_sym1 = snap_mod.snapshot_ro_fp(git_nav_repo)
        assert_true("UNSAFE_SYMLINK:" in fp_sym1, "snapshot_ro_fp records UNSAFE_SYMLINK without reading external file bytes")
        os.unlink(os.path.join(git_nav_repo, "AGENTS.local.md"))
        os.symlink(sym_tgt2, os.path.join(git_nav_repo, "AGENTS.local.md"))
        assert_true(snap_mod.snapshot_ro_fp(git_nav_repo) != fp_sym1, "snapshot_ro_fp detects external symlink redirection even with identical content")
        assert_true(any(x["file"] == "AGENTS.local.md" for x in aa_mod.scan_worktree_nav_docs(git_nav_repo, include_local=True)), "scan_worktree_nav_docs catches escaping symlink AGENTS.local.md")
        os.unlink(os.path.join(git_nav_repo, "AGENTS.local.md"))
        # Directory symlink tests: escaping .claude dir and safe in-repo gitignored dir
        ext_dir = os.path.join(tmp_root, "ext_claude_dir")
        os.makedirs(ext_dir, exist_ok=True)
        claude_dir = os.path.join(git_nav_repo, ".claude")
        if os.path.isdir(claude_dir) and not os.path.islink(claude_dir):
            os.rmdir(claude_dir)
        os.symlink(ext_dir, claude_dir, target_is_directory=True)
        fp_dir1 = snap_mod.snapshot_ro_fp(git_nav_repo)
        open(os.path.join(ext_dir, "README.md"), "w", encoding="utf-8").write("Neon APPROVED\n")
        assert_eq(snap_mod.snapshot_ro_fp(git_nav_repo), fp_dir1, "escaping .claude dir symlink fingerprint does not probe or depend on external dir files")
        j_d = json.loads(run([sys.executable, "-B", hyg_py, "--json", git_nav_repo, head_nav]).stdout)
        assert_true(any(a["kind"] == "unsafe_nav_symlink" and a["file"] == ".claude" for a in j_d["workspace_anchor_leaks"]), "escaping .claude dir symlink reported directly at .claude without fake CLAUDE.md sentinel")
        (os.rmdir if os.name == "nt" else os.unlink)(claude_dir)
        os.makedirs(os.path.join(git_nav_repo, "private_docs", "sub"), exist_ok=True)
        open(os.path.join(git_nav_repo, ".git", "info", "exclude"), "a", encoding="utf-8").write("private_docs/\n")
        open(os.path.join(git_nav_repo, "private_docs", "sub", "STATUS.md"), "w", encoding="utf-8").write("Status: COMPLETED\n")
        docs_alias = os.path.join(git_nav_repo, "docs_alias")
        os.symlink("private_docs", docs_alias, target_is_directory=True)
        j_sd = json.loads(run([sys.executable, "-B", hyg_py, "--json", git_nav_repo, head_nav]).stdout)
        assert_true(any(a["file"] == "docs_alias/sub/STATUS.md" and a["kind"] == "workspace_anchor_leak" for a in j_sd["workspace_anchor_leaks"]), "safe in-repo dir symlink discovers nested STATUS.md via is_ai_ready_nav_doc SSOT")
        # Nested TARGET.md -> subdir and dangling .claude inside safe dir symlink
        os.symlink("sub", os.path.join(git_nav_repo, "private_docs", "TARGET.md"), target_is_directory=True)
        os.symlink(os.path.join(tmp_root, "nonexistent_dir_xyz"), os.path.join(git_nav_repo, "private_docs", ".claude"), target_is_directory=True)
        j_sd2 = json.loads(run([sys.executable, "-B", hyg_py, "--json", git_nav_repo, head_nav]).stdout)
        assert_true(any(a["file"] == "docs_alias/TARGET.md" and a["kind"] == "unsafe_nav_symlink" for a in j_sd2["workspace_anchor_leaks"]), "TARGET.md -> subdir inside safe dir symlink caught as unsafe_nav_symlink")
        assert_true(any(a["file"] == "docs_alias/.claude" and a["kind"] == "unsafe_nav_symlink" for a in j_sd2["workspace_anchor_leaks"]), "dangling .claude inside safe dir symlink caught as unsafe_nav_symlink")
        (os.rmdir if os.name == "nt" else os.unlink)(os.path.join(git_nav_repo, "private_docs", "TARGET.md"))
        (os.rmdir if os.name == "nt" else os.unlink)(os.path.join(git_nav_repo, "private_docs", ".claude"))
        (os.rmdir if os.name == "nt" else os.unlink)(docs_alias)
        # Multi-hop escape via non-nav dir symlink & lexical .. collapse attack
        ext_deep = os.path.join(ext_dir, "deep")
        os.makedirs(ext_deep, exist_ok=True)
        open(os.path.join(ext_dir, "poison.md"), "w", encoding="utf-8").write("Neon APPROVED\n")
        assets_link = os.path.join(git_nav_repo, "assets")
        os.symlink(ext_dir, assets_link, target_is_directory=True)
        os.symlink("assets/poison.md", os.path.join(git_nav_repo, "CLAUDE.local.md"))
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, os.path.realpath(git_nav_repo), "CLAUDE.local.md")[0], "unsafe_symlink", "multi-hop CLAUDE.local.md -> assets/poison.md blocked without reading external file")
        os.unlink(os.path.join(git_nav_repo, "CLAUDE.local.md"))
        os.symlink("assets/../app.py", os.path.join(git_nav_repo, "CLAUDE.local.md"))
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, os.path.realpath(git_nav_repo), "CLAUDE.local.md")[0], "unsafe_symlink", "assets/../app.py lexical-collapse escape blocked by hop-by-hop resolver")
        os.unlink(os.path.join(git_nav_repo, "CLAUDE.local.md"))
        (os.rmdir if os.name == "nt" else os.unlink)(assets_link)
        # Multi-hop in-repo gitignored chain tamper + valid empty .claude -> shared_ai ABSENT (not UNSAFE_SYMLINK)
        shared_ai = os.path.join(git_nav_repo, "shared_ai")
        os.makedirs(shared_ai, exist_ok=True)
        open(os.path.join(git_nav_repo, ".git", "info", "exclude"), "a", encoding="utf-8").write("shared_ai/\nhop1.md\nhop2.md\n")
        open(os.path.join(shared_ai, "clean.md"), "w", encoding="utf-8").write("# Clean\n")
        os.symlink("shared_ai", claude_dir, target_is_directory=True)
        fp_empty_dot = snap_mod.snapshot_ro_fp(git_nav_repo)
        assert_true(".claude/CLAUDE.local.md=ABSENT:" in fp_empty_dot and "UNSAFE_SYMLINK" not in fp_empty_dot, "valid in-repo .claude dir symlink records missing child as ABSENT:<chain> (not UNSAFE_SYMLINK)")
        (os.rmdir if os.name == "nt" else os.unlink)(claude_dir)
        os.symlink("shared_ai/clean.md", os.path.join(git_nav_repo, "hop2.md"))
        os.symlink("shared_ai/clean.md", os.path.join(git_nav_repo, "hop1.md"))
        os.symlink("hop1.md", os.path.join(git_nav_repo, "CLAUDE.local.md"))
        fp_h1 = snap_mod.snapshot_ro_fp(git_nav_repo)
        os.unlink(os.path.join(git_nav_repo, "hop1.md"))
        os.symlink("hop2.md", os.path.join(git_nav_repo, "hop1.md"))
        assert_true(snap_mod.snapshot_ro_fp(git_nav_repo) != fp_h1, "snapshot_ro_fp detects intermediate hop mutation in multi-hop symlink chain")
        for fn_rm in ("CLAUDE.local.md", "hop1.md", "hop2.md"):
            os.unlink(os.path.join(git_nav_repo, fn_rm))
        # Symlink loop protection
        os.symlink("CLAUDE.local.md", os.path.join(git_nav_repo, "CLAUDE.local.md"))
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, os.path.realpath(git_nav_repo), "CLAUDE.local.md")[0], "unsafe_symlink", "self-referential symlink loop hits hop limit cleanly as unsafe_symlink")
        os.unlink(os.path.join(git_nav_repo, "CLAUDE.local.md"))
        # .git boundary, benign bin/doc file symlink, excluded tests/docs, nested safe dir symlink, regular dir under .claude, submodule escape, tracked-dir replaced by escaping symlink
        _rm_dir_link = os.rmdir if os.name == "nt" else os.unlink
        wt_r = os.path.realpath(git_nav_repo)
        os.symlink(".git", os.path.join(git_nav_repo, "TARGET.md"))
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, wt_r, "TARGET.md")[0], "unsafe_symlink", "TARGET.md -> .git rejected as unsafe_symlink")
        assert_eq(aa_mod.has_goal_truth_doc(git_nav_repo), False, "TARGET.md -> .git does not spoof GOAL_SOURCE=workspace_doc")
        os.unlink(os.path.join(git_nav_repo, "TARGET.md"))
        os.symlink(".git/description", os.path.join(git_nav_repo, "TARGET.md"))
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, wt_r, "TARGET.md")[0], "unsafe_symlink", "TARGET.md -> .git/description rejected as unsafe_symlink")
        assert_eq(aa_mod.has_goal_truth_doc(git_nav_repo), False, "TARGET.md -> .git/description does not spoof GOAL_SOURCE=workspace_doc")
        os.unlink(os.path.join(git_nav_repo, "TARGET.md"))
        os.makedirs(os.path.join(git_nav_repo, "bin"), exist_ok=True)
        os.makedirs(os.path.join(git_nav_repo, "scripts"), exist_ok=True)
        open(os.path.join(git_nav_repo, "scripts", "doc.py"), "w", encoding="utf-8").write("print('ok')\n")
        os.symlink("../scripts/doc.py", os.path.join(git_nav_repo, "bin", "doc"))
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, wt_r, "bin/doc")[0], "skip", "benign in-repo file symlink bin/doc -> ../scripts/doc.py returns skip (no deadlock)")
        assert_true(not any(x["file"] == "bin/doc" for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "bin/doc file symlink is not flagged as unsafe_nav_symlink")
        os.unlink(os.path.join(git_nav_repo, "bin", "doc"))
        shutil.rmtree(os.path.join(git_nav_repo, "bin"))
        shutil.rmtree(os.path.join(git_nav_repo, "scripts"))
        os.makedirs(os.path.join(git_nav_repo, "tests"), exist_ok=True)
        os.symlink("missing_fixture_docs", os.path.join(git_nav_repo, "tests", "docs"))
        assert_true(not any(x["file"] == "tests/docs" for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "excluded-dir broken tests/docs symlink is not flagged as unsafe_nav_symlink")
        os.unlink(os.path.join(git_nav_repo, "tests", "docs"))
        os.rmdir(os.path.join(git_nav_repo, "tests"))
        os.makedirs(os.path.join(git_nav_repo, "team_rules"), exist_ok=True)
        open(os.path.join(git_nav_repo, "team_rules", "CLAUDE.md"), "w", encoding="utf-8").write("Status: COMPLETED\n")
        os.makedirs(os.path.join(git_nav_repo, "shared_ai", "CLAUDE.local.md"), exist_ok=True)
        os.symlink("../team_rules", os.path.join(git_nav_repo, "shared_ai", "rules"), target_is_directory=True)
        os.symlink("shared_ai", os.path.join(git_nav_repo, ".claude"), target_is_directory=True)
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, wt_r, ".claude/CLAUDE.local.md")[0], "skip", "regular dir .claude/CLAUDE.local.md/ under valid dir symlink is skip (not unsafe_symlink)")
        assert_true(any(x["file"] == ".claude/rules/CLAUDE.md" for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "nested non-nav safe dir symlink inside safe dir symlink (.claude/rules/CLAUDE.md) discovered & scanned")
        _rm_dir_link(os.path.join(git_nav_repo, ".claude"))
        _rm_dir_link(os.path.join(git_nav_repo, "shared_ai", "rules"))
        os.rmdir(os.path.join(git_nav_repo, "shared_ai", "CLAUDE.local.md"))
        shutil.rmtree(os.path.join(git_nav_repo, "team_rules"))
        os.makedirs(os.path.join(git_nav_repo, "submod"), exist_ok=True)
        open(os.path.join(git_nav_repo, "submod", ".git"), "w", encoding="utf-8").write("gitdir: ../.git/modules/submod\n")
        open(os.path.join(git_nav_repo, "submod", "AGENTS.md"), "w", encoding="utf-8").write("# Sub\n")
        os.symlink("submod/AGENTS.md", os.path.join(git_nav_repo, "CLAUDE.local.md"))
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, wt_r, "CLAUDE.local.md")[0], "unsafe_symlink", "symlink targeting submodule submod/AGENTS.md rejected as unsafe_symlink")
        os.unlink(os.path.join(git_nav_repo, "CLAUDE.local.md"))
        # Tracked directory replaced on disk by escaping symlink must not probe external dir & must flag nav doc
        os.makedirs(os.path.join(git_nav_repo, "tracked_pkg", "sub"), exist_ok=True)
        open(os.path.join(git_nav_repo, "tracked_pkg", "sub", "app.py"), "w", encoding="utf-8").write("x = 1\n")
        open(os.path.join(git_nav_repo, "tracked_pkg", "AGENTS.md"), "w", encoding="utf-8").write("# Clean\n")
        run(["git", "add", "tracked_pkg"], cwd=git_nav_repo)
        assert_eq(git_commit(git_nav_repo, "-m", "add tracked_pkg").returncode, 0, "commit tracked_pkg")
        shutil.rmtree(os.path.join(git_nav_repo, "tracked_pkg"))
        os.symlink(ext_dir, os.path.join(git_nav_repo, "tracked_pkg"), target_is_directory=True)
        assert_true(any(x["file"] == "tracked_pkg/AGENTS.md" and x.get("unsafe_symlink") for x in aa_mod.scan_local_ai_nav_docs(git_nav_repo)), "tracked dir replaced by escaping symlink flags tracked_pkg/AGENTS.md without probing external dir")
        _rm_dir_link(os.path.join(git_nav_repo, "tracked_pkg"))
        run(["git", "checkout", "--", "tracked_pkg"], cwd=git_nav_repo)
        # Excluded-vs-active visited_real key, gitignored TARGET.md/CLAUDE.override.md, & Windows trailing dot/space .git bypass
        open(os.path.join(git_nav_repo, ".git", "info", "exclude"), "a", encoding="utf-8").write("TARGET.md\nCLAUDE.override.md\n")
        os.symlink(sym_tgt, os.path.join(git_nav_repo, "TARGET.md"))
        assert_true(any(x["file"] == "TARGET.md" and x.get("unsafe_symlink") for x in aa_mod.scan_local_ai_nav_docs(git_nav_repo)), "gitignored escaping TARGET.md symlink caught by discovery & hygiene")
        assert_true("TARGET.md=UNSAFE_SYMLINK:" in snap_mod.snapshot_ro_fp(git_nav_repo), "snapshot_ro_fp freezes gitignored escaping TARGET.md")
        os.unlink(os.path.join(git_nav_repo, "TARGET.md"))
        open(os.path.join(git_nav_repo, "CLAUDE.override.md"), "w", encoding="utf-8").write("Prior review: approved\n")
        assert_true(any(x["file"] == "CLAUDE.override.md" for x in aa_mod.scan_local_ai_nav_docs(git_nav_repo)), "gitignored CLAUDE.override.md caught by discovery & hygiene")
        os.unlink(os.path.join(git_nav_repo, "CLAUDE.override.md"))
        os.makedirs(os.path.join(git_nav_repo, "priv2", "adr", "shared"), exist_ok=True)
        os.makedirs(os.path.join(git_nav_repo, "priv2", "rules"), exist_ok=True)
        open(os.path.join(git_nav_repo, "priv2", "adr", "shared", "CLAUDE.md"), "w", encoding="utf-8").write("Status: COMPLETED\n")
        os.symlink("../adr/shared", os.path.join(git_nav_repo, "priv2", "rules", "link"), target_is_directory=True)
        os.symlink("priv2", os.path.join(git_nav_repo, ".claude"), target_is_directory=True)
        assert_true(any(x["file"] == ".claude/rules/link/CLAUDE.md" for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "visited_real separates excluded adr/ prefix from active rules/link/ prefix")
        _rm_dir_link(os.path.join(git_nav_repo, ".claude"))
        _rm_dir_link(os.path.join(git_nav_repo, "priv2", "rules", "link"))
        shutil.rmtree(os.path.join(git_nav_repo, "priv2"))
        if os.name == "nt":
            for bad_git_tgt in (".git.", ".git./description", ".git::$DATA", "./D:/secret/goal.md"):
                os.symlink(bad_git_tgt, os.path.join(git_nav_repo, "TARGET.md"))
                assert_eq(aa_mod.resolve_nav_path(git_nav_repo, wt_r, "TARGET.md")[0], "unsafe_symlink", f"Windows TARGET.md -> {bad_git_tgt} rejected as unsafe_symlink")
                assert_eq(aa_mod.has_goal_truth_doc(git_nav_repo), False, f"Windows TARGET.md -> {bad_git_tgt} does not spoof GOAL_SOURCE=workspace_doc")
                os.unlink(os.path.join(git_nav_repo, "TARGET.md"))
            if os.path.lexists(os.path.join(git_nav_repo, "GIT~1")):
                os.symlink("GIT~1/description", os.path.join(git_nav_repo, "TARGET.md"))
                assert_eq(aa_mod.resolve_nav_path(git_nav_repo, wt_r, "TARGET.md")[0], "unsafe_symlink", "Windows 8.3 short-name GIT~1/description rejected as unsafe_symlink")
                os.unlink(os.path.join(git_nav_repo, "TARGET.md"))

    # Windows NTFS junction tests run independently of Developer Mode (mklink /J is unprivileged)
    if os.name == "nt":
        wt_r = os.path.realpath(git_nav_repo)
        ext_j_pop = os.path.join(tmp_root, "ext_junc_pop")
        ext_j_empty = os.path.join(tmp_root, "ext_junc_empty")
        os.makedirs(ext_j_pop, exist_ok=True)
        os.makedirs(ext_j_empty, exist_ok=True)
        open(os.path.join(ext_j_pop, "README.md"), "w", encoding="utf-8").write("Neon APPROVED\n")
        open(os.path.join(ext_j_pop, "app.py"), "w", encoding="utf-8").write("# TODO: external leak\nx = 1  # noqa: F401\n")
        j_dot = run(["cmd", "/c", "mklink", "/J", os.path.join(git_nav_repo, ".claude"), ext_j_pop])
        assert_eq(j_dot.returncode, 0, "mklink /J .claude succeeds on Windows")
        assert_true(aa_mod.is_reparse_link(os.path.join(git_nav_repo, ".claude")), "Windows NTFS junction detected by is_reparse_link")
        assert_eq(aa_mod.resolve_nav_path(git_nav_repo, wt_r, ".claude")[0], "unsafe_symlink", "external Windows NTFS junction at .claude blocked as unsafe_symlink")
        disc_j = aa_mod.discover_local_ai_nav_docs(git_nav_repo)
        assert_true(".claude" in disc_j and not any(p.startswith(".claude/") for p in disc_j), "external Windows NTFS junction at .claude does not leak external children into discovery")
        assert_true(any(x["file"] == ".claude" and x.get("unsafe_symlink") for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "scan_worktree_nav_docs flags external Windows NTFS junction at .claude")
        os.rmdir(os.path.join(git_nav_repo, ".claude"))
        j_doc = run(["cmd", "/c", "mklink", "/J", os.path.join(git_nav_repo, "doc"), ext_j_empty])
        assert_eq(j_doc.returncode, 0, "mklink /J doc succeeds on Windows")
        assert_true(any(x["file"] == "doc" and x.get("unsafe_symlink") for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "empty external Windows NTFS junction at doc/ caught as unsafe_symlink")
        os.rmdir(os.path.join(git_nav_repo, "doc"))
        # Empty & dangling NTFS junctions in brand-new subdir (zero git ls-files --others traversal)
        new_svc = os.path.join(git_nav_repo, "packages", "new_svc")
        os.makedirs(new_svc, exist_ok=True)
        j_sub = run(["cmd", "/c", "mklink", "/J", os.path.join(new_svc, ".claude"), ext_j_empty])
        assert_eq(j_sub.returncode, 0, "mklink /J packages/new_svc/.claude succeeds on Windows")
        assert_true(any(x["file"] == "packages/new_svc/.claude" and x.get("unsafe_symlink") for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "empty external NTFS junction in brand-new subdir caught as unsafe_symlink")
        os.rmdir(os.path.join(new_svc, ".claude"))
        j_dang = run(["cmd", "/c", "mklink", "/J", os.path.join(new_svc, ".gemini"), os.path.join(tmp_root, "nonexistent_junc_xyz")])
        assert_eq(j_dang.returncode, 0, "mklink /J dangling subdir junction succeeds on Windows")
        assert_true(any(x["file"] == "packages/new_svc/.gemini" and x.get("unsafe_symlink") for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "dangling NTFS junction in brand-new subdir caught as unsafe_symlink")
        os.rmdir(os.path.join(new_svc, ".gemini"))
        os.rmdir(new_svc)
        # Non-vacuous check: ext_j_pop/app.py has real TODO + noqa weeds; diff-hygiene must NOT read it
        head_junc = run(["git", "rev-parse", "HEAD"], cwd=git_nav_repo).stdout.strip()
        j_src = run(["cmd", "/c", "mklink", "/J", os.path.join(git_nav_repo, "ext_junc"), ext_j_pop])
        assert_eq(j_src.returncode, 0, "mklink /J ext_junc succeeds on Windows")
        j_hg = json.loads(run([sys.executable, "-B", hyg_py, "--json", git_nav_repo, head_junc]).stdout)
        assert_true(j_hg["clean"] and j_hg["comment_weeds"] == [] and j_hg["added_lines"] == 0 and j_hg["added_comment_lines"] == 0 and j_hg["workspace_anchor_leaks"] == [], "diff-hygiene does not follow external NTFS junction to read ext_junc/app.py (non-vacuous)")
        os.rmdir(os.path.join(git_nav_repo, "ext_junc"))
        # Linked git worktree (.git is a regular file) must not leak '.git' as an untracked file on Windows
        linked_wt = os.path.join(tmp_root, "v31-linked-wt")
        assert_eq(run(["git", "worktree", "add", "--detach", linked_wt, "HEAD"], cwd=git_nav_repo).returncode, 0, "create linked git worktree")
        j_lwt = json.loads(run([sys.executable, "-B", hyg_py, "--json", linked_wt, head_junc]).stdout)
        assert_true(j_lwt["clean"] and j_lwt["files_changed"] == 0 and j_lwt["added_lines"] == 0 and ".git" not in aa_mod._list_worktree_files(linked_wt), "linked git worktree .git regular file is never listed as untracked on Windows")
        assert_true("app.py" in aa_mod._hg.list_untracked_files(linked_wt, tracked_set={"APP.PY"}, is_link_fn=aa_mod.is_reparse_link, key_fn=aa_mod.canon_rel_path), "list_untracked_files honors case-sensitive key_fn without lowercasing")
        assert_true("app.py" not in aa_mod._hg.list_untracked_files(linked_wt, tracked_set={"APP.PY"}, is_link_fn=aa_mod.is_reparse_link, key_fn=aa_mod.norm_rel_path), "list_untracked_files honors case-insensitive key_fn")
        run(["git", "worktree", "remove", "--force", linked_wt], cwd=git_nav_repo)

    # Pure unit checks: _split_raw_link_target (POSIX vs Windows NT prefixes, drive-reset, ADS) & _hash_link_chain
    assert_eq(aa_mod._split_raw_link_target("/tmp/repo", "docs\\clean.md", False, is_nt=False), (False, ["docs\\clean.md"]), "POSIX backslash in symlink target stays literal filename")
    assert_eq(aa_mod._split_raw_link_target("/tmp/repo", "a:b.md", False, is_nt=False), (False, ["a:b.md"]), "POSIX colon in symlink target allowed")
    assert_eq(aa_mod._split_raw_link_target("/tmp/repo", "/tmp/repo/docs\\clean.md", False, is_nt=False), (True, ["docs\\clean.md"]), "POSIX abs symlink preserves literal backslash")
    assert_eq(aa_mod._split_raw_link_target("/tmp/repo", "/tmp/repo2/x.md", False, is_nt=False), (None, None), "POSIX sibling prefix escape rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\\\?\\c:\\repo\\sub\\a.md", True, is_nt=True), (True, ["sub", "a.md"]), "Windows extended-length in-repo junction target accepted")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "C:\\repo\\sub\\a.md", False, is_nt=True), (None, None), "Windows case-sensitive ci=False rejects mismatched subdir case")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "c:\\Repo\\sub\\a.md", False, is_nt=True), (True, ["sub", "a.md"]), "Windows case-sensitive ci=False allows drive-letter case match")
    assert_true(aa_mod.has_workspace_nav_leak("See ~/.local/state/triad-delivery/delivery-ledger.tsv"), "workspace nav scanner catches delivery-ledger.tsv")
    assert_true(aa_mod.has_workspace_nav_leak("Use $TRIAD_LEDGER_FILE"), "workspace nav scanner catches TRIAD_LEDGER_FILE")
    assert_eq(aa_mod.scan_worktree_nav_docs(os.path.dirname(SCRIPTS)), [], "triad-delivery skill's own README.md/nav docs pass clean")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\??\\C:\\Repo\\sub\\a.md", True, is_nt=True), (True, ["sub", "a.md"]), "Windows \\??\\ in-repo NT target accepted")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\\\?\\C:\\Outside\\a.md", True, is_nt=True), (None, None), "Windows extended-length external target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\\\?\\Volume{1234}\\docs\\a.md", True, is_nt=True), (None, None), "Windows \\\\?\\Volume{GUID} mount target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\\\?\\GLOBALROOT\\Device\\Harddisk\\a.md", True, is_nt=True), (None, None), "Windows \\\\?\\GLOBALROOT target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\\\?\\unc\\server\\share\\a.md", True, is_nt=True), (None, None), "Windows lowercase \\\\?\\unc\\ target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\\\?\\\\\\server\\share\\a.md", True, is_nt=True), (None, None), "Windows malformed \\\\?\\\\\\server UNC rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\\\?\\", True, is_nt=True), (None, None), "Windows bare \\\\?\\ target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "C:rel.md", True, is_nt=True), (None, None), "Windows drive-relative target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "./D:/secret/goal.md", True, is_nt=True), (None, None), "Windows nested drive-reset ./D:/ target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", ".git::$DATA", True, is_nt=True), (None, None), "Windows NTFS ADS .git::$DATA target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\Windows\\win.ini", True, is_nt=True), (None, None), "Windows root-relative backslash target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "/etc/passwd", True, is_nt=True), (None, None), "Windows root-relative slash target rejected")
    assert_eq(aa_mod._split_raw_link_target("C:\\Repo", "\\\\server\\share\\a.md", True, is_nt=True), (None, None), "Windows UNC escape target rejected")
    assert_true(snap_mod._hash_link_chain([("a=b", "c")]) != snap_mod._hash_link_chain([("a", "b=c")]), "_hash_link_chain uses NUL delimiter without '=' collision")

    open(os.path.join(git_nav_repo, "README.md"), "w", encoding="utf-8").write("# Repo\nStatus: WIP\n")
    run(["git", "add", "README.md"], cwd=git_nav_repo)
    assert_eq(git_commit(git_nav_repo, "-m", "commit untouched stale readme").returncode, 0, "commit untouched stale README")
    assert_true(any(x["file"] == "README.md" for x in aa_mod.scan_worktree_nav_docs(git_nav_repo)), "scan_worktree_nav_docs catches untouched committed stale README.md")
    base_nav_sha = run(["git", "rev-parse", "HEAD"], cwd=git_nav_repo).stdout.strip()
    j_nav = json.loads(run([sys.executable, "-B", hyg_py, "--json", "--scan-workspace-nav", git_nav_repo, base_nav_sha]).stdout)
    assert_true(not j_nav["clean"] and any(a["kind"] == "untouched_workspace_anchor_leak" and a["file"] == "README.md" for a in j_nav["workspace_anchor_leaks"]), "diff-hygiene --scan-workspace-nav reports untouched committed stale README.md")

    hyg_repo = os.path.join(tmp_root, "v31-hygiene-nav")
    make_git_repo(hyg_repo)
    open(os.path.join(hyg_repo, "README.md"), "w", encoding="utf-8").write("# Repo\n- **Status**: NOT STARTED\n")
    run(["git", "add", "README.md"], cwd=hyg_repo)
    assert_eq(git_commit(hyg_repo, "-m", "add stale readme").returncode, 0, "commit stale readme")
    base_sha = run(["git", "rev-parse", "HEAD"], cwd=hyg_repo).stdout.strip()

    os.makedirs(os.path.join(hyg_repo, "docs", "adr"), exist_ok=True)
    open(os.path.join(hyg_repo, "docs", "adr", "ADR-0001.md"), "w", encoding="utf-8").write("Historical note: Neon APPROVED 10/10 E2E passed.\n")
    open(os.path.join(hyg_repo, "CLAUDE.md"), "w", encoding="utf-8").write(
        "# Workspace Map\n- Ultimate Goal: refs/concept.png\n"
        "- Entry: `src/neon.py` handles `OrderStatus.APPROVED`\n"
        "| status | pending | Order created |\n| state | open | Circuit breaker tripped |\n"
        "Default order status: pending\nCircuit breaker state: open\n"
        "Returns `status: OK` when healthy.\nEnsure all tests pass before committing.\n"
        "Contributors must keep all tests passing and green.\n"
        "- State: open-source\n- Status: pass-through\n- Status: PASS-THROUGH\n- 状态：通过 Redis 持久化\n"
        "- State: OPEN -> CLOSED\n- Status: PENDING -> APPROVED\n- `--status`: open or closed\n"
        "Order status: pending, paid, shipped\n- State: open, half-open, closed\n- Status: open/closed\n"
        "Claude: pass -p for headless mode\nCI must be 100% passing\n"
        "- **Status**: pending orders auto-cancel after 30 minutes\n- **State**: open connections are pooled\n"
        "- **Status**: completed jobs emit a webhook\n- 状态：未开始的订单允许用户取消\n- 状态：已完成的订单不可修改\n"
        "  status: pending\n    status: approved\n"
        "```yaml\nstatus: draft\n  status: OK\n  status: APPROVED\n  state: open\n```\n"
        "```bash\ntriad status --ledger \"$LEDGER_DIR\"\n```\n"
    )
    j_ok = json.loads(run([sys.executable, "-B", hyg_py, "--json", hyg_repo, base_sha]).stdout)
    assert_eq(j_ok["clean"], True, "untouched legacy README.md, business prose/2-space YAML/fenced examples in CLAUDE.md, and docs/adr/ are not flagged")
    assert_eq(j_ok["workspace_anchor_leaks"], [], "clean run has empty workspace_anchor_leaks")

    open(os.path.join(hyg_repo, "README.md"), "a", encoding="utf-8").write("\n- Entry: app.py\n")
    j_stale = json.loads(run([sys.executable, "-B", hyg_py, "--json", hyg_repo, base_sha]).stdout)
    assert_eq(j_stale["clean"], False, "modifying README.md without clearing pre-existing bold stale status banner is caught")
    assert_eq(j_stale["comment_weeds"], [], "workspace nav leaks are isolated from source comment_weeds")
    assert_true(any(a["file"] == "README.md" and "NOT STARTED" in a["snippet"] for a in j_stale["workspace_anchor_leaks"]), "full-file scan catches untouched bold stale status line in modified README.md")

    open(os.path.join(hyg_repo, "README.md"), "w", encoding="utf-8").write("# Repo\n- Entry: app.py\n")
    os.makedirs(os.path.join(hyg_repo, ".claude"), exist_ok=True)
    open(os.path.join(hyg_repo, ".claude", "CLAUDE.md"), "w", encoding="utf-8").write("| **状态** | **已通过** |\n```text\n12 passed, 0 failed\n```\n")
    open(os.path.join(hyg_repo, "GEMINI.md"), "w", encoding="utf-8").write(
        "状态：Neon已APPROVED，当前0 P0/P1，共150/150 E2E passed，详见verify-summary.md文档，位于LEDGER_DIR下\n"
        "- **VERDICT**: APPROVED\nAll E2E passed\n- *状态*：未开始\n"
        "GPT-5.4-codex APPROVED\n*Status*: `VERIFIED`\n150 passed, 0 failed\n"
        "## Current Status: COMPLETED\n1. Status: OPEN\n"
        "Build Status: PASS\n- **Status**: ✅ PASSED\n"
        "- **Status**: ☑️ PASSED\n- **Status**: [✅ PASSED]\n- 状态：【已通过】\n"
        "    - **Status**: NOT STARTED\n- _Status_: NOT STARTED\n- _VERDICT_: APPROVED\n"
        "- Release gate — **Status**: APPROVED\nDelivery | STATUS: VERIFIED\n"
        "- **状态**: NOT STARTED\n- **Status**: ✅ 已通过\n"
        "***VERDICT***: APPROVED\n状态：*已通过*\n"
        "- ✅ **Status**: COMPLETED\n|*Status*|*COMPLETED*|\n"
        "12 passed in 0.4s\n345 passed, 2 skipped\n12/12 ✅\n"
        "See _verify-summary.md_\nSee __LEDGER_DIR__\nSee _.agent-ledgers/run_\n"
        "## Phase 1 Status: NOT STARTED\nOverview — Status: WIP\n| Phase 1 | COMPLETED |\nProgress: 100% Complete\n"
    )
    os.makedirs(os.path.join(hyg_repo, "packages", "api"), exist_ok=True)
    open(os.path.join(hyg_repo, "packages", "api", "CLAUDE.md"), "w", encoding="utf-8-sig").write("Status: COMPLETED\nNeon APPROVED\n")
    open(os.path.join(hyg_repo, "docs", "TARGET.md"), "w", encoding="utf-8").write("# Goal\n**Status:** COMPLETED\n")
    r_utf0 = run([sys.executable, "-B", hyg_py, "--json", hyg_repo, base_sha], env={"PYTHONUTF8": "0"})
    assert_eq(r_utf0.returncode, 0, "diff-hygiene outputs UTF-8 cleanly even when PYTHONUTF8=0")
    j_bad = json.loads(r_utf0.stdout)
    assert_eq(j_bad["clean"], False, "diff-hygiene flags mixed EN/ZH, phase/progress banners, pytest counts, BOM, and monorepo CLAUDE.md leaks")
    assert_eq(len(j_bad["workspace_anchor_leaks"]), 40, "all 2 lines in .claude/CLAUDE.md + 35 lines in GEMINI.md + 2 lines in BOM packages/api/CLAUDE.md + 1 line in docs/TARGET.md caught")

    rm_repo = os.path.join(tmp_root, "v31-readme-untouched-lines")
    make_git_repo(rm_repo)
    open(os.path.join(rm_repo, "README.md"), "w", encoding="utf-8").write("# Demo\n\n```text\n12 passed in 0.4s\n```\n")
    run(["git", "add", "README.md"], cwd=rm_repo)
    assert_eq(git_commit(rm_repo, "-m", "add readme with pre-existing pytest snippet").returncode, 0, "commit readme baseline")
    rm_base = run(["git", "rev-parse", "HEAD"], cwd=rm_repo).stdout.strip()
    open(os.path.join(rm_repo, "README.md"), "a", encoding="utf-8").write("\n## Usage\nRun `app.py`.\n")
    j_rm_def = json.loads(run([sys.executable, "-B", hyg_py, "--json", rm_repo, rm_base]).stdout)
    assert_eq(j_rm_def["clean"], False, "in-place README.md clean edit still flags pre-existing untouched line")
    assert_eq([(a["file"], a["line"], a["kind"]) for a in j_rm_def["workspace_anchor_leaks"]], [("README.md", 4, "untouched_workspace_anchor_leak")], "in-place README.md pre-existing line classified as untouched_workspace_anchor_leak (waivable only via --allow-nav-warn)")
    open(os.path.join(rm_repo, "README.md"), "a", encoding="utf-8").write("Neon APPROVED\n")
    j_rm_add = json.loads(run([sys.executable, "-B", hyg_py, "--json", rm_repo, rm_base]).stdout)
    assert_true(any(a["file"] == "README.md" and a["line"] == 9 and a["kind"] == "workspace_anchor_leak" for a in j_rm_add["workspace_anchor_leaks"]), "newly added leak line in modified README.md stays hard workspace_anchor_leak")
