"""Step 3/4 CLI commands: prepare-cr, check-handoff, verify-ro, and next-gpt-cycle."""

import os
import shutil
import sys

from . import anti_anchor, handoffs
from .human_e2e_contract import check_no_open_human_e2e_dispatches, verify_open_human_e2e_handoffs
from .triad_evidence import extract_neutral_e2e_commands
from .triad_compat import is_link_or_reparse, strip_trailing_sep
from .triad_receipts import check_blocking_receipts, load_receipts, receipt_kind, repro_receipts, write_sanitized_evidence
from .triad_state import (
    BUILD_AND_REVIEW_EPHEMERAL_KEYS, LIFECYCLE_SH, MAX_AUTO_ROUNDS, MAX_LOCAL_AUTO_ROUNDS, active_adopted_ext_reviewers,
    active_e2e_policy, append_unique, check_frozen_ro_live, clean_git_env, cycle_prefix, cycle_tag,
    emit_kv_or_json, enforce_frozen_ro, fail, ledger_lock, load_state, make_isolated_temp_dir, make_round_key,
    norm_rc, parse_kv_lines, paths_overlap, read_state_unlocked, require_bash, require_no_active_adopted_ext,
    require_uncommitted, reserve_fresh_path, resolve_e2e_policy, resolve_ledger, run_capture, run_git, write_state_unlocked,
)
from .triad_verify import execute_post_build, run_hygiene_gate


def enforce_handoff_clean(path, kind, ledger_dir, worktree_dir, forbidden_paths=()):
    errs = handoffs.scan_handoff(
        path, kind, ledger_dir=ledger_dir, worktree_dir=worktree_dir, forbidden_paths=forbidden_paths
    )
    if errs:
        fail(f"handoff validation failed ({path}): {'; '.join(errs)}")


def _first_heading(path):
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for ln in fh:
            s = ln.strip()
            if s.startswith("#"):
                return s
    return ""


def _check_input_dir_safe(path, label, wt, ledger_dir):
    norm = strip_trailing_sep(path)
    if is_link_or_reparse(norm) or not os.path.isdir(norm):
        fail(f"{label} must be an existing non-symlink directory: {path}")
    real = os.path.realpath(norm)
    if paths_overlap(real, wt) or paths_overlap(real, ledger_dir):
        fail(f"{label} ({real}) must reside outside worktree and ledger")
    return real


def _read_text_safe(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _check_unanchored_dir(path, label, wt, ledger_dir, expected_file):
    real = _check_input_dir_safe(path, label, wt, ledger_dir)
    for entry in sorted(os.listdir(real)):
        if entry != expected_file:
            fail(f"{label} must contain only {expected_file} (found unexpected entry {entry!r}): {real}")
    return real


def _other_review_dirs(st, current_dirs, exclude):
    ex_real = os.path.realpath(exclude) if exclude else ""
    out = []
    seen = set()
    for p in list(st.get("temp_dirs", [])) + list(current_dirs):
        if not p:
            continue
        rp = os.path.realpath(p)
        if ex_real and rp == ex_real:
            continue
        if rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


def _review_mode(scope):
    return "R2_3WAY_FOCUSED_FULL_ONTO" if scope == "dual" else "R1_2WAY_FULL_ONTO"


def cmd_prepare_cr(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    require_uncommitted(st, "prepare-cr")
    require_no_active_adopted_ext(st, "prepare-cr")
    tree_pre = st.get("tree_pre_build", "")
    if not tree_pre:
        fail("TREE_PRE_BUILD is unset. Run 'scripts/triad pre-build --ledger <LEDGER_DIR>' first.")

    rnd = st["round"]
    pre_fix = st.get("pre_fix_tree", "")
    is_repair = bool(pre_fix or rnd > 1)
    pre_fix_consumed_tree = st.get("pre_fix_consumed_tree", "")
    target_tree = st.get("verified_tree") or tree_pre
    pre_fix_stale = bool(pre_fix_consumed_tree and pre_fix_consumed_tree != target_tree)
    scope = args.scope
    if not scope:
        scope = "dual" if is_repair else "full"
    if scope not in ("full", "dual"):
        fail(f"invalid --scope: {scope} (only 'full' or 'dual' is supported; focused-only is disabled)")
    if scope == "full" and is_repair:
        fail(
            f"repair round active (round={rnd}, PRE_FIX_TREE={'set' if pre_fix else 'unset'}); pass --scope dual "
            "(or reset via 'scripts/triad pre-build --round 1 --batch <tag>')."
        )
    if scope == "dual" and (not pre_fix or pre_fix_stale):
        fail("--scope dual requires a fresh PRE_FIX_TREE. Run 'scripts/triad snapshot-pre-fix --ledger <LEDGER_DIR>' before repair edits.")

    goal_arg = getattr(args, "goal", None)
    goal_explicit = goal_arg is not None
    raw_goal = goal_arg if goal_explicit else st.get("goal_ref", "")
    goal_errs = handoffs.validate_goal_ref(raw_goal, ledger_dir=ledger_dir, worktree_dir=st["worktree_dir"])
    if goal_errs:
        fail(f"invalid --goal: {'; '.join(goal_errs)}")
    goal_ref = raw_goal.strip()
    mode_arg = getattr(args, "repo_mode", None)
    mode_explicit = mode_arg is not None
    repo_mode = handoffs.normalize_repo_mode(mode_arg if mode_explicit else st.get("repo_mode", "brownfield"))

    cur_pol = active_e2e_policy(st, tree_pre)
    req_pol = resolve_e2e_policy(args, default=cur_pol)
    check_no_open_human_e2e_dispatches(ledger_dir, st, "prepare-cr")

    vfp = st.get("verified_fp_file", "")
    need_post_build = (
        not vfp
        or not os.path.isfile(vfp)
        or req_pol != cur_pol
        or (args.allow_no_verify and st.get("allow_no_verify_tree") != tree_pre)
    )
    allow_nav_warn = getattr(args, "allow_nav_warn", False)
    auto_post_built = False
    if need_post_build:
        _, st = execute_post_build(
            ledger_dir,
            st,
            max_lines=args.max_lines,
            allow_hygiene_warn=args.allow_hygiene_warn,
            allow_no_verify=args.allow_no_verify or (st.get("allow_no_verify_tree") == tree_pre),
            e2e_policy=req_pol,
            scan_workspace_nav=True,
            allow_nav_warn=allow_nav_warn,
        )
        vfp = st["verified_fp_file"]
        auto_post_built = True
    else:
        run_hygiene_gate(
            st["worktree_dir"],
            st["master_base_sha"],
            ledger_dir,
            max_lines=args.max_lines,
            allow_hygiene_warn=args.allow_hygiene_warn,
            scan_workspace_nav=True,
            allow_nav_warn=allow_nav_warn,
            nav_only=True,
        )

    tree_pre = st.get("tree_pre_build", "")
    gen_before = st.get("pre_build_gen", 0)
    vfp_before = vfp
    allow_no_verify = bool(tree_pre and st.get("allow_no_verify_tree") == tree_pre)
    e2e_policy = active_e2e_policy(st, tree_pre)
    cur_receipts = check_blocking_receipts(
        ledger_dir, tree_pre, allow_no_verify=allow_no_verify, e2e_policy=e2e_policy, stage="pre_cr", pre_build_gen=gen_before,
    )

    ext_rnd = st.get("ext_round", 1)
    b_pfx = cycle_prefix(st.get("batch", ""), ext_rnd)
    ro_out = reserve_fresh_path(ledger_dir, f"ro-fp{b_pfx}-r{rnd}", ".before")
    in_full = ""
    in_foc = ""
    in_onto = ""
    in_ext = ""
    ext_goal_hf = ""
    ev_foc = ""
    created = []
    ro_published = False
    try:
        if scope == "full":
            in_full = make_isolated_temp_dir(f"triad-r{rnd}-full-", st["worktree_dir"], ledger_dir)
            created.append(in_full)
            cmd = [require_bash(), LIFECYCLE_SH, "prepare-cr", st["worktree_dir"], vfp, ro_out, st["master_base_sha"], in_full]
        else:
            in_full = make_isolated_temp_dir(f"triad-r{rnd}-full-", st["worktree_dir"], ledger_dir)
            created.append(in_full)
            in_foc = make_isolated_temp_dir(f"triad-r{rnd}-foc-", st["worktree_dir"], ledger_dir)
            created.append(in_foc)
            cmd = [require_bash(), LIFECYCLE_SH, "prepare-cr", st["worktree_dir"], vfp, ro_out, st["master_base_sha"], in_full, pre_fix, in_foc]

        res = run_capture(cmd, env=clean_git_env())
        if res.returncode != 0:
            sys.exit(norm_rc(res.returncode))

        in_ext = make_isolated_temp_dir("triad-ext-goal-", st["worktree_dir"], ledger_dir)
        created.append(in_ext)
        in_onto = make_isolated_temp_dir(f"triad-r{rnd}-onto-", st["worktree_dir"], ledger_dir)
        created.append(in_onto)

        g_src = anti_anchor.goal_source(st["worktree_dir"], goal_ref, ledger_dir=ledger_dir)
        if g_src == "missing":
            sys.stderr.write("WARN: --goal is empty and no non-empty neutral goal truth doc (TARGET.md/GOAL.md) found; pass --goal or add a neutral TARGET.md/GOAL.md.\n")

        cur_dirs = [p for p in (in_full, in_foc, in_onto, in_ext) if p]
        e2e_cmds = extract_neutral_e2e_commands(cur_receipts, worktree_dir=st["worktree_dir"], ledger_dir=ledger_dir)
        if in_full:
            full_stage = "INITIAL_FULL" if scope == "full" else "STAGE_2_FULL"
            full_hf = os.path.join(in_full, "handoff.md")
            with open(full_hf, "w", encoding="utf-8") as fh:
                fh.write(handoffs.render_full_handoff(full_stage, st["worktree_dir"], goal_ref=goal_ref, repo_mode=repo_mode, e2e_commands=e2e_cmds))
            enforce_handoff_clean(full_hf, "full", ledger_dir, st["worktree_dir"], forbidden_paths=_other_review_dirs(st, cur_dirs, in_full))
        ext_goal_hf = os.path.join(in_ext, "external-goal.md")
        with open(ext_goal_hf, "w", encoding="utf-8") as fh:
            fh.write(handoffs.render_external_goal_handoff(st["worktree_dir"], goal_ref=goal_ref, repo_mode=repo_mode))
        enforce_handoff_clean(ext_goal_hf, "external_goal", ledger_dir, st["worktree_dir"], forbidden_paths=_other_review_dirs(st, cur_dirs, in_ext))
        if in_foc:
            cur_repros = repro_receipts(ledger_dir, exclude_tree=tree_pre)
            ev_foc = write_sanitized_evidence(in_foc, cur_receipts, ledger_dir, st, full_isolation=False, repros=cur_repros)
            delta_patch = os.path.join(in_foc, "fix-delta.patch")
            delta_files = handoffs.extract_patch_files(delta_patch)
            with open(os.path.join(in_foc, "handoff.md"), "w", encoding="utf-8") as fh:
                fh.write(handoffs.render_focused_handoff(st["worktree_dir"], delta_files, delta_patch, evidence_summary_path=ev_foc))
        onto_hf = os.path.join(in_onto, "handoff.md")
        with open(onto_hf, "w", encoding="utf-8") as fh:
            fh.write(handoffs.render_ontology_handoff(st["worktree_dir"], goal_ref=goal_ref, repo_mode=repo_mode))
        enforce_handoff_clean(onto_hf, "ontology", ledger_dir, st["worktree_dir"], forbidden_paths=_other_review_dirs(st, cur_dirs, in_onto))

        kv = parse_kv_lines(res.stdout)
        reviewed_tree = kv.get("REVIEWED_TREE", "")
        ro_fp = kv.get("RO_FP_BEFORE_FILE", ro_out)
        round_key = make_round_key(st.get("batch", ""), ext_rnd, rnd)

        with ledger_lock(ledger_dir):
            cur_st = read_state_unlocked(ledger_dir)
            require_uncommitted(cur_st, "prepare-cr")
            require_no_active_adopted_ext(cur_st, "prepare-cr")
            check_no_open_human_e2e_dispatches(ledger_dir, cur_st, "prepare-cr")
            if (
                cur_st.get("pre_build_gen", 0) != gen_before
                or cur_st.get("tree_pre_build") != tree_pre
                or cur_st.get("verified_fp_file") != vfp_before
                or (not goal_explicit and cur_st.get("goal_ref", "") != goal_ref)
                or (not mode_explicit and handoffs.normalize_repo_mode(cur_st.get("repo_mode", "brownfield")) != repo_mode)
            ):
                fail("pre-build state changed during prepare-cr; stale CR artifacts discarded. Re-run prepare-cr.")
            cur_st["last_prepared_round"] = rnd
            cur_st["local_closing_round"] = 0
            append_unique(cur_st.setdefault("prepared_rounds", []), round_key)
            cur_st["ro_fp_before_file"] = ro_fp
            cur_st["reviewed_tree"] = reviewed_tree
            cur_st["ro_verified_tree"] = ""
            cur_st["input_full_dir"] = in_full
            cur_st["input_focused_dir"] = in_foc
            cur_st["input_onto_dir"] = in_onto
            cur_st["input_ext_goal_dir"] = in_ext
            for k in ("human_e2e_skip_tree", "human_e2e_skip_ro_fp", "human_e2e_skip_reason"):
                cur_st[k] = ""
            if goal_explicit:
                cur_st["goal_ref"] = goal_ref
            if mode_explicit:
                cur_st["repo_mode"] = repo_mode
            if scope == "full":
                cur_st["pre_fix_tree"] = ""
                cur_st["pre_fix_consumed_tree"] = ""
            else:
                cur_st["pre_fix_consumed_tree"] = reviewed_tree
            for d in created:
                append_unique(cur_st.setdefault("temp_dirs", []), d)
            write_state_unlocked(ledger_dir, cur_st)
            ro_published = True
    finally:
        if not ro_published:
            for d in created:
                shutil.rmtree(d, ignore_errors=True)
            try:
                os.unlink(ro_out)
            except OSError:
                pass

    out = {
        "EXT_ROUND": st.get("ext_round", 1),
        "ROUND": rnd,
        "SCOPE": scope,
        "REVIEW_MODE": _review_mode(scope),
        "ONTOLOGY_ENABLED": True,
        "E2E_POLICY": e2e_policy,
        "QA_REQUIRED": bool(cur_st.get("qa_required", False)),
        "E2E_RECEIPTS": sum(1 for r in cur_receipts if receipt_kind(r) == "e2e"),
        "QA_RECEIPTS": sum(1 for r in cur_receipts if receipt_kind(r) == "qa"),
        "MASTER_BASE_SHA": st["master_base_sha"],
        "REVIEWED_TREE": reviewed_tree,
        "RO_FP_BEFORE_FILE": ro_fp,
        "GOAL_REF": cur_st.get("goal_ref", ""),
        "GOAL_SOURCE": g_src,
        "REPO_MODE": repo_mode,
        "AUTO_POST_BUILT": auto_post_built,
    }
    if in_full:
        out["INPUT_FULL_DIR"] = in_full
        out["HANDOFF_FULL"] = os.path.join(in_full, "handoff.md")
    if in_ext:
        out["INPUT_EXT_GOAL_DIR"] = in_ext
        out["HANDOFF_EXTERNAL_GOAL"] = ext_goal_hf
    if in_foc:
        out["INPUT_FOCUSED_DIR"] = in_foc
        out["HANDOFF_FOCUSED"] = os.path.join(in_foc, "handoff.md")
        if ev_foc:
            out["EVIDENCE_FOCUSED"] = ev_foc
    if in_onto:
        out["INPUT_ONTO_DIR"] = in_onto
        out["HANDOFF_ONTO"] = os.path.join(in_onto, "handoff.md")
    emit_kv_or_json(out, args.json)


def verify_unanchored_handoffs(ledger_dir, st):
    """Revalidate canonical unanchored review artifacts (full, external_goal, ontology) for existence & exactness."""
    wt = st["worktree_dir"]
    in_full, in_foc, in_onto, in_ext = (
        st.get("input_full_dir", ""), st.get("input_focused_dir", ""),
        st.get("input_onto_dir", ""), st.get("input_ext_goal_dir", ""),
    )
    if not in_full or not in_ext or not in_onto:
        fail("INPUT_FULL_DIR, INPUT_EXT_GOAL_DIR, or INPUT_ONTO_DIR is unset. Run 'scripts/triad prepare-cr --ledger <LEDGER_DIR>' first.")
    full_real = _check_unanchored_dir(in_full, "INPUT_FULL_DIR", wt, ledger_dir, "handoff.md")
    ext_real = _check_unanchored_dir(in_ext, "INPUT_EXT_GOAL_DIR", wt, ledger_dir, "external-goal.md")
    if paths_overlap(full_real, ext_real):
        fail(f"INPUT_FULL_DIR ({full_real}) and INPUT_EXT_GOAL_DIR ({ext_real}) must not overlap")
    cur_dirs = [p for p in (full_real, ext_real, in_foc, in_onto) if p]
    g_ref = st.get("goal_ref", "")
    r_mode = handoffs.normalize_repo_mode(st.get("repo_mode", "brownfield"))
    full_hf = os.path.join(full_real, "handoff.md")
    enforce_handoff_clean(full_hf, "full", ledger_dir, wt, forbidden_paths=_other_review_dirs(st, cur_dirs, full_real))
    exp_stage = "STAGE_2_FULL" if in_foc else "INITIAL_FULL"
    cur_tree, cur_gen = st.get("reviewed_tree") or st.get("tree_pre_build", ""), st.get("pre_build_gen", 0)
    cur_e2e = [
        r for r in load_receipts(ledger_dir)
        if cur_tree and isinstance(r, dict) and r.get("tree") == cur_tree
        and r.get("pre_build_gen", 0) == cur_gen and receipt_kind(r) == "e2e"
    ]
    e2e_cmds = extract_neutral_e2e_commands(cur_e2e, worktree_dir=wt, ledger_dir=ledger_dir)
    if _read_text_safe(full_hf) != handoffs.render_full_handoff(exp_stage, wt, goal_ref=g_ref, repo_mode=r_mode, e2e_commands=e2e_cmds):
        fail(f"full handoff differs from canonical rendering (do not hand-edit unanchored handoff; if E2E receipts changed after prepare-cr, re-run 'prepare-cr' -> blind CR -> 'verify-ro'): {full_hf}")
    ext_goal_hf = os.path.join(ext_real, "external-goal.md")
    enforce_handoff_clean(ext_goal_hf, "external_goal", ledger_dir, wt, forbidden_paths=_other_review_dirs(st, cur_dirs, ext_real))
    if _read_text_safe(ext_goal_hf) != handoffs.render_external_goal_handoff(wt, goal_ref=g_ref, repo_mode=r_mode):
        fail(f"external_goal handoff differs from canonical rendering (do not hand-edit unanchored handoff): {ext_goal_hf}")
    onto_real = _check_unanchored_dir(in_onto, "INPUT_ONTO_DIR", wt, ledger_dir, "handoff.md")
    if paths_overlap(onto_real, ext_real) or paths_overlap(onto_real, full_real) or (in_foc and paths_overlap(onto_real, in_foc)):
        fail(f"INPUT_ONTO_DIR ({onto_real}) must not overlap sibling review directories")
    onto_hf = os.path.join(onto_real, "handoff.md")
    enforce_handoff_clean(onto_hf, "ontology", ledger_dir, wt, forbidden_paths=_other_review_dirs(st, cur_dirs, onto_real))
    if _read_text_safe(onto_hf) != handoffs.render_ontology_handoff(wt, goal_ref=g_ref, repo_mode=r_mode):
        fail(f"ontology handoff differs from canonical rendering (do not hand-edit unanchored handoff): {onto_hf}")
    return full_real, ext_real, cur_dirs, full_hf, ext_goal_hf, onto_hf


def cmd_check_handoff(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)

    wt = st["worktree_dir"]
    if not st.get("ro_fp_before_file"):
        fail("RO_FP_BEFORE_FILE is missing. Run 'scripts/triad prepare-cr --ledger <LEDGER_DIR>' first.")
    enforce_frozen_ro(ledger_dir, st)

    full_real, ext_real, cur_dirs, full_hf, ext_goal_hf, onto_hf = verify_unanchored_handoffs(ledger_dir, st)
    verify_open_human_e2e_handoffs(ledger_dir, st)
    in_foc = st.get("input_focused_dir", "")
    foc_hf = ""
    if in_foc:
        foc_real = _check_input_dir_safe(in_foc, "INPUT_FOCUSED_DIR", wt, ledger_dir)
        if paths_overlap(full_real, foc_real) or paths_overlap(ext_real, foc_real):
            fail(f"INPUT_FOCUSED_DIR ({foc_real}) must not overlap unanchored review directories")
        delta_path = os.path.join(foc_real, "fix-delta.patch")
        if os.path.islink(delta_path) or not os.path.isfile(delta_path):
            fail(f"missing fix-delta.patch in INPUT_FOCUSED_DIR: {foc_real}")
        foc_hf = os.path.join(foc_real, "handoff.md")
        enforce_handoff_clean(foc_hf, "focused", ledger_dir, wt, forbidden_paths=_other_review_dirs(st, cur_dirs, foc_real))
        hdr_foc = _first_heading(foc_hf)
        if "STAGE_1_FOCUSED" not in hdr_foc or "INITIAL_FULL" in hdr_foc or "STAGE_2_FULL" in hdr_foc:
            fail(f"focused handoff heading must contain STAGE_1_FOCUSED without INITIAL_FULL/STAGE_2_FULL: {foc_hf}")

    out = {
        "HANDOFF_CHECK": "OK",
        "KIND": "cr",
        "REVIEW_MODE": _review_mode("dual" if foc_hf else "full"),
        "EXT_ROUND": st.get("ext_round", 1),
        "ROUND": st.get("round", 1),
        "HANDOFF_FULL": full_hf,
    }
    if ext_goal_hf:
        out["HANDOFF_EXTERNAL_GOAL"] = ext_goal_hf
    if foc_hf:
        out["HANDOFF_FOCUSED"] = foc_hf
    if onto_hf:
        out["HANDOFF_ONTO"] = onto_hf
    emit_kv_or_json(out, args.json)


def cmd_verify_ro(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    ro_fp = st.get("ro_fp_before_file", "")
    if not ro_fp:
        fail("RO_FP_BEFORE_FILE is unset. Run 'scripts/triad prepare-cr --ledger <LEDGER_DIR>' first.", code=3)
    if is_link_or_reparse(ro_fp) or not os.path.isfile(ro_fp) or os.path.getsize(ro_fp) == 0 or check_frozen_ro_live(st["worktree_dir"], ro_fp) != 0:
        enforce_frozen_ro(ledger_dir, st, mark_verified=False, capture=False)
    verify_unanchored_handoffs(ledger_dir, st)
    verify_open_human_e2e_handoffs(ledger_dir, st)
    enforce_frozen_ro(ledger_dir, st, mark_verified=True, capture=False)


def cmd_next_gpt_cycle(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    require_uncommitted(st, "next-gpt-cycle")
    cur_ext = st.get("ext_round", 1)
    next_ext = cur_ext + 1
    if next_ext > MAX_AUTO_ROUNDS and not args.allow_after_breaker:
        fail(
            f"External GPT cycle breaker reached (ext_round {next_ext} > {MAX_AUTO_ROUNDS}). "
            "Halt and confirm with user; pass --allow-after-breaker only after explicit approval."
        )

    reviewed_tree = st.get("reviewed_tree", "")
    if not reviewed_tree:
        fail("REVIEWED_TREE is unset. Complete Neon internal review (prepare-cr + verify-ro) before starting a GPT repair cycle.")
    if not st.get("input_onto_dir"):
        fail("Fresh ONTOLOGY_AUDIT is required before next-gpt-cycle (re-run prepare-cr).")
    has_adopted = bool(active_adopted_ext_reviewers(st, tree=reviewed_tree))
    if not (args.from_reviewed and has_adopted):
        if st.get("ro_verified_tree") != reviewed_tree:
            fail("RO integrity has not been verified for REVIEWED_TREE. Run 'scripts/triad verify-ro --ledger <LEDGER_DIR>' first.")
        verify_unanchored_handoffs(ledger_dir, st)
    if not has_adopted:
        fail(
            "next-gpt-cycle requires an ADOPTED external review on REVIEWED_TREE in the current ext_round; "
            "run 'scripts/triad record-ext-review --ledger <LEDGER_DIR> --tree <REVIEWED_TREE> --reviewer <name> --verdict CHANGES_REQUIRED --disposition ADOPTED --reason \"<reason>\"' first."
        )

    wt = st["worktree_dir"]
    if args.from_reviewed:
        chk = run_git(wt, ["rev-parse", "--verify", f"{reviewed_tree}^{{tree}}"], quiet_stderr=True)
        if chk.returncode != 0:
            fail(f"recorded REVIEWED_TREE ({reviewed_tree}) is missing from git object DB")
        gpt_base = reviewed_tree
    else:
        ro_fp = st.get("ro_fp_before_file", "")
        if not ro_fp or is_link_or_reparse(ro_fp) or not os.path.isfile(ro_fp) or os.path.getsize(ro_fp) == 0:
            enforce_frozen_ro(ledger_dir, st)
        if check_frozen_ro_live(wt, ro_fp) != 0:
            fail(
                "worktree/branch/index/submodules/local-nav drifted since REVIEWED_TREE; "
                "run 'verify-ro' first if external review just finished, or pass --from-reviewed if local repair edits already started."
            )
        gpt_base = reviewed_tree

    batch = st.get("batch", "")
    ctag = cycle_tag(batch, next_ext)

    with ledger_lock(ledger_dir):
        cur_st = read_state_unlocked(ledger_dir)
        require_uncommitted(cur_st, "next-gpt-cycle")
        if (
            cur_st.get("ext_round", 1) != cur_ext
            or cur_st.get("reviewed_tree") != reviewed_tree
            or (not args.from_reviewed and cur_st.get("ro_verified_tree") != reviewed_tree)
            or cur_st.get("input_onto_dir") != st.get("input_onto_dir")
            or not active_adopted_ext_reviewers(cur_st, tree=reviewed_tree)
        ):
            fail("review state changed during next-gpt-cycle; retry.")
        cur_st["ext_round"] = next_ext
        cur_st["round"] = 1
        cur_st["last_prepared_round"] = 0
        cur_st["local_closing_round"] = 0
        cur_st["local_closing_limit"] = MAX_LOCAL_AUTO_ROUNDS
        cur_st["pre_build_gen"] = cur_st.get("pre_build_gen", 0) + 1
        cur_st["gpt_base_tree"] = gpt_base
        append_unique(cur_st.setdefault("gpt_handoff_trees", []), gpt_base)
        cur_st["pre_fix_tree"] = gpt_base
        cur_st["pre_fix_consumed_tree"] = ""
        cur_st["last_reviewed_tree"] = gpt_base
        for k in BUILD_AND_REVIEW_EPHEMERAL_KEYS:
            cur_st[k] = ""
        write_state_unlocked(ledger_dir, cur_st)

    emit_kv_or_json(
        {
            "EXT_ROUND": next_ext,
            "ROUND": 1,
            "BATCH": batch,
            "CYCLE_TAG": ctag,
            "GPT_BASE_TREE": gpt_base,
            "PRE_FIX_TREE": gpt_base,
        },
        args.json,
    )
