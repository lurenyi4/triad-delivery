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
    return k if k in ("e2e", "qa") else "check"


def receipts_for_tree(ledger_dir, tree_sha, pre_build_gen=None):
    if not tree_sha:
        return []
    return [
        r for r in load_receipts(ledger_dir)
        if isinstance(r, dict)
        and r.get("tree") == tree_sha
        and receipt_kind(r) != "repro"
        and (pre_build_gen is None or r.get("pre_build_gen", 0) == pre_build_gen)
    ]


def invalidate_receipts_for_tree(ledger_dir, tree_sha, pre_build_gen=None):
    if not tree_sha:
        return
    items = load_receipts(ledger_dir)
    kept = [
        r for r in items
        if not (
            isinstance(r, dict)
            and r.get("tree") == tree_sha
            and receipt_kind(r) not in ("repro", "qa")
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


def classify_receipts(ledger_dir, tree_sha, e2e_policy="local_e2e", stage="final", pre_build_gen=None, qa_required=False):
    all_items = load_receipts(ledger_dir)
    cur = [
        r for r in all_items
        if tree_sha
        and isinstance(r, dict)
        and r.get("tree") == tree_sha
        and receipt_kind(r) != "repro"
        and (pre_build_gen is None or r.get("pre_build_gen", 0) == pre_build_gen)
    ]
    bad = _failing_receipts(cur)
    bad_ids = {id(r) for r in bad}
    has_any_qa = False
    latest_tree_qa = {}
    for r in all_items:
        if not isinstance(r, dict) or receipt_kind(r) != "qa":
            continue
        has_any_qa = True
        if tree_sha and r.get("tree") == tree_sha:
            latest_tree_qa[r.get("name", "?")] = r
            if r.get("status") == "NOT_VERIFIED" and id(r) not in bad_ids:
                bad.append(r)
                bad_ids.add(id(r))
    if stage == "final":
        for r in latest_tree_qa.values():
            if r.get("status") != "VERIFIED" and id(r) not in bad_ids:
                bad.append(r)
                bad_ids.add(id(r))
    has_e2e = any(receipt_kind(r) == "e2e" for r in cur)
    has_qa = any(receipt_kind(r) == "qa" and r.get("status") == "VERIFIED" for r in cur)
    need_qa = (e2e_policy == "deferred_qa") or bool(qa_required) or has_any_qa
    if bad:
        status = "INCONCLUSIVE"
    elif not cur:
        status = "PENDING"
    elif stage == "final" and need_qa and not has_qa:
        status = "PENDING"
    elif e2e_policy in ("waived", "deferred_qa"):
        status = "VERIFIED"
    else:
        status = "VERIFIED" if (has_e2e or (stage == "final" and has_qa)) else "PENDING"
    return cur, bad, status


def derive_verify_status(ledger_dir, tree_sha, e2e_policy="local_e2e", pre_build_gen=None, qa_required=False):
    _, _, status = classify_receipts(
        ledger_dir, tree_sha, e2e_policy=e2e_policy, stage="final", pre_build_gen=pre_build_gen, qa_required=qa_required,
    )
    return status


def check_blocking_receipts(
    ledger_dir, tree_sha, allow_no_verify=False, e2e_policy="local_e2e", stage="pre_cr", pre_build_gen=None, qa_required=False
):
    cur, bad, status = classify_receipts(
        ledger_dir, tree_sha, e2e_policy=e2e_policy, stage=stage, pre_build_gen=pre_build_gen, qa_required=qa_required,
    )
    if bad:
        desc = ", ".join(f"{r.get('name', '?')}={r.get('status', '?')}(rc={r.get('exit_code', '?')})" for r in bad)
        fail(
            f"blocking verification receipt(s) not VERIFIED for current tree: {desc}. "
            "Fix and re-verify, or pause as Pending Verification."
        )
    if not cur and not allow_no_verify:
        short = tree_sha[:12] if tree_sha else "<unset>"
        fail(
            f"no VERIFIED receipt recorded for TREE_PRE_BUILD ({short}); "
            "run 'scripts/triad verify --e2e --ledger <LEDGER_DIR> --name <label> -- <cmd>' first "
            "(or pass --allow-no-verify only for justified exceptions)."
        )
    if stage == "final" and status != "VERIFIED" and (
        e2e_policy == "deferred_qa"
        or qa_required
        or any(isinstance(r, dict) and receipt_kind(r) == "qa" for r in load_receipts(ledger_dir))
    ):
        short = tree_sha[:12] if tree_sha else "<unset>"
        reason = "deferred external QA acceptance" if e2e_policy == "deferred_qa" else "required external QA retest/acceptance"
        fail(
            f"{reason} incomplete for TREE_PRE_BUILD ({short}); "
            "run Step 4 external QA on frozen REVIEWED_TREE and record "
            "'scripts/triad verify --qa --record-only --ledger <LEDGER_DIR> --name <label> --tree <REVIEWED_TREE> --status VERIFIED --summary ...' before committing."
        )
    if (cur or not allow_no_verify) and status != "VERIFIED":
        short = tree_sha[:12] if tree_sha else "<unset>"
        fail(
            f"no VERIFIED E2E receipt recorded for TREE_PRE_BUILD ({short}); "
            "run 'scripts/triad verify --e2e --ledger <LEDGER_DIR> --name <label> -- <cmd>' before code review "
            "(or pass --defer-e2e-to-qa for staging/deployed services / --allow-no-e2e for non-E2E exceptions)."
        )
    return cur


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
