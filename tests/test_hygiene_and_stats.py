"""Diff-hygiene lexer/ratchet matrix and external ledger/stats regression tests."""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys

from test_helpers import CAN_SYMLINK, FALSE_CMD, REAL_SKILL, SCRIPTS, TRIAD, TRUE_CMD, assert_eq, assert_true, complete_human_e2e, git_commit, make_dir_link, rm_dir_link, run


def run_hygiene_matrix(wt, ledger, allowed):
    os.unlink(os.path.join(wt, "obsolete.py"))
    with open(os.path.join(wt, "legacy_shrink.py"), "w", encoding="utf-8") as fh:
        fh.write("".join(f"L{i} = {i}\n" for i in range(11)))
    with open(os.path.join(wt, "legacy_grow.py"), "w", encoding="utf-8") as fh:
        fh.write("".join(f"G{i} = {i}\n" for i in range(13)))
    os.rename(os.path.join(wt, "legacy_rename.py"), os.path.join(wt, "legacy_renamed.py"))
    with open(os.path.join(wt, "new_big.py"), "w", encoding="utf-8") as fh:
        fh.write("".join(f"N{i} = {i}\n" for i in range(11)))
    with open(os.path.join(wt, "triple_doc.py"), "w", encoding="utf-8") as fh:
        fh.write(
            'DOC = """\n# workaround inside triple-quoted string\n"""\n'
            'X = 1  # temporary hack after triple quote\n'
            'Y = 2  # prose mentioning eslint-disable and noqa\n'
            'Z1 = 3  # ruff: noqa: F401\n'
            'Z2 = 4  # flake8: noqa\n'
        )
    with open(os.path.join(wt, "jsx_and_tmpl.tsx"), "w", encoding="utf-8") as fh:
        fh.write(
            'export function View() {\n'
            '  const a = <div>hello</div>; // temporary hack after JSX closing tag\n'
            '  const b = <></>; /* workaround after fragment */\n'
            '  const c = obj.in / 2; // workaround after obj.in division\n'
            '  const msg = `\n'
            '    https://example.com // TODO: inside template literal\n'
            '    /* glob src/**/*.ts inside template literal\n'
            '  `; // workaround after closing backtick\n'
            '  const x = 1; // @ts-ignore after template literal\n'
            '  const y = 2; /* shortcut: temp, upgrade_when: v3 */ // eslint-disable-line no-alert\n'
            '  const z = 3; // Avoid *eslint-disable* here\n'
            '  const t = 4; // @ts-expect-error\n'
            '  /*\n'
            '   *eslint-disable*\n'
            '   */\n'
            '  const urlRe = /https?:\\/\\//gi;\n'
            '  return a;\n'
            '}\n'
        )
    with open(os.path.join(wt, "cpp_nolint.cpp"), "w", encoding="utf-8") as fh:
        fh.write(
            'int f(long x) {\n'
            '  int a = (int)x; // shortcut: cast, upgrade_when: v3 NOLINT(google-readability-casting)\n'
            '  int b = (int)x; // Avoid *NOLINT* and lowercase nolint in prose\n'
            '  int c = (int)x; // shortcut: cast, NOLINT(google-readability-casting), upgrade_when: v3\n'
            '  int d = (int)x; // NOLINTNEXTLINE(misc-unused): reason\n'
            '  return a + b + c + d;\n'
            '}\n'
        )
    with open(os.path.join(wt, "raw_go.go"), "w", encoding="utf-8") as fh:
        fh.write('package p\nconst s = `raw\\` // workaround after Go raw backtick ending with backslash\n')
    with open(os.path.join(wt, "TextBlockDemo.java"), "w", encoding="utf-8") as fh:
        fh.write(
            'class TextBlockDemo {\n'
            '  String sql = """\n'
            '    -- SELECT 1 // TODO: inside Java text block\n'
            '  """;\n'
            '  int x = 1; // CHECKSTYLE:OFF real suppression outside text block\n'
            '  int y = 2; // shortcut: gen, upgrade_when: v3 CHECKSTYLE:OFF\n'
            '}\n'
        )
    with open(os.path.join(wt, "suppress.rs"), "w", encoding="utf-8") as fh:
        fh.write('#![allow(missing_docs)]\n#[allow(dead_code)]\nfn f(x: &\'a str) {} // nolint: unused\n')
    with open(os.path.join(wt, "raw_kt.kt"), "w", encoding="utf-8") as fh:
        fh.write(
            'val p = """C:\\dir\\"""\n'
            'val q = """quoted""""\n'
            'val x = 1 // TODO: real weed after Kotlin raw strings\n'
        )
    with open(os.path.join(wt, "test_fixture_str.py"), "w", encoding="utf-8") as fh:
        fh.write(
            'def test_string_fixtures_are_masked():\n'
            '    s1 = "@pytest.mark.skip"\n'
            '    s2 = "assert True"\n'
            '    s3 = "#[allow(dead_code)]"\n'
            '    assert s1 != s2 and s3\n'
        )
    with open(os.path.join(wt, "space file.py"), "w", encoding="utf-8") as fh:
        fh.write("S = 1\n# workaround for legacy path\n")
    with open(os.path.join(wt, "mod.mts"), "w", encoding="utf-8") as fh:
        fh.write("export const x = 1; // @ts-nocheck\n")

    h1 = run([TRIAD, "hygiene", "--ledger", ledger, "--max-lines", "15", "--json", "--strict"])
    assert_eq(h1.returncode, 1, "triad hygiene --strict catches planted smells")
    j1 = json.loads(h1.stdout)
    weeds = [(w["file"], w["line"], w["snippet"]) for w in j1["comment_weeds"]]
    weed_kinds = {(w["file"], w["line"]): w["kind"] for w in j1["comment_weeds"]}
    smells = [(s["file"], s["line"], s["kind"]) for s in j1["test_smells"]]
    assert_eq(weed_kinds.get(("TextBlockDemo.java", 5)), "lint_suppression", "CHECKSTYLE:OFF classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("suppress.rs", 1)), "lint_suppression", "Rust #![allow] classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("jsx_and_tmpl.tsx", 9)), "lint_suppression", "@ts-ignore classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("jsx_and_tmpl.tsx", 10)), "lint_suppression", "shortcut on same line does NOT mask eslint-disable-line")
    assert_eq(weed_kinds.get(("jsx_and_tmpl.tsx", 11)), None, "markdown *eslint-disable* inside JS comment does NOT false-positive")
    assert_eq(weed_kinds.get(("jsx_and_tmpl.tsx", 12)), "lint_suppression", "@ts-expect-error classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("jsx_and_tmpl.tsx", 14)), None, "block-comment leading *eslint-disable* does NOT false-positive")
    assert_eq(weed_kinds.get(("triple_doc.py", 4)), "comment_weed", "subjective temporary/hack stays advisory comment_weed")
    assert_eq(weed_kinds.get(("triple_doc.py", 5)), None, "Python prose mentioning eslint-disable/noqa does NOT false-positive")
    assert_eq(weed_kinds.get(("triple_doc.py", 6)), "lint_suppression", "# ruff: noqa classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("triple_doc.py", 7)), "lint_suppression", "# flake8: noqa classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("cpp_nolint.cpp", 2)), "lint_suppression", "C++ inline NOLINT after shortcut classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("cpp_nolint.cpp", 3)), None, "C++ prose *NOLINT* and lowercase nolint do NOT false-positive")
    assert_eq(weed_kinds.get(("cpp_nolint.cpp", 4)), "lint_suppression", "C++ punctuated NOLINT(...), classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("cpp_nolint.cpp", 5)), "lint_suppression", "C++ punctuated NOLINTNEXTLINE(...): classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("TextBlockDemo.java", 6)), "lint_suppression", "JVM CHECKSTYLE:OFF after shortcut classified as hard lint_suppression")
    assert_eq(weed_kinds.get(("mod.mts", 1)), "lint_suppression", ".mts @ts-nocheck classified as hard lint_suppression")

    assert_eq(sorted(ln for f, ln, _ in weeds if f == "jsx_and_tmpl.tsx"), [2, 3, 4, 8, 9, 10, 12], "lexer: JSX/template/@ts-expect-error/emphasis exact")
    assert_eq([ln for f, ln, _ in weeds if f == "raw_go.go"], [2], "lexer: Go raw backtick ending in backslash exact")
    assert_eq(sorted(ln for f, ln, _ in weeds if f == "triple_doc.py"), [4, 6, 7], "lexer: Python triple-quoted string & ruff/flake8 noqa exact")
    assert_eq(sorted(ln for f, ln, _ in weeds if f == "TextBlockDemo.java"), [5, 6], "lexer: Java text block & CHECKSTYLE:OFF exact")
    assert_eq(sorted(ln for f, ln, _ in weeds if f == "suppress.rs"), [1, 2, 3], "lexer: Rust #![allow], #[allow], and nolint exact")
    assert_eq([ln for f, ln, _ in weeds if f == "raw_kt.kt"], [3], "lexer: Kotlin raw triple-quote ending with backslash/4th-quote exact")
    assert_eq([x for x in smells if x[0] == "test_fixture_str.py"], [], "lexer: string fixtures containing skip/assert True do NOT false-positive")
    assert_eq([x for x in weeds if x[0] == "test_fixture_str.py"], [], "lexer: #[allow] string in .py does NOT false-positive")

    h1_ratchet = json.loads(run([TRIAD, "hygiene", "--ledger", ledger, "--max-lines", "10", "--json"]).stdout)
    large_names = {lf["file"]: lf for lf in h1_ratchet["large_files"]}
    assert_true("legacy_shrink.py" not in large_names and "legacy_renamed.py" not in large_names, "ratchet passes shrink & rename")
    assert_true("legacy_grow.py" in large_names and "new_big.py" in large_names, "ratchet flags growth & new big file")

    for fn in ("new_big.py", "triple_doc.py", "jsx_and_tmpl.tsx", "cpp_nolint.cpp", "raw_go.go",
               "TextBlockDemo.java", "suppress.rs", "raw_kt.kt", "test_fixture_str.py", "legacy_renamed.py", "mod.mts"):
        os.unlink(os.path.join(wt, fn))
    with open(os.path.join(wt, "obsolete.py"), "w", encoding="utf-8") as fh:
        fh.write("OLD = 1\nOLD2 = 2\n")
    with open(os.path.join(wt, "space file.py"), "w", encoding="utf-8") as fh:
        fh.write("S = 1\n")
    with open(os.path.join(wt, "legacy_grow.py"), "w", encoding="utf-8") as fh:
        fh.write("".join(f"G{i} = {i}\n" for i in range(12)))
    with open(os.path.join(wt, "legacy_rename.py"), "w", encoding="utf-8") as fh:
        fh.write("".join(f"R{i} = {i}\n" for i in range(12)))
    with open(os.path.join(wt, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")
    with open(allowed, "w", encoding="utf-8") as fh:
        fh.write("app.py\nlegacy_shrink.py\n")


def run_ledger_and_stats_tests(ledger, ext_ledger_file):
    s0 = json.loads(run([TRIAD, "stats", "--ledger-file", ext_ledger_file, "--json"]).stdout)
    assert_eq(s0["total_runs"], 0, "triad stats handles missing ledger file cleanly")

    r_low_rnd = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_ledger_file, "--cr-rounds", "1"])
    assert_eq(r_low_rnd.returncode, 2, "record-ledger rejects --cr-rounds below state.json prepared_rounds")
    assert_eq(run([TRIAD, "record-ledger", "--ledger-file", ext_ledger_file, "--task", "neg", "--repo", "r", "--verify-status", "PENDING", "--cr-rounds", "-1"]).returncode, 2, "record-ledger rejects negative --cr-rounds")
    assert_eq(run([TRIAD, "record-ledger", "--ledger-file", ext_ledger_file, "--task", "neg", "--repo", "r", "--verify-status", "PENDING", "--weeds-encoded", "-1"]).returncode, 2, "record-ledger rejects negative --weeds-encoded")
    assert_eq(run([TRIAD, "record-ledger", "--ledger-file", ext_ledger_file, "--task", "neg", "--repo", "r", "--verify-status", "PENDING", "--caught", "codex_full=-1"]).returncode, 2, "record-ledger rejects negative --caught count")
    cur_tree_pre = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["TREE_PRE_BUILD"]
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_ledger_file, "--commit-sha", cur_tree_pre, "--verify-status", "VERIFIED"]).returncode, 2, "record-ledger rejects raw tree SHA passed as --commit-sha")
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_ledger_file, "--commit-sha", "none", "--verify-status", "VERIFIED"]).returncode, 2, "record-ledger rejects --commit-sha none override on committed task")

    r_row1 = run(
        [
            TRIAD, "record-ledger", "--ledger-file", ext_ledger_file,
            "--caught", "neon_full=1,codex_full=1,codex_foc=0", "--rejected", "1",
            "--verify-artifact", "unit+e2e",
            "--defects", "primary-read-after-write,innodb-lock-order,innodb-lock-order",
            "--refs-opened", "principles,principles,guardrails",
            "--weeds-encoded", "1", "--escaped", "no",
            "--notes", '"unclosed quote in notes', "--json",
        ],
        env={"TRIAD_LEDGER": ledger},
    )
    assert_eq(r_row1.returncode, 0, f"record-ledger row 1 auto-derives VERIFIED & cr_rounds (stderr={r_row1.stderr.strip()})")
    row1_out = json.loads(r_row1.stdout)
    assert_eq((row1_out["VERIFY_STATUS"], row1_out["VERIFY_ARTIFACT"]), ("VERIFIED", "unit+e2e+human-e2e:waived"), "row 1 derived VERIFIED and canonical waived artifact")
    assert_eq(row1_out["CR_ROUNDS"], 4, "row 1 derived CR_ROUNDS == 4 from prepared_rounds")
    assert_eq(row1_out["CR_SEATS"], "unknown", "row 1 emitted CR_SEATS == unknown when omitted")
    with open(ext_ledger_file, encoding="utf-8") as fh:
        tsv_lines = [ln.rstrip("\n").split("\t") for ln in fh.readlines()]
    assert_eq(tsv_lines[1][5], "unknown", "row 1 persisted cr_seats == unknown in TSV (not '0')")
    assert_eq(
        run([
            TRIAD, "record-ledger", "--ledger-file", ext_ledger_file,
            "--task", "lease-refactor", "--repo", "demo-repo", "--tier", "high-rigor",
            "--cr-rounds", "2", "--cr-seats", "10", "--breaker", "r3", "--caught", "codex=2", "--rejected", "3",
            "--verify-status", "VERIFIED", "--verify-artifact", "property+cli",
            "--defects", "primary-read-after-write,lease-concurrency-cas", "--refs-opened", "principles,architecture-plan",
            "--weeds-encoded", "2", "--escaped", "yes", "--commit-sha", "deadbeef",
        ]).returncode,
        0,
        "record-ledger row 2",
    )
    assert_eq(
        run([
            TRIAD, "record-ledger", "--ledger-file", ext_ledger_file,
            "--task", "diag-timeout", "--repo", "other-repo", "--tier", "read-only",
            "--cr-rounds", "0", "--cr-seats", "unknown", "--breaker", "premise", "--rejected", "unknown",
            "--verify-status", "VERIFIED", "--verify-artifact", "readonly-trace", "--escaped", "unknown",
        ]).returncode,
        0,
        "record-ledger row 3 (Track 0 with unknown seats/rejected)",
    )

    s3 = json.loads(run([TRIAD, "stats", "--ledger-file", ext_ledger_file, "--json"]).stdout)
    assert_eq(s3["total_runs"], 3, "stats total_runs == 3 (unclosed quote did NOT swallow row 2)")
    assert_eq(s3["cr_runs"], 2, "stats cr_runs == 2 (excludes Track 0)")
    assert_eq(s3["median_cr_rounds"], 3.0, "stats median_cr_rounds == 3.0")
    assert_eq(s3["median_cr_seats"], 10.0, "stats median_cr_seats == 10.0 (row 1 omitted seats -> unknown)")
    assert_eq(s3["verify_status_counts"], {"VERIFIED": 3}, "stats verify_status_counts confirms derived VERIFIED")
    assert_eq(s3["breaker_count"], 2, "stats total breaker_count == 2")
    assert_eq(s3["cr_breaker_count"], 1, "stats cr_breaker_count == 1")
    assert_eq(s3["breaker_rate"], 0.5, "stats CR breaker_rate == 0.5 (never > 1.0)")
    assert_eq(s3["avg_rejected_per_cr_run"], 2.0, "stats avg_rejected_per_cr_run == 2.0")
    assert_eq(s3["seat_catch_runs"], {"codex": 2, "neon": 1}, "stats tracks per-seat true-positive catch runs")
    assert_eq(s3["seat_catch_counts_v2"], {"codex": 3, "neon": 1}, "stats tracks v2 numeric catch counts")
    assert_eq(s3["stage_catch_counts_v2"], {"neon_full": 1, "codex_full": 1, "codex_foc": 0}, "stats tracks stage-level catch counts for ablation")
    assert_eq(s3["recurring_defect_classes"], {"primary-read-after-write": 2}, "stats surfaces >=2x recurring defect classes")
    assert_eq(s3["refs_opened_counts"]["principles"], 2, "stats tracks opened references for text ablation")
    assert_eq(s3["total_weeds_encoded"], 3, "stats total_weeds_encoded == 3")
    assert_eq(s3["escaped_rate_known"], 0.5, "stats escaped_rate_known == 0.5")
    s_repo = json.loads(run([TRIAD, "stats", "--ledger-file", ext_ledger_file, "--repo", "demo-repo", "--json"]).stdout)
    assert_eq(s_repo["total_runs"], 2, "stats --repo filters accurately")
    assert_eq(run([TRIAD, "stats", "--ledger-file", ext_ledger_file]).returncode, 0, "triad stats human output succeeds")


def run_multi_checkout_isolation_tests(triad_mod, tmp_root, repo):
    checkout_b = os.path.join(tmp_root, "checkout-b")
    shutil.copytree(SCRIPTS, os.path.join(checkout_b, "scripts"))
    triad_b = os.path.join(checkout_b, "scripts", "triad")
    hygiene_b = os.path.join(checkout_b, "scripts", "diff-hygiene.py")
    real_b = os.path.realpath(checkout_b)

    loader_b = importlib.machinery.SourceFileLoader("triad_cli_b", triad_b)
    spec_b = importlib.util.spec_from_loader("triad_cli_b", loader_b)
    mod_b = importlib.util.module_from_spec(spec_b)
    loader_b.exec_module(mod_b)

    assert_true(
        mod_b.INIT_SH != triad_mod.INIT_SH and mod_b.INIT_SH.startswith(real_b + os.sep),
        "dual-checkout in-process load resolves checkout-B INIT_SH independently",
    )
    assert_true(
        not mod_b.safe_to_remove(os.path.join(checkout_b, "scripts"), repo, []),
        "dual-checkout in-process safe_to_remove protects checkout-B scripts/",
    )

    shadow_env = {"PYTHONPATH": os.pathsep.join([os.path.join(SCRIPTS, "lib"), os.path.join(checkout_b, "scripts", "lib")])}
    r_shadow = run(
        [
            triad_b, "record-ledger",
            "--ledger-file", os.path.join(checkout_b, "runtime-leak.tsv"),
            "--task", "t", "--repo", "r", "--verify-status", "VERIFIED",
        ],
        env=shadow_env,
    )
    assert_eq(r_shadow.returncode, 2, "PYTHONPATH shadowing cannot bypass checkout-B SKILL_DIR protection")
    assert_true(real_b in r_shadow.stderr, "PYTHONPATH-shadowed checkout-B refuses write inside its own SKILL_DIR")

    decoy_lib = os.path.join(tmp_root, "decoy-lib")
    os.makedirs(decoy_lib)
    for mod_name in ("hygiene_git.py", "hygiene_lexer.py"):
        with open(os.path.join(decoy_lib, mod_name), "w", encoding="utf-8") as fh:
            fh.write('raise RuntimeError("POISONED_PYTHONPATH")\n')

    iso_repo = os.path.join(tmp_root, "hyg-iso-repo")
    os.makedirs(iso_repo)
    assert_eq(run(["git", "init", "-b", "main"], cwd=iso_repo).returncode, 0, "git init hyg-iso-repo")
    run(["git", "config", "user.email", "test@example.com"], cwd=iso_repo)
    run(["git", "config", "user.name", "Test User"], cwd=iso_repo)
    run(["git", "config", "commit.gpgsign", "false"], cwd=iso_repo)
    run(["git", "config", "core.hooksPath", "/dev/null"], cwd=iso_repo)
    with open(os.path.join(iso_repo, "base.py"), "w", encoding="utf-8") as fh:
        fh.write("X = 1\n")
    run(["git", "add", "."], cwd=iso_repo)
    assert_eq(git_commit(iso_repo, "-m", "base").returncode, 0, "commit hyg-iso-repo base")
    with open(os.path.join(iso_repo, "added.py"), "w", encoding="utf-8") as fh:
        fh.write("Y = 2  # workaround planted\n")

    hyg_env = {"PYTHONPATH": os.pathsep.join([decoy_lib, os.path.join(SCRIPTS, "lib"), os.path.join(checkout_b, "scripts", "lib")])}
    r_hyg = run([sys.executable, "-B", hygiene_b, "--json", iso_repo, "HEAD"], env=hyg_env)
    assert_eq(r_hyg.returncode, 0, f"diff-hygiene.py ignores poisoned PYTHONPATH decoy (stderr={r_hyg.stderr.strip()})")
    hyg_out = json.loads(r_hyg.stdout)
    assert_eq(len(hyg_out["comment_weeds"]), 1, "diff-hygiene.py exercises checkout-B git+lexer under poisoned PYTHONPATH")

    hyg_loader_b = importlib.machinery.SourceFileLoader("hygiene_cli_b", hygiene_b)
    hyg_spec_b = importlib.util.spec_from_loader("hygiene_cli_b", hyg_loader_b)
    mod_hyg_b = importlib.util.module_from_spec(hyg_spec_b)
    hyg_loader_b.exec_module(mod_hyg_b)
    assert_true(
        os.path.realpath(mod_hyg_b._hygiene_git.__file__).startswith(real_b + os.sep)
        and os.path.realpath(mod_hyg_b._hygiene_lexer.__file__).startswith(real_b + os.sep),
        "in-process diff-hygiene.py binds _hygiene_git and _hygiene_lexer to checkout-B",
    )


def run_v23_feedforward_and_escapes_tests(tmp_root):
    ff_repo = os.path.join(tmp_root, "demo-ff")
    os.makedirs(ff_repo)
    assert_eq(run(["git", "init", "-b", "main"], cwd=ff_repo).returncode, 0, "git init demo-ff")
    run(["git", "config", "user.email", "test@example.com"], cwd=ff_repo)
    run(["git", "config", "user.name", "Test User"], cwd=ff_repo)
    run(["git", "config", "commit.gpgsign", "false"], cwd=ff_repo)
    run(["git", "config", "core.hooksPath", "/dev/null"], cwd=ff_repo)
    with open(os.path.join(ff_repo, "svc.py"), "w", encoding="utf-8") as fh:
        fh.write("V = 1\n")
    run(["git", "add", "."], cwd=ff_repo)
    assert_eq(git_commit(ff_repo, "-m", "base").returncode, 0, "commit demo-ff base")
    base_ff_sha = run(["git", "-C", ff_repo, "rev-parse", "HEAD"]).stdout.strip()

    with open(os.path.join(ff_repo, "verify-app"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("#!/bin/sh\necho ok\n")
    with open(os.path.join(ff_repo, "svc.py"), "w", encoding="utf-8") as fh:
        fh.write("V = 2\n")
    run(["git", "add", "."], cwd=ff_repo)
    assert_eq(git_commit(ff_repo, "-m", "fix: retry").returncode, 0, "commit C1 (same subject)")
    good_sha = run(["git", "-C", ff_repo, "rev-parse", "HEAD"]).stdout.strip()

    with open(os.path.join(ff_repo, "svc.py"), "w", encoding="utf-8") as fh:
        fh.write("V = 3\n")
    run(["git", "add", "."], cwd=ff_repo)
    assert_eq(git_commit(ff_repo, "-m", "fix: retry").returncode, 0, "commit C2 (same subject)")
    bad_sha = run(["git", "-C", ff_repo, "rev-parse", "HEAD"]).stdout.strip()
    assert_eq(run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C", ff_repo, "revert", "--no-edit", bad_sha]).returncode, 0, "git revert C2 only")
    assert_eq(run(["git", "-C", ff_repo, "checkout", "-b", "side"]).returncode, 0, "branch side for merge revert")
    with open(os.path.join(ff_repo, "side.py"), "w", encoding="utf-8") as fh:
        fh.write("SIDE = 1\n")
    run(["git", "add", "."], cwd=ff_repo)
    assert_eq(git_commit(ff_repo, "-m", "feat: side").returncode, 0, "commit side")
    assert_eq(run(["git", "-C", ff_repo, "checkout", "main"]).returncode, 0, "back to main")
    with open(os.path.join(ff_repo, "svc.py"), "a", encoding="utf-8") as fh:
        fh.write("NOTE = 1\n")
    run(["git", "add", "."], cwd=ff_repo)
    assert_eq(git_commit(ff_repo, "-m", f"docs: inline prose mentions This reverts commit {good_sha} casually").returncode, 0, "commit inline revert prose")
    assert_eq(run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C", ff_repo, "merge", "--no-ff", "side", "-m", "merge side"]).returncode, 0, "merge side")
    merge_sha = run(["git", "-C", ff_repo, "rev-parse", "HEAD"]).stdout.strip()
    assert_eq(run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C", ff_repo, "revert", "-m", "1", "--no-edit", merge_sha]).returncode, 0, "git revert -m 1 merge commit")

    ff_ledger = os.path.join(tmp_root, "ff-ledger.tsv")
    seed_rows = [
        ("t1", good_sha, "primary-read-after-write", "1"),
        ("t2", bad_sha[:10], "primary-read-after-write,lease-concurrency-cas", "0"),
        ("t3", merge_sha, "none", "0"),
    ]
    assert_eq(len(seed_rows), 3, "seed_rows non-empty")
    for task_i, sha_i, defects_i, weeds_i in seed_rows:
        assert_eq(run([TRIAD, "record-ledger", "--ledger-file", ff_ledger, "--task", task_i, "--repo", "demo-ff", "--tier", "standard", "--cr-rounds", "1", "--cr-seats", "2", "--verify-status", "VERIFIED", "--defects", defects_i, "--weeds-encoded", weeds_i, "--escaped", "unknown", "--commit-sha", sha_i]).returncode, 0, f"seed ff ledger {task_i}")

    r_ff_init = run([TRIAD, "init", ff_repo, "ff-check", "--json"], env={"TRIAD_LEDGER_FILE": ff_ledger})
    assert_eq(r_ff_init.returncode, 0, f"triad init emits feedforward (stderr={r_ff_init.stderr.strip()})")
    ff_init = json.loads(r_ff_init.stdout)
    assert_eq(ff_init["REPO_HISTORY_RUNS"], 3, "init feedforward reports REPO_HISTORY_RUNS")
    assert_eq(ff_init["REPO_WEEDS_RATIO"], "1/3", "init feedforward reports REPO_WEEDS_RATIO")
    assert_eq(ff_init["REPO_RECURRING_DEFECTS"], "primary-read-after-write:2", "init feedforward reports >=2x REPO_RECURRING_DEFECTS")
    assert_eq(ff_init["VERIFY_INFRA"], "verify-app", "init feedforward detects VERIFY_INFRA in worktree")

    with open(ff_init["ALLOWED_FILES_FILE"], "w", encoding="utf-8") as fh:
        fh.write("svc.py\n")
    with open(os.path.join(ff_init["WORKTREE_DIR"], "svc.py"), "a", encoding="utf-8") as fh:
        fh.write("V = 4\n")
    pb1 = json.loads(run([TRIAD, "pre-build", "--ledger", ff_init["LEDGER_DIR"], "--json"]).stdout)
    sp_ff = os.path.join(ff_init["LEDGER_DIR"], "state.json")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ff_init["LEDGER_DIR"], "--scope", "dual", "--allow-no-verify"]).returncode, 2, "prepare-cr --scope dual fails before execute_post_build")
    assert_eq(json.loads(open(sp_ff, encoding="utf-8").read()).get("allow_no_verify_tree"), "", "failed prepare-cr did NOT persist allow_no_verify_tree")

    inflight_cmd = f"import subprocess, sys; r=subprocess.run([sys.executable,'-B',{TRIAD!r},'verify','--ledger',{ff_init['LEDGER_DIR']!r},'--repro','--name','inf','--',sys.executable,'-c','raise SystemExit(1)']); assert r.returncode==2"
    assert_eq(run([TRIAD, "verify", "--ledger", ff_init["LEDGER_DIR"], "--e2e", "--name", "oos", "--", sys.executable, "-c", inflight_cmd]).returncode, 0, "in-flight verify blocks concurrent --repro before finishing")
    open(os.path.join(ff_init["WORKTREE_DIR"], "verify-app"), "a", encoding="utf-8").write("# dirty\n")
    pb2 = json.loads(run([TRIAD, "pre-build", "--ledger", ff_init["LEDGER_DIR"], "--json"]).stdout)
    assert_eq(pb2["TREE_PRE_BUILD"], pb1["TREE_PRE_BUILD"], "repeated pre-build restores exact same TREE_PRE_BUILD")
    r_no_res = run([TRIAD, "prepare-cr", "--ledger", ff_init["LEDGER_DIR"], "--scope", "full"])
    assert_eq(r_no_res.returncode, 2, "repeated pre-build cannot resurrect older-generation receipt for same tree")
    assert_true("no VERIFIED receipt" in r_no_res.stderr, "older-generation receipt rejected as missing VERIFIED receipt")

    assert_eq(run([TRIAD, "verify", "--ledger", ff_init["LEDGER_DIR"], "--e2e", "--name", "oos2", "--", *TRUE_CMD]).returncode, 0, "second clean verify before out-of-scope drift")
    open(os.path.join(ff_init["WORKTREE_DIR"], "verify-app"), "a", encoding="utf-8").write("# dirty2\n")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ff_init["LEDGER_DIR"], "--scope", "full"]).returncode, 2, "auto-post-build fails on out-of-scope drift")
    st_drift = json.loads(open(sp_ff, encoding="utf-8").read())
    assert_eq(st_drift.get("tree_pre_build"), "", "post-build drift cleared TREE_PRE_BUILD")
    assert_eq(st_drift.get("pre_build_gen"), 3, "post-build drift bumped pre_build_gen")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ff_init["LEDGER_DIR"]]).returncode, 0, "re-lock restored tree via pre-build")
    r_retry_cr = run([TRIAD, "prepare-cr", "--ledger", ff_init["LEDGER_DIR"], "--scope", "full"])
    assert_eq(r_retry_cr.returncode, 2, "retrying prepare-cr after pre-build proves drifted receipt was invalidated")
    assert_true("no VERIFIED receipt" in r_retry_cr.stderr, "post-drift retry fails specifically on missing VERIFIED receipt")

    race_cmd = f"import json; p={sp_ff!r}; d=json.load(open(p)); d['pre_build_gen']=d.get('pre_build_gen',0)+1; json.dump(d,open(p,'w'))"
    r_race = run([TRIAD, "verify", "--ledger", ff_init["LEDGER_DIR"], "--name", "stale-race", "--", sys.executable, "-c", race_cmd])
    assert_eq(r_race.returncode, 2, "concurrent verify discards stale receipt when pre_build_gen changed in flight")
    assert_true("stale receipt discarded" in r_race.stderr, "concurrent verify stderr explains stale receipt discarded")
    rec_file = os.path.join(ff_init["LEDGER_DIR"], "verify-receipts.json")
    assert_true(not any(r.get("name") == "stale-race" for r in json.loads(open(rec_file, encoding="utf-8").read())), "discarded stale-race receipt was NOT persisted")

    pb_u = json.loads(run([TRIAD, "pre-build", "--ledger", ff_init["LEDGER_DIR"], "--json"]).stdout)
    assert_eq(run([TRIAD, "verify", "--ledger", ff_init["LEDGER_DIR"], "--e2e", "--name", "u-ok", "--", *TRUE_CMD]).returncode, 0, "verify --e2e on uncommitted task")
    r_p_r1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ff_init["LEDGER_DIR"], "--scope", "full", "--json"]).stdout)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ff_init["LEDGER_DIR"]]).returncode, 0, "verify-ro before uncommitted commit-sha checks")
    complete_human_e2e(ff_init["LEDGER_DIR"], r_p_r1["REVIEWED_TREE"])
    r_raw_tree = run([TRIAD, "record-ledger", "--ledger", ff_init["LEDGER_DIR"], "--ledger-file", ff_ledger, "--commit-sha", pb_u["TREE_PRE_BUILD"], "--verify-status", "VERIFIED"])
    assert_eq(r_raw_tree.returncode, 2, "uncommitted task rejects raw tree SHA as --commit-sha")
    assert_true("not a valid commit" in r_raw_tree.stderr, "raw tree SHA rejected specifically by ^{commit} check")
    r_unrel = run([TRIAD, "record-ledger", "--ledger", ff_init["LEDGER_DIR"], "--ledger-file", ff_ledger, "--commit-sha", base_ff_sha, "--verify-status", "VERIFIED"])
    assert_eq(r_unrel.returncode, 2, "uncommitted task rejects unrelated commit_sha")
    assert_true("does not match verified TREE_PRE_BUILD" in r_unrel.stderr, "unrelated commit rejected specifically by ^{tree} check")
    with open(os.path.join(ff_init["WORKTREE_DIR"], "svc.py"), "a", encoding="utf-8") as fh:
        fh.write("V = 6\n")
    assert_eq(run([TRIAD, "post-build", "--ledger", ff_init["LEDGER_DIR"]]).returncode, 2, "post-build drift after R1 full review fails")
    st_r1d = json.loads(open(sp_ff, encoding="utf-8").read())
    assert_eq(st_r1d.get("ro_fp_before_file"), "", "drift clears ro_fp_before_file")
    assert_eq(st_r1d.get("reviewed_tree"), r_p_r1["REVIEWED_TREE"], "drift preserves R1 reviewed_tree for snapshot-pre-fix recovery")
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ff_init["LEDGER_DIR"], "--from-reviewed"]).returncode, 0, "snapshot-pre-fix --from-reviewed recovers R1 baseline after drift")

    with open(os.path.join(ff_init["WORKTREE_DIR"], "svc.py"), "a", encoding="utf-8") as fh:
        fh.write("V = 5\n")
    assert_eq(run([TRIAD, "verify", "--ledger", ff_init["LEDGER_DIR"], "--repro", "--name", "cross-tree", "--", *FALSE_CMD]).returncode, 2, "verify --repro rejects cross-tree late repro after target verification started")

    scratch_ledger = os.path.join(tmp_root, "scratch-seats.tsv")
    r_omit_seats = run([TRIAD, "record-ledger", "--ledger", ff_init["LEDGER_DIR"], "--ledger-file", scratch_ledger, "--verify-status", "PENDING", "--json"])
    assert_eq(r_omit_seats.returncode, 0, "record-ledger allows omitting --cr-seats when cr_rounds>0")
    assert_eq(json.loads(r_omit_seats.stdout)["CR_SEATS"], "unknown", "omitted --cr-seats with cr_rounds>0 records unknown")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ff_init["LEDGER_DIR"], "--force"]).returncode, 0, "cleanup ff-check worktree")

    bad_ledger = os.path.join(tmp_root, "ledger-as-dir")
    os.makedirs(bad_ledger)
    r_bad_stats = run([TRIAD, "stats", "--ledger-file", bad_ledger])
    assert_eq(r_bad_stats.returncode, 2, "triad stats fails cleanly (exit 2) when ledger path is a directory")
    assert_true("ERROR:" in r_bad_stats.stderr, "triad stats emits ERROR: instead of traceback on directory ledger")
    if hasattr(os, "mkfifo"):
        fifo_ledger = os.path.join(tmp_root, "ledger.fifo")
        os.mkfifo(fifo_ledger)
        assert_eq(run([TRIAD, "record-ledger", "--ledger-file", fifo_ledger, "--task", "x", "--repo", "r", "--verify-status", "PENDING"]).returncode, 2, "record-ledger rejects FIFO ledger without hanging")
    if CAN_SYMLINK:
        broken_sym = os.path.join(tmp_root, "broken-ledger.tsv")
        os.symlink(os.path.join(tmp_root, "does-not-exist.tsv"), broken_sym)
        assert_eq(run([TRIAD, "stats", "--ledger-file", broken_sym]).returncode, 2, "stats rejects broken-symlink ledger (exit 2)")
        assert_eq(run([TRIAD, "audit-escapes", "--repo-dir", ff_repo, "--ledger-file", broken_sym]).returncode, 2, "audit-escapes rejects broken-symlink ledger (exit 2)")
        assert_eq(run([TRIAD, "record-ledger", "--ledger-file", broken_sym, "--task", "x", "--repo", "r", "--verify-status", "PENDING"]).returncode, 2, "record-ledger rejects broken-symlink ledger")
        ref_env = {"TRIAD_LEDGER_FILE": broken_sym}
    else:
        ref_env = {"TRIAD_LEDGER_FILE": bad_ledger}
    r_ref_init = run([TRIAD, "init", ff_repo, "ff-ref", "--start-ref", base_ff_sha, "--json"], env=ref_env)
    assert_eq(r_ref_init.returncode, 0, "init rejects non-regular ledger cleanly and falls back")
    assert_true("WARN:" in r_ref_init.stderr, "init emits advisory WARN on non-regular ledger")
    ref_init = json.loads(r_ref_init.stdout)
    assert_eq(ref_init["REPO_HISTORY_RUNS"], 0, "non-regular ledger falls back to REPO_HISTORY_RUNS=0")
    assert_eq(ref_init["VERIFY_INFRA"], "none", "VERIFY_INFRA inspects worktree at --start-ref")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ref_init["LEDGER_DIR"]]).returncode, 0, "cleanup ff-ref worktree")

    raw_other_row = b"2026-01-01\tother\tother-repo\tstandard\t1\t2\tnone\tnone\t0\tVERIFIED\tu\tnone\tnone\t0\tno\t1234567\tlatin1-\xff-ok\r\n"
    with open(ff_ledger, "ab") as fh:
        fh.write(raw_other_row)
    os.chmod(ff_ledger, 0o644)
    mode_before = os.stat(ff_ledger).st_mode & 0o777
    r_aud_ro = run([TRIAD, "audit-escapes", "--repo-dir", ff_repo, "--ledger-file", ff_ledger, "--json"])
    assert_eq(r_aud_ro.returncode, 0, "audit-escapes read-only succeeds")
    aud_ro = json.loads(r_aud_ro.stdout)
    assert_eq(aud_ro["AUDITED_COMMITS"], 3, "audit-escapes audited C1, C2, and merge commit")
    assert_eq(aud_ro["REVERTED_COUNT"], 2, "audit-escapes flags C2 and merge revert, never C1 or inline prose")
    assert_eq(aud_ro["REVERTED_SHAS"], sorted([bad_sha[:10], merge_sha]), "audit-escapes identified both C2 short SHA and reverted merge SHA")
    assert_eq(aud_ro["UPDATED_ROWS"], 0, "audit-escapes read-only does not mutate ledger")

    r_aud_up = run([TRIAD, "audit-escapes", "--repo-dir", ff_repo, "--ledger-file", ff_ledger, "--update", "--json"])
    assert_eq(r_aud_up.returncode, 0, "audit-escapes --update succeeds")
    assert_eq(json.loads(r_aud_up.stdout)["UPDATED_ROWS"], 2, "audit-escapes --update backfilled 2 reverted rows")
    assert_eq(os.stat(ff_ledger).st_mode & 0o777, mode_before, "audit-escapes --update preserves original ledger permissions")
    assert_true(raw_other_row in open(ff_ledger, "rb").read(), "audit-escapes --update preserves unrelated row bytes and CRLF losslessly")
    ino_before = os.stat(ff_ledger).st_ino
    st_after = json.loads(run([TRIAD, "stats", "--ledger-file", ff_ledger, "--json"]).stdout)
    assert_eq(st_after["escaped_or_reverted_counts"].get("yes"), 2, "stats sees both backfilled escaped_or_reverted=yes rows")
    r_aud_idemp = run([TRIAD, "audit-escapes", "--repo-dir", ff_repo, "--ledger-file", ff_ledger, "--update", "--json"])
    assert_eq(json.loads(r_aud_idemp.stdout)["UPDATED_ROWS"], 0, "audit-escapes --update is idempotent")
    assert_eq(os.stat(ff_ledger).st_ino, ino_before, "idempotent audit-escapes --update skips unnecessary file replacement")

    reord = os.path.join(tmp_root, "reordered.tsv")
    with open(reord, "w", encoding="utf-8") as fh:
        fh.write("repo\tcommit_sha\tnotes\tescaped_or_reverted\n" f"demo-ff\t{bad_sha[:10]}\tkeep-me\tunknown\n")
    assert_eq(json.loads(run([TRIAD, "audit-escapes", "--repo-dir", ff_repo, "--ledger-file", reord, "--update", "--json"]).stdout)["UPDATED_ROWS"], 1, "audit-escapes --update works on reordered header")
    assert_eq(open(reord, encoding="utf-8").read().splitlines()[1], f"demo-ff\t{bad_sha[:10]}\tkeep-me\tyes", "reordered update wrote escaped_or_reverted without clobbering notes")

    import handoffs as hf_mod
    hb = os.path.join(tmp_root, "breaker-handoff.md")
    with open(hb, "w", encoding="utf-8") as fh:
        fh.write("# Review\nfix_delta=references/circuit-breaker.md\n")
    assert_eq(hf_mod.scan_handoff(hb, "focused", worktree_dir=REAL_SKILL), [], "scan_handoff allows repo-relative references/circuit-breaker.md when present in worktree")
    assert_true(any("circuit-breaker.md" in e for e in hf_mod.scan_handoff(hb, "focused", worktree_dir=ff_repo)), "scan_handoff still blocks references/circuit-breaker.md in other repos")
    sym_dir_wt, sym_file_wt = os.path.join(tmp_root, "sym-dir-wt"), os.path.join(tmp_root, "sym-file-wt")
    os.makedirs(sym_dir_wt)
    sym_ref_dir = os.path.join(sym_dir_wt, "references")
    make_dir_link(os.path.join(REAL_SKILL, "references"), sym_ref_dir)
    try:
        assert_true(any("circuit-breaker.md" in e for e in hf_mod.scan_handoff(hb, "focused", worktree_dir=sym_dir_wt)), "scan_handoff rejects symlinked references/ dir")
    finally:
        rm_dir_link(sym_ref_dir)
    if CAN_SYMLINK:
        os.makedirs(os.path.join(sym_file_wt, "references"))
        os.symlink(os.path.join(REAL_SKILL, "references", "circuit-breaker.md"), os.path.join(sym_file_wt, "references", "circuit-breaker.md"))
        assert_true(any("circuit-breaker.md" in e for e in hf_mod.scan_handoff(hb, "focused", worktree_dir=sym_file_wt)), "scan_handoff rejects symlinked circuit-breaker.md file")
    for bad_tok in ("See circuit-breaker.md", "See /tmp/references/circuit-breaker.md", "See References/circuit-breaker.md", "See references\\circuit-breaker.md"):
        with open(hb, "w", encoding="utf-8") as fh:
            fh.write(f"# Review\n{bad_tok}\n")
        assert_true(any("circuit-breaker.md" in e for e in hf_mod.scan_handoff(hb, "focused", worktree_dir=REAL_SKILL)), f"scan_handoff still blocks {bad_tok} even inside triad-delivery")
