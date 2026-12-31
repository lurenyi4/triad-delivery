#!/usr/bin/env python3
"""Offline regression test suite for triad-delivery (dev-only; never loaded by SKILL.md)."""

import ast
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from test_helpers import (
    FALSE_CMD, IS_LINK_OR_REPARSE, REAL_SKILL, SCRIPTS, SKIP_BOTH, TRIAD, TRUE_CMD,
    assert_eq, assert_true, fill_slots, get_bash, git_commit, make_dir_link, rm_dir_link, run,
)
from test_hygiene_and_stats import (
    run_hygiene_matrix,
    run_ledger_and_stats_tests,
    run_multi_checkout_isolation_tests,
    run_v23_feedforward_and_escapes_tests,
)
from test_v24_observability import run_v24_observability_tests
from test_v28_neon_loop import run_v28_neon_loop_tests
from test_v3_qa import run_v3_qa_tests
from test_v31_goal_first import run_v31_goal_first_tests
from test_v32_ext_gate import run_v32_ext_gate_tests
from test_v33_human_e2e import run_v33_human_e2e_tests
from test_v34_human_e2e_hardening import run_v34_human_e2e_hardening_tests
from test_win_compat import run_win_compat_tests


def scan_syntax_and_ratchet(root_dirs, skill_root, frozen_py_limits):
    checked_sh = []
    checked_py = []
    for root_dir in root_dirs:
        for dp, dns, fns in os.walk(root_dir):
            kept_dirs = []
            for d in sorted(dns):
                if d in (".git", "__pycache__"):
                    continue
                d_path = os.path.join(dp, d)
                if IS_LINK_OR_REPARSE(d_path):
                    raise AssertionError(f"FAIL: symlinked directory forbidden: {os.path.relpath(d_path, skill_root)}")
                kept_dirs.append(d)
            dns[:] = kept_dirs
            for fn in sorted(fns):
                fp = os.path.join(dp, fn)
                rel = os.path.relpath(fp, skill_root)
                if IS_LINK_OR_REPARSE(fp):
                    raise AssertionError(f"FAIL: symlinked file forbidden: {rel}")
                if not os.path.isfile(fp):
                    continue
                if fn.endswith(".sh"):
                    assert_eq(run([get_bash(), "-n", fp]).returncode, 0, f"bash -n {rel}")
                    checked_sh.append(rel)
                elif fn.endswith(".py") or rel == os.path.join("scripts", "triad"):
                    with open(fp, encoding="utf-8") as fh:
                        src = fh.read()
                    ast.parse(src, filename=fp)
                    print(f"PASS: ast.parse {rel}")
                    n_lines = len(src.splitlines())
                    limit = frozen_py_limits.get(rel, 500)
                    assert_true(n_lines <= limit, f"L2 file-size ratchet {rel} ({n_lines} <= {limit})")
                    checked_py.append(rel)
    return checked_sh, checked_py


def check_syntax_links_and_ratchet():
    checked_sh, checked_py = scan_syntax_and_ratchet((SCRIPTS, TESTS_DIR), REAL_SKILL, {})
    assert_true(len(checked_sh) >= 4, f"recursive bash syntax check covered {len(checked_sh)} shell scripts")
    assert_true(os.path.join("scripts", "triad") in checked_py, "recursive L2 check covered scripts/triad")
    assert_true(len(checked_py) >= 12, f"recursive L2 file-size ratchet checked {len(checked_py)} Python files")

    for removed in (
        "scripts/run-code-review.sh",
        "scripts/run-ontology-audit.sh",
        "scripts/run-plan-review.sh",
        "scripts/lib/codex_session.py",
        "scripts/lib/ontology_session.py",
        "scripts/lib/validate_report.py",
        "scripts/lib/triad_plan.py",
    ):
        assert_true(not os.path.exists(os.path.join(REAL_SKILL, removed)), f"obsolete artifact removed on branch: {removed}")

    assert_true(
        not os.path.exists(os.path.join(REAL_SKILL, "references", "delivery-ledger.tsv")),
        "runtime delivery-ledger.tsv removed from skill directory",
    )
    skill_sz = os.path.getsize(os.path.join(REAL_SKILL, "SKILL.md"))
    assert_true(skill_sz <= 5120, f"SKILL.md <= 5 KB ({skill_sz} B)")
    assert_true(
        not os.path.exists(os.path.join(REAL_SKILL, "references", "handoff-templates.md")),
        "redundant handoff-templates.md removed",
    )
    with open(os.path.join(REAL_SKILL, "references", "circuit-breaker.md"), encoding="utf-8") as fh:
        assert_true("GLOBAL_REFRAME_DIAGNOSIS" in fh.read(), "circuit-breaker.md retains GLOBAL_REFRAME_DIAGNOSIS template")

    link_re = re.compile(r"\[[^\]]+\]\((\./[^)#]+)\)")
    broken_links = []
    for dp, dns, fns in os.walk(REAL_SKILL):
        dns[:] = sorted(d for d in dns if d not in (".git", "__pycache__", ".pytest_cache"))
        for fn in fns:
            if not fn.endswith(".md"):
                continue
            fp = os.path.join(dp, fn)
            if os.path.relpath(fp, REAL_SKILL).startswith(("docs" + os.sep + "adr", "references" + os.sep + "local")):
                continue
            with open(fp, encoding="utf-8") as fh:
                content = fh.read()
            for m in link_re.finditer(content):
                if not os.path.exists(os.path.normpath(os.path.join(dp, m.group(1)))):
                    broken_links.append((os.path.relpath(fp, REAL_SKILL), m.group(1)))
    assert_eq(broken_links, [], "all relative markdown links resolve")


def load_triad_module():
    loader = importlib.machinery.SourceFileLoader("triad_cli", TRIAD)
    spec = importlib.util.spec_from_loader("triad_cli", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def check_unit_invariants(triad_mod, handoffs, tmp_root, repo):
    assert_true(triad_mod.path_inside("/Users/demo", "/"), "path_inside handles root '/' correctly")
    assert_eq(triad_mod.norm_rc(-15), 143, "norm_rc(-15) -> 143 (128+SIGTERM)")
    assert_eq(run([TRIAD, "review"]).returncode, 2, "removed 'triad review' subcommand rejected by CLI")
    assert_eq(run([TRIAD, "plan-review"]).returncode, 2, "removed 'triad plan-review' subcommand rejected by CLI")

    sample_patch = os.path.join(tmp_root, "sample.patch")
    with open(sample_patch, "w", encoding="utf-8") as fh:
        fh.write(
            "diff --git a/z_real.py b/z_real.py\n"
            "--- a/z_real.py\n"
            "+++ b/z_real.py\n"
            "@@ -1,1 +1,2 @@\n"
            " old = 1\n"
            "+++ b/fake_inside_hunk.py\n"
            "diff --git a/bin.dat b/bin.dat\n"
            "Binary files a/bin.dat and b/bin.dat differ\n"
            "diff --git a/exec.sh b/exec.sh\n"
            "old mode 100644\n"
            "new mode 100755\n"
            "diff --git a/old_name.py b/new_name.py\n"
            "similarity index 100%\n"
            "rename from old_name.py\n"
            "rename to new_name.py\n"
            'diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\n'
            '--- "a/caf\\303\\251.py"\n'
            '+++ "b/caf\\303\\251.py"\n'
            "@@ -0,0 +1 @@\n"
            "+x = 1\n"
        )
    assert_eq(
        handoffs.extract_patch_files(sample_patch),
        ["bin.dat", "café.py", "exec.sh", "new_name.py", "old_name.py", "z_real.py"],
        "extract_patch_files skips hunk bodies, parses binary/mode/rename/quoted paths, and sorts",
    )

    assert_true(not triad_mod.safe_to_remove(os.path.join(REAL_SKILL, "scripts"), repo, []), "safe_to_remove rejects SKILL_DIR/scripts")
    assert_true(not triad_mod.safe_to_remove(os.path.join(REAL_SKILL, "SKILL.md"), repo, []), "safe_to_remove rejects SKILL_DIR/SKILL.md")
    skill_upper = os.path.join(os.path.dirname(REAL_SKILL), os.path.basename(REAL_SKILL).upper())
    home_real = os.path.realpath(os.path.expanduser("~"))
    home_upper = home_real.upper()
    if os.path.exists(skill_upper) and os.path.samefile(skill_upper, REAL_SKILL):
        assert_true(triad_mod.path_inside(os.path.join(skill_upper, "foo.tsv"), REAL_SKILL), "path_inside folds case on case-insensitive FS via samefile")
    if os.path.exists(home_upper) and os.path.samefile(home_upper, home_real):
        assert_true(not triad_mod.safe_to_remove(home_upper, repo, []), "safe_to_remove rejects case-variant HOME via samefile")
    assert_true(not triad_mod.safe_to_remove("/tmp", repo, []), "safe_to_remove rejects /tmp")
    assert_true(not triad_mod.safe_to_remove(tempfile.gettempdir(), repo, []), "safe_to_remove rejects TMPDIR root")
    assert_true(
        not triad_mod.safe_to_remove(os.path.join(tmp_root, "kept-wt"), repo, [os.path.join(tmp_root, "kept-wt")]),
        "safe_to_remove rejects protected kept worktree",
    )


def run_e2e():
    check_syntax_links_and_ratchet()
    sys.path.insert(0, os.path.join(SCRIPTS, "lib"))
    import handoffs

    triad_mod = load_triad_module()
    tmp_root = tempfile.mkdtemp(prefix="triad-v2-e2e-")
    ext_ledger_file = os.path.join(tmp_root, "state", "delivery-ledger.tsv")
    try:
        repo = os.path.join(tmp_root, "demo-repo")
        os.makedirs(repo)
        assert_eq(run(["git", "init", "-b", "main"], cwd=repo).returncode, 0, "git init demo-repo")
        run(["git", "config", "user.email", "test@example.com"], cwd=repo)
        run(["git", "config", "user.name", "Test User"], cwd=repo)
        run(["git", "config", "commit.gpgsign", "false"], cwd=repo)
        run(["git", "config", "core.hooksPath", "/dev/null"], cwd=repo)

        check_unit_invariants(triad_mod, handoffs, tmp_root, repo)

        for name, body in [
            ("app.py", "def add(a, b):\n    return a + b\n"),
            ("obsolete.py", "OLD = 1\nOLD2 = 2\n"),
            ("test_app.py", "from app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"),
            ("untouched.py", "X = 1\n"),
            ("space file.py", "S = 1\n"),
            ("legacy_shrink.py", "".join(f"L{i} = {i}\n" for i in range(12))),
            ("legacy_grow.py", "".join(f"G{i} = {i}\n" for i in range(12))),
            ("legacy_rename.py", "".join(f"R{i} = {i}\n" for i in range(12))),
        ]:
            with open(os.path.join(repo, name), "w", encoding="utf-8") as fh:
                fh.write(body)
        run(["git", "add", "."], cwd=repo)
        assert_eq(git_commit(repo, "-m", "init").returncode, 0, "initial commit")

        run_win_compat_tests(triad_mod, tmp_root, repo)
        run_multi_checkout_isolation_tests(triad_mod, tmp_root, repo)
        run_v23_feedforward_and_escapes_tests(tmp_root)
        run_v24_observability_tests(triad_mod, tmp_root)
        run_v28_neon_loop_tests(triad_mod, tmp_root)
        run_v3_qa_tests(triad_mod, tmp_root)
        run_v31_goal_first_tests(tmp_root)
        run_v32_ext_gate_tests(tmp_root)
        run_v33_human_e2e_tests(tmp_root)
        run_v34_human_e2e_hardening_tests(tmp_root)

        r_init = run([TRIAD, "init", repo, "smoke-v22", "--tier", "standard", "--json"], env={"TRIAD_LEDGER_FILE": ext_ledger_file})
        assert_eq(r_init.returncode, 0, f"triad init succeeds (stderr={r_init.stderr.strip()})")
        init_data = json.loads(r_init.stdout)
        assert_eq(init_data["REPO_HISTORY_RUNS"], 0, "cold-start init emits stable REPO_HISTORY_RUNS=0")
        assert_eq(init_data["REPO_WEEDS_RATIO"], "0/0", "cold-start init emits stable REPO_WEEDS_RATIO=0/0")
        assert_eq(init_data["REPO_RECURRING_DEFECTS"], "none", "cold-start init emits stable REPO_RECURRING_DEFECTS=none")
        assert_eq(init_data["VERIFY_INFRA"], "none", "cold-start init emits stable VERIFY_INFRA=none")
        ledger, wt, allowed = init_data["LEDGER_DIR"], init_data["WORKTREE_DIR"], init_data["ALLOWED_FILES_FILE"]
        base_sha, master_sha = init_data["WORKTREE_BASE_SHA"], init_data["MASTER_BASE_SHA"]

        r_repro_ok = run([TRIAD, "verify", "--ledger", ledger, "--repro", "--name", "bug-repro", "--json", "--", sys.executable, "-c", "import app, sys; assert hasattr(app, 'sub'), 'REPRO_BEFORE_SUB'"])
        assert_eq(r_repro_ok.returncode, 0, "verify --repro captures behavioral red-before-green failure on pre-fix base tree")
        assert_eq(json.loads(r_repro_ok.stdout)["VERIFY_STATUS"], "REPRO_CONFIRMED", "repro receipt status is REPRO_CONFIRMED")
        r_repro_bad = run([TRIAD, "verify", "--ledger", ledger, "--repro", "--name", "bad-repro", "--", sys.executable, "-c", "import app; assert app.add(1, 2) == 3"])
        assert_eq(r_repro_bad.returncode, 2, "verify --repro fails fast when repro command exits 0")

        sym_ledger = os.path.join(tmp_root, "sym-ledger")
        make_dir_link(ledger, sym_ledger)
        try:
            assert_eq(run([TRIAD, "status", "--ledger", sym_ledger]).returncode, 2, "resolve_ledger rejects symlinked --ledger")
        finally:
            rm_dir_link(sym_ledger)

        st_data = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
        assert_eq(st_data["MASTER_BASE_SHA"], master_sha, "triad status exposes MASTER_BASE_SHA")
        assert_eq(st_data["WORKTREE_BASE_SHA"], base_sha, "triad status exposes WORKTREE_BASE_SHA")
        assert_true("BRANCH_NAME" in st_data, "triad status exposes BRANCH_NAME")

        run_hygiene_matrix(wt, ledger, allowed)

        assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "R1 pre-build")
        r_zero_v = run([TRIAD, "post-build", "--ledger", ledger])
        assert_eq(r_zero_v.returncode, 2, "post-build blocks when 0 receipts exist on TREE_PRE_BUILD")
        assert_true("no VERIFIED receipt" in r_zero_v.stderr, "post-build zero-receipt stderr names missing VERIFIED receipt")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "badcmd", "--status", "VERIFIED", "--", *FALSE_CMD]).returncode, 2, "verify rejects --status VERIFIED in command mode")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "badart", "--record-only", "--status", "VERIFIED", "--summary", "x", "--artifact", "/tmp/ephemeral.png"]).returncode, 2, "verify rejects /tmp artifact path")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "badart2", "--record-only", "--status", "VERIFIED", "--summary", "x", "--artifact", os.path.dirname(ledger)]).returncode, 2, "verify rejects .agent-ledgers ancestor artifact path")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "entrypoint", "--record-only", "--status", "INCONCLUSIVE", "--summary", "staging unreachable"]).returncode, 0, "verify --record-only records INCONCLUSIVE receipt")
        assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "post-build blocks when a receipt is INCONCLUSIVE")
        assert_eq(run([TRIAD, "post-build", "--ledger", ledger, "--allow-no-verify"]).returncode, 2, "--allow-no-verify never bypasses an INCONCLUSIVE receipt")

        proof_cmd = f"import app; assert app.sub(5, 2) == 3; print('OK_PROOF', {ledger!r}, {ledger + '/state.json'!r}, 'decision-history.md', 'fix-delta.patch', 'VERIFIED_FIXED')"
        r_vok = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "entrypoint", "--json", "--", sys.executable, "-c", proof_cmd])
        assert_eq(r_vok.returncode, 0, f"triad verify --e2e executes real command and records VERIFIED (stderr={r_vok.stderr.strip()})")
        vok_out = json.loads(r_vok.stdout)
        assert_eq(vok_out["VERIFY_STATUS"], "VERIFIED", "verify receipt status is VERIFIED")
        assert_eq(vok_out["VERIFY_KIND"], "e2e", "verify --e2e records VERIFY_KIND=e2e")
        r_late_repro = run([TRIAD, "verify", "--ledger", ledger, "--repro", "--name", "late-repro", "--", *FALSE_CMD])
        assert_eq(r_late_repro.returncode, 2, "verify --repro rejects post-verification repro on already-verified tree")

        with open(os.path.join(wt, "test_app.py"), "a", encoding="utf-8") as fh:
            fh.write("\n@pytest.mark.skip\ndef test_skip():\n    x = 1  # noqa\n")
        with open(allowed, "a", encoding="utf-8") as fh:
            fh.write("test_app.py\n")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "driftcheck", "--", *TRUE_CMD]).returncode, 2, "verify rejects drifted worktree before pre-build")
        assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "pre-build with planted skipped test and noqa")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "planted", "--", *TRUE_CMD]).returncode, 0, "record VERIFIED E2E receipt on planted-smell tree")
        r_hyg_blk = run([TRIAD, "post-build", "--ledger", ledger])
        assert_eq(r_hyg_blk.returncode, 2, "post-build hard-blocks skipped_test and lint_suppression via integrated diff-hygiene")
        assert_true("skipped_test" in r_hyg_blk.stderr and "lint_suppression" in r_hyg_blk.stderr, "post-build stderr names both skipped_test and lint_suppression")

        with open(os.path.join(wt, "test_app.py"), "w", encoding="utf-8") as fh:
            fh.write("from app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
        with open(allowed, "w", encoding="utf-8") as fh:
            fh.write("app.py\nlegacy_shrink.py\n")
        assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "R1 clean pre-build")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "entrypoint", "--", sys.executable, "-c", proof_cmd]).returncode, 0, "R1 verify --e2e command passes on clean tree")
        pb_r1 = json.loads(run([TRIAD, "post-build", "--ledger", ledger, "--json"]).stdout)
        assert_eq(pb_r1["E2E_RECEIPTS"], 1, "R1 post-build reports E2E_RECEIPTS=1")

        p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full", "--json"]).stdout)
        assert_eq(p1["MASTER_BASE_SHA"], master_sha, "prepare-cr emits MASTER_BASE_SHA")
        assert_eq(p1["ONTOLOGY_ENABLED"], True, "standard prepare-cr defaults ONTOLOGY_ENABLED=True (R1 2-way)")
        assert_eq(p1["REVIEW_MODE"], "R1_2WAY_FULL_ONTO", "standard R1 prepare-cr reports REVIEW_MODE=R1_2WAY_FULL_ONTO")
        assert_eq(p1["E2E_RECEIPTS"], 1, "prepare-cr reports E2E_RECEIPTS=1")
        assert_true("EVIDENCE_FULL" not in p1 and os.path.isfile(p1["HANDOFF_ONTO"]), "standard full prepare-cr omits verify-summary.md and renders HANDOFF_ONTO")
        assert_true(not os.path.exists(os.path.join(p1["INPUT_FULL_DIR"], "full.patch")), "zero-anchor INPUT_FULL_DIR does not emit full.patch")
        hf1 = p1["HANDOFF_FULL"]
        with open(hf1, encoding="utf-8") as fh:
            hf1_txt = fh.read()
        assert_true(
            "(INITIAL_FULL)" in hf1_txt and f"repo={wt}" in hf1_txt and master_sha not in hf1_txt
            and "Self-Discovery & Anti-Anchoring Protocol" in hf1_txt and "Review Focus" in hf1_txt
            and "git status -uall" in hf1_txt and "Simplified Chinese" in hf1_txt
            and "<!-- FILL:" not in hf1_txt and "diff_patch=" not in hf1_txt and "verify-summary.md" not in hf1_txt,
            "rendered INITIAL_FULL handoff is pure repo-only with self-discovery protocol and Chinese output",
        )
        assert_eq(handoffs.scan_handoff(hf1, "full", ledger_dir=ledger, worktree_dir=wt), [], "zero-anchor full handoff passes scan_handoff immediately without manual edits")
        clean_hf1 = hf1_txt
        for label, poison, expected_substr in [
            ("LEDGER_DIR", f"\nRef: {ledger}/notes.md\n", "LEDGER_DIR"),
            ("/tmp alias of /private/tmp", "\nRef: /tmp/.agent-ledgers-501/demo-12345678-task/x.md\n", ".agent-ledgers"),
            ("KV .agent-ledgers", "\npath=.agent-ledgers/foo/bar\n", ".agent-ledgers"),
            ("${LEDGER_DIR}/state.json", "\nRead ${LEDGER_DIR}/state.json\n", "state.json"),
            ("file=state.json", "\nfile=state.json\n", "state.json"),
            ("Markdown [decision-history.md]", "\nSee [decision-history.md]\n", "decision-history.md"),
            ("Bold **circuit-breaker.md**", "\nSee **circuit-breaker.md**\n", "circuit-breaker.md"),
            ("KV prev=fix-delta.patch", "\nprev=fix-delta.patch\n", "fix-delta.patch"),
            ("KV diff=full.patch", "\ndiff=full.patch\n", "full.patch"),
            ("VERIFIED_FIXED", "\nF1: VERIFIED_FIXED\n", "VERIFIED_FIXED"),
        ]:
            with open(hf1, "w", encoding="utf-8") as fh:
                fh.write(clean_hf1 + poison)
            r_leak = run([TRIAD, "check-handoff", "--ledger", ledger])
            assert_eq(r_leak.returncode, 2, f"triad check-handoff blocks {label} leak (exit 2)")
            assert_true("handoff validation failed" in r_leak.stderr and expected_substr in r_leak.stderr, f"triad check-handoff stderr names {expected_substr} for {label}")
        with open(hf1, "w", encoding="utf-8") as fh:
            fh.write(clean_hf1 + "\nSee /tmp/custom-ledger-xyz/notes.md\n")
        errs_alias = handoffs.scan_handoff(hf1, "full", ledger_dir="/private/tmp/custom-ledger-xyz", worktree_dir=wt)
        assert_true(any("LEDGER_DIR" in e for e in errs_alias), "scan_handoff catches /tmp alias of /private/tmp LEDGER_DIR")
        with open(hf1, "w", encoding="utf-8") as fh:
            fh.write(clean_hf1)

        assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 0, "R2 snapshot-pre-fix")
        with open(os.path.join(wt, "app.py"), "a", encoding="utf-8") as fh:
            fh.write("\ndef mul(a, b):\n    return a * b\n")
        assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "R2 pre-build")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "r2-ok", "--", *TRUE_CMD]).returncode, 0, "R2 verify --e2e")
        assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "full"]).returncode, 2, "prepare-cr rejects --scope full while repair PRE_FIX_TREE is active")
        p2_dual = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "dual", "--json"]).stdout)
        assert_eq(p2_dual["AUTO_POST_BUILT"], True, "prepare-cr auto-chains post-build when VERIFIED_FP_FILE is unset")
        assert_eq(p2_dual["REVIEW_MODE"], "R2_3WAY_FOCUSED_FULL_ONTO", "R2 dual prepare-cr reports REVIEW_MODE=R2_3WAY_FOCUSED_FULL_ONTO")
        with open(p2_dual["HANDOFF_FULL"], encoding="utf-8") as fh:
            assert_true("(STAGE_2_FULL)" in fh.read(), "dual renders STAGE_2_FULL")
        with open(p2_dual["HANDOFF_FOCUSED"], encoding="utf-8") as fh:
            foc_txt = fh.read()
        assert_true("(STAGE_1_FOCUSED)" in foc_txt and "app.py" in foc_txt, "dual renders STAGE_1_FOCUSED with auto fix_delta=app.py")

        assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--scope", "focused-only"]).returncode, 2, "prepare-cr rejects removed --scope focused-only")
        assert_eq(run([get_bash(), os.path.join(SCRIPTS, "cr-lifecycle.sh"), "prepare-cr-focused"]).returncode, 2, "cr-lifecycle.sh rejects removed prepare-cr-focused")
        hf_foc = p2_dual["HANDOFF_FOCUSED"]
        assert_true("Simplified Chinese" in foc_txt and os.path.isfile(hf_foc), "dual focused handoff requires Simplified Chinese")
        r_foc_unfilled = run([TRIAD, "check-handoff", "--ledger", ledger])
        assert_eq(r_foc_unfilled.returncode, 2, "dual check-handoff blocks unfilled FILL slot")
        assert_true("handoff validation failed" in r_foc_unfilled.stderr and "FILL:" in r_foc_unfilled.stderr, "dual stderr proves enforce_handoff_clean caught FILL")
        fill_slots(hf_foc)
        with open(hf_foc, encoding="utf-8") as fh:
            clean_hf_foc = fh.read()
        with open(hf_foc, "w", encoding="utf-8") as fh:
            fh.write(clean_hf_foc + "\nSee **circuit-breaker.md**\n")
        r_foc_leak = run([TRIAD, "check-handoff", "--ledger", ledger])
        assert_eq(r_foc_leak.returncode, 2, "dual check-handoff blocks circuit-breaker.md leak in focused handoff")
        assert_true("handoff validation failed" in r_foc_leak.stderr and "circuit-breaker.md" in r_foc_leak.stderr, "dual stderr proves circuit-breaker.md leak blocked")
        with open(hf_foc, "w", encoding="utf-8") as fh:
            fh.write(clean_hf_foc)
        assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "clean dual handoffs pass check-handoff")

        with open(os.path.join(wt, "app.py"), "a", encoding="utf-8") as fh:
            fh.write("\ndef div(a, b):\n    return a / b\n")
        r_stale = run([TRIAD, "pre-build", "--ledger", ledger])
        assert_eq(r_stale.returncode, 2, "pre-build blocks R3 edits when prior PRE_FIX_TREE was already consumed without snapshot-pre-fix")
        assert_true("--from-reviewed" in r_stale.stderr, "stale PRE_FIX_TREE stderr tells controller to run snapshot-pre-fix --from-reviewed")
        assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger]).returncode, 2, "snapshot-pre-fix without --from-reviewed refuses to snapshot already-edited worktree")
        assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "R3 snapshot-pre-fix --from-reviewed anchors PRE_FIX_TREE to prior REVIEWED_TREE and advances to round 3")
        assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "R3 pre-build succeeds")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "r3-ok", "--", *TRUE_CMD]).returncode, 0, "R3 verify --e2e succeeds")
        assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 0, "R3 post-build succeeds")
        p3 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
        assert_eq(p3["SCOPE"], "dual", "repair prepare-cr defaults cleanly to dual (4 seats)")
        with open(os.path.join(p3["INPUT_FOCUSED_DIR"], "fix-delta.patch"), encoding="utf-8") as fh:
            assert_true("def div" in fh.read() and os.path.isfile(p3["HANDOFF_FULL"]), "R3 dual captures fix-delta 'def div' and renders HANDOFF_FULL")
        r_r4 = run([TRIAD, "snapshot-pre-fix", "--ledger", ledger])
        assert_eq(r_r4.returncode, 2, "snapshot-pre-fix enforces R3 hard circuit-breaker (blocks round 4)")
        assert_true("circuit-breaker" in r_r4.stderr, "R3 breaker stderr names circuit-breaker")
        assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "4"]).returncode, 2, "pre-build --round 4 blocked by R3 circuit-breaker without --allow-after-breaker")

        assert_eq(run([TRIAD, "prepare-plan-review", "--ledger", ledger]).returncode, 2, "removed prepare-plan-review subcommand rejected by CLI")
        assert_eq(run([TRIAD, "check-handoff", "--plan", "--ledger", ledger]).returncode, 2, "removed check-handoff --plan flag rejected by CLI")
        assert_eq(run([TRIAD, "verify-ro", "--plan", "--ledger", ledger]).returncode, 2, "removed verify-ro --plan flag rejected by CLI")

        pre_rst = run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "p1", "--json"])
        assert_eq(pre_rst.returncode, 0, "Controlled Reset pre-build --round 1 --batch p1 succeeds")
        assert_true(json.loads(pre_rst.stdout)["PRE_BUILD_REPORT"].endswith("clean-pre-p1-r1.md"), "batch=p1 applied to clean-pre-p1-r1.md")
        st_rst = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
        assert_eq(st_rst["PRE_FIX_TREE"], "", "Controlled Reset clears stale PRE_FIX_TREE")
        assert_eq(st_rst["INPUT_FOCUSED_DIR"], "", "Controlled Reset clears stale INPUT_FOCUSED_DIR")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "rst-unit", "--", *TRUE_CMD]).returncode, 0, "Reset verify unit")
        assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "rst-ok", "--", *TRUE_CMD]).returncode, 0, "Reset verify --e2e")
        assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 0, "Reset post-build")
        p_rst = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
        assert_eq(p_rst["SCOPE"], "full", "after Controlled Reset, prepare-cr defaults cleanly to full")
        assert_true(p_rst["RO_FP_BEFORE_FILE"].endswith("ro-fp-p1-r1.before"), "inherited batch=p1 propagated to ro-fp")

        r_no_ro = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: skipped ro", *SKIP_BOTH])
        assert_true(r_no_ro.returncode == 2 and "RO integrity has not been verified" in r_no_ro.stderr, "triad commit blocks if verify-ro was not run on REVIEWED_TREE")
        assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro passes and locks ro_verified_tree")
        c_real = run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: v2.0 verified", *SKIP_BOTH, "--json"])
        assert_eq(c_real.returncode, 0, f"triad commit succeeds after verify-ro (stderr={c_real.stderr.strip()})")
        commit_sha = json.loads(c_real.stdout)["COMMIT_SHA"]

        assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--bind-branch", "feat/pre-ledger"]).returncode, 2, "cleanup blocks when commit_sha is set before record-ledger (unless --skip-ledger)")
        r_bad_sha = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_ledger_file, "--commit-sha", master_sha, "--verify-status", "VERIFIED"])
        assert_eq(r_bad_sha.returncode, 2, "record-ledger rejects VERIFIED attribution to unrelated commit_sha")
        run_ledger_and_stats_tests(ledger, ext_ledger_file)

        assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--bind-branch", "main", "--dry-run"]).returncode, 2, "cleanup --dry-run refuses colliding --bind-branch main without --force")
        r_dash = run([TRIAD, "cleanup", "--ledger", ledger, "--bind-branch=--bad"])
        assert_eq(r_dash.returncode, 2, "cleanup rejects leading-dash --bind-branch")
        assert_true("leading '-'" in r_dash.stderr, "cleanup stderr proves leading-dash guard fired rather than argparse")
        main_sha = run(["git", "-C", repo, "rev-parse", "main"]).stdout.strip()
        assert_eq(run(["git", "-C", repo, "checkout", "--detach", main_sha]).returncode, 0, "detach main repo HEAD")
        assert_eq(run([TRIAD, "cleanup", "--ledger", ledger]).returncode, 2, "cleanup refuses detached commit even when main repo is detached")

        cl_ok = run([TRIAD, "cleanup", "--ledger", ledger, "--bind-branch", "feat/v22-clean", "--json"])
        assert_eq(cl_ok.returncode, 0, f"cleanup --bind-branch feat/v22-clean succeeds (stderr={cl_ok.stderr.strip()})")
        assert_eq(cl_ok.stderr.strip(), "", "cleanup --bind-branch produces zero stderr noise")
        assert_eq(run(["git", "-C", repo, "rev-parse", "refs/heads/feat/v22-clean"]).stdout.strip(), commit_sha, "feat/v22-clean points to exact commit_sha")
        assert_true(not os.path.exists(wt) and not os.path.exists(ledger) and not os.path.exists(p1["INPUT_FULL_DIR"]), "cleanup removed worktree, ledger, and CR temp dirs")

        d3 = json.loads(run([TRIAD, "init", repo, "smoke-amend", "--json"]).stdout)
        with open(d3["ALLOWED_FILES_FILE"], "w", encoding="utf-8") as fh:
            fh.write("app.py\n")
        with open(os.path.join(d3["WORKTREE_DIR"], "app.py"), "a", encoding="utf-8") as fh:
            fh.write("\nZ = 1\n")
        assert_eq(run([TRIAD, "pre-build", "--ledger", d3["LEDGER_DIR"], "--round", "2"]).returncode, 0, "amend test pre-build round 2 without snapshot")
        r_r2_def = run([TRIAD, "prepare-cr", "--ledger", d3["LEDGER_DIR"]])
        r_r2_full = run([TRIAD, "prepare-cr", "--ledger", d3["LEDGER_DIR"], "--scope", "full"])
        assert_true(r_r2_def.returncode == 2 and "PRE_FIX_TREE" in r_r2_def.stderr and r_r2_full.returncode == 2 and "repair round active" in r_r2_full.stderr, "round 2 without PRE_FIX_TREE rejects both default and --scope full")
        assert_eq(run([TRIAD, "pre-build", "--ledger", d3["LEDGER_DIR"], "--round", "1"]).returncode, 0, "amend test pre-build")
        assert_eq(run([TRIAD, "post-build", "--ledger", d3["LEDGER_DIR"], "--allow-no-verify"]).returncode, 0, "amend test post-build with --allow-no-verify")
        assert_eq(run([TRIAD, "prepare-cr", "--ledger", d3["LEDGER_DIR"], "--scope", "full"]).returncode, 0, "amend test prepare-cr with persisted allow_no_verify")
        assert_eq(run([TRIAD, "verify-ro", "--ledger", d3["LEDGER_DIR"]]).returncode, 0, "amend test verify-ro")
        assert_eq(run([TRIAD, "commit", "--ledger", d3["LEDGER_DIR"], "-m", "first", *SKIP_BOTH]).returncode, 0, "amend test commit")
        r_fake_v = run([TRIAD, "record-ledger", "--ledger", d3["LEDGER_DIR"], "--ledger-file", ext_ledger_file, "--verify-status", "VERIFIED"])
        assert_eq(r_fake_v.returncode, 2, "record-ledger rejects self-reported VERIFIED when tree has 0 receipts")
        assert_true("derives PENDING" in r_fake_v.stderr, "record-ledger stderr names derived PENDING mismatch")
        assert_eq(git_commit(d3["WORKTREE_DIR"], "--amend", "-m", "amended").returncode, 0, "amend worktree HEAD")
        assert_eq(run([TRIAD, "cleanup", "--ledger", d3["LEDGER_DIR"], "--skip-ledger", "--bind-branch", "feat/stale"]).returncode, 2, "cleanup refuses binding stale commit_sha when worktree HEAD was amended")
        assert_eq(run([TRIAD, "cleanup", "--ledger", d3["LEDGER_DIR"], "--skip-ledger", "--keep-worktree"]).returncode, 0, "cleanup --keep-worktree succeeds without --bind-branch when amended")
        assert_eq(run(["git", "-C", repo, "worktree", "remove", "--force", d3["WORKTREE_DIR"]]).returncode, 0, "remove test worktree")

        print("\nALL triad-delivery v2.0 HARDENED PERMANENT REGRESSION ASSERTIONS PASSED!")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    md_total = 0
    for dp, dns, fns in os.walk(REAL_SKILL):
        dns[:] = sorted(d for d in dns if d not in (".git", "__pycache__", ".pytest_cache"))
        for fn in sorted(fns):
            fp = os.path.join(dp, fn)
            rel = os.path.relpath(fp, REAL_SKILL)
            if fn.endswith((".md", ".tsv")) and not rel.startswith(("docs" + os.sep, "references" + os.sep + "local" + os.sep)) and rel != "README.md":
                sz = os.path.getsize(fp)
                lines = sum(1 for _ in open(fp, "rb"))
                md_total += sz
                print(f"SKILL_DOC  {rel}: {sz} bytes, {lines} lines")
    print(f"TOTAL triad-delivery core skill docs: {md_total} bytes (vs v1.0 85.7 KB excl. log)")


if __name__ == "__main__":
    run_e2e()
