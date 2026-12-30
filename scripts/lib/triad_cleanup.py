"""Step 5 worktree commit and safe cleanup CLI commands."""

import os
import shutil
import sys

from .triad_compat import (
    find_active_junctions,
    is_fs_root,
    is_link_or_reparse,
    platform_forbidden_roots,
    platform_temp_parents,
    strip_trailing_sep,
)
from .human_e2e_contract import verify_open_human_e2e_handoffs
from .triad_ext import enforce_external_review_gate
from .triad_receipts import evaluate_final_commit_gate
from .triad_review import verify_unanchored_handoffs
from .triad_state import (
    COMMIT_SH,
    SKILL_DIR,
    SNAPSHOT_PY,
    active_e2e_policy,
    adopted_ext_reviewers,
    append_unique,
    check_frozen_ro_live,
    clean_git_env,
    emit_kv_or_json,
    enforce_frozen_ro,
    fail,
    ledger_lock,
    load_state,
    norm_rc,
    parse_kv_lines,
    path_inside,
    paths_overlap,
    read_state_unlocked,
    require_bash,
    resolve_ledger,
    run_capture,
    run_git,
    samefile_safe,
    write_state_unlocked,
)


def cmd_commit(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    reviewed_tree = st.get("reviewed_tree", "")
    if not reviewed_tree:
        fail("REVIEWED_TREE is unset. Run Step 3 prepare-cr before committing.")
    if st.get("commit_sha"):
        fail("REVIEWED_TREE was already committed; refusing duplicate commit.")
    if not st.get("input_onto_dir"):
        fail("Fresh ONTOLOGY_AUDIT is required before committing (re-run prepare-cr).")
    if st.get("ro_verified_tree") != reviewed_tree:
        fail("RO integrity has not been verified for REVIEWED_TREE. Run 'scripts/triad verify-ro --ledger <LEDGER_DIR>' before committing.")
    if not (args.message or "").strip():
        fail("commit message must be non-empty")
    enforce_frozen_ro(ledger_dir, st)
    verify_unanchored_handoffs(ledger_dir, st)
    tree_pre = st.get("tree_pre_build", "")
    if not tree_pre or tree_pre != reviewed_tree:
        fail("REVIEWED_TREE does not match TREE_PRE_BUILD. Re-run Step 2+3 before committing.")
    ro_fp = st.get("ro_fp_before_file", "")
    skip_he2e = getattr(args, "skip_human_e2e", None)
    skip_ext = bool(getattr(args, "skip_external_review", False))
    skip_reason = getattr(args, "skip_reason", "")
    gen_before = st.get("pre_build_gen", 0)

    with ledger_lock(ledger_dir):
        cur_st = read_state_unlocked(ledger_dir)
        if cur_st.get("commit_sha"):
            fail("REVIEWED_TREE was already committed; refusing duplicate commit.")
        if (
            cur_st.get("reviewed_tree") != reviewed_tree
            or cur_st.get("ro_verified_tree") != reviewed_tree
            or cur_st.get("ro_fp_before_file", "") != ro_fp
            or cur_st.get("tree_pre_build", "") != reviewed_tree
            or cur_st.get("pre_build_gen", 0) != gen_before
            or cur_st.get("input_onto_dir", "") != st.get("input_onto_dir", "")
        ):
            fail("review or RO state changed before commit; re-run verify-ro and retry.")
        if adopted_ext_reviewers(cur_st, reviewed_tree):
            enforce_external_review_gate(cur_st, reviewed_tree, skip_external=skip_ext, skip_reason=skip_reason)
        gate = evaluate_final_commit_gate(
            ledger_dir, tree_pre, reviewed_tree=reviewed_tree,
            allow_no_verify=bool(tree_pre and cur_st.get("allow_no_verify_tree") == tree_pre),
            e2e_policy=active_e2e_policy(cur_st, tree_pre), pre_build_gen=gen_before,
            qa_required=bool(cur_st.get("qa_required", False)), ro_fp=ro_fp,
            human_e2e_required=bool(cur_st.get("human_e2e_required", False)), skip_human_e2e=skip_he2e,
        )
        verify_open_human_e2e_handoffs(ledger_dir, cur_st, items=gate["he"]["all"])
        if not gate["ok"]:
            fail(gate["block_message"])
        he2e_info = gate["he2e_info"]
        gate_info = enforce_external_review_gate(cur_st, reviewed_tree, skip_external=skip_ext, skip_reason=skip_reason)
        gate_val = gate_info if args.json else (f"skipped:{gate_info['skip_reason']}" if gate_info["skipped"] else f"cleared:{','.join(gate_info['cleared'])}")
        he2e_val = he2e_info if args.json else (f"skipped:{he2e_info['skip_reason']}" if he2e_info["skipped"] else f"cleared:{','.join(he2e_info['cleared'])}")
        if args.dry_run:
            emit_kv_or_json({
                "DRY_RUN": True,
                "WORKTREE_DIR": cur_st["worktree_dir"],
                "WORKTREE_BASE_SHA": cur_st["worktree_base_sha"],
                "REVIEWED_TREE": reviewed_tree,
                "MESSAGE": args.message,
                "EXT_REVIEW_GATE": gate_val,
                "HUMAN_E2E_GATE": he2e_val,
            }, args.json)
            return

        res = run_capture(
            [require_bash(), COMMIT_SH, "--msg-stdin", cur_st["worktree_dir"], cur_st["worktree_base_sha"], reviewed_tree],
            env=clean_git_env(),
            input_text=args.message,
        )
        if res.stdout:
            sys.stderr.write(res.stdout)
            sys.stderr.flush()
        if res.returncode != 0:
            rc = norm_rc(res.returncode)
            revoke = rc in (3, 4) or check_frozen_ro_live(cur_st.get("worktree_dir", ""), ro_fp) != 0
            if revoke and cur_st.get("reviewed_tree") == reviewed_tree:
                cur_st["ro_verified_tree"] = ""
                write_state_unlocked(ledger_dir, cur_st)
            sys.exit(rc)

        kv = parse_kv_lines(res.stdout)
        commit_sha = kv.get("COMMIT_SHA", "")
        if not commit_sha:
            sha_res = run_git(cur_st["worktree_dir"], ["rev-parse", "HEAD"])
            if sha_res.returncode != 0 or not sha_res.stdout.strip():
                fail("commit succeeded but failed to read HEAD SHA", code=3)
            commit_sha = sha_res.stdout.strip()
        cur_st["commit_sha"] = commit_sha
        if he2e_info["skipped"]:
            cur_st["human_e2e_skip_tree"] = reviewed_tree
            cur_st["human_e2e_skip_ro_fp"] = ro_fp
            cur_st["human_e2e_skip_reason"] = he2e_info["skip_reason"]
        write_state_unlocked(ledger_dir, cur_st)

    emit_kv_or_json({"COMMIT_SHA": commit_sha, "REVIEWED_TREE": reviewed_tree, "EXT_REVIEW_GATE": gate_val, "HUMAN_E2E_GATE": he2e_val}, args.json)


def list_registered_worktrees(repo_dir):
    if not os.path.isdir(repo_dir):
        fail(f"repository directory not found: {repo_dir}")
    res = run_git(repo_dir, ["worktree", "list", "--porcelain", "-z"])
    if res.returncode != 0:
        fail(f"failed to list registered git worktrees for {repo_dir}; aborting cleanup")
    wts = []
    for entry in res.stdout.split("\0"):
        if entry.startswith("worktree "):
            wts.append(os.path.realpath(entry[9:]))
    return wts


def safe_to_remove(path, repo_dir, protected_roots, allowed_parents=None):
    if not path:
        return False
    norm_raw = strip_trailing_sep(path)
    if is_link_or_reparse(norm_raw):
        return False
    rp = os.path.realpath(norm_raw)
    if is_fs_root(rp):
        return False
    forbidden_exact = platform_forbidden_roots()
    if rp in forbidden_exact or any(os.path.normcase(rp) == os.path.normcase(f) or samefile_safe(rp, f) for f in forbidden_exact):
        return False
    if paths_overlap(rp, repo_dir) or paths_overlap(rp, SKILL_DIR):
        return False
    for pr in protected_roots:
        if pr and paths_overlap(rp, pr):
            return False
    if allowed_parents is not None:
        in_allowed = False
        for parent in allowed_parents:
            pr = os.path.realpath(parent)
            if rp != pr and not samefile_safe(rp, pr) and path_inside(rp, pr):
                in_allowed = True
                break
        if not in_allowed:
            return False
    return True


def is_commit_on_branch(repo_dir, sha):
    res = run_git(repo_dir, ["for-each-ref", "--contains", sha, "refs/heads"])
    if res.returncode != 0:
        fail(f"failed to check branch reachability for {sha}")
    return bool(res.stdout.strip())


def cmd_cleanup(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    repo_dir = os.path.realpath(st["repo_dir"])
    wt = st["worktree_dir"]
    base_sha = st["worktree_base_sha"]
    rec_sha = st.get("commit_sha", "")

    if rec_sha and not (st.get("ledger_recorded") and st.get("ledger_recorded_sha") == rec_sha) and not args.skip_ledger and not args.dry_run:
        fail(
            f"commit {rec_sha[:10]} has not been recorded in the external ledger yet. "
            f"Run 'scripts/triad record-ledger --ledger {ledger_dir} ...' first (or pass --skip-ledger)."
        )

    bind_branch = args.bind_branch or ""
    if bind_branch:
        if bind_branch.startswith("-"):
            fail(f"invalid --bind-branch name (leading '-'): {bind_branch}")
        chk = run_git(repo_dir, ["check-ref-format", "--branch", bind_branch], quiet_stderr=True)
        if chk.returncode != 0:
            fail(f"invalid git branch name for --bind-branch: {bind_branch}")

    if is_link_or_reparse(wt):
        fail(f"refusing to touch symlinked worktree path: {wt}")
    wt_exists = os.path.isdir(wt)
    wt_head = ""

    if wt_exists:
        head_res = run_git(wt, ["rev-parse", "HEAD"])
        if head_res.returncode != 0 or not head_res.stdout.strip():
            fail(f"failed to resolve HEAD in worktree ({wt}); aborting cleanup")
        wt_head = head_res.stdout.strip()
        if rec_sha and wt_head != rec_sha and (not args.keep_worktree or bind_branch):
            fail(
                f"worktree HEAD ({wt_head}) differs from recorded commit_sha ({rec_sha}); "
                "reconcile commits or pass --keep-worktree (without --bind-branch) before cleanup."
            )

    target_sha = wt_head or rec_sha
    need_branch_update = False
    branch_exists_diff = False

    if bind_branch:
        if not target_sha:
            fail("--bind-branch requested but no commit SHA available")
        existing = run_git(repo_dir, ["rev-parse", "--verify", "--quiet", f"refs/heads/{bind_branch}"], quiet_stderr=True)
        if existing.returncode == 0:
            cur_ref_sha = existing.stdout.strip()
            if cur_ref_sha != target_sha:
                if not args.force:
                    fail(
                        f"branch '{bind_branch}' already exists at {cur_ref_sha} (differs from {target_sha}); "
                        "choose a new branch name or pass --force to overwrite."
                    )
                need_branch_update = True
                branch_exists_diff = True
        else:
            need_branch_update = True

    if wt_exists and not args.keep_worktree:
        try:
            wt_juncs = find_active_junctions(wt, include_ignored=True)
        except RuntimeError as exc:
            fail(str(exc))
        if wt_juncs:
            fail(
                f"refusing to remove worktree containing Windows NTFS junction(s) ({', '.join(wt_juncs)}); "
                "remove junctions safely (rmdir) or pass --keep-worktree to avoid deleting external targets."
            )
        if not args.force:
            porc = run_git(wt, ["status", "--porcelain", "-uall"])
            if porc.returncode != 0:
                fail(f"failed to check git status in worktree ({wt}); aborting cleanup")
            if porc.stdout.strip():
                fail(
                    f"worktree ({wt}) has uncommitted changes; commit first, pass --keep-worktree, or pass --force."
                )
            head_tree = run_git(wt, ["rev-parse", "--verify", "HEAD^{tree}"], quiet_stderr=True)
            if head_tree.returncode == 0 and head_tree.stdout.strip():
                snap = run_capture([sys.executable, "-B", SNAPSHOT_PY, "tree", wt], env=clean_git_env())
                if snap.returncode != 0 or not snap.stdout.strip():
                    fail(f"failed to snapshot worktree tree ({wt}); aborting cleanup")
                if snap.stdout.strip() != head_tree.stdout.strip():
                    fail(
                        f"worktree ({wt}) has uncommitted changes (including hidden index flags); "
                        "commit first, pass --keep-worktree, or pass --force."
                    )
        if wt_head != base_sha or rec_sha:
            if not bind_branch:
                if not is_commit_on_branch(repo_dir, wt_head):
                    fail(
                        f"worktree HEAD ({wt_head}) is detached and not referenced by any branch under refs/heads. "
                        "Pass --bind-branch <name> or --keep-worktree to avoid losing the commit."
                    )
                if rec_sha and rec_sha != wt_head and not is_commit_on_branch(repo_dir, rec_sha):
                    fail(
                        f"recorded commit_sha ({rec_sha}) is not referenced by any branch under refs/heads. "
                        "Pass --bind-branch <name> or --keep-worktree."
                    )

    wt_real = os.path.realpath(wt) if wt_exists else ""
    protected_roots = []
    for reg_wt in list_registered_worktrees(repo_dir):
        if args.keep_worktree or reg_wt != wt_real:
            protected_roots.append(reg_wt)
    if args.keep_worktree and wt_real:
        append_unique(protected_roots, wt_real)

    allowed_temp_parents = platform_temp_parents(ledger_dir)

    remove_dirs = []
    seen_dirs = set()
    for bucket in ("temp_dirs", "out_dirs", "codex_homes"):
        for p in st.get(bucket, []):
            if not p or not os.path.lexists(p):
                continue
            if is_link_or_reparse(p) or not os.path.isdir(p):
                fail(f"refusing to delete non-directory or symlink recorded in {bucket}: {p}")
            if not safe_to_remove(p, repo_dir, protected_roots, allowed_parents=allowed_temp_parents):
                fail(f"refusing to delete unsafe recorded directory: {p}")
            rp = os.path.realpath(p)
            if rp not in seen_dirs:
                seen_dirs.add(rp)
                remove_dirs.append(rp)

    remove_files = []
    seen_files = set()
    for p in st.get("extra_files", []):
        if not p or not os.path.lexists(p):
            continue
        if is_link_or_reparse(p) or not os.path.isfile(p):
            fail(f"refusing to delete non-file or symlink recorded in extra_files: {p}")
        if not safe_to_remove(p, repo_dir, protected_roots, allowed_parents=allowed_temp_parents):
            fail(f"refusing to delete unsafe recorded file: {p}")
        rp = os.path.realpath(p)
        if rp not in seen_files:
            seen_files.add(rp)
            remove_files.append(rp)

    if not safe_to_remove(ledger_dir, repo_dir, protected_roots, allowed_parents=None):
        fail(f"refusing to delete unsafe ledger_dir: {ledger_dir}")

    remove_dirs.sort(key=lambda d: len(d), reverse=True)
    all_remove_dirs = [d for d in remove_dirs if d != ledger_dir] + [ledger_dir]
    for d in all_remove_dirs:
        try:
            d_juncs = find_active_junctions(d, include_ignored=True)
        except RuntimeError as exc:
            fail(str(exc))
        if d_juncs:
            fail(f"refusing to remove directory containing Windows NTFS junction(s) ({d}: {', '.join(d_juncs)})")

    plan = {
        "DRY_RUN": bool(args.dry_run),
        "BIND_BRANCH": bind_branch or None,
        "BIND_SHA": target_sha if bind_branch else None,
        "BIND_FORCE_OVERWRITE": branch_exists_diff,
        "REMOVE_WORKTREE": (wt if (wt_exists and not args.keep_worktree) else None),
        "KEEP_WORKTREE": (wt if (wt_exists and args.keep_worktree) else None),
        "REMOVE_DIRS": all_remove_dirs,
        "REMOVE_FILES": remove_files,
    }

    if args.dry_run:
        emit_kv_or_json(plan, True if args.json else False)
        return

    if bind_branch and need_branch_update:
        bcmd = ["branch"]
        if branch_exists_diff:
            bcmd.append("-f")
        bcmd.extend(["--", bind_branch, target_sha])
        bres = run_git(repo_dir, bcmd, capture=False)
        if bres.returncode != 0:
            sys.exit(norm_rc(bres.returncode))

    if wt_exists and not args.keep_worktree:
        wcmd = ["worktree", "remove"]
        if args.force:
            wcmd.append("--force")
        wcmd.extend(["--", wt])
        wres = run_git(repo_dir, wcmd, capture=False)
        if wres.returncode != 0:
            sys.exit(norm_rc(wres.returncode))

    for f in remove_files:
        try:
            os.unlink(f)
        except FileNotFoundError:
            pass
    for d in all_remove_dirs:
        if os.path.exists(d):
            try:
                shutil.rmtree(d)
            except FileNotFoundError:
                pass

    emit_kv_or_json({
        "CLEANUP": "OK",
        "REMOVED_WORKTREE": wt if (wt_exists and not args.keep_worktree) else "KEPT",
        "BOUND_BRANCH": bind_branch or "NONE",
        "REMOVED_TEMP_COUNT": len(all_remove_dirs),
    }, args.json)
