"""Step 4 L2 append-only external review ledger and commit gate."""

import datetime
import os
import re

from .nav_patterns import strip_md_inline
from .triad_compat import is_link_or_reparse, strip_trailing_sep
from .triad_review import verify_unanchored_handoffs
from .triad_state import (
    active_adopted_ext_reviewers,
    adopted_ext_reviewers,
    emit_kv_or_json,
    enforce_frozen_ro,
    fail,
    ledger_lock,
    load_state,
    path_inside,
    read_state_unlocked,
    resolve_ledger,
    write_state_unlocked,
)

VALID_VERDICTS = ("APPROVED", "CHANGES_REQUIRED")
VALID_DISPOSITIONS = ("ADOPTED", "VETOED")
REVIEWER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
TREE_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_FENCE_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")
REPORT_VERDICT_RE = re.compile(r"^(?:(?:[#>*+-]+|\d+[.)])\s+)*(?:(?i:Final\s+line:\s*))?VERDICT:\s*(APPROVED|CHANGES_REQUIRED)\s*$")


def _ext_history(st):
    raw = st.get("ext_reviews")
    if not isinstance(raw, list):
        return []
    return [e for e in raw if isinstance(e, dict)]


def prior_adopted_reviewers(st):
    """Return sorted reviewers who ever recorded ADOPTED in this task (all must clear final tree)."""
    return sorted({
        e.get("reviewer", "")
        for e in _ext_history(st)
        if e.get("verdict") == "CHANGES_REQUIRED" and e.get("disposition") == "ADOPTED" and e.get("reviewer")
    })


def has_adopted_history(st):
    """Return True if task adopted an external finding or entered an external repair cycle."""
    if st.get("ext_round", 1) > 1 or bool(st.get("gpt_handoff_trees")):
        return True
    return bool(prior_adopted_reviewers(st))


def active_ext_reviews(st, reviewed_tree, ro_fp=""):
    """Return {reviewer: entry} effective for (reviewed_tree, ro_fp); ADOPTED stays sticky per tree."""
    if not reviewed_tree:
        return {}
    out = {}
    for e in _ext_history(st):
        if e.get("tree") != reviewed_tree:
            continue
        name = e.get("reviewer")
        if not name:
            continue
        if e.get("verdict") == "CHANGES_REQUIRED" and e.get("disposition") == "ADOPTED":
            continue
        if ro_fp and e.get("ro_fp") == ro_fp:
            out[name] = e
    for e in _ext_history(st):
        if e.get("tree") == reviewed_tree and e.get("verdict") == "CHANGES_REQUIRED" and e.get("disposition") == "ADOPTED":
            name = e.get("reviewer")
            if name:
                out[name] = e
    return out


def format_ext_reviews_summary(st, reviewed_tree, ro_fp=""):
    ext_map = active_ext_reviews(st, reviewed_tree, ro_fp=ro_fp)
    if not ext_map:
        return "none"
    parts = []
    for name in sorted(ext_map):
        entry = ext_map[name]
        verdict = entry.get("verdict", "")
        disp = entry.get("disposition", "")
        parts.append(f"{name}:{verdict}" if verdict == "APPROVED" else f"{name}:{verdict}/{disp}")
    return ",".join(parts)


def _validate_report_path(raw_report, worktree_dir, expected_verdict=""):
    rep = (raw_report or "").strip()
    if not rep:
        return ""
    if any(ch in rep for ch in ("\r", "\n", "`", "\x00")):
        fail(f"invalid --report path: {rep!r}")
    norm = strip_trailing_sep(rep)
    if is_link_or_reparse(norm) or not os.path.isfile(norm) or os.path.getsize(norm) == 0:
        fail(f"--report must be an existing non-empty regular file (not symlink/junction): {rep}")
    real_rep = os.path.realpath(norm)
    if worktree_dir and path_inside(real_rep, worktree_dir):
        fail(f"--report must live outside worktree_dir: {rep}")
    if expected_verdict:
        try:
            with open(real_rep, "r", encoding="utf-8-sig", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError as exc:
            fail(f"failed to read --report {rep}: {exc}")
        last_v = ""
        fence_ch, fence_len = "", 0
        for ln in lines:
            fm = _FENCE_RE.match(ln)
            if fm:
                tok = fm.group(1)
                if not fence_ch:
                    if tok[0] == "~" or "`" not in ln[fm.end():]:
                        fence_ch, fence_len = tok[0], len(tok)
                        continue
                elif tok[0] == fence_ch and len(tok) >= fence_len and not ln[fm.end():].strip():
                    fence_ch, fence_len = "", 0
                    continue
                else:
                    continue
            if fence_ch:
                continue
            clean = strip_md_inline(ln).strip()
            m = REPORT_VERDICT_RE.match(clean)
            if m:
                last_v = m.group(1)
        if not last_v:
            fail(f"--report must contain a non-fenced 'VERDICT: APPROVED|CHANGES_REQUIRED' line: {rep}")
        if last_v != expected_verdict:
            fail(f"--report ends with 'VERDICT: {last_v}' which contradicts --verdict {expected_verdict}: {rep}")
    return real_rep


def cmd_record_ext_review(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    reviewer = (args.reviewer or "").strip().lower()
    if not REVIEWER_RE.fullmatch(reviewer):
        fail(f"invalid --reviewer (use lowercase alphanumeric/._- only, 1-32 chars): {args.reviewer!r}")
    verdict = args.verdict
    if verdict not in VALID_VERDICTS:
        fail(f"invalid --verdict: {verdict!r}")
    disp = (args.disposition or "").strip().upper()
    reason = (args.reason or "").strip()
    if verdict == "APPROVED":
        if disp:
            fail("--disposition is only valid when --verdict CHANGES_REQUIRED")
        disp = "APPROVED"
    else:
        if disp not in VALID_DISPOSITIONS:
            fail("--verdict CHANGES_REQUIRED requires --disposition ADOPTED or VETOED")
        if not reason:
            fail("--verdict CHANGES_REQUIRED requires a non-empty --reason explaining the adoption or veto")

    req_tree = (getattr(args, "tree", "") or "").strip()
    if not TREE_SHA_RE.fullmatch(req_tree):
        fail("--tree requires exact 40-char SHA-1 or 64-char SHA-256 REVIEWED_TREE SHA reviewed by this external reviewer")
    reviewed_tree = st.get("reviewed_tree", "")
    ro_fp = st.get("ro_fp_before_file", "")
    if not reviewed_tree or not ro_fp:
        fail("REVIEWED_TREE is unset. Run Step 3 prepare-cr and verify-ro before recording external review.")
    if req_tree != reviewed_tree:
        fail(f"--tree ({req_tree[:12]}) does not match current frozen REVIEWED_TREE ({reviewed_tree[:12]}); refusing stale/mismatched external review verdict.")
    if not st.get("input_onto_dir"):
        fail("Fresh ONTOLOGY_AUDIT is required before recording external review (re-run prepare-cr).")
    if st.get("commit_sha"):
        fail("REVIEWED_TREE was already committed; refusing late external review write.")
    if st.get("ro_verified_tree") != reviewed_tree:
        fail("RO integrity has not been verified for REVIEWED_TREE. Run 'scripts/triad verify-ro --ledger <LEDGER_DIR>' first.")
    report_path = _validate_report_path(args.report, st.get("worktree_dir", ""), expected_verdict=verdict)

    enforce_frozen_ro(ledger_dir, st)
    verify_unanchored_handoffs(ledger_dir, st)

    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    entry = {
        "reviewer": reviewer,
        "tree": reviewed_tree,
        "ro_fp": ro_fp,
        "ext_round": st.get("ext_round", 1),
        "verdict": verdict,
        "disposition": disp,
        "reason": reason,
        "report": report_path,
        "recorded_at": now,
    }
    with ledger_lock(ledger_dir):
        cur_st = read_state_unlocked(ledger_dir)
        if cur_st.get("commit_sha"):
            fail("REVIEWED_TREE was already committed; refusing late external review write.")
        if (
            cur_st.get("reviewed_tree") != req_tree
            or cur_st.get("ro_verified_tree") != req_tree
            or cur_st.get("ro_fp_before_file") != ro_fp
        ):
            fail("RO or REVIEWED_TREE state changed while recording external review; re-run verify-ro and retry.")
        if reviewer in adopted_ext_reviewers(cur_st, reviewed_tree):
            next_cmd = (
                "next-gpt-cycle"
                if active_adopted_ext_reviewers(cur_st, tree=reviewed_tree)
                else "snapshot-pre-fix"
            )
            fail(
                f"cannot overwrite prior ADOPTED external review for '{reviewer}' on REVIEWED_TREE ({reviewed_tree[:12]}); "
                f"run 'scripts/triad {next_cmd} --ledger <LEDGER_DIR>' -> fix -> Step 2+3 -> re-run external review on a new tree."
            )
        hist = _ext_history(cur_st)
        hist.append(entry)
        cur_st["ext_reviews"] = hist
        write_state_unlocked(ledger_dir, cur_st)

    ext_map = active_ext_reviews(cur_st, reviewed_tree, ro_fp=ro_fp)
    has_adopted = bool(adopted_ext_reviewers(cur_st, reviewed_tree))
    emit_kv_or_json(
        {
            "REVIEWER": reviewer,
            "VERDICT": verdict,
            "DISPOSITION": disp,
            "REVIEWED_TREE": reviewed_tree,
            "EXT_REVIEWS": format_ext_reviews_summary(cur_st, reviewed_tree, ro_fp=ro_fp),
            "EXT_REVIEWS_COUNT": len(ext_map),
            "HAS_ADOPTED": has_adopted,
            "EXT_RE_REVIEW_REQUIRED": has_adopted_history(cur_st),
            "RO_INTEGRITY": "OK",
        },
        args.json,
    )


def enforce_external_review_gate(st, reviewed_tree, skip_external=False, skip_reason=""):
    """Enforce L2 external review receipt before commit (ADOPTED permanently taints tree and disables waivers)."""
    if skip_reason and not skip_external:
        fail("--skip-reason requires --skip-external-review")
    adopted = adopted_ext_reviewers(st, reviewed_tree)
    if adopted:
        next_step = (
            "Run 'scripts/triad next-gpt-cycle --ledger <LEDGER_DIR>' -> fix (producing a new tree) -> Step 2+3 -> re-run external review."
            if active_adopted_ext_reviewers(st, tree=reviewed_tree)
            else "Run 'scripts/triad snapshot-pre-fix --ledger <LEDGER_DIR>' -> fix (producing a new tree) -> Step 2+3 -> re-run external review."
        )
        fail(
            f"external review finding(s) ADOPTED for REVIEWED_TREE ({', '.join(adopted)}); "
            f"this tree is permanently blocked from commit/waiver. {next_step}"
        )
    ro_fp = st.get("ro_fp_before_file", "")
    ext_map = active_ext_reviews(st, reviewed_tree, ro_fp=ro_fp)
    cleared = sorted(
        k
        for k, v in ext_map.items()
        if v.get("verdict") == "APPROVED"
        or (v.get("verdict") == "CHANGES_REQUIRED" and v.get("disposition") == "VETOED" and (v.get("reason") or "").strip())
    )
    re_req = has_adopted_history(st)
    missing_adopted = [r for r in prior_adopted_reviewers(st) if r not in cleared]
    if missing_adopted:
        fail(
            f"prior ADOPTED reviewer(s) have not cleared REVIEWED_TREE ({', '.join(missing_adopted)}); "
            f"--skip-external-review is forbidden. Re-run external review and 'scripts/triad record-ext-review --ledger <LEDGER_DIR> --tree {reviewed_tree} --reviewer <name> ...' for each pending reviewer."
        )
    if cleared:
        return {"cleared": cleared, "skipped": False, "skip_reason": "", "re_review_required": re_req}
    if re_req:
        fail(
            "prior ADOPTED external finding(s) locked task-level re-review obligation; "
            "--skip-external-review is forbidden. Re-run Step 4 external review and 'scripts/triad record-ext-review' on the new REVIEWED_TREE."
        )
    if skip_external:
        if not (skip_reason or "").strip():
            fail("--skip-external-review requires a non-empty --skip-reason explaining why external review was waived")
        if any(ch in skip_reason for ch in ("\r", "\n")):
            fail("--skip-reason must be single-line (no CR/LF)")
        return {"cleared": [], "skipped": True, "skip_reason": skip_reason.strip(), "re_review_required": False}
    fail(
        "external review has not been recorded for REVIEWED_TREE. "
        "Run Step 4 external review + 'scripts/triad record-ext-review --ledger <LEDGER_DIR> --tree <REVIEWED_TREE> --reviewer <name> --verdict <APPROVED|CHANGES_REQUIRED> ...', "
        "or pass '--skip-external-review --skip-reason \"<reason>\"' only with explicit user approval."
    )
