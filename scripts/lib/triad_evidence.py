"""Cohesive Step 3 neutral E2E command extractor and Step 5 ledger artifact/waiver resolver."""

import re

from . import anti_anchor as _aa, handoffs
from .human_e2e_contract import _strip_md_fixed, contains_path_alias
from .triad_receipts import classify_receipts_detail, receipt_kind
from .triad_state import fail

_ARTIFACT_TOK_RE = re.compile(r"^[a-z0-9._-]+(?::[a-z0-9._-]+)?$")
_NEUTRAL_CMD_SCRUB_RES = (
    handoffs.FILL_MARKER_RE, handoffs.LEDGER_ENV_TOKEN_RE, handoffs.FULL_PATCH_RE,
    handoffs.VERIFY_SUMMARY_RE, handoffs.VERIFY_RECEIPTS_RE, handoffs.INTERNAL_STATE_TOK_RE,
    handoffs.PATCH_FIELD_RE, handoffs.CR_STAGE_TOK_RE, handoffs.BARE_STATE_RE,
    _aa._MODEL_VERDICT_RE, _aa.PASS_COUNT_ANCHOR_RE, _aa.VERDICT_BANNER_RE,
    _aa.GOAL_PROTOCOL_RE, _aa.INLINE_STATUS_VERDICT_RE, _aa.STALE_STATUS_BANNER_RE,
)
_NEUTRAL_MD_LEAK_RES = _NEUTRAL_CMD_SCRUB_RES + (
    handoffs.LEDGER_DIR_TOKEN_RE, handoffs.LEDGER_STATE_RE, handoffs.LEDGER_SUBDIR_STATE_RE,
    handoffs.LOCK_TOKEN_RE, handoffs.BREAKER_TOKEN_RE, handoffs.HISTORY_TOKEN_RE,
    handoffs.FIX_DELTA_RE, handoffs.STATUS_ANCHOR_RE,
)


def extract_neutral_e2e_commands(receipts, worktree_dir="", ledger_dir=""):
    """Extract deduplicated status-free [E2E] command strings aligned with scan_handoff anti-anchor rules."""
    out, seen = [], set()
    wt_aliases = sorted(_aa.path_aliases(worktree_dir), key=len, reverse=True) if worktree_dir else []
    led_aliases = _aa.path_aliases(ledger_dir) if ledger_dir else ()

    def _scrub(text):
        s = handoffs.sanitize_evidence_text(text, ledger_dir=ledger_dir, full_isolation=True)
        for alias in wt_aliases:
            s = re.sub(rf"(?<![A-Za-z0-9._-]){re.escape(alias)}(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])", "<repo>", s, flags=re.I)
        for rx in _NEUTRAL_CMD_SCRUB_RES:
            s = rx.sub("<REDACTED>", s)
        return re.sub(r" {2,}", " ", s).strip()

    def _clean_pass(text):
        s = _scrub(text)
        md_view = _strip_md_fixed(s)
        has_md_leak = any(rx.search(md_view) for rx in _NEUTRAL_MD_LEAK_RES) or (led_aliases and contains_path_alias(md_view, led_aliases))
        return _scrub(md_view) if has_md_leak else s

    for r in receipts or ():
        if not isinstance(r, dict) or receipt_kind(r) != "e2e":
            continue
        raw = str(r.get("command") or "").strip()
        if not raw:
            continue
        clean = _clean_pass(re.sub(r"[\r\n\t]+", " ", raw).replace("`", "'"))
        if len(clean) > 1024:
            clean = _clean_pass(f"{clean[:500].rstrip()} ... [TRUNCATED] ... {clean[-480:].lstrip()}")
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def resolve_ledger_artifact_and_notes(
    ledger_dir, st, tree_pre, e2e_policy, gen_before, ro_fp, he2e_waived, explicit_artifact, raw_notes,
    live_inconsistent=False,
):
    """Derive truthful ledger verify_artifact from classify_receipts_detail, guard explicit claims, and preserve waivers."""
    cur, bad, _, _, he = classify_receipts_detail(
        ledger_dir, tree_pre, e2e_policy=e2e_policy, stage="final", pre_build_gen=gen_before,
        qa_required=bool(st.get("qa_required", False)), ro_fp=ro_fp,
        human_e2e_waived=bool(he2e_waived), human_e2e_required=bool(st.get("human_e2e_required", False)),
    )
    bad_kinds = {receipt_kind(r) for r in bad}

    def _clean_ok(kind, mode=None):
        return (not live_inconsistent) and (kind not in bad_kinds) and any(
            receipt_kind(r) == kind and r.get("status") == "VERIFIED" and (mode is None or r.get("mode") == mode)
            for r in cur
        )

    has_unit = _clean_ok("check", mode="command")
    has_attested = (not has_unit) and _clean_ok("check", mode="record-only")
    has_e2e = _clean_ok("e2e")
    has_qa = _clean_ok("qa")
    has_human = (not live_inconsistent) and bool(he["verified"])
    e2e_waived = (not live_inconsistent) and (e2e_policy == "waived") and not has_e2e and ("e2e" not in bad_kinds)
    e2e_deferred = (not live_inconsistent) and (e2e_policy == "deferred_qa") and not has_e2e and not has_qa and ("e2e" not in bad_kinds)
    waivable = (not he["has_prior_fail"]) and (not he["open_dispatches"]) and (not he["unmet_obligations"])
    human_waived = (not live_inconsistent) and bool(he2e_waived) and waivable and ("human_e2e" not in bad_kinds) and not has_human
    waiver_reason = (st.get("human_e2e_skip_reason") or "").strip() if human_waived else ""

    parts = [p for p, ok in (
        ("unit", has_unit), ("check:attested", has_attested), ("e2e", has_e2e), ("e2e:waived", e2e_waived),
        ("e2e:deferred", e2e_deferred), ("qa", has_qa), ("human-e2e", has_human), ("human-e2e:waived", human_waived),
    ) if ok]
    derived = "+".join(parts) if parts else ("ro-drifted" if live_inconsistent else "none")

    explicit = (explicit_artifact or "").strip()
    if explicit:
        raw_parts = [p.strip() for p in explicit.split("+")]
        if not all(raw_parts):
            fail(f"invalid --verify-artifact syntax (use '+'-separated tokens like 'unit+e2e+human-e2e'): {explicit!r}")
        raw_toks = []
        for p in raw_parts:
            low = p.lower().replace("human_e2e", "human-e2e")
            if not _ARTIFACT_TOK_RE.fullmatch(low):
                fail(f"invalid --verify-artifact token {p!r} (use '+'-separated lowercase tags without ',', '/', '=', or spaces)")
            raw_toks.append(low)
        if live_inconsistent:
            if raw_toks != ["ro-drifted"]:
                fail(f"worktree RO/live state drifted (derived: {derived}); omit --verify-artifact or pass 'ro-drifted'.")
        elif not parts:
            if raw_toks != ["none"]:
                fail(f"no clean VERIFIED or waived receipt exists (derived: {derived}); omit --verify-artifact or pass 'none'.")
        else:
            valid = set(parts)
            aliases = {}
            if e2e_waived:
                aliases["e2e:skipped"] = "e2e:waived"
            if human_waived:
                aliases["human-e2e:skipped"] = "human-e2e:waived"
            for tok in raw_toks:
                if aliases.get(tok, tok) not in valid:
                    fail(f"--verify-artifact token '{tok}' is not backed by clean receipts/waivers (derived: {derived}).")
    artifact = derived

    notes = (raw_notes or "").strip()
    if waiver_reason:
        tag = f"human_e2e_waived={waiver_reason}"
        if tag not in notes:
            notes = f"{notes}; {tag}" if notes else tag
    return artifact, notes, (derived, waiver_reason)
