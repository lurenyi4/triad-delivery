"""Empirical verification receipt storage, artifact path validation, and sanitized reviewer evidence writer."""

import datetime
import json
import os
import re
import tempfile

from . import handoffs
from .triad_compat import is_link_or_reparse, strip_trailing_sep
from .triad_state import fail, paths_overlap


def receipts_path(ledger_dir):
    return os.path.join(ledger_dir, "verify-receipts.json")


def repro_blocked(st, receipts):
    return bool(
        st.get("verify_started") or st.get("prepared_rounds") or st.get("last_prepared_round", 0) > 0
        or st.get("verified_tree") or st.get("commit_sha")
        or any(isinstance(r, dict) and r.get("mode") != "repro" for r in receipts)
    )


def make_receipt(name, mode, tree, rnd, status, exit_code, dur, cmd="", summary="", artifact="", tail="", kind=None, gen=None):
    rec = {
        "name": name, "mode": mode, "tree": tree, "round": rnd,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "status": status, "exit_code": exit_code, "duration_s": dur,
        "command": cmd, "summary": summary, "artifact": artifact, "output_tail": tail,
    }
    if kind is not None:
        rec["kind"] = kind
    if gen is not None:
        rec["pre_build_gen"] = gen
    return rec


def validate_verify_args(args, is_qa):
    name = args.name.strip()
    if not re.match(r"^[A-Za-z0-9_.-]+$", name):
        fail(f"invalid --name (use alphanumeric/._- only): {name}")
    cmd_tokens = list(args.cmd or [])
    if cmd_tokens and cmd_tokens[0] == "--":
        cmd_tokens = cmd_tokens[1:]
    req_tree = (getattr(args, "tree", "") or "").strip()
    if is_qa:
        if args.repro or args.e2e:
            fail("--qa cannot be combined with --repro or --e2e")
        if not args.record_only or args.cmd:
            fail("--qa requires --record-only (no command after '--'); invoke configured external QA skill/harness directly")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", req_tree):
            fail("--qa requires --tree <40/64-char REVIEWED_TREE> matching the tested frozen candidate")
    elif req_tree:
        fail("--tree is only valid with --qa")
    if args.repro:
        if args.record_only or args.status or args.e2e:
            fail("--repro cannot be combined with --record-only, --status, or --e2e")
        if not cmd_tokens:
            fail("provide a failing reproduction command after '--' when using --repro")
    elif args.e2e and args.record_only:
        fail("--e2e requires a real command after '--' (cannot combine --e2e with --record-only); use Step 4 'prepare-human-e2e'/'record-human-e2e' or '--qa' for interactive/external verification")
    elif args.record_only:
        if not args.status:
            fail("--record-only requires --status VERIFIED|INCONCLUSIVE|NOT_VERIFIED")
        if not (args.summary or "").strip():
            fail("--record-only requires non-empty --summary")
    else:
        if args.status == "VERIFIED":
            fail("--status VERIFIED is automatic on rc=0; do not pass --status VERIFIED in command mode.")
        if not cmd_tokens:
            fail("provide a verification command after '--' (or pass --record-only --status ... --summary ...)")
    return name, cmd_tokens, req_tree


def load_receipts(ledger_dir):
    rp = receipts_path(ledger_dir)
    if not os.path.lexists(rp):
        return []
    if os.path.islink(rp) or not os.path.isfile(rp):
        fail(f"invalid verify-receipts.json (symlink or non-file): {rp}")
    try:
        with open(rp, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"failed to parse {rp}: {exc}")
    if not isinstance(data, list):
        fail(f"corrupt verify-receipts.json (expected list): {rp}")
    return data


def save_receipts(ledger_dir, items):
    rp = receipts_path(ledger_dir)
    fd, tmp = tempfile.mkstemp(dir=ledger_dir, prefix=".receipts.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(items, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, rp)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def receipt_kind(r):
    if not isinstance(r, dict):
        return "check"
    if r.get("mode") == "repro":
        return "repro"
    k = r.get("kind")
    return k if k in ("e2e", "qa", "human_e2e") else "check"


def invalidate_receipts_for_tree(ledger_dir, tree_sha, pre_build_gen=None):
    if not tree_sha:
        return
    items = load_receipts(ledger_dir)
    kept = [
        r for r in items
        if not (
            isinstance(r, dict)
            and r.get("tree") == tree_sha
            and receipt_kind(r) not in ("repro", "qa", "human_e2e")
            and (pre_build_gen is None or r.get("pre_build_gen", 0) == pre_build_gen)
        )
    ]
    if len(kept) != len(items):
        save_receipts(ledger_dir, kept)


def repro_receipts(ledger_dir, exclude_tree=""):
    return [
        r for r in load_receipts(ledger_dir)
        if isinstance(r, dict)
        and receipt_kind(r) == "repro"
        and r.get("status") == "REPRO_CONFIRMED"
        and (not exclude_tree or r.get("tree") != exclude_tree)
    ]


def _failing_receipts(cur):
    bad = []
    latest_qa = {}
    for r in cur:
        if receipt_kind(r) == "qa":
            if r.get("status") == "NOT_VERIFIED":
                bad.append(r)
            latest_qa[r.get("name", "?")] = r
        elif r.get("status") != "VERIFIED" or (r.get("mode") == "command" and r.get("exit_code") != 0):
            bad.append(r)
    for r in latest_qa.values():
        if r.get("status") != "VERIFIED" and r not in bad:
            bad.append(r)
    return bad


def _root_obligations(h_items):
    parent = {}
    for r in h_items:
        jid = r.get("journey_id") or ""
        if jid and (r.get("retest_of") or jid not in parent):
            parent[jid] = r.get("retest_of") or ""
    roots = {}
    for jid in parent:
        cur, seen = jid, set()
        while parent.get(cur) and cur not in seen:
            seen.add(cur)
            cur = parent[cur]
        roots[jid] = cur
    return roots


def _superseded_by_verified(
    h_items, disp_idx, roots, start_idx, surface, obligation_id,
    require_diff_tree="", require_tree="", require_ro_fp="",
):
    surf = (surface or "").lower()
    for v_idx, v_rec in enumerate(h_items):
        if v_idx <= start_idx or v_rec.get("status") != "VERIFIED":
            continue
        v_jid = v_rec.get("journey_id") or ""
        if disp_idx.get(v_jid, v_idx) <= start_idx:
            continue
        if require_diff_tree and v_rec.get("tree", "") == require_diff_tree:
            continue
        if require_tree and v_rec.get("tree", "") != require_tree:
            continue
        if require_ro_fp and v_rec.get("ro_fp", "") != require_ro_fp:
            continue
        if surf and (v_rec.get("surface") or "").lower() != surf:
            continue
        if obligation_id and roots.get(v_jid, v_jid) != obligation_id:
            continue
        return True
    return False


def evaluate_human_e2e(all_items, tree_sha, ro_fp="", human_e2e_required=False):
    """Single source of truth for append-only Step 4 Human-E2E journey lifecycle across status, commit, and ledger."""
    h_items = [r for r in all_items if isinstance(r, dict) and receipt_kind(r) == "human_e2e"]
    dispatches = [r for r in h_items if r.get("status") == "DISPATCHED" and r.get("journey_id")]
    outcomes = [r for r in h_items if r.get("status") in ("VERIFIED", "NOT_VERIFIED", "INCONCLUSIVE")]
    closed_ids = {r.get("journey_id") for r in outcomes if r.get("journey_id")}
    has_prior_fail = bool(human_e2e_required) or any(r.get("status") == "NOT_VERIFIED" for r in outcomes)
    tree_outcomes = [r for r in outcomes if tree_sha and r.get("tree") == tree_sha]
    disp_idx = {r.get("journey_id"): idx for idx, r in enumerate(h_items) if r.get("status") == "DISPATCHED" and r.get("journey_id")}
    roots = _root_obligations(h_items)
    open_dispatches = [
        r for r in dispatches
        if tree_sha and ro_fp and r.get("tree") == tree_sha and r.get("ro_fp") == ro_fp and r.get("journey_id") not in closed_ids
    ]
    open_ids = {r.get("journey_id") for r in open_dispatches}
    unmet = []
    for idx, r in enumerate(h_items):
        st_val, surf, jid = r.get("status"), r.get("surface", ""), r.get("journey_id") or ""
        ob = roots.get(jid, jid)
        if st_val in ("NOT_VERIFIED", "INCONCLUSIVE") or (st_val == "DISPATCHED" and jid and jid not in closed_ids and jid not in open_ids):
            if not tree_sha or not ro_fp or not _superseded_by_verified(
                h_items, disp_idx, roots, idx, surf, ob,
                require_diff_tree=(r.get("tree", "") if st_val in ("NOT_VERIFIED", "DISPATCHED") else ""),
                require_tree=tree_sha, require_ro_fp=ro_fp,
            ):
                unmet.append(r)
    tainted = [r for r in tree_outcomes if r.get("status") == "NOT_VERIFIED"] + [
        r for r in unmet if r.get("status") == "DISPATCHED" and tree_sha and r.get("tree") == tree_sha
    ]
    tree_incs = [r for r in unmet if r.get("status") == "INCONCLUSIVE" and tree_sha and r.get("tree") == tree_sha]
    unresolved_inc = tree_incs[-1] if tree_incs else None
    matching = [r for r in tree_outcomes if ro_fp and r.get("ro_fp") == ro_fp]
    verified = (
        [r for r in matching if r.get("status") == "VERIFIED"]
        if (not tainted and not open_dispatches and not unmet and matching and matching[-1].get("status") == "VERIFIED")
        else []
    )
    return {
        "all": h_items, "dispatches": dispatches, "outcomes": outcomes, "closed_ids": closed_ids,
        "tree_human": tree_outcomes, "matching": matching, "tainted": tainted,
        "unresolved_inconclusive": unresolved_inc, "open_dispatches": open_dispatches,
        "unmet_obligations": unmet, "verified": verified, "has_prior_fail": has_prior_fail, "roots": roots,
    }


def classify_receipts_detail(
    ledger_dir, tree_sha, e2e_policy="local_e2e", stage="final", pre_build_gen=None,
    qa_required=False, ro_fp="", human_e2e_waived=False, human_e2e_required=False,
):
    all_items = load_receipts(ledger_dir)
    cur = [
        r for r in all_items
        if tree_sha
        and isinstance(r, dict)
        and r.get("tree") == tree_sha
        and receipt_kind(r) not in ("repro", "human_e2e")
        and (pre_build_gen is None or r.get("pre_build_gen", 0) == pre_build_gen)
    ]
    bad = _failing_receipts(cur)
    bad_ids = {id(r) for r in bad}
    def _add_bad(rec):
        if rec is not None and id(rec) not in bad_ids:
            bad.append(rec)
            bad_ids.add(id(rec))
    has_any_qa, latest_tree_qa = False, {}
    for r in all_items:
        if not isinstance(r, dict) or receipt_kind(r) != "qa":
            continue
        has_any_qa = True
        if tree_sha and r.get("tree") == tree_sha:
            latest_tree_qa[r.get("name", "?")] = r
            if r.get("status") == "NOT_VERIFIED":
                _add_bad(r)
    he = evaluate_human_e2e(all_items, tree_sha, ro_fp=ro_fp, human_e2e_required=human_e2e_required)
    for r in he["tainted"]:
        _add_bad(r)
    if stage == "final":
        for r in latest_tree_qa.values():
            if r.get("status") != "VERIFIED":
                _add_bad(r)
        _add_bad(he["unresolved_inconclusive"])
    has_e2e = any(receipt_kind(r) == "e2e" for r in cur)
    has_qa = any(receipt_kind(r) == "qa" and r.get("status") == "VERIFIED" for r in cur)
    has_human = bool(he["verified"])
    need_qa = (e2e_policy == "deferred_qa") or bool(qa_required) or has_any_qa
    waivable = (not he["has_prior_fail"]) and (not he["open_dispatches"]) and (not he["unmet_obligations"])
    need_human = (stage == "final") and not (bool(human_e2e_waived) and waivable)
    if bad:
        return cur, bad, "INCONCLUSIVE", "bad", he
    if stage == "final" and need_qa and not has_qa:
        return cur, bad, "PENDING", "qa", he
    if need_human and not has_human:
        return cur, bad, "PENDING", "human_e2e", he
    if not cur and not (stage == "final" and has_human):
        return cur, bad, "PENDING", "empty", he
    if e2e_policy in ("waived", "deferred_qa") or has_e2e or (stage == "final" and (has_qa or has_human)):
        return cur, bad, "VERIFIED", "", he
    return cur, bad, "PENDING", "e2e", he


def derive_verify_status(
    ledger_dir, tree_sha, e2e_policy="local_e2e", pre_build_gen=None,
    qa_required=False, ro_fp="", human_e2e_waived=False, human_e2e_required=False,
):
    _, _, status, _, _ = classify_receipts_detail(
        ledger_dir, tree_sha, e2e_policy=e2e_policy, stage="final", pre_build_gen=pre_build_gen,
        qa_required=qa_required, ro_fp=ro_fp, human_e2e_waived=human_e2e_waived,
        human_e2e_required=human_e2e_required,
    )
    return status


def check_blocking_receipts(ledger_dir, tree_sha, allow_no_verify=False, e2e_policy="local_e2e", stage="pre_cr", pre_build_gen=None):
    """Enforce Step 2 pre-CR verification receipts (Step 5 final commit gate uses evaluate_final_commit_gate)."""
    if stage != "pre_cr":
        fail(f"check_blocking_receipts only supports stage='pre_cr' (got {stage!r}); use evaluate_final_commit_gate for final checks")
    cur, bad, status, _, _ = classify_receipts_detail(
        ledger_dir, tree_sha, e2e_policy=e2e_policy, stage="pre_cr", pre_build_gen=pre_build_gen,
    )
    if bad:
        desc = ", ".join(f"{r.get('name', '?')}={r.get('status', '?')}(rc={r.get('exit_code', '?')})" for r in bad)
        fail(f"blocking verification receipt(s) not VERIFIED for current tree: {desc}. Fix and re-verify, or pause as Pending Verification.")
    short = tree_sha[:12] if tree_sha else "<unset>"
    if not cur and not allow_no_verify:
        fail(f"no VERIFIED receipt recorded for TREE_PRE_BUILD ({short}); run 'scripts/triad verify --e2e --ledger <LEDGER_DIR> --name <label> -- <cmd>' first (or pass --allow-no-verify only for justified exceptions).")
    if (cur or not allow_no_verify) and status != "VERIFIED":
        fail(f"no VERIFIED E2E receipt recorded for TREE_PRE_BUILD ({short}); run 'scripts/triad verify --e2e --ledger <LEDGER_DIR> --name <label> -- <cmd>' before code review (or pass --defer-e2e-to-qa for staging/deployed services / --allow-no-e2e for non-E2E exceptions).")
    return cur


def _fmt_obligations(items):
    return ", ".join(f"{r.get('journey_id') or r.get('name', '?')}({r.get('surface') or '?'}:{r.get('status', '?')})" for r in items)


def evaluate_final_commit_gate(
    ledger_dir, tree_sha, reviewed_tree="", allow_no_verify=False, e2e_policy="local_e2e",
    pre_build_gen=None, qa_required=False, ro_fp="", human_e2e_required=False, skip_human_e2e=None,
):
    """Single-source final commit/ledger gate unifying Step 2 receipts, External QA, and Step 4 Human-E2E."""
    skip_req = skip_human_e2e is not None
    cur, bad, status, gap, he = classify_receipts_detail(
        ledger_dir, tree_sha, e2e_policy=e2e_policy, stage="final", pre_build_gen=pre_build_gen,
        qa_required=qa_required, ro_fp=ro_fp, human_e2e_waived=skip_req, human_e2e_required=human_e2e_required,
    )
    short = (reviewed_tree or tree_sha)[:12] if (reviewed_tree or tree_sha) else "<unset>"
    out = {"ok": False, "block_code": "", "block_message": "", "ledger_status": status, "he": he, "he2e_info": None}

    def _blk(code, msg):
        out["block_code"], out["block_message"] = code, msg
        return out

    non_human_bad = [r for r in bad if receipt_kind(r) != "human_e2e"]
    if non_human_bad:
        desc = ", ".join(f"{r.get('name', '?')}={r.get('status', '?')}(rc={r.get('exit_code', '?')})" for r in non_human_bad)
        return _blk("blocking_receipt", f"blocking verification receipt(s) not VERIFIED for current tree: {desc}. Fix and re-verify, or pause as Pending Verification.")
    if he["tainted"]:
        ids = ", ".join(r.get("journey_id") or r.get("name", "?") for r in he["tainted"])
        fid = he["tainted"][0].get("journey_id") or "<JOURNEY_ID>"
        return _blk("human_e2e_tainted", f"Human-E2E NOT_VERIFIED/unclosed dispatch ({ids}) permanently taints REVIEWED_TREE ({short}); fix the broken chain (producing a new tree) -> Step 2+3 -> 'prepare-human-e2e --retest {fid}' + 'record-human-e2e' before committing.")
    if he["unresolved_inconclusive"] is not None:
        inc_id = he["unresolved_inconclusive"].get("journey_id") or "<JOURNEY_ID>"
        return _blk("human_e2e_inconclusive", f"latest Human-E2E journey ({inc_id}) is INCONCLUSIVE on REVIEWED_TREE ({short}); run 'prepare-human-e2e --retest {inc_id}' + blank-context subagent + 'record-human-e2e' before committing.")
    if gap == "qa":
        if not cur and not allow_no_verify and e2e_policy != "deferred_qa":
            return _blk("no_receipt", f"no VERIFIED receipt recorded for TREE_PRE_BUILD ({short}); run 'scripts/triad verify --e2e --ledger <LEDGER_DIR> --name <label> -- <cmd>' first (or pass --allow-no-verify only for justified exceptions).")
        reason = "deferred external QA acceptance" if e2e_policy == "deferred_qa" else "required external QA retest/acceptance"
        return _blk("qa_incomplete", f"{reason} incomplete for TREE_PRE_BUILD ({short}); run Step 4 external QA on frozen REVIEWED_TREE and record 'scripts/triad verify --qa --record-only --ledger <LEDGER_DIR> --name <label> --tree <REVIEWED_TREE> --status VERIFIED --summary ...' before committing.")
    if he["open_dispatches"]:
        ids = ", ".join(d.get("journey_id", "?") for d in he["open_dispatches"])
        return _blk("human_e2e_open", f"active Human-E2E dispatch ({ids}) is still open on REVIEWED_TREE ({short}); record its result with 'scripts/triad record-human-e2e' (waiving an in-flight dispatch via --skip-human-e2e is forbidden).")
    if he["unmet_obligations"]:
        desc = _fmt_obligations(he["unmet_obligations"])
        first_id = he["unmet_obligations"][0].get("journey_id") or "<JOURNEY_ID>"
        return _blk(
            "human_e2e_retest_required",
            f"unmet Human-E2E obligation(s) ({desc}): --skip-human-e2e is forbidden; run 'scripts/triad prepare-human-e2e --ledger <LEDGER_DIR> --retest {first_id}' -> blank-context subagent -> 'record-human-e2e' VERIFIED on REVIEWED_TREE ({short}).",
        )
    if he["verified"]:
        he2e_info = {"cleared": [r.get("journey_id") or r.get("name", "human-e2e") for r in he["verified"]], "skipped": False, "skip_reason": "", "retest_required": he["has_prior_fail"]}
    elif skip_req:
        if he["has_prior_fail"]:
            fid = next((r.get("journey_id") for r in he["outcomes"] if r.get("status") == "NOT_VERIFIED" and r.get("journey_id")), "<JOURNEY_ID>")
            return _blk("human_e2e_skip_forbidden", f"prior NOT_VERIFIED Human-E2E locked task-level retest obligation; --skip-human-e2e is forbidden. Run 'prepare-human-e2e --retest {fid}' + blank-context subagent + 'record-human-e2e' on the fixed REVIEWED_TREE.")
        reason = skip_human_e2e.strip()
        if not reason or any(ch in reason for ch in ("\r", "\n")):
            return _blk("human_e2e_skip_invalid", "--skip-human-e2e requires a non-empty single-line reason (no CR/LF) explaining why no interactive human journey applies")
        he2e_info = {"cleared": [], "skipped": True, "skip_reason": reason, "retest_required": False}
    else:
        return _blk("human_e2e_missing", "Blank-context Human-E2E acceptance has not been recorded for REVIEWED_TREE. Run Step 4 'scripts/triad prepare-human-e2e --ledger <LEDGER_DIR> --outcome \"...\" --entry \"...\"' -> fresh blank subagent -> 'verify-ro' -> 'record-human-e2e --tree <REVIEWED_TREE>', or pass '--skip-human-e2e \"<reason>\"' ONLY for non-interactive changes with user approval.")
    if gap == "empty" and not allow_no_verify:
        return _blk("no_receipt", f"no VERIFIED receipt recorded for TREE_PRE_BUILD ({short}); run 'scripts/triad verify --e2e --ledger <LEDGER_DIR> --name <label> -- <cmd>' first (or pass --allow-no-verify only for justified exceptions).")
    if gap == "e2e" and (cur or not allow_no_verify):
        return _blk("no_e2e", f"no VERIFIED E2E receipt recorded for TREE_PRE_BUILD ({short}); run 'scripts/triad verify --e2e --ledger <LEDGER_DIR> --name <label> -- <cmd>' before code review (or pass --defer-e2e-to-qa for staging/deployed services / --allow-no-e2e for non-E2E exceptions).")
    out["ok"], out["he2e_info"] = True, he2e_info
    return out


def _artifact_forbidden_roots(ledger_dir, st):
    roots = [
        ledger_dir,
        st.get("worktree_dir", ""),
        "/tmp",
        tempfile.gettempdir(),
    ]
    parent = os.path.dirname(os.path.realpath(ledger_dir))
    if os.path.basename(parent).startswith(".agent-ledgers"):
        roots.append(parent)
    for bucket in ("temp_dirs", "out_dirs", "codex_homes"):
        roots.extend(st.get(bucket, []))
    return [r for r in roots if r]


def validate_persistent_artifact(raw_artifact, ledger_dir, st):
    """Validate and canonicalize a persistent proof artifact path outside worktree, ledger, and temp dirs."""
    if any(ch in raw_artifact for ch in ("\r", "\n", "`")):
        fail(f"--artifact must not contain newlines or backticks: {raw_artifact!r}")
    if not os.path.isabs(raw_artifact):
        fail(f"--artifact must be an absolute persistent path outside temp/ledger/worktree: {raw_artifact}")
    norm_raw = strip_trailing_sep(raw_artifact)
    if is_link_or_reparse(norm_raw):
        fail(f"--artifact must not be a symlink: {raw_artifact}")
    real_art = os.path.realpath(norm_raw)
    if handoffs.LEDGER_DIR_TOKEN_RE.search(raw_artifact) or handoffs.LEDGER_DIR_TOKEN_RE.search(real_art):
        fail(f"--artifact must not reference .agent-ledgers directories: {raw_artifact}")
    for root in _artifact_forbidden_roots(ledger_dir, st):
        if paths_overlap(real_art, root) or paths_overlap(norm_raw, root):
            fail(f"--artifact must live outside worktree, ledger, and temp directories ({root}): {raw_artifact}")
    return real_art


def _append_receipt_section(lines, r, ledger_dir, st, full_isolation):
    name = handoffs.sanitize_evidence_text(str(r.get("name", "check")), ledger_dir=ledger_dir, full_isolation=full_isolation)
    status = r.get("status", "UNKNOWN")
    mode = r.get("mode", "command")
    rc = r.get("exit_code")
    dur = r.get("duration_s")
    rk = receipt_kind(r)
    kind_tag = " [E2E]" if rk == "e2e" else (" [QA]" if rk == "qa" else "")
    if mode in ("command", "repro"):
        hdr = f"### `{name}`{kind_tag} - `{status}` ({mode}, rc={rc}, {dur}s)"
    else:
        hdr = f"### `{name}`{kind_tag} - `{status}` (record-only)"
    lines.append(hdr)
    if r.get("command"):
        cmd_clean = handoffs.sanitize_evidence_text(str(r["command"]), ledger_dir=ledger_dir, full_isolation=full_isolation)
        lines.append(f"- **Command**: `{cmd_clean}`")
    if r.get("summary"):
        sum_clean = handoffs.sanitize_evidence_text(str(r["summary"]), ledger_dir=ledger_dir, full_isolation=full_isolation)
        lines.append(f"- **Summary**: {sum_clean}")
    art = r.get("artifact") or ""
    if art and not any(ch in art for ch in ("\r", "\n", "`")) and os.path.isabs(art) and not is_link_or_reparse(art):
        real_art = os.path.realpath(art)
        forbidden = _artifact_forbidden_roots(ledger_dir, st)
        if (
            not handoffs.LEDGER_DIR_TOKEN_RE.search(art)
            and not handoffs.LEDGER_DIR_TOKEN_RE.search(real_art)
            and not any(paths_overlap(real_art, root) or paths_overlap(art, root) for root in forbidden)
        ):
            art_clean = handoffs.sanitize_evidence_text(real_art, ledger_dir=ledger_dir, full_isolation=full_isolation)
            lines.append(f"- **Persistent Artifact**: `{art_clean}`")
    tail = r.get("output_tail") or ""
    if tail:
        tail_clean = handoffs.sanitize_evidence_text(tail, ledger_dir=ledger_dir, full_isolation=full_isolation)
        lines.append("```text")
        lines.append(tail_clean.rstrip())
        lines.append("```")
    lines.append("")


def write_sanitized_evidence(target_dir, receipts, ledger_dir, st, full_isolation=False, repros=None):
    """Write ledger-scrubbed verify-summary.md inside target_dir/evidence/ for blind reviewers."""
    repros = repros or []
    if not receipts and not repros:
        return ""
    ev_dir = os.path.join(target_dir, "evidence")
    os.makedirs(ev_dir, exist_ok=True)
    out_path = os.path.join(ev_dir, "verify-summary.md")
    lines = ["# Recorded Verification Receipts (Sanitized)", ""]
    if repros:
        lines.append("## Before (Repro Confirmed)")
        lines.append("")
        for r in repros:
            _append_receipt_section(lines, r, ledger_dir, st, full_isolation)
    if receipts:
        lines.append("## After (Target Build Receipts)")
        lines.append("")
        for r in receipts:
            _append_receipt_section(lines, r, ledger_dir, st, full_isolation)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return out_path
