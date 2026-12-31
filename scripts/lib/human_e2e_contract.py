"""Pure black-box Human-E2E handoff/report contracts, boundary path guards, and active handoff integrity checks."""

import hashlib
import os
import re

from . import anti_anchor as _aa, handoffs
from .triad_compat import is_link_or_reparse, strip_trailing_sep
from .triad_receipts import evaluate_human_e2e, load_receipts
from .triad_state import fail, path_inside, paths_overlap

REPORT_SCHEMA = "human-e2e/v1"
VALID_SURFACES = ("browser", "cli", "gui", "multi-surface")
VALID_VERDICTS = ("VERIFIED", "NOT_VERIFIED", "INCONCLUSIVE")
JOURNEY_ID_RE = re.compile(r"^he2e-[0-9a-f]{12}$")
TREE_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_FENCE_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")
_FIELD_RE = re.compile(
    r"^(?:(?:[#>*+-]+|\d+[.)])\s+)*"
    r"(REPORT_SCHEMA|JOURNEY_ID|SURFACE|ENTRYPOINT|BUILD_OR_ENV|CHAIN|READBACK|EVIDENCE|NOT_CHECKED|VERDICT)"
    r"\s*:\s*(.*)$"
)
_CHAIN_STEP_RE = re.compile(r"^(?:[-*]\s+)?(\d+)[.)]\s+(.+)$")
_CHAIN_TAG_RE = re.compile(r"^(?:[*_`]+)?\[[ \t*_`]*(?:Action|Observed)[ \t*_`]*\](?:[*_`]+)?\s*", re.I)
_PLACEHOLDER_RE = re.compile(r"^(?:TODO|TBD|PENDING|PLACEHOLDER|NONE|\.{3,}|<[^>]+>)$", re.I)
_STRICT_EMPTY_NA_RE = re.compile(r"^(?:N/?A|NONE|TODO|TBD|PENDING|PLACEHOLDER|\.{3,}|<[^>]+>)$", re.I)
_OBS_ARROW_RE = re.compile(r"(?:->|→)[ \t*_`]*(?=\[[ \t*_`]*Observed[ \t*_`]*\])", re.I)
_ANY_ARROW_RE = re.compile(r"->|→")
_MULTILINE_FIELDS = frozenset({"ENTRYPOINT", "BUILD_OR_ENV", "READBACK", "EVIDENCE", "NOT_CHECKED"})
_SCALAR_SINGLE_FIELDS = frozenset({"REPORT_SCHEMA", "JOURNEY_ID", "SURFACE"})
_REQUIRED_HANDOFF_TOKENS = (
    "ROLE: BLIND_HUMAN_E2E_SUBAGENT",
    f"REPORT_SCHEMA: {REPORT_SCHEMA}",
    "JOURNEY_ID:",
    "Unbroken Real-Human Journey Protocol",
    "VERDICT: VERIFIED | NOT_VERIFIED | INCONCLUSIVE",
)
_INTERNAL_LEAK_RES = (
    handoffs.HISTORY_TOKEN_RE, handoffs.FIX_DELTA_RE, handoffs.FULL_PATCH_RE,
    handoffs.VERIFY_SUMMARY_RE, handoffs.VERIFY_RECEIPTS_RE, handoffs.STATUS_ANCHOR_RE,
    handoffs.INTERNAL_STATE_TOK_RE, handoffs.PATCH_FIELD_RE, handoffs.CR_STAGE_TOK_RE,
)


_CONTROLLER_STATUS_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:HUMAN_E2E_STATUS|VERIFY_STATUS|controller[ \t]+status)[ \t]*[:：=][ \t]*(?:VERIFIED|NOT[_ ]VERIFIED|INCONCLUSIVE|FAILED|FAIL|RETEST_REQUIRED|DISPATCHED|WAIVED|PENDING)(?![A-Za-z0-9_])",
    re.I,
)
_RUN_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:human[-_ ]?e2e|he2e-[0-9a-f]{12}|(?:prior|previous|last|earlier)[ \t]+(?:(?:human[-_ ]?e2e|browser|cli|gui)[ \t]+)?(?:run|attempt|journey|test|check|dispatch))(?![A-Za-z0-9_])|(?:上次|上轮|前序|之前)(?:测试|验收|盲测|运行|旅程)",
    re.I,
)
_NEG_VERDICT_TOK_RE = re.compile(r"(?<![A-Za-z0-9_])(?:NOT[_ ]VERIFIED|INCONCLUSIVE)(?![A-Za-z0-9_])|未通过|不通过|未验证", re.I)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _strip_md_fixed(text):
    cur = text or ""
    for _ in range(3):
        nxt = _aa.strip_md_inline(cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


def contains_path_alias(text, aliases):
    raw = text or ""
    for alias in aliases or ():
        if alias and re.search(rf"(?<![A-Za-z0-9._-]){re.escape(alias)}(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])", raw, re.I):
            return True
    return False


def repo_forbidden_roots(st, worktree_dir="", repo_dir="", extra_roots=()):
    raw = [st[k] for k in ("worktree_dir", "repo_dir", "worktree_gitdir") if isinstance(st, dict) and st.get(k)]
    raw.extend(r for r in (worktree_dir, repo_dir, *(extra_roots or ())) if r)
    out, seen = [], set()
    for r in raw:
        rp = os.path.normcase(os.path.realpath(r))
        if rp not in seen:
            seen.add(rp)
            out.append(r)
    return out


def sibling_review_dirs(st, exclude=""):
    ex_real = os.path.realpath(exclude) if exclude else ""
    out, seen = [], set()
    for p in list(st.get("temp_dirs", [])):
        rp = os.path.realpath(p) if p else ""
        if rp and rp != ex_real and rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


def _has_blackbox_anchor_leak(norm_text):
    if (
        _aa.has_model_verdict(norm_text) or _aa.PASS_COUNT_ANCHOR_RE.search(norm_text)
        or _aa.VERDICT_BANNER_RE.search(norm_text) or _aa.GOAL_PROTOCOL_RE.search(norm_text)
        or _CONTROLLER_STATUS_RE.search(norm_text)
    ):
        return True
    return any(_RUN_REF_RE.search(ln) and _NEG_VERDICT_TOK_RE.search(ln) for ln in (norm_text or "").splitlines())


def _scan_blackbox_text(raw_text, norm_text, label, ledger_dir, roots, anchor_norm=None, forbidden_paths=()):
    errs = []
    for r in roots:
        aliases = _aa.path_aliases(r)
        if contains_path_alias(raw_text, aliases) or contains_path_alias(norm_text, aliases):
            errs.append(f"{label} must not expose repository/worktree source path to black-box Human-E2E tester")
            break
    led_aliases = _aa.path_aliases(ledger_dir) if ledger_dir else ()
    if (led_aliases and (contains_path_alias(raw_text, led_aliases) or contains_path_alias(norm_text, led_aliases))) or _aa.LEDGER_DIR_TOKEN_RE.search(norm_text) or _aa.LEDGER_ENV_TOKEN_RE.search(norm_text):
        errs.append(f"{label} must not reference LEDGER_DIR or '.agent-ledgers'")
    if _aa.LOCK_TOKEN_RE.search(norm_text) or _aa.BREAKER_TOKEN_RE.search(norm_text) or handoffs.LEDGER_STATE_RE.search(norm_text):
        errs.append(f"{label} must not reference controller/ledger internal files")
    for fp in forbidden_paths or ():
        if not fp:
            continue
        fp_aliases = _aa.path_aliases(fp)
        if contains_path_alias(raw_text, fp_aliases) or contains_path_alias(norm_text, fp_aliases):
            errs.append(f"{label} must not leak forbidden sibling review path")
            break
    if any(rx.search(norm_text) for rx in _INTERNAL_LEAK_RES):
        errs.append(f"{label} must not reference patches, verification receipts, or internal CR state/stage tokens")
    if _has_blackbox_anchor_leak(norm_text if anchor_norm is None else anchor_norm):
        errs.append(f"{label} must state only black-box user journey inputs (no prior model verdicts or pass counts)")
    return errs


def validate_human_e2e_input(raw_val, label, required=True, ledger_dir="", worktree_dir="", repo_dir="", extra_roots=()):
    if not isinstance(raw_val, str):
        return [f"{label} must be a string"]
    if any(ch in raw_val for ch in ("\r", "\n", "\x00")):
        return [f"{label} must be a single line without newlines or NUL bytes"]
    val = raw_val.strip()
    if not val:
        return [f"{label} is required and must be non-empty"] if required else []
    errs = [f"{label} must not contain '<!-- FILL: ... -->' markers"] if handoffs.FILL_MARKER_RE.search(val) else []
    roots = repo_forbidden_roots(None, worktree_dir=worktree_dir, repo_dir=repo_dir, extra_roots=extra_roots)
    errs.extend(_scan_blackbox_text(val, _strip_md_fixed(val), label, ledger_dir, roots))
    return errs


def render_human_e2e_handoff(journey_id, outcome, entry, report_path, env_boundary="", surface="multi-surface"):
    if surface not in VALID_SURFACES:
        raise ValueError(f"invalid surface: {surface}")
    env_line = f"- **Environment & Safety/Cleanup Boundary**: {env_boundary.strip()}\n" if (env_boundary or "").strip() else ""
    return f"""# Blind Blank-Context Human-E2E Acceptance (HUMAN_E2E)
> **ROLE: BLIND_HUMAN_E2E_SUBAGENT (Non-Controller)**: Fresh blank-context real-human end-to-end tester (0 inherited conversation history, 0 subagents). Do NOT load delivery workflow skills or run controller ledger commands against the delivery under test.

- **JOURNEY_ID**: `{journey_id}`
- **Target Surface**: `{surface}`
- **User Outcome**: {outcome.strip()}
- **Public Entrypoint(s)**: {entry.strip()}
{env_line}- **Report Output Path**: `{report_path}` *(write your final report here if you have file-write tools; otherwise return the exact report text verbatim in your final reply)*

## Unbroken Real-Human Journey Protocol
1. **Act Strictly as a Real Human (Black-Box)**: Start cold from the `Public Entrypoint(s)` above and walk ONE continuous, unbroken chain through real human interactions (real browser navigation/clicks/form inputs, real CLI commands, real chat/plugin/GUI surfaces) until the `User Outcome` is achieved or breaks.
2. **Hard Ban on Insider Shortcuts**:
   - Do NOT read repository source code, git diffs, tests, or internal configs to reverse-engineer endpoints or bypass the public surface.
   - Do NOT replace UI/ingress interactions with raw internal `fetch()`/`curl`/DB writes/unit scripts, seed intermediate state, or stitch disconnected single-point checks together.
   - Read-only diagnostic inspection (browser console/network errors or user-visible error output) is permitted ONLY AFTER observing a failure to report root-cause evidence.
3. **Strict Read-Only Repository Rule**: Do NOT modify, create, or delete any repository files. Keep any scratch artifacts outside the repository and respect the cleanup boundary.
4. **End-State Readback & Honesty**: After completing the final action, verify observable persistence/readback (e.g., page reload, list/detail readback, or fresh user-facing command output). Never claim `VERIFIED` if any handoff between steps fails, stalls, or degrades; classify strictly as `VERIFIED`, `NOT_VERIFIED`, or `INCONCLUSIVE`.

## Required Output Format (`{REPORT_SCHEMA}`)
Output the exact structured report below (outside code fences; keep labels verbatim):

REPORT_SCHEMA: {REPORT_SCHEMA}
JOURNEY_ID: {journey_id}
SURFACE: {surface}
ENTRYPOINT: <actual public entrypoint opened or invoked>
BUILD_OR_ENV: <observed URL/build/version/env identity, or N/A if opaque>
CHAIN:
1. [Action] <real human action> -> [Observed] <real observed UI/output/state>
2. [Action] <real human action> -> [Observed] <real observed UI/output/state>
READBACK: <post-action reload / persistence / observable final outcome verification, or N/A if broken before end-state>
EVIDENCE: <screenshot path, trace/log pointer, or verbatim observed output>
NOT_CHECKED: <untested surfaces, branches, or blind spots>
VERDICT: VERIFIED | NOT_VERIFIED | INCONCLUSIVE
"""


def scan_human_e2e_handoff(path, ledger_dir="", worktree_dir="", repo_dir="", extra_roots=(), forbidden_paths=()):
    if not path or not os.path.isfile(path) or is_link_or_reparse(path):
        return [f"human-e2e handoff file missing or invalid: {path}"]
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
    except OSError as exc:
        return [f"failed to read human-e2e handoff {path}: {exc}"]
    if not text.strip():
        return [f"human-e2e handoff file is empty: {path}"]
    errors = ["unfilled '<!-- FILL: ... -->' placeholder remains in human-e2e handoff"] if handoffs.FILL_MARKER_RE.search(text) else []
    missing = [tok for tok in _REQUIRED_HANDOFF_TOKENS if tok not in text]
    if missing:
        errors.append(f"human-e2e handoff missing required sections: {', '.join(missing)}")
    roots = repo_forbidden_roots(None, worktree_dir=worktree_dir, repo_dir=repo_dir, extra_roots=extra_roots)
    body = _strip_md_fixed(text.replace("VERDICT: VERIFIED | NOT_VERIFIED | INCONCLUSIVE", "<HUMAN_VERDICT_SPEC>"))
    errors.extend(_scan_blackbox_text(text, _strip_md_fixed(text), "human-e2e handoff", ledger_dir, roots, anchor_norm=body, forbidden_paths=forbidden_paths))
    return errors


def check_no_open_human_e2e_dispatches(ledger_dir, st, action):
    rt, rfp = st.get("reviewed_tree", ""), st.get("ro_fp_before_file", "")
    if rt and rfp and rt == st.get("tree_pre_build", ""):
        od = evaluate_human_e2e(load_receipts(ledger_dir), rt, ro_fp=rfp)["open_dispatches"]
        if od:
            ids = ", ".join(d.get("journey_id", "?") for d in od)
            fail(f"active Human-E2E dispatch ({ids}) is still open on current REVIEWED_TREE; close it with 'scripts/triad record-human-e2e' (or '--abandon --reason ...') before {action} on the same tree.")


def verify_open_human_e2e_handoffs(ledger_dir, st, items=None):
    """Revalidate every active open human-e2e.md on (reviewed_tree, ro_fp): regular file, outside repo/ledger, exact SHA-256, clean scan."""
    reviewed_tree, ro_fp = st.get("reviewed_tree", ""), st.get("ro_fp_before_file", "")
    if not reviewed_tree or not ro_fp:
        return
    he = evaluate_human_e2e(
        load_receipts(ledger_dir) if items is None else items,
        reviewed_tree, ro_fp=ro_fp, human_e2e_required=bool(st.get("human_e2e_required", False)),
    )
    roots = repo_forbidden_roots(st) + ([ledger_dir] if ledger_dir else [])
    for disp in he["open_dispatches"]:
        hf = (disp.get("handoff_path") or "").strip()
        exp_sha = (disp.get("handoff_sha256") or "").strip()
        norm = strip_trailing_sep(hf)
        if not hf or is_link_or_reparse(norm) or not os.path.isfile(norm):
            fail(f"active human-e2e handoff is missing or invalid (do not delete or replace human-e2e.md): {hf}")
        real_hf = os.path.realpath(norm)
        for root in roots:
            if paths_overlap(real_hf, root):
                fail(f"active human-e2e handoff must reside outside repository and ledger ({root}): {hf}")
        try:
            with open(real_hf, "rb") as fh:
                raw = fh.read()
        except OSError as exc:
            fail(f"failed to read active human-e2e handoff {hf}: {exc}")
        if not exp_sha or sha256_bytes(raw) != exp_sha:
            fail(f"active human-e2e handoff was modified after prepare-human-e2e (SHA-256 mismatch; do not tamper with {hf})")
        errs = scan_human_e2e_handoff(
            real_hf, ledger_dir=ledger_dir, worktree_dir=st.get("worktree_dir", ""), repo_dir=st.get("repo_dir", ""),
            extra_roots=(st.get("worktree_gitdir", ""),), forbidden_paths=sibling_review_dirs(st, exclude=os.path.dirname(real_hf)),
        )
        if errs:
            fail(f"active human-e2e handoff validation failed ({hf}): {'; '.join(errs)}")


def _read_report_bytes(raw_report, forbidden_roots):
    rep = (raw_report or "").strip()
    if not rep or any(ch in rep for ch in ("\r", "\n", "`", "\x00")):
        fail(f"missing or invalid --report path: {rep!r}")
    norm = strip_trailing_sep(rep)
    if is_link_or_reparse(norm) or not os.path.isfile(norm) or os.path.getsize(norm) == 0:
        fail(f"--report must be an existing non-empty regular file (not symlink/junction): {rep}")
    real_rep = os.path.realpath(norm)
    for root in forbidden_roots or ():
        if root and path_inside(real_rep, root):
            fail(f"--report must live outside repository/worktree/ledger ({root}): {rep}")
    try:
        with open(real_rep, "rb") as fh:
            raw_bytes = fh.read()
    except OSError as exc:
        fail(f"failed to read --report {rep}: {exc}")
    if b"\x00" in raw_bytes[:4096]:
        fail(f"--report must be UTF-8 text (binary NUL byte detected): {rep}")
    return rep, real_rep, raw_bytes


def _iter_nonfenced_fields(text, include_unclosed_tail=False):
    fence_ch, fence_len, buf = "", 0, []
    for raw_ln in text.splitlines():
        fm = _FENCE_RE.match(raw_ln)
        if fm:
            tok = fm.group(1)
            if not fence_ch and (tok[0] == "~" or "`" not in raw_ln[fm.end():]):
                fence_ch, fence_len, buf = tok[0], len(tok), []
                continue
            if fence_ch and tok[0] == fence_ch and len(tok) >= fence_len and not raw_ln[fm.end():].strip():
                fence_ch, fence_len, buf = "", 0, []
                continue
        if fence_ch:
            if include_unclosed_tail:
                buf.append(raw_ln)
            continue
        m_fld = _FIELD_RE.match(_strip_md_fixed(raw_ln).strip())
        if m_fld:
            yield m_fld.group(1), m_fld.group(2).strip()
    if fence_ch and include_unclosed_tail:
        for raw_ln in buf:
            m_fld = _FIELD_RE.match(_strip_md_fixed(raw_ln).strip())
            if m_fld:
                yield m_fld.group(1), m_fld.group(2).strip()


def peek_report_journey_id(raw_report, forbidden_roots):
    _, _, raw_bytes = _read_report_bytes(raw_report, forbidden_roots)
    for k, v in _iter_nonfenced_fields(raw_bytes.decode("utf-8-sig", errors="replace")):
        if k == "JOURNEY_ID":
            return v
    return ""


def report_has_nonfenced_not_verified(raw_bytes):
    if not raw_bytes or b"\x00" in raw_bytes[:4096]:
        return False
    nv_re = re.compile(rf"^{_aa._DECO}NOT[_ ]VERIFIED(?![A-Za-z0-9_])", re.I)
    return any(
        k == "VERDICT" and nv_re.match(v)
        for k, v in _iter_nonfenced_fields(raw_bytes.decode("utf-8-sig", errors="replace"), include_unclosed_tail=True)
    )


def validate_human_e2e_report(raw_report, forbidden_roots, expected_journey_id, expected_surface="", ledger_dir=""):
    eff_roots = list(forbidden_roots or ())
    if ledger_dir:
        eff_roots.append(ledger_dir)
    rep, real_rep, raw_bytes = _read_report_bytes(raw_report, eff_roots)
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    if handoffs.FILL_MARKER_RE.search(text):
        fail(f"--report contains unfilled '<!-- FILL: ... -->' placeholder: {rep}")

    fields, seen_keys, journey_ids, verdicts, chain_steps, raw_entry_parts = {}, set(), [], [], [], []
    cur_field, last_key, fence_ch, fence_len = "", "", "", 0
    for raw_ln in text.splitlines():
        fm = _FENCE_RE.match(raw_ln)
        if fm:
            tok = fm.group(1)
            if not fence_ch and (tok[0] == "~" or "`" not in raw_ln[fm.end():]):
                fence_ch, fence_len, last_key = tok[0], len(tok), "__BODY__"
                continue
            if fence_ch and tok[0] == fence_ch and len(tok) >= fence_len and not raw_ln[fm.end():].strip():
                fence_ch, fence_len, last_key = "", 0, "__BODY__"
                continue
        if fence_ch:
            if cur_field == "CHAIN":
                if not chain_steps:
                    fail(f"--report CHAIN does not allow fenced blocks before numbered steps: {rep}")
                if raw_ln.strip():
                    chain_steps[-1][1] = (chain_steps[-1][1] + " " + raw_ln.strip()).strip()
                    chain_steps[-1][2] = (chain_steps[-1][2] + " " + raw_ln.strip()).strip()
            elif cur_field in _MULTILINE_FIELDS and raw_ln.strip():
                fields[cur_field] = (fields.get(cur_field, "") + " " + raw_ln.strip()).strip()
                if cur_field == "ENTRYPOINT":
                    raw_entry_parts.append(raw_ln.strip())
            continue
        clean = _strip_md_fixed(raw_ln).strip()
        if not clean:
            continue
        m_fld = _FIELD_RE.match(clean)
        if m_fld:
            key, val = m_fld.group(1), m_fld.group(2).strip()
            cur_field, last_key = key, key
            if key == "JOURNEY_ID":
                journey_ids.append(val)
            elif key == "VERDICT":
                verdicts.append(val)
            else:
                if key in seen_keys:
                    fail(f"--report contains duplicate '{key}:' field: {rep}")
                seen_keys.add(key)
                fields[key] = val
                if key == "ENTRYPOINT":
                    raw_entry_parts.append(raw_ln.strip())
                if key == "CHAIN" and val:
                    m_st = _CHAIN_STEP_RE.match(val)
                    if not m_st:
                        fail(f"--report CHAIN inline text must be a numbered step (e.g. '1. [Action] ... -> [Observed] ...'): {val!r}")
                    raw_tail = raw_ln.split(":", 1)[1].strip() if ":" in raw_ln else val
                    raw_m = _CHAIN_STEP_RE.match(raw_tail)
                    chain_steps.append([int(m_st.group(1)), m_st.group(2).strip(), raw_m.group(2).strip() if raw_m else raw_tail])
            continue
        last_key = "__BODY__"
        if cur_field == "CHAIN":
            m_st = _CHAIN_STEP_RE.match(clean)
            if m_st:
                raw_body = re.sub(r"^\s*(?:[-*]\s+)?\d+[.)]\s+", "", raw_ln.strip())
                chain_steps.append([int(m_st.group(1)), m_st.group(2).strip(), raw_body])
            elif chain_steps and (clean.startswith(("->", "→")) or raw_ln[:1].isspace()):
                chain_steps[-1][1] = (chain_steps[-1][1] + " " + clean).strip()
                chain_steps[-1][2] = (chain_steps[-1][2] + " " + raw_ln.strip()).strip()
            else:
                fail(f"--report CHAIN contains unnumbered non-continuation line: {clean!r}")
        elif cur_field in _MULTILINE_FIELDS:
            fields[cur_field] = (fields.get(cur_field, "") + " " + clean).strip()
            if cur_field == "ENTRYPOINT":
                raw_entry_parts.append(raw_ln.strip())
        elif cur_field in _SCALAR_SINGLE_FIELDS:
            fail(f"--report scalar field '{cur_field}:' does not accept continuation lines: {clean!r}")

    if fence_ch:
        fail(f"--report contains unclosed code fence ({fence_ch * fence_len}): {rep}")
    if fields.get("REPORT_SCHEMA", "") != REPORT_SCHEMA:
        fail(f"--report must declare 'REPORT_SCHEMA: {REPORT_SCHEMA}' outside code fences (got {fields.get('REPORT_SCHEMA', '')!r}): {rep}")
    if not journey_ids or any(j != expected_journey_id for j in journey_ids):
        fail(f"--report JOURNEY_ID mismatch (expected {expected_journey_id!r}, got {journey_ids!r}): {rep}")
    surface = fields.get("SURFACE", "").lower()
    if surface not in VALID_SURFACES or (expected_surface and surface != expected_surface):
        fail(f"--report SURFACE mismatch/invalid (expected {expected_surface or ', '.join(VALID_SURFACES)!r}, got {surface!r}): {rep}")
    if not verdicts or verdicts[-1] not in VALID_VERDICTS or last_key != "VERDICT":
        fail(f"--report must end with non-fenced terminal 'VERDICT: VERIFIED|NOT_VERIFIED|INCONCLUSIVE' (got {verdicts!r}): {rep}")
    if len(set(verdicts)) > 1:
        fail(f"--report contains conflicting non-fenced VERDICT lines ({verdicts!r}): {rep}")

    verdict = verdicts[-1]
    entry_val, ev_val = fields.get("ENTRYPOINT", ""), fields.get("EVIDENCE", "")
    benv, rb, nc = fields.get("BUILD_OR_ENV", ""), fields.get("READBACK", ""), fields.get("NOT_CHECKED", "")
    if not entry_val or _STRICT_EMPTY_NA_RE.match(entry_val):
        fail(f"--report requires concrete non-empty ENTRYPOINT (got {entry_val!r}): {rep}")
    entry_views = (entry_val, _strip_md_fixed(entry_val), " ".join(raw_entry_parts), _strip_md_fixed(" ".join(raw_entry_parts)))
    _check_forbidden_roots(entry_views, eff_roots, f"--report ENTRYPOINT must be a public user surface, not a repository/worktree/ledger path: {entry_val!r}")
    if any(_aa.LEDGER_DIR_TOKEN_RE.search(v) or _aa.LEDGER_ENV_TOKEN_RE.search(v) for v in entry_views[:2]):
        fail(f"--report ENTRYPOINT must not reference LEDGER_DIR or '.agent-ledgers': {entry_val!r}")
    if not ev_val or _STRICT_EMPTY_NA_RE.match(ev_val):
        fail(f"--report requires concrete non-empty EVIDENCE (got {ev_val!r}): {rep}")
    if not benv or _PLACEHOLDER_RE.match(benv):
        fail(f"--report requires non-empty BUILD_OR_ENV (or N/A if opaque; got {benv!r}): {rep}")
    if (verdict == "VERIFIED" and (not rb or _STRICT_EMPTY_NA_RE.match(rb))) or (verdict != "VERIFIED" and (not rb or _PLACEHOLDER_RE.match(rb))):
        fail(f"--report requires valid READBACK for {verdict} verdict (got {rb!r}): {rep}")
    if not nc or _PLACEHOLDER_RE.match(nc):
        fail(f"--report requires non-empty NOT_CHECKED (got {nc!r}): {rep}")
    if not chain_steps:
        fail(f"--report CHAIN section must contain >=1 numbered action->observed step (e.g. '1. [Action] ... -> [Observed] ...'): {rep}")
    for idx, (step_no, step_body, raw_body) in enumerate(chain_steps, 1):
        if step_no != idx:
            fail(f"--report CHAIN steps must be contiguous starting at 1 (expected {idx}, got {step_no}): {rep}")
        left, right, used_obs = _split_chain_step(step_body)
        if left == "AMBIGUOUS":
            fail(f"--report CHAIN step {idx} has ambiguous multiple '->' or '[Observed]' markers; use a single '-> [Observed]' separator: {step_body!r}")
        if left is None:
            fail(f"--report CHAIN step {idx} must pair action and observation with '->': {step_body!r}")
        a_side, o_side = _CHAIN_TAG_RE.sub("", left.strip()).strip(), _CHAIN_TAG_RE.sub("", right.strip()).strip()
        if not a_side or not o_side or _STRICT_EMPTY_NA_RE.match(a_side) or _STRICT_EMPTY_NA_RE.match(o_side):
            fail(f"--report CHAIN step {idx} requires concrete action and observation (no empty/N/A/placeholder sides): {step_body!r}")
        raw_left, _, _ = _split_chain_step(raw_body, obs_only=used_obs)
        raw_src = raw_body if raw_left in (None, "AMBIGUOUS") else raw_left
        raw_a = _CHAIN_TAG_RE.sub("", raw_src.strip()).strip()
        _check_forbidden_roots((a_side, _strip_md_fixed(a_side), raw_a, _strip_md_fixed(raw_a)), eff_roots, f"--report CHAIN step {idx} action must not directly invoke repository/worktree/ledger paths: {a_side!r}")
    return {
        "verdict": verdict, "surface": surface, "entrypoint": entry_val, "build_or_env": benv,
        "readback": rb, "evidence": ev_val, "last_step": chain_steps[-1][1],
        "steps_count": len(chain_steps), "report_sha256": sha256_bytes(raw_bytes), "real_path": real_rep,
    }


def _check_forbidden_roots(views, eff_roots, err_msg):
    for root in eff_roots:
        if root and any(contains_path_alias(v, _aa.path_aliases(root)) for v in views if v):
            fail(err_msg)


def _split_chain_step(body, obs_only=False):
    obs_ms = list(_OBS_ARROW_RE.finditer(body))
    if len(obs_ms) == 1:
        m = obs_ms[0]
        return body[:m.start()], body[m.end():], True
    if len(obs_ms) > 1:
        return "AMBIGUOUS", None, True
    if obs_only:
        return None, None, False
    any_ms = list(_ANY_ARROW_RE.finditer(body))
    if len(any_ms) == 1:
        m = any_ms[0]
        return body[:m.start()], body[m.end():], False
    if len(any_ms) > 1:
        return "AMBIGUOUS", None, False
    return None, None, False
