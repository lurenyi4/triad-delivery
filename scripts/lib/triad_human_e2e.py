"""Step 4 blank-context Human-E2E dispatch, append-only lifecycle recording, and status projection."""

import os
import secrets
import shutil

from .human_e2e_contract import (
    JOURNEY_ID_RE, NAME_RE, REPORT_SCHEMA, TREE_SHA_RE, VALID_SURFACES, VALID_VERDICTS,
    contains_path_alias, peek_report_journey_id, render_human_e2e_handoff, repo_forbidden_roots,
    scan_human_e2e_handoff, sha256_bytes, sibling_review_dirs, validate_human_e2e_input,
    validate_human_e2e_report, verify_open_human_e2e_handoffs,
)
from .triad_receipts import (
    evaluate_human_e2e, load_receipts, make_receipt, save_receipts, validate_persistent_artifact,
)
from .triad_review import verify_unanchored_handoffs
from .triad_state import (
    append_unique, emit_kv_or_json, enforce_frozen_ro, fail, ledger_lock,
    load_state, make_isolated_temp_dir, read_state_unlocked, require_no_active_adopted_ext,
    resolve_ledger, write_state_unlocked,
)

__all__ = [
    "JOURNEY_ID_RE", "NAME_RE", "REPORT_SCHEMA", "TREE_SHA_RE", "VALID_SURFACES", "VALID_VERDICTS",
    "cmd_prepare_human_e2e", "cmd_record_human_e2e", "contains_path_alias",
    "human_e2e_status_info", "human_e2e_status_summary",
    "render_human_e2e_handoff", "scan_human_e2e_handoff", "validate_human_e2e_input",
    "validate_human_e2e_report", "verify_open_human_e2e_handoffs",
]


def _require_frozen_post_cr(ledger_dir, st, action):
    reviewed_tree, ro_fp, tree_pre = st.get("reviewed_tree", ""), st.get("ro_fp_before_file", ""), st.get("tree_pre_build", "")
    if not reviewed_tree or not ro_fp or reviewed_tree != tree_pre:
        fail(f"{action} requires a frozen post-CR REVIEWED_TREE (run prepare-cr and verify-ro first).")
    if not st.get("input_onto_dir"):
        fail(f"Fresh ONTOLOGY_AUDIT is required before {action} (re-run prepare-cr).")
    if st.get("ro_verified_tree") != reviewed_tree:
        fail("RO integrity has not been verified for REVIEWED_TREE. Run 'scripts/triad verify-ro --ledger <LEDGER_DIR>' first.")
    return reviewed_tree, ro_fp, st.get("pre_build_gen", 0)


def cmd_prepare_human_e2e(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    if st.get("commit_sha"):
        fail("REVIEWED_TREE was already committed; refusing prepare-human-e2e on a committed ledger.")
    require_no_active_adopted_ext(st, "prepare-human-e2e")
    reviewed_tree, ro_fp, gen_before = _require_frozen_post_cr(ledger_dir, st, "prepare-human-e2e")
    enforce_frozen_ro(ledger_dir, st)
    verify_unanchored_handoffs(ledger_dir, st)
    verify_open_human_e2e_handoffs(ledger_dir, st)

    wt, repo_dir, wt_git = st["worktree_dir"], st.get("repo_dir", ""), st.get("worktree_gitdir", "")
    surface = (args.surface or "multi-surface").strip().lower()
    if surface not in VALID_SURFACES:
        fail(f"invalid --surface (expected {', '.join(VALID_SURFACES)}): {args.surface!r}")
    for val, lbl, req in ((args.outcome or "", "--outcome", True), (args.entry or "", "--entry", True), (args.env or "", "--env", False)):
        errs = validate_human_e2e_input(val, lbl, required=req, ledger_dir=ledger_dir, worktree_dir=wt, repo_dir=repo_dir, extra_roots=(wt_git,))
        if errs:
            fail(f"invalid {lbl}: {'; '.join(errs)}")
    outcome, entry, env_b = args.outcome.strip(), args.entry.strip(), (args.env or "").strip()

    journey_id = "he2e-" + secrets.token_hex(6)
    in_dir = make_isolated_temp_dir("triad-human-e2e-", wt, ledger_dir)
    published = False
    try:
        hf_path, rep_path = os.path.join(in_dir, "human-e2e.md"), os.path.join(in_dir, "report.md")
        hf_text = render_human_e2e_handoff(journey_id, outcome, entry, rep_path, env_boundary=env_b, surface=surface)
        with open(hf_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(hf_text)
        errs = scan_human_e2e_handoff(
            hf_path, ledger_dir=ledger_dir, worktree_dir=wt, repo_dir=repo_dir,
            extra_roots=(wt_git,), forbidden_paths=sibling_review_dirs(st, exclude=in_dir),
        )
        if errs:
            fail(f"human-e2e handoff validation failed ({hf_path}): {'; '.join(errs)}")
        hf_sha = sha256_bytes(hf_text.encode("utf-8"))
        with ledger_lock(ledger_dir):
            cur_st = read_state_unlocked(ledger_dir)
            if cur_st.get("commit_sha"):
                fail("REVIEWED_TREE was already committed; refusing prepare-human-e2e on a committed ledger.")
            require_no_active_adopted_ext(cur_st, "prepare-human-e2e")
            if (
                cur_st.get("reviewed_tree") != reviewed_tree or cur_st.get("ro_verified_tree") != reviewed_tree
                or cur_st.get("ro_fp_before_file") != ro_fp or cur_st.get("pre_build_gen", 0) != gen_before
            ):
                fail("RO or REVIEWED_TREE state changed during prepare-human-e2e; retry.")
            items = load_receipts(ledger_dir)
            disp_rec = make_receipt(
                f"dispatch-{journey_id}", "record-only", reviewed_tree, cur_st["round"], "DISPATCHED",
                0, 0.0, summary=f"{journey_id} ({surface}): {outcome[:140]}", kind="human_e2e", gen=gen_before,
            )
            disp_rec.update({
                "ro_fp": ro_fp, "journey_id": journey_id, "surface": surface, "outcome": outcome,
                "entry": entry, "env": env_b, "handoff_path": hf_path, "handoff_sha256": hf_sha, "report_path": rep_path,
            })
            items.append(disp_rec)
            cur_st["verify_started"] = True
            append_unique(cur_st.setdefault("temp_dirs", []), in_dir)
            write_state_unlocked(ledger_dir, cur_st)
            save_receipts(ledger_dir, items)
            published = True
    finally:
        if not published:
            shutil.rmtree(in_dir, ignore_errors=True)
    emit_kv_or_json({
        "JOURNEY_ID": journey_id, "REVIEWED_TREE": reviewed_tree, "SURFACE": surface,
        "INPUT_HUMAN_E2E_DIR": in_dir, "HANDOFF_HUMAN_E2E": hf_path,
        "REPORT_PATH": rep_path, "HANDOFF_SHA256": hf_sha, "RO_INTEGRITY": "OK",
    }, args.json)


def _select_open_dispatch(open_dispatches, raw_report_arg, forbidden_roots):
    if not open_dispatches:
        fail("no active prepare-human-e2e dispatch for current frozen REVIEWED_TREE; run 'scripts/triad prepare-human-e2e --ledger <LEDGER_DIR> ...' first.")
    if len(open_dispatches) == 1:
        disp = open_dispatches[0]
        return disp, (raw_report_arg or disp.get("report_path", ""))
    ids = ", ".join(d.get("journey_id", "?") for d in open_dispatches)
    if not raw_report_arg:
        fail(f"multiple active Human-E2E dispatches ({ids}); pass --report <path> to record a specific journey.")
    peeked = peek_report_journey_id(raw_report_arg, forbidden_roots)
    for disp in open_dispatches:
        if disp.get("journey_id") == peeked:
            return disp, raw_report_arg
    fail(f"--report JOURNEY_ID ({peeked!r}) does not match any active Human-E2E dispatch ({ids})")


def cmd_record_human_e2e(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    if st.get("commit_sha"):
        fail("REVIEWED_TREE was already committed; refusing late record-human-e2e write.")
    name = (args.name or "human-e2e").strip()
    if not NAME_RE.fullmatch(name):
        fail(f"invalid --name (use alphanumeric/._- only): {name}")
    req_tree = (args.tree or "").strip()
    if not TREE_SHA_RE.fullmatch(req_tree):
        fail("--tree requires exact 40/64-char REVIEWED_TREE SHA tested by Human-E2E")
    reviewed_tree, ro_fp, gen_before = _require_frozen_post_cr(ledger_dir, st, "record-human-e2e")
    if req_tree != reviewed_tree:
        fail(f"--tree ({req_tree[:12]}) does not match current frozen REVIEWED_TREE ({reviewed_tree[:12]}); refusing stale/mismatched Human-E2E receipt.")
    enforce_frozen_ro(ledger_dir, st)
    verify_unanchored_handoffs(ledger_dir, st)

    pre_items = load_receipts(ledger_dir)
    verify_open_human_e2e_handoffs(ledger_dir, st, items=pre_items)
    he_pre = evaluate_human_e2e(pre_items, reviewed_tree, ro_fp=ro_fp, human_e2e_required=bool(st.get("human_e2e_required", False)))
    forb_roots = repo_forbidden_roots(st) + [ledger_dir]
    target, raw_report = _select_open_dispatch(he_pre["open_dispatches"], (args.report or "").strip(), forb_roots)
    journey_id = target["journey_id"]
    parsed = validate_human_e2e_report(raw_report, forb_roots, journey_id, expected_surface=target.get("surface", ""), ledger_dir=ledger_dir)
    if args.status and args.status != parsed["verdict"]:
        fail(f"--status {args.status} contradicts report VERDICT: {parsed['verdict']} ({parsed['real_path']})")
    artifact = validate_persistent_artifact(args.artifact, ledger_dir, st) if args.artifact else ""
    detail_snip = parsed["readback"] if parsed["readback"].upper() not in ("N/A", "NA") else (parsed["last_step"] or parsed["evidence"])
    summary = (args.summary or "").strip() or f"{journey_id} ({parsed['surface']}, {parsed['steps_count']} steps): {detail_snip[:160]}"
    status = parsed["verdict"]

    with ledger_lock(ledger_dir):
        cur_st = read_state_unlocked(ledger_dir)
        if cur_st.get("commit_sha"):
            fail("REVIEWED_TREE was already committed; refusing late record-human-e2e write.")
        if (
            cur_st.get("reviewed_tree") != req_tree or cur_st.get("ro_verified_tree") != req_tree
            or cur_st.get("ro_fp_before_file") != ro_fp or cur_st.get("pre_build_gen", 0) != gen_before
        ):
            fail("RO or REVIEWED_TREE state changed during record-human-e2e; retry.")
        items = load_receipts(ledger_dir)
        verify_open_human_e2e_handoffs(ledger_dir, cur_st, items=items)
        he_cur = evaluate_human_e2e(items, reviewed_tree, ro_fp=ro_fp, human_e2e_required=bool(cur_st.get("human_e2e_required", False)))
        if journey_id in he_cur["closed_ids"]:
            fail(f"JOURNEY_ID {journey_id} was already consumed; run 'scripts/triad prepare-human-e2e' for a fresh journey.")
        cur_disp = next((d for d in he_cur["open_dispatches"] if d.get("journey_id") == journey_id), None)
        if cur_disp is None:
            fail(f"JOURNEY_ID {journey_id} is no longer an active Human-E2E dispatch on current REVIEWED_TREE.")
        rec = make_receipt(name, "record-only", reviewed_tree, cur_st["round"], status, 0 if status == "VERIFIED" else 1, 0.0, summary=summary, artifact=artifact, kind="human_e2e", gen=gen_before)
        rec.update({
            "ro_fp": ro_fp, "journey_id": journey_id, "surface": parsed["surface"],
            "entrypoint": parsed["entrypoint"], "build_or_env": parsed["build_or_env"],
            "outcome": cur_disp.get("outcome", ""), "handoff_sha256": cur_disp.get("handoff_sha256", ""),
            "report_path": parsed["real_path"], "report_sha256": parsed["report_sha256"], "steps_count": parsed["steps_count"],
        })
        items.append(rec)
        cur_st["verify_started"] = True
        if status == "NOT_VERIFIED":
            cur_st["human_e2e_required"] = True
        save_receipts(ledger_dir, items)
        write_state_unlocked(ledger_dir, cur_st)

    emit_kv_or_json({
        "VERIFY_NAME": name, "VERIFY_KIND": "human_e2e", "VERIFY_STATUS": status, "JOURNEY_ID": journey_id,
        "REVIEWED_TREE": reviewed_tree, "SURFACE": parsed["surface"], "STEPS_COUNT": parsed["steps_count"],
        "REPORT_SHA256": parsed["report_sha256"], "HUMAN_E2E_REQUIRED": bool(cur_st.get("human_e2e_required", False)), "RO_INTEGRITY": "OK",
    }, args.json)


def human_e2e_status_info(ledger_dir, st, reviewed_tree, ro_fp=""):
    he = evaluate_human_e2e(load_receipts(ledger_dir), reviewed_tree, ro_fp=ro_fp, human_e2e_required=bool(st.get("human_e2e_required", False)))
    active_hf = (he["open_dispatches"][-1].get("handoff_path", "") if he["open_dispatches"] else "")
    req = bool(he["has_prior_fail"] or he["open_dispatches"] or he["unmet_obligations"])
    if he["tainted"]:
        return "NOT_VERIFIED", active_hf, True
    if he["open_dispatches"]:
        return "DISPATCHED:" + ",".join(d.get("journey_id", "?") for d in he["open_dispatches"]), active_hf, req
    if he["unresolved_inconclusive"] is not None:
        return "INCONCLUSIVE", active_hf, req
    if he["unmet_obligations"]:
        return "RETEST_REQUIRED:" + ",".join(sorted({r.get("surface") or "?" for r in he["unmet_obligations"]})), active_hf, req
    if he["verified"]:
        return "VERIFIED", active_hf, req
    if reviewed_tree and ro_fp and st.get("human_e2e_skip_tree") == reviewed_tree and st.get("human_e2e_skip_ro_fp") == ro_fp and st.get("human_e2e_skip_reason"):
        return "WAIVED", active_hf, req
    return "PENDING", active_hf, req


def human_e2e_status_summary(ledger_dir, st, reviewed_tree, ro_fp=""):
    return human_e2e_status_info(ledger_dir, st, reviewed_tree, ro_fp=ro_fp)[0]
