"""Revert auditing against target git repository history for external delivery-ledger.tsv."""

import fcntl
import json
import os
import re
import tempfile

from .triad_ledger import _ledger_paths, _read_ledger_rows_or_fail
from .triad_state import SKILL_DIR, fail, path_inside, run_git

REVERT_SHA_RE = re.compile(r"^This reverts commit ([0-9a-fA-F]{7,64})(?:\.|,\s+reversing\b.*)?\s*$", re.M)


def _split_eol(raw_ln):
    eol = b"\r\n" if raw_ln.endswith(b"\r\n") else (b"\n" if raw_ln.endswith(b"\n") else b"")
    return (raw_ln[:-len(eol)] if eol else raw_ln), eol


def cmd_audit_escapes(args):
    repo_dir = os.path.realpath(args.repo_dir)
    if not os.path.isdir(repo_dir):
        fail(f"repository directory not found: {args.repo_dir}")
    chk = run_git(repo_dir, ["rev-parse", "--git-dir"], quiet_stderr=True)
    if chk.returncode != 0:
        fail(f"not a git repository: {repo_dir}")

    repo_name = args.repo or os.path.basename(repo_dir.rstrip(os.sep))
    raw_lf, ledger_file = _ledger_paths(args.ledger_file)
    if args.update and path_inside(ledger_file, SKILL_DIR):
        fail(f"refusing to modify ledger inside skill directory ({SKILL_DIR})")

    rows = [r for r in _read_ledger_rows_or_fail(raw_lf) if (r.get("repo") or "").strip() == repo_name]
    resolved = {}
    missing_shas = []
    for r in rows:
        raw_sha = (r.get("commit_sha") or "").strip()
        if not re.fullmatch(r"[0-9a-fA-F]{7,64}", raw_sha):
            continue
        res = run_git(repo_dir, ["rev-parse", "--verify", f"{raw_sha}^{{commit}}"], quiet_stderr=True)
        if res.returncode != 0 or not res.stdout.strip():
            missing_shas.append(raw_sha)
            continue
        resolved[raw_sha] = res.stdout.strip().lower()

    reverted_full = {}
    if resolved:
        log_res = run_git(repo_dir, ["log", "--all", "--grep=This reverts commit", "--format=%H%x1f%B%x1e"])
        if log_res.returncode != 0:
            fail(f"git log failed while auditing reverts in {repo_dir} (rc={log_res.returncode})")
        target_fulls = set(resolved.values())
        max_target_len = max(len(t) for t in target_fulls)
        for rec in log_res.stdout.split("\x1e"):
            rec = rec.strip()
            if not rec or "\x1f" not in rec:
                continue
            rev_sha, rev_body = rec.split("\x1f", 1)
            rev_sha = rev_sha.strip().lower()
            for m in REVERT_SHA_RE.finditer(rev_body):
                tok = m.group(1).lower()
                if tok in target_fulls:
                    tf = tok
                elif len(tok) < max_target_len and any(t.startswith(tok) for t in target_fulls):
                    r_tok = run_git(repo_dir, ["rev-parse", "--verify", "--quiet", f"{tok}^{{commit}}"], quiet_stderr=True)
                    tf = r_tok.stdout.strip().lower() if r_tok.returncode == 0 else ""
                else:
                    continue
                if not tf or tf not in target_fulls or tf == rev_sha:
                    continue
                anc = run_git(repo_dir, ["merge-base", "--is-ancestor", tf, rev_sha], quiet_stderr=True)
                if anc.returncode == 0:
                    reverted_full[tf] = rev_sha
                elif anc.returncode != 1:
                    fail(f"git merge-base failed comparing {tf[:10]} and {rev_sha[:10]} (rc={anc.returncode})")

    audited_canon = set(resolved.values())
    reverted_canon = {full for full in audited_canon if full in reverted_full}
    clean_canon = audited_canon - reverted_canon
    reverted_raw = sorted({raw for raw, full in resolved.items() if full in reverted_full})
    updated_rows = 0

    if args.update and reverted_raw and os.path.isfile(ledger_file):
        lock_file = os.path.join(os.path.dirname(ledger_file), ".delivery-ledger.lock")
        repo_b = repo_name.encode("utf-8")
        reverted_b = {s.encode("utf-8") for s in reverted_raw}
        with open(lock_file, "a+") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                orig_mode = os.stat(ledger_file).st_mode & 0o777
                with open(ledger_file, "rb") as fh:
                    all_lines = fh.readlines()
                out_lines = []
                if all_lines:
                    h_body, _ = _split_eol(all_lines[0])
                    h_cols = [c.strip() for c in h_body.split(b"\t")]
                    try:
                        repo_i, esc_i, sha_i = h_cols.index(b"repo"), h_cols.index(b"escaped_or_reverted"), h_cols.index(b"commit_sha")
                    except ValueError:
                        fail(f"ledger TSV header missing required columns for --update: {ledger_file}")
                    need_cols = max(repo_i, esc_i, sha_i) + 1
                    out_lines.append(all_lines[0])
                    for raw_ln in all_lines[1:]:
                        body, eol = _split_eol(raw_ln)
                        cols = body.split(b"\t")
                        if len(cols) >= need_cols and cols[repo_i].strip() == repo_b and cols[sha_i].strip() in reverted_b and cols[esc_i].strip() != b"yes":
                            cols[esc_i] = b"yes"
                            updated_rows += 1
                            raw_ln = b"\t".join(cols) + eol
                        out_lines.append(raw_ln)
                if updated_rows > 0:
                    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ledger_file), prefix=".ledger.", suffix=".tmp")
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.writelines(out_lines)
                            fh.flush()
                            os.fsync(fh.fileno())
                        os.chmod(tmp, orig_mode)
                        os.replace(tmp, ledger_file)
                    finally:
                        if os.path.exists(tmp):
                            try:
                                os.unlink(tmp)
                            except OSError:
                                pass
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    payload = {
        "REPO": repo_name, "LEDGER_FILE": ledger_file,
        "AUDITED_COMMITS": len(audited_canon), "REVERTED_COUNT": len(reverted_canon),
        "REVERTED_SHAS": reverted_raw, "CLEAN_IN_REPO_COUNT": len(clean_canon),
        "MISSING_IN_REPO_COUNT": len(missing_shas), "UPDATED_ROWS": updated_rows,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"AUDIT_ESCAPES: repo={repo_name} audited={len(audited_canon)} reverted={len(reverted_canon)} "
            f"clean={len(clean_canon)} missing={len(missing_shas)} updated={updated_rows}"
        )
        if reverted_raw:
            print(f"  reverted_shas={reverted_raw}")
