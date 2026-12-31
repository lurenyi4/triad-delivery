"""External 17-column delivery ledger recording, repo feedforward, and stats."""

import collections
import csv
import datetime
import json
import os
import re
import stat
import statistics

from .triad_compat import expand_user_path, file_lock, is_link_or_reparse, strip_trailing_sep
from .triad_evidence import resolve_ledger_artifact_and_notes
from .triad_receipts import derive_verify_status
from .triad_state import (
    LEDGER_HEADER, SKILL_DIR,
    active_e2e_policy, check_candidate_live_consistent, emit_kv_or_json, fail, ledger_lock, load_state, mutate_state,
    path_inside, read_state_unlocked, resolve_ledger, run_git, write_state_unlocked,
)

STAGE_SUFFIX_RE = re.compile(r"^([a-z0-9-]+)_(r[1-9]\d*_(?:full|onto|goal)|full|foc|onto|plan|goal)$")
SEAT_KEY_RE = re.compile(r"^[a-z0-9-]+(?:_(?:r[1-9]\d*_(?:full|onto|goal)|full|foc|onto|plan|goal))?$")


def sanitize_tsv(val):
    return re.sub(r"[\t\r\n]+", " ", str(val)).strip()


def _validate_int_or_unknown(val, flag_name):
    s = str(val).strip()
    if s == "unknown" or re.fullmatch(r"\d+", s):
        return s
    fail(f"{flag_name} must be a non-negative integer or 'unknown', got: {val}")


def _parse_rejected_findings(raw):
    """Parse rejected_ext_findings ('22', 'unknown', or 'codex_r1_full=3,neon=1')."""
    s = str(raw or "").strip()
    if not s or s == "unknown":
        return None, {}, {}
    plain = _to_int_opt(s)
    if plain is not None:
        return plain, {}, {}
    total = 0
    seat_counts, stage_counts = {}, {}
    parts = re.split(r"[,+]", s)
    if not parts:
        return None, {}, {}
    for raw_part in parts:
        part = raw_part.strip()
        if not part or "=" not in part:
            return None, {}, {}
        k_raw, v_raw = part.split("=", 1)
        k = k_raw.strip().lower()
        vi = _to_int_opt(v_raw)
        if not k or vi is None or not SEAT_KEY_RE.fullmatch(k):
            return None, {}, {}
        total += vi
        m = STAGE_SUFFIX_RE.match(k)
        if m:
            stage_counts[k] = stage_counts.get(k, 0) + vi
            base = m.group(1)
        else:
            base = k
        if vi > 0:
            seat_counts[base] = seat_counts.get(base, 0) + vi
    return total, seat_counts, stage_counts


def _validate_rejected(val):
    s = str(val).strip()
    if s == "unknown" or re.fullmatch(r"\d+", s):
        return s
    tot, _, _ = _parse_rejected_findings(s)
    if tot is not None:
        return s
    fail(
        "--rejected must be a non-negative integer, 'unknown', or comma-separated seat/stage counts "
        f"(e.g. codex=4,neon=1 or codex_r1_full=3,codex_r2_full=1), got: {val}"
    )


def _to_int(val, default=0):
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return default


def _to_int_opt(val):
    s = str(val or "").strip()
    return int(s) if re.fullmatch(r"\d+", s) else None


def _ledger_paths(explicit=""):
    raw = expand_user_path(explicit or os.environ.get("TRIAD_LEDGER_FILE") or "~/.local/state/triad-delivery/delivery-ledger.tsv")
    return raw, os.path.realpath(raw)


def _check_regular_or_missing(ledger_file):
    norm = strip_trailing_sep(ledger_file)
    try:
        st_res = os.stat(ledger_file)
    except FileNotFoundError:
        if is_link_or_reparse(norm):
            raise OSError(f"ledger path is a broken symlink: {ledger_file}")
        return False
    if not stat.S_ISREG(st_res.st_mode):
        raise OSError(f"ledger path is not a regular file: {ledger_file}")
    return True


def _read_ledger_rows(ledger_file):
    rows = []
    if not _check_regular_or_missing(ledger_file):
        return rows
    with open(ledger_file, "r", encoding="utf-8", errors="ignore", newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE):
            if row and any(isinstance(v, str) and v.strip() for v in row.values()):
                rows.append(row)
    return rows


def _read_ledger_rows_or_fail(ledger_file):
    try:
        return _read_ledger_rows(ledger_file)
    except (OSError, csv.Error) as exc:
        fail(f"failed to read ledger file {ledger_file}: {exc}")


def summarize_repo_history(repo_name, ledger_file=None):
    """Read-only summary of historical deliveries and >=2x defect classes for Step 0 feedforward."""
    raw_lf, _ = _ledger_paths(ledger_file)
    rows = [r for r in _read_ledger_rows(raw_lf) if (r.get("repo") or "").strip() == repo_name]
    defects = collections.Counter()
    weeds = 0
    for r in rows:
        weeds += _to_int(r.get("weeds_encoded"), 0)
        for dtag in {x.strip() for x in (r.get("defect_classes") or "").split(",") if x.strip() and x.strip() not in ("none", "unknown")}:
            defects[dtag] += 1
    recurring = {k: v for k, v in defects.most_common() if v >= 2}
    return {"runs": len(rows), "weeds_encoded": weeds, "recurring_defects": recurring}


def _human_e2e_waived(st, tree_pre, ro_fp):
    return bool(
        tree_pre and ro_fp and st.get("commit_sha")
        and st.get("human_e2e_skip_tree") == tree_pre
        and st.get("human_e2e_skip_ro_fp") == ro_fp
        and (st.get("human_e2e_skip_reason") or "").strip()
    )


def _derive_ledger_verify_status(ledger_dir, st, tree_pre, e2e_policy, gen_before, has_commit_sha):
    ro_fp = st.get("ro_fp_before_file", "")
    derived = derive_verify_status(
        ledger_dir, tree_pre, e2e_policy=e2e_policy, pre_build_gen=gen_before,
        qa_required=bool(st.get("qa_required", False)), ro_fp=ro_fp,
        human_e2e_waived=_human_e2e_waived(st, tree_pre, ro_fp),
        human_e2e_required=bool(st.get("human_e2e_required", False)),
    )
    if not has_commit_sha and tree_pre:
        if st.get("reviewed_tree") == tree_pre and st.get("ro_verified_tree") != tree_pre:
            return "INCONCLUSIVE", False, True
        if not check_candidate_live_consistent(st, tree_pre):
            return "INCONCLUSIVE", bool(st.get("ro_verified_tree")), True
    return derived, False, False


def cmd_record_ledger(args):
    raw_lf, ledger_file = _ledger_paths(args.ledger_file)
    if path_inside(ledger_file, SKILL_DIR):
        fail(f"refusing to write runtime delivery ledger inside skill directory ({SKILL_DIR}); use ~/.local/state/triad-delivery/delivery-ledger.tsv")
    try:
        _check_regular_or_missing(raw_lf)
    except OSError as exc:
        fail(str(exc))
    if args.weeds_encoded < 0:
        fail("--weeds-encoded must be >= 0")
    caught_raw = (args.caught or "none").strip()
    if caught_raw not in ("", "none", "unknown"):
        for raw_part in re.split(r"[,+]", caught_raw):
            part = raw_part.strip()
            if not part:
                fail(f"invalid --caught entry (empty segment): {args.caught}")
            if "=" in part:
                ck, cv = part.split("=", 1)
                if not SEAT_KEY_RE.fullmatch(ck.strip().lower()) or _to_int_opt(cv) is None:
                    fail(f"invalid --caught entry (must match seat/stage key=non-negative int): {part}")
            elif not SEAT_KEY_RE.fullmatch(part.lower()):
                fail(f"invalid --caught key (must match seat/stage key): {part}")

    task, repo, tier = args.task or "", args.repo or "", args.tier or ""
    commit_sha, verify_status = (args.commit_sha or "").strip(), args.verify_status or ""
    cr_rounds, cr_seats = args.cr_rounds, args.cr_seats
    if cr_rounds is not None and cr_rounds < 0:
        fail("--cr-rounds must be >= 0")

    ledger_dir, gen_before, tree_pre_before, e2e_policy_before, rec_sha_before, derived_verify = "", 0, "", "local_e2e", "", ""
    qa_req_before, he2e_req_before, ro_ver_before, ro_fp_before, vfp_before, rev_tree_before, has_commit_sha = False, False, "", "", "", "", False
    verify_artifact, notes_val, artifact_sig_before = (args.verify_artifact or "").strip() or "unit+e2e", args.notes or "", None
    ledger_ref = args.ledger or ("" if (task and repo) else os.environ.get("TRIAD_LEDGER", ""))
    if ledger_ref:
        ledger_dir = resolve_ledger(ledger_ref)
        st = load_state(ledger_dir)
        task = task or st.get("task_slug", "")
        repo = repo or os.path.basename(strip_trailing_sep(st.get("repo_dir", "")))
        tier = tier or st.get("tier", "standard")
        recorded_sha = (st.get("commit_sha") or "").strip()
        rec_sha_before = recorded_sha
        if recorded_sha and commit_sha.lower() in ("none", "unknown"):
            fail(f"cannot override recorded commit_sha ({recorded_sha[:10]}) with placeholder '{commit_sha}'")
        commit_sha = commit_sha or recorded_sha or "none"
        has_commit_sha = bool(recorded_sha)
        tree_pre, gen_before = st.get("tree_pre_build", ""), st.get("pre_build_gen", 0)
        tree_pre_before = tree_pre
        e2e_policy_before = active_e2e_policy(st, tree_pre)
        qa_req_before = bool(st.get("qa_required", False))
        he2e_req_before = bool(st.get("human_e2e_required", False))
        ro_ver_before = st.get("ro_verified_tree", "")
        ro_fp_before = st.get("ro_fp_before_file", "")
        vfp_before = st.get("verified_fp_file", "")
        rev_tree_before = st.get("reviewed_tree", "")

        derived_verify, ro_drifted, live_inconsistent = _derive_ledger_verify_status(
            ledger_dir, st, tree_pre, e2e_policy_before, gen_before, has_commit_sha,
        )
        if ro_drifted:
            mutate_state(ledger_dir, lambda s: s.update({"ro_verified_tree": ""}) if s.get("pre_build_gen", 0) == gen_before and (not ro_fp_before or s.get("ro_fp_before_file") == ro_fp_before) else None)
            ro_ver_before = ""
        if not verify_status:
            verify_status = derived_verify
        elif verify_status == "VERIFIED" and derived_verify != "VERIFIED":
            fail(f"cannot record --verify-status VERIFIED: current TREE_PRE_BUILD derives {derived_verify} from verify-receipts.json (run 'scripts/triad verify' first or pass --verify-status {derived_verify}).")
        verify_artifact, notes_val, artifact_sig_before = resolve_ledger_artifact_and_notes(
            ledger_dir, st, tree_pre, e2e_policy_before, gen_before, ro_fp_before,
            _human_e2e_waived(st, tree_pre, ro_fp_before), args.verify_artifact or "", args.notes or "",
            live_inconsistent=live_inconsistent,
        )

        if commit_sha not in ("", "none", "unknown"):
            git_target = st["worktree_dir"] if os.path.isdir(st.get("worktree_dir", "")) else st.get("repo_dir", "")
            c_res = run_git(git_target, ["rev-parse", "--verify", f"{commit_sha}^{{commit}}"], quiet_stderr=True)
            if c_res.returncode != 0 or not c_res.stdout.strip():
                fail(f"commit_sha ({commit_sha}) is not a valid commit in target repository")
            commit_sha = c_res.stdout.strip()
            if recorded_sha and commit_sha.lower() != recorded_sha.lower():
                fail(f"commit_sha ({commit_sha[:10]}) does not match recorded state commit_sha ({recorded_sha[:10]})")
            if verify_status == "VERIFIED":
                ct_res = run_git(git_target, ["rev-parse", "--verify", f"{commit_sha}^{{tree}}"], quiet_stderr=True)
                if ct_res.returncode != 0 or ct_res.stdout.strip() != tree_pre:
                    fail(
                        f"commit_sha ({commit_sha}) tree does not match verified TREE_PRE_BUILD ({tree_pre[:12]}); "
                        "cannot attribute VERIFIED receipt to an unrelated commit."
                    )

        prepared = st.get("prepared_rounds", [])
        recorded_rounds = len(prepared) if prepared else _to_int(st.get("last_prepared_round"), 0)
        if cr_rounds is None:
            cr_rounds = recorded_rounds
        elif cr_rounds < recorded_rounds:
            fail(f"--cr-rounds ({cr_rounds}) is lower than prepared CR rounds recorded in state.json ({recorded_rounds})")

        if cr_seats is None:
            cr_seats = "0" if cr_rounds == 0 else "unknown"

    if not task or not repo:
        fail("provide --ledger <LEDGER_DIR> (or TRIAD_LEDGER env) or explicit --task and --repo")
    if not verify_status:
        fail("provide --verify-status VERIFIED|PENDING|INCONCLUSIVE (or pass --ledger to derive from verify-receipts.json)")
    tier = tier or "standard"
    commit_sha = commit_sha or "none"
    cr_rounds = 0 if cr_rounds is None else cr_rounds
    cr_seats_default = "0" if cr_rounds == 0 else "unknown"
    cr_seats_val = _validate_int_or_unknown(cr_seats_default if cr_seats is None else cr_seats, "--cr-seats")
    rejected_val = _validate_rejected(args.rejected)

    os.makedirs(os.path.dirname(ledger_file), exist_ok=True)
    lock_file = os.path.join(os.path.dirname(ledger_file), ".delivery-ledger.lock")
    row_fields = [
        datetime.date.today().isoformat(), task, repo, tier, str(cr_rounds), cr_seats_val,
        args.breaker, args.caught or "none", rejected_val, verify_status, verify_artifact,
        args.defects or "none", args.refs_opened or "none", str(args.weeds_encoded),
        args.escaped, commit_sha, notes_val,
    ]
    line = "\t".join(sanitize_tsv(f) for f in row_fields) + "\n"

    def _append_tsv():
        need_header = (not os.path.exists(ledger_file)) or os.path.getsize(ledger_file) == 0
        with open(ledger_file, "a", encoding="utf-8") as fh:
            if need_header:
                fh.write(LEDGER_HEADER)
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())

    with file_lock(lock_file):
        if ledger_dir:
            with ledger_lock(ledger_dir):
                cur_st = read_state_unlocked(ledger_dir)
                cur_e2e_policy = active_e2e_policy(cur_st, tree_pre_before)
                if (
                    cur_st.get("pre_build_gen", 0) != gen_before
                    or cur_st.get("tree_pre_build", "") != tree_pre_before
                    or cur_e2e_policy != e2e_policy_before
                    or bool(cur_st.get("qa_required", False)) != qa_req_before
                    or bool(cur_st.get("human_e2e_required", False)) != he2e_req_before
                    or cur_st.get("ro_verified_tree", "") != ro_ver_before
                    or cur_st.get("ro_fp_before_file", "") != ro_fp_before
                    or cur_st.get("verified_fp_file", "") != vfp_before
                    or cur_st.get("reviewed_tree", "") != rev_tree_before
                    or (cur_st.get("commit_sha") or "").strip() != rec_sha_before
                ):
                    fail("task verification/commit state changed while waiting to record ledger; retry record-ledger.")
                cur_derived, cur_ro_drifted, cur_live_inc = _derive_ledger_verify_status(
                    ledger_dir, cur_st, tree_pre_before, cur_e2e_policy, gen_before, has_commit_sha,
                )
                if cur_ro_drifted and cur_st.get("ro_verified_tree"):
                    cur_st["ro_verified_tree"] = ""
                    write_state_unlocked(ledger_dir, cur_st)
                if cur_derived != derived_verify:
                    fail("task verification/commit state changed while waiting to record ledger; retry record-ledger.")
                _, _, cur_art_sig = resolve_ledger_artifact_and_notes(
                    ledger_dir, cur_st, tree_pre_before, cur_e2e_policy, gen_before, ro_fp_before,
                    _human_e2e_waived(cur_st, tree_pre_before, ro_fp_before), args.verify_artifact or "", args.notes or "",
                    live_inconsistent=cur_live_inc,
                )
                if cur_art_sig != artifact_sig_before:
                    fail("task verification/commit state changed while waiting to record ledger; retry record-ledger.")
                _append_tsv()
                cur_st["ledger_recorded"] = True
                cur_st["ledger_recorded_sha"] = commit_sha
                write_state_unlocked(ledger_dir, cur_st)
        else:
            _append_tsv()

    emit_kv_or_json(
        {"LEDGER_FILE": ledger_file, "COMMIT_SHA": commit_sha, "VERIFY_STATUS": verify_status, "VERIFY_ARTIFACT": verify_artifact, "CR_ROUNDS": cr_rounds, "CR_SEATS": cr_seats_val, "RECORDED": True},
        args.json,
    )


def _parse_caught_blockers(raw):
    """Parse numeric ('neon=2,codex_r1_full=1,codex_foc=0') and v1 presence ('neon+codex+ds') formats."""
    s = str(raw or "").strip()
    if not s or s in ("none", "unknown"):
        return {}, set(), {}
    model_counts, model_present, stage_counts = {}, set(), {}
    for part in re.split(r"[,+]", s):
        part = part.strip()
        if not part or part in ("none", "unknown"):
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            k, vi = k.strip().lower(), _to_int_opt(v)
            if not k or vi is None:
                continue
            m = STAGE_SUFFIX_RE.match(k)
            if m:
                stage_counts[k] = stage_counts.get(k, 0) + vi
                base = m.group(1)
            else:
                base = k
            if vi > 0:
                model_counts[base] = model_counts.get(base, 0) + vi
                model_present.add(base)
        else:
            m = STAGE_SUFFIX_RE.match(part.lower())
            model_present.add(m.group(1) if m else part.lower())
    return model_counts, model_present, stage_counts


def cmd_stats(args):
    raw_lf, ledger_file = _ledger_paths(args.ledger_file)
    rows = _read_ledger_rows_or_fail(raw_lf)
    if args.repo:
        rows = [r for r in rows if (r.get("repo") or "").strip() == args.repo]
    excluded_repos = sorted({
        x.strip()
        for raw_ex in (getattr(args, "exclude_repo", None) or [])
        for x in str(raw_ex).split(",")
        if x.strip()
    })
    if excluded_repos:
        ex_set = set(excluded_repos)
        rows = [r for r in rows if (r.get("repo") or "").strip() not in ex_set]
    if args.era == "v2":
        rows = [r for r in rows if (r.get("refs_opened") or "").strip() != "v1-legacy"]
    elif args.era == "v1":
        rows = [r for r in rows if (r.get("refs_opened") or "").strip() == "v1-legacy"]

    total = len(rows)
    v1_runs = v2_runs = cr_runs = breaker_count = cr_breaker_count = 0
    rejected_total = cr_rejected_total = cr_rejected_known_runs = rejected_unknown_runs = weeds_total = 0
    by_tier, verify_status, verify_artifacts, escaped_counts = (collections.Counter() for _ in range(4))
    seat_catch_runs, seat_catch_counts, stage_catch_counts, defect_counts, refs_counts = (collections.Counter() for _ in range(5))
    seat_rejected_counts, stage_rejected_counts = collections.Counter(), collections.Counter()
    cr_rounds_all, cr_seats_all = [], []

    for r in rows:
        refs_raw = (r.get("refs_opened") or "").strip()
        if refs_raw == "v1-legacy":
            v1_runs += 1
        else:
            v2_runs += 1
            for ref in {x.strip() for x in refs_raw.split(",") if x.strip() and x.strip() not in ("none", "unknown")}:
                refs_counts[ref] += 1

        by_tier[(r.get("tier") or "").strip() or "unknown"] += 1
        verify_status[(r.get("verify_status") or "").strip() or "unknown"] += 1
        verify_artifacts[(r.get("verify_artifact_type") or "").strip() or "unknown"] += 1
        escaped_counts[(r.get("escaped_or_reverted") or "").strip() or "unknown"] += 1

        for dtag in {x.strip() for x in (r.get("defect_classes") or "").split(",") if x.strip() and x.strip() not in ("none", "unknown")}:
            defect_counts[dtag] += 1

        c_counts, c_present, s_counts = _parse_caught_blockers(r.get("caught_blockers"))
        seat_catch_runs.update(c_present)
        seat_catch_counts.update(c_counts)
        stage_catch_counts.update(s_counts)

        rnds = _to_int(r.get("cr_rounds"), 0)
        seats_opt = _to_int_opt(r.get("cr_seats"))
        has_breaker = (r.get("breaker") or "none").strip() not in ("", "none")
        rej_opt, rej_seats, rej_stages = _parse_rejected_findings(r.get("rejected_ext_findings"))
        if has_breaker:
            breaker_count += 1
        if rej_opt is not None:
            rejected_total += rej_opt
            seat_rejected_counts.update(rej_seats)
            stage_rejected_counts.update(rej_stages)
        else:
            rejected_unknown_runs += 1
        if rnds > 0:
            cr_runs += 1
            cr_rounds_all.append(rnds)
            if seats_opt is not None and seats_opt > 0:
                cr_seats_all.append(seats_opt)
            if has_breaker:
                cr_breaker_count += 1
            if rej_opt is not None:
                cr_rejected_total += rej_opt
                cr_rejected_known_runs += 1
        weeds_total += _to_int(r.get("weeds_encoded"), 0)

    known_escaped = escaped_counts.get("yes", 0) + escaped_counts.get("no", 0)
    recurring_defects = {k: v for k, v in defect_counts.most_common() if v >= 2}
    summary = {
        "ledger_file": ledger_file, "repo_filter": args.repo or None, "excluded_repos": excluded_repos, "era_filter": args.era,
        "total_runs": total, "v2_runs": v2_runs, "v1_migrated_runs": v1_runs, "cr_runs": cr_runs,
        "by_tier": dict(sorted(by_tier.items())),
        "median_cr_rounds": statistics.median(cr_rounds_all) if cr_rounds_all else 0,
        "median_cr_seats": statistics.median(cr_seats_all) if cr_seats_all else 0,
        "breaker_count": breaker_count, "cr_breaker_count": cr_breaker_count,
        "breaker_rate": round(cr_breaker_count / cr_runs, 3) if cr_runs else 0.0,
        "seat_catch_runs": dict(seat_catch_runs.most_common()),
        "seat_catch_counts_v2": dict(seat_catch_counts.most_common()),
        "stage_catch_counts_v2": dict(stage_catch_counts.most_common()),
        "seat_rejected_counts_v2": dict(seat_rejected_counts.most_common()),
        "stage_rejected_counts_v2": dict(stage_rejected_counts.most_common()),
        "total_rejected_ext_findings": rejected_total, "cr_rejected_ext_findings": cr_rejected_total,
        "rejected_unknown_runs": rejected_unknown_runs,
        "avg_rejected_per_cr_run": round(cr_rejected_total / cr_rejected_known_runs, 3) if cr_rejected_known_runs else 0.0,
        "recurring_defect_classes": recurring_defects,
        "refs_opened_counts": dict(refs_counts.most_common()),
        "verify_status_counts": dict(sorted(verify_status.items())),
        "verify_artifact_counts": dict(sorted(verify_artifacts.items())),
        "total_weeds_encoded": weeds_total,
        "escaped_or_reverted_counts": dict(sorted(escaped_counts.items())),
        "escaped_rate_known": round(escaped_counts.get("yes", 0) / known_escaped, 3) if known_escaped else None,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return
    scope_lbl = f" repo={args.repo}" if args.repo else ""
    if excluded_repos:
        scope_lbl += f" exclude={','.join(excluded_repos)}"
    print(
        f"DELIVERY_STATS:{scope_lbl} total_runs={total} (v2={v2_runs}, v1={v1_runs}) cr_runs={cr_runs} "
        f"median_rounds={summary['median_cr_rounds']} median_seats={summary['median_cr_seats']} "
        f"breaker={cr_breaker_count}/{cr_runs} avg_rejected={summary['avg_rejected_per_cr_run']} "
        f"(unknown={rejected_unknown_runs}) weeds_encoded={weeds_total} escaped_yes={escaped_counts.get('yes', 0)}/{known_escaped}"
    )
    if total > 0:
        print(f"  by_tier={summary['by_tier']} seat_catch_runs={summary['seat_catch_runs']}")
        if stage_catch_counts:
            print(f"  stage_catch_counts_v2={summary['stage_catch_counts_v2']}")
        if seat_rejected_counts:
            print(f"  seat_rejected_counts_v2={summary['seat_rejected_counts_v2']}")
        if stage_rejected_counts:
            print(f"  stage_rejected_counts_v2={summary['stage_rejected_counts_v2']}")
        if recurring_defects:
            top_d = dict(list(recurring_defects.items())[:8])
            print(f"  recurring_defects(>=2x)={top_d}")
        if refs_counts:
            print(f"  refs_opened={summary['refs_opened_counts']}")
        print(f"  verify_status={summary['verify_status_counts']} artifacts={summary['verify_artifact_counts']}")
