#!/usr/bin/env python3
"""Read-only Step 2 diff hygiene scanner (/no-comments, vacuous-test smells, LOC & size).

Inspects ONLY added lines relative to <base_sha> (plus untracked non-ignored files)
without mutating the worktree or git object database.
"""

import argparse
import hashlib
import importlib
import json
import os
import re
import sys
import types

sys.dont_write_bytecode = True

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = os.path.join(SCRIPT_DIR, "lib")


def _load_local_pkg(lib_dir):
    real_lib = os.path.realpath(lib_dir)
    pkg = f"_hygiene_lib_{hashlib.sha256(os.fsencode(real_lib)).hexdigest()[:12]}"
    if pkg not in sys.modules:
        mod = types.ModuleType(pkg)
        mod.__path__ = [real_lib]
        mod.__package__ = pkg
        sys.modules[pkg] = mod
    return pkg


_PKG = _load_local_pkg(LIB_DIR)
_anti_anchor = importlib.import_module(f"{_PKG}.anti_anchor")
_hygiene_git = importlib.import_module(f"{_PKG}.hygiene_git")
_hygiene_lexer = importlib.import_module(f"{_PKG}.hygiene_lexer")
is_ai_ready_nav_doc = _anti_anchor.is_ai_ready_nav_doc
is_reparse_link = _anti_anchor.is_reparse_link
path_key_fn = _anti_anchor.path_key_fn
scan_local_ai_nav_docs = _anti_anchor.scan_local_ai_nav_docs
scan_nav_doc_entry = _anti_anchor.scan_nav_doc_entry
scan_worktree_nav_docs = _anti_anchor.scan_worktree_nav_docs
base_file_lines = _hygiene_git.base_file_lines
_first_link_prefix = _hygiene_git._first_link_prefix
match_unstaged_rename_base = _hygiene_git.match_unstaged_rename_base
parse_diff = _hygiene_git.parse_diff
verify_base_ref = _hygiene_git.verify_base_ref
split_code_and_comments = _hygiene_lexer.split_code_and_comments

SOURCE_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts",
    ".java", ".kt", ".scala", ".go", ".rs", ".sh", ".bash", ".zsh",
    ".c", ".cc", ".cpp", ".h", ".hpp", ".vue", ".svelte", ".rb", ".php",
}

COMMENT_PREFIX = r"(?:^\s*(?:\*+\s+)?|//+\s*|/\*+\s*)"
PY_SUPPRESS_RE = re.compile(r"#\s*(?:(?:(?:ruff|flake8)\s*:\s*)?noqa(?:\b|:)|type:\s*ignore\b|pragma:\s*no\s+cover\b)", re.I)
JS_SUPPRESS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte"}
JS_SUPPRESS_RE = re.compile(rf"{COMMENT_PREFIX}(?:eslint-disable(?:-next-line|-line)?\b|@ts-(?:ignore|nocheck|expect-error)\b)", re.I)
JVM_CHECKSTYLE_RE = re.compile(r"(?:^|[\s/]|/\*+)CHECKSTYLE:OFF(?=\s|$|\*/|[,:;])")
NOLINT_EXTS = {".go", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp"}
NOLINT_RE = re.compile(rf"{COMMENT_PREFIX}nolint(?:\b|:)", re.I)
CPP_EXTS = {".c", ".cc", ".cpp", ".h", ".hpp"}
CPP_INLINE_NOLINT_RE = re.compile(r"(?:^|[\s/]|/\*+)NOLINT(?:NEXTLINE|BEGIN|END)?(?:\s*\([^)]*\))?(?=\s|$|\*/|[,:;])")
SOFT_WEED_RE = re.compile(
    r"\b(?:TODO|FIXME|HACK|XXX|workaround|temporary|temp\s+fix|quick\s+fix|for\s+now|"
    r"legacy|kept\s+for\s+compat)\b",
    re.I,
)
JVM_SUPPRESS_EXTS = {".java", ".kt", ".scala"}
JVM_SUPPRESS_RE = re.compile(r"(?:^|[\s(])@SuppressWarnings\b")
RUST_ALLOW_RE = re.compile(r"#!?\[\s*allow\s*\(")
SHORTCUT_START_RE = re.compile(r"^\s*(?://+|#+|/\*+|\*+)?\s*shortcut\s*:\s*\S", re.I)
UPGRADE_WHEN_VAL_RE = re.compile(r"\bupgrade_when\s*:\s*\S", re.I)

TEST_PATH_RE = re.compile(
    r"(?:^|/)(?i:tests?|specs?|__tests__)(?:/|$)|"
    r"(?:^|/)(?i:test_|spec_)[^/]+$|"
    r"(?:Test|Spec|(?i:_test|_spec|\.(?:test|spec)))\.[^/]+$"
)
TEST_CASE_START_RE = re.compile(
    r"^\s*(?:async\s+)?(?:def\s+test_|(?:it|test)\s*\(|@Test\b|func\s+Test|fn\s+test_)"
)
SKIP_TEST_RE = re.compile(
    r"@Disabled\b|@Ignore\b|\b(?:it|test|describe)\.skip\s*\(|\bx(?:it|test|describe)\s*\(|"
    r"@pytest\.mark\.skip\b|pytest\.skip\s*\(|@unittest\.skip\b|\bt\.Skip(?:f|Now)?\s*\("
)
TRIVIAL_ASSERT_RE = re.compile(
    r"\bassert\s+True\b|\bassertTrue\s*\(\s*true\s*\)|\bexpect\s*\(\s*true\s*\)\.toBe\s*\(\s*true\s*\)"
)
LOOP_RE = re.compile(r"^\s*(?:for\b|while\b|.*\.forEach\s*\()")
CONST_LOOP_RE = re.compile(
    r"\brange\s*\(\s*[1-9]\d*\s*(?:,\s*-?\d+\s*)*\)|"
    r"\bfor\s*\([^;]*;\s*\w+\s*<=?\s*[1-9]\d*\s*;|"
    r"\bof\s*\[\s*\S|"
    r"\bin\s*\[\s*\S|"
    r"\bin\s*\(\s*\S"
)
ASSERT_CALL_RE = re.compile(
    r"\b(?:assert\w*|expect\s*\(|Assertions\.|require\.\w+\s*\(|t\.(?:Error|Fatal|Fail)\w*\s*\()"
)
NON_EMPTY_GUARD_RE = re.compile(
    r"\b(?:len\s*\(|isEmpty|assertNotEmpty|assertFalse\s*\([^)]*isEmpty|not\.toHaveLength\s*\(\s*0|toHaveLength\s*\(\s*[1-9])"
    r"|\.(?:length\b|size\s*\()"
    r"|\b(?:count|size|total|num_\w*)\s*(?:>\s*0\b|>=\s*1\b|!=\s*0\b)"
)


def analyze(wt, base_sha, max_lines, scan_workspace_nav=False, ledger_dir=""):
    wt = os.path.realpath(wt)
    base_tree = verify_base_ref(wt, base_sha)
    added_by_file, changed_files, deleted_lines, old_path_by_new, deleted_files = parse_diff(
        wt, base_tree, SOURCE_EXTS, is_link_fn=is_reparse_link, key_fn=path_key_fn(wt)
    )
    deleted_pool = list(deleted_files)
    deleted_cache = {}

    total_added = 0
    added_comment_lines = 0
    added_code_lines = 0
    comment_weeds = []
    workspace_anchor_leaks = []
    test_smells = []
    large_files = []

    wt_real = wt
    for rel in sorted(added_by_file.keys()):
        added_pairs = added_by_file[rel]
        total_added += len(added_pairs)
        ext = os.path.splitext(rel)[1].lower()
        is_src = ext in SOURCE_EXTS
        is_test = bool(TEST_PATH_RE.search(rel))

        full = os.path.join(wt, rel)
        if is_ai_ready_nav_doc(rel):
            is_existing_readme = (
                os.path.basename(rel).lower() == "readme.md"
                and old_path_by_new.get(rel) == rel
                and _first_link_prefix(wt, rel, is_reparse_link) is None
            )
            added_ln_set = {ln for ln, _ in added_pairs} if is_existing_readme else None
            for item in scan_nav_doc_entry(wt, wt_real, rel, ledger_dir=ledger_dir):
                if item.get("unsafe_symlink"):
                    kind = "unsafe_nav_symlink"
                elif is_existing_readme and item["line"] not in added_ln_set:
                    kind = "untouched_workspace_anchor_leak"
                else:
                    kind = "workspace_anchor_leak"
                workspace_anchor_leaks.append({
                    "file": item["file"], "line": item["line"],
                    "kind": kind, "snippet": item["snippet"],
                })
        if not is_src or _first_link_prefix(wt, rel, is_reparse_link) is not None or not os.path.isfile(full):
            continue

        try:
            with open(full, "rb") as fh:
                raw_bytes = fh.read()
            if b"\x00" in raw_bytes[:4096]:
                continue
            full_lines = raw_bytes.decode("utf-8", errors="ignore").splitlines()
        except OSError:
            continue

        if len(full_lines) > max_lines:
            old_rel = old_path_by_new.get(rel)
            if old_rel is not None:
                base_lines = len(base_file_lines(wt, base_tree, old_rel) or [])
            else:
                base_lines = match_unstaged_rename_base(wt, base_tree, ext, full_lines, deleted_pool, deleted_cache)
            if base_lines == 0 or len(full_lines) > base_lines:
                large_files.append({
                    "file": rel,
                    "lines": len(full_lines),
                    "base_lines": base_lines,
                    "delta": len(full_lines) - base_lines,
                    "limit": max_lines,
                })

        lexed = split_code_and_comments(".ts" if ext in (".mts", ".cts") else ext, full_lines)
        added_line_nums = sorted({ln for ln, _ in added_pairs if 1 <= ln <= len(lexed)})

        code_entries = []
        for lineno in added_line_nums:
            code_part, comment_part, is_pure_comment = lexed[lineno - 1]
            raw_line = full_lines[lineno - 1]
            if not raw_line.strip():
                continue

            if is_pure_comment:
                added_comment_lines += 1
            else:
                added_code_lines += 1
                code_entries.append((lineno, code_part))

            if comment_part.strip():
                is_shortcut = bool(SHORTCUT_START_RE.match(comment_part))
                if is_shortcut:
                    next_comment = lexed[lineno][1] if lineno < len(lexed) else ""
                    if not (UPGRADE_WHEN_VAL_RE.search(comment_part) or UPGRADE_WHEN_VAL_RE.search(next_comment)):
                        comment_weeds.append({
                            "file": rel, "line": lineno, "kind": "shortcut_missing_upgrade_when",
                            "snippet": comment_part.strip()[:120],
                        })
                has_lint_suppress = (
                    (ext == ".py" and PY_SUPPRESS_RE.search(comment_part))
                    or (ext in JS_SUPPRESS_EXTS and JS_SUPPRESS_RE.search(comment_part))
                    or (ext in JVM_SUPPRESS_EXTS and JVM_CHECKSTYLE_RE.search(comment_part))
                    or (ext in NOLINT_EXTS and NOLINT_RE.search(comment_part))
                    or (ext in CPP_EXTS and CPP_INLINE_NOLINT_RE.search(comment_part))
                )
                if has_lint_suppress:
                    comment_weeds.append({
                        "file": rel, "line": lineno, "kind": "lint_suppression",
                        "snippet": comment_part.strip()[:120],
                    })
                elif not is_shortcut and SOFT_WEED_RE.search(comment_part):
                    comment_weeds.append({
                        "file": rel, "line": lineno, "kind": "comment_weed",
                        "snippet": comment_part.strip()[:120],
                    })

            if code_part.strip():
                if (ext in JVM_SUPPRESS_EXTS and JVM_SUPPRESS_RE.search(code_part)) or (
                    ext == ".rs" and RUST_ALLOW_RE.search(code_part)
                ):
                    comment_weeds.append({
                        "file": rel, "line": lineno, "kind": "lint_suppression",
                        "snippet": raw_line.strip()[:120],
                    })

            if is_test and code_part.strip():
                if SKIP_TEST_RE.search(code_part):
                    test_smells.append({
                        "file": rel, "line": lineno, "kind": "skipped_test",
                        "snippet": raw_line.strip()[:120],
                    })
                if TRIVIAL_ASSERT_RE.search(code_part):
                    test_smells.append({
                        "file": rel, "line": lineno, "kind": "vacuous_trivial_assert",
                        "snippet": raw_line.strip()[:120],
                    })

        if is_test and code_entries:
            blocks = []
            cur_block = []
            for ln, code_part in code_entries:
                if TEST_CASE_START_RE.search(code_part) and cur_block:
                    blocks.append(cur_block)
                    cur_block = [(ln, code_part)]
                else:
                    cur_block.append((ln, code_part))
            if cur_block:
                blocks.append(cur_block)

            for blk in blocks:
                dynamic_loops = [
                    (ln, t) for ln, t in blk
                    if LOOP_RE.search(t) and not CONST_LOOP_RE.search(t)
                ]
                if not dynamic_loops:
                    continue
                first_loop_ln = dynamic_loops[0][0]
                pre_loop_lines = [t for ln, t in blk if ln < first_loop_ln and not LOOP_RE.search(t)]
                has_assert = any(ASSERT_CALL_RE.search(t) for _, t in blk)
                has_non_empty = any(NON_EMPTY_GUARD_RE.search(t) for t in pre_loop_lines)
                if has_assert and not has_non_empty:
                    test_smells.append({
                        "file": rel, "line": first_loop_ln, "kind": "vacuous_loop_assert_suspect",
                        "snippet": "dynamic loop + assertion added without non-empty guard; verify not vacuously true",
                    })

    pkey = path_key_fn(wt)
    seen_nav = {(pkey(a["file"]), a["line"]) for a in workspace_anchor_leaks}
    for item in scan_local_ai_nav_docs(wt, touched_files=added_by_file.keys(), ledger_dir=ledger_dir):
        key = (pkey(item["file"]), item["line"])
        if key not in seen_nav:
            seen_nav.add(key)
            kind = "unsafe_nav_symlink" if item.get("unsafe_symlink") else "workspace_anchor_leak"
            workspace_anchor_leaks.append({
                "file": item["file"], "line": item["line"],
                "kind": kind, "snippet": item["snippet"],
            })

    if scan_workspace_nav:
        for item in scan_worktree_nav_docs(wt, exclude_files=added_by_file.keys(), include_local=False, ledger_dir=ledger_dir):
            key = (pkey(item["file"]), item["line"])
            if key not in seen_nav:
                seen_nav.add(key)
                kind = "unsafe_nav_symlink" if item.get("unsafe_symlink") else "untouched_workspace_anchor_leak"
                workspace_anchor_leaks.append({
                    "file": item["file"], "line": item["line"],
                    "kind": kind, "snippet": item["snippet"],
                })

    denom = added_comment_lines + added_code_lines
    comment_ratio = round(added_comment_lines / denom, 3) if denom > 0 else 0.0
    high_comment_ratio = added_comment_lines >= 10 and comment_ratio > 0.25

    return {
        "files_changed": len(changed_files),
        "added_lines": total_added,
        "deleted_lines": deleted_lines,
        "net_delta": total_added - deleted_lines,
        "added_comment_lines": added_comment_lines,
        "added_code_lines": added_code_lines,
        "comment_ratio": comment_ratio,
        "high_comment_ratio": high_comment_ratio,
        "comment_weeds": comment_weeds,
        "workspace_anchor_leaks": workspace_anchor_leaks,
        "test_smells": test_smells,
        "large_files": large_files,
        "clean": (
            not comment_weeds
            and not workspace_anchor_leaks
            and not test_smells
            and not large_files
            and not high_comment_ratio
        ),
    }


def main():
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    p = argparse.ArgumentParser(description="Read-only Step 2 diff hygiene scanner.")
    p.add_argument("worktree")
    p.add_argument("base_sha")
    p.add_argument("--max-lines", type=int, default=500)
    p.add_argument("--scan-workspace-nav", action="store_true", help="Also scan untouched AI-Ready nav/goal docs across worktree.")
    p.add_argument("--ledger-dir", default="", help="Optional configured LEDGER_DIR path to block from workspace nav docs.")
    p.add_argument("--json", action="store_true", dest="as_json")
    p.add_argument("--strict", action="store_true", help="Exit 1 if any hygiene warning is found.")
    args = p.parse_args()

    if not os.path.isdir(args.worktree):
        sys.stderr.write(f"ERROR: worktree not found: {args.worktree}\n")
        sys.exit(2)

    try:
        report = analyze(args.worktree, args.base_sha, args.max_lines, scan_workspace_nav=args.scan_workspace_nav, ledger_dir=args.ledger_dir)
    except RuntimeError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        sys.exit(2)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        sign = "+" if report["net_delta"] >= 0 else ""
        print(
            f"DIFF_HYGIENE: status={'CLEAN' if report['clean'] else 'WARNINGS'} "
            f"files={report['files_changed']} +{report['added_lines']}/-{report['deleted_lines']} "
            f"(net {sign}{report['net_delta']}) "
            f"added_comments={report['added_comment_lines']} ({report['comment_ratio']*100:.1f}%)"
        )
        if report["high_comment_ratio"]:
            print("  [comment-ratio] Added comments exceed 25% of added source lines; apply /no-comments cleanup.")
        for w in report["comment_weeds"]:
            print(f"  [{w['kind']}] {w['file']}:{w['line']} | {w['snippet']}")
        for al in report.get("workspace_anchor_leaks", []):
            print(f"  [{al['kind']}] {al['file']}:{al['line']} | {al['snippet']}")
        for s in report["test_smells"]:
            print(f"  [{s['kind']}] {s['file']}:{s['line']} | {s['snippet']}")
        for lf in report["large_files"]:
            d = lf.get("delta", lf["lines"])
            sign_d = "+" if d >= 0 else ""
            print(f"  [large-file] {lf['file']}: {lf['lines']} lines (base {lf.get('base_lines', 0)}, {sign_d}{d}, limit {lf['limit']})")

    if args.strict and not report["clean"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
