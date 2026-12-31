"""Step 2 CLI commands: pre-build, verify (--repro), hygiene, post-build, and snapshot-pre-fix."""

import json
import os
import shlex
import signal
import subprocess
import sys
import time

from .human_e2e_contract import check_no_open_human_e2e_dispatches
from .triad_receipts import (
    check_blocking_receipts, invalidate_receipts_for_tree, load_receipts, make_receipt, receipt_kind,
    repro_blocked, save_receipts, validate_persistent_artifact, validate_verify_args,
)
from .triad_state import (
    BUILD_AND_REVIEW_EPHEMERAL_KEYS, HARD_HYGIENE_TEST_SMELLS, HARD_HYGIENE_WEEDS, HYGIENE_PY, LIFECYCLE_SH,
    MAX_LOCAL_AUTO_ROUNDS, REVIEW_EPHEMERAL_KEYS, SNAPSHOT_PY, active_adopted_ext_reviewers, active_e2e_policy, advance_local_closing,
    allocate_post_build_paths, check_frozen_ro_live, check_pre_freeze_tree_drift, check_round_breaker,
    clean_git_env, cycle_prefix, emit_kv_or_json, enforce_frozen_ro, fail, is_link_or_reparse,
    kill_process_group_or_proc, ledger_lock, load_state, mutate_state, next_fresh_path, norm_rc, parse_kv_lines,
    prepare_verify_cmd, read_state_unlocked, require_bash, require_no_active_adopted_ext, require_uncommitted, resolve_e2e_policy,
    resolve_ledger, revoke_ro_if_drifted_unlocked, run_capture, run_git, same_regular_files, validate_batch,
    verify_pre_freeze_tree, write_state_unlocked,
)


def cmd_pre_build(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    require_uncommitted(st, "pre-build")
    require_no_active_adopted_ext(st, "pre-build")
    check_no_open_human_e2e_dispatches(ledger_dir, st, "pre-build")
    rnd = args.round if args.round is not None else st["round"]
    if rnd < 1:
        fail("--round must be >= 1")
    last_prep = st.get("last_prepared_round", 0)
    check_round_breaker(rnd, last_prep, st, args.allow_after_breaker, args.local_closing)
    batch = validate_batch(args.batch if args.batch is not None else st.get("batch", ""))
    ext_rnd = st.get("ext_round", 1)
    batch_used = bool(batch) and any(r.split(":", 1)[0] == batch for r in st.get("prepared_rounds", []))
    if args.batch is not None and (args.round == 1 or batch != st.get("batch", "")):
        if not batch or batch_used:
            fail(f"--batch '{batch}' is empty or already prepared; pass a fresh non-empty --batch <tag>.")
    if bool(batch) and not batch_used and args.round != 1 and (last_prep > 0 or st.get("gpt_base_tree")):
        fail("changing/pending --batch requires Controlled Reset ('--round 1 --batch <tag>').")
    is_reset = (
        args.round == 1 and bool(batch) and not batch_used
        and (args.batch is not None or st["round"] > 1 or last_prep > 0 or bool(st.get("gpt_base_tree")))
    )
    if last_prep > 0 and not is_reset and rnd <= last_prep:
        fail(f"round {rnd} <= last_prepared_round ({last_prep}) already prepared; run 'snapshot-pre-fix --from-reviewed' (or pass '--round 1 --batch <tag>' to reset).")
    b_pfx = cycle_prefix(batch, ext_rnd)
    report_path = next_fresh_path(ledger_dir, f"clean-pre{b_pfx}-r{rnd}", ".md")

    res = run_capture([require_bash(), LIFECYCLE_SH, "pre-build", st["worktree_dir"], st["worktree_base_sha"], st["allowed_files_file"], report_path], env=clean_git_env())
    if res.returncode != 0:
        sys.exit(norm_rc(res.returncode))
    kv = parse_kv_lines(res.stdout)
    tree_pre = kv.get("TREE_PRE_BUILD", "")
    if not tree_pre:
        fail("cr-lifecycle.sh pre-build did not emit TREE_PRE_BUILD")

    consumed_tree = st.get("pre_fix_consumed_tree", "")
    if rnd > 1 and consumed_tree and tree_pre != consumed_tree:
        fail("stale PRE_FIX_TREE was already consumed in a prior round, and worktree changed. Run 'scripts/triad snapshot-pre-fix --ledger <LEDGER_DIR> --from-reviewed' to anchor fix-delta to the prior reviewed tree (or reset via 'pre-build --round 1 --batch <tag>').")

    def _upd(s):
        require_uncommitted(s, "pre-build")
        require_no_active_adopted_ext(s, "pre-build")
        check_no_open_human_e2e_dispatches(ledger_dir, s, "pre-build")
        s["round"], s["batch"] = rnd, batch
        advance_local_closing(s, rnd, args.local_closing, args.allow_after_breaker)
        s["pre_build_gen"], s["tree_pre_build"], s["verify_attempts"] = s.get("pre_build_gen", 0) + 1, tree_pre, {}
        s["last_reviewed_tree"] = s.get("reviewed_tree") or s.get("last_reviewed_tree") or ""
        for k in BUILD_AND_REVIEW_EPHEMERAL_KEYS:
            if k != "tree_pre_build":
                s[k] = ""
        if rnd == 1 and (is_reset or not s.get("gpt_base_tree")):
            for k in ("pre_fix_tree", "pre_fix_consumed_tree", "last_reviewed_tree"):
                s[k] = ""
            if is_reset:
                s["gpt_base_tree"] = ""
            s["last_prepared_round"], s["local_closing_limit"] = 0, MAX_LOCAL_AUTO_ROUNDS

    mutate_state(ledger_dir, _upd)
    emit_kv_or_json({"ROUND": rnd, "BATCH": batch, "TREE_PRE_BUILD": tree_pre, "PRE_BUILD_REPORT": report_path}, args.json)


def _raise_sigterm(_signum, _frame):
    raise SystemExit(143)


def _run_verify_cmd(cmd_tokens, worktree_dir, log_path, timeout):
    if not worktree_dir or is_link_or_reparse(worktree_dir) or not os.path.isdir(worktree_dir):
        fail(f"refusing symlinked/junctioned or invalid worktree_dir: {worktree_dir}")
    t0, timed_out, proc, prev_term = time.monotonic(), False, None, None
    if hasattr(os, "killpg") and hasattr(signal, "SIGTERM") and signal.getsignal(signal.SIGTERM) != signal.SIG_IGN:
        try:
            prev_term = signal.signal(signal.SIGTERM, _raise_sigterm)
        except ValueError:
            prev_term = None
    try:
        env = clean_git_env()
        run_cmd = prepare_verify_cmd(cmd_tokens, env, cwd=worktree_dir)
        pkw = {"start_new_session": True} if hasattr(os, "killpg") else {}
        with open(log_path, "wb") as lf:
            proc = subprocess.Popen(run_cmd, cwd=worktree_dir, env=env, stdout=lf, stderr=subprocess.STDOUT, **pkw)
            rc = norm_rc(proc.wait(timeout=timeout))
    except subprocess.TimeoutExpired:
        if prev_term is not None:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if proc is not None:
            kill_process_group_or_proc(proc)
        timed_out, rc = True, 124
    except OSError as exc:
        fail(f"verification command failed to launch: {exc}")
    except BaseException:
        if prev_term is not None:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if proc is not None and (hasattr(os, "killpg") or proc.poll() is None):
            kill_process_group_or_proc(proc)
        raise
    finally:
        if prev_term is not None:
            signal.signal(signal.SIGTERM, prev_term)
    dur = round(time.monotonic() - t0, 2)
    try:
        with open(log_path, "r", encoding="utf-8", errors="ignore") as lfh:
            raw_log = lfh.read()
    except OSError:
        raw_log = ""
    return rc, dur, timed_out, "\n".join(raw_log.splitlines()[-40:])[-4096:]


def _unlink_quiet(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _attempt_key(tree_pre, gen_before, kind, name):
    return f"{tree_pre}:{gen_before}:{kind}:{name}"


def _mark_verify_started(ledger_dir, tree_pre, gen_before, kind="", name=""):
    with ledger_lock(ledger_dir):
        cur_st = read_state_unlocked(ledger_dir)
        if kind != "qa":
            require_no_active_adopted_ext(cur_st, "verify")
        if cur_st.get("pre_build_gen", 0) != gen_before or cur_st.get("tree_pre_build") != tree_pre:
            fail(f"pre-build state changed before verification (gen {gen_before}->{cur_st.get('pre_build_gen', 0)}); re-run pre-build and verify.")
        attempt_id = None
        dirty = not cur_st.get("verify_started")
        if dirty:
            cur_st["verify_started"] = True
        if kind and name and kind != "qa":
            attempt_id = int(cur_st.get("verify_attempt_seq", 0)) + 1
            cur_st["verify_attempt_seq"] = attempt_id
            attempts = dict(cur_st.get("verify_attempts") or {})
            attempts[_attempt_key(tree_pre, gen_before, kind, name)] = attempt_id
            cur_st["verify_attempts"] = attempts
            dirty = True
            items, changed = load_receipts(ledger_dir), False
            for i, r in enumerate(items):
                if r.get("tree") == tree_pre and r.get("pre_build_gen", 0) == gen_before and receipt_kind(r) == kind and r.get("name") == name and r.get("status") != "NOT_VERIFIED":
                    items[i] = make_receipt(name, "command", tree_pre, cur_st["round"], "INCONCLUSIVE", -1, 0.0, summary="retry in progress / did not complete", kind=kind, gen=gen_before)
                    changed = True
            if changed:
                save_receipts(ledger_dir, items)
        if dirty:
            write_state_unlocked(ledger_dir, cur_st)
        return attempt_id


def _save_verified_receipt_checked(ledger_dir, tree_pre, gen_before, name, receipt, expected_ro_fp="", expected_ro_verified=None, attempt_id=None):
    with ledger_lock(ledger_dir):
        cur_st = read_state_unlocked(ledger_dir)
        require_uncommitted(cur_st, "verify")
        kind = receipt_kind(receipt)
        if kind != "qa":
            require_no_active_adopted_ext(cur_st, "verify")
        if cur_st.get("pre_build_gen", 0) != gen_before or cur_st.get("tree_pre_build") != tree_pre:
            revoke_ro_if_drifted_unlocked(ledger_dir, cur_st)
            fail(f"pre-build state changed during verification (gen {gen_before}->{cur_st.get('pre_build_gen', 0)}); stale receipt discarded. Re-run pre-build and verify.")
        if expected_ro_fp is not None and cur_st.get("ro_fp_before_file", "") != expected_ro_fp:
            revoke_ro_if_drifted_unlocked(ledger_dir, cur_st)
            fail("RO state changed during verification; stale receipt discarded. Re-run verify-ro and verify.")
        if expected_ro_verified is not None and cur_st.get("ro_verified_tree", "") != expected_ro_verified:
            fail("RO verification state changed during --qa verification; stale receipt discarded. Re-run verify-ro and verify --qa.")
        dirty = False
        if kind != "qa":
            akey = _attempt_key(tree_pre, gen_before, kind, name)
            attempts = dict(cur_st.get("verify_attempts") or {})
            if attempt_id is not None:
                latest = attempts.get(akey)
                if latest != attempt_id:
                    fail(f"superseded verification attempt for '{name}' (attempt {attempt_id} != latest {latest}); stale receipt discarded.")
            else:
                seq = int(cur_st.get("verify_attempt_seq", 0)) + 1
                cur_st["verify_attempt_seq"] = seq
                attempts[akey] = seq
                cur_st["verify_attempts"] = attempts
                dirty = True
        items = load_receipts(ledger_dir)
        if kind != "qa":
            items = [r for r in items if not (r.get("tree") == tree_pre and r.get("pre_build_gen", 0) == gen_before and receipt_kind(r) == kind and r.get("name") == name)]
        items.append(receipt)
        if not cur_st.get("verify_started"):
            cur_st["verify_started"] = dirty = True
        if kind == "qa" and not cur_st.get("qa_required"):
            cur_st["qa_required"] = dirty = True
        if kind == "e2e" and expected_ro_fp:
            check_no_open_human_e2e_dispatches(ledger_dir, cur_st, "verify --e2e")
            if cur_st.get("ro_verified_tree"):
                cur_st["ro_verified_tree"] = ""
                dirty = True
        if dirty:
            write_state_unlocked(ledger_dir, cur_st)
        save_receipts(ledger_dir, items)


def _snapshot_live_tree(worktree_dir):
    snap_res = run_capture([sys.executable, "-B", SNAPSHOT_PY, "tree", worktree_dir], env=clean_git_env())
    if snap_res.returncode != 0 or not snap_res.stdout.strip():
        fail("failed to snapshot worktree tree before verification")
    return snap_res.stdout.strip()


def cmd_verify(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    is_qa = bool(getattr(args, "qa", False))
    name, cmd_tokens, req_tree = validate_verify_args(args, is_qa)
    artifact = validate_persistent_artifact(args.artifact, ledger_dir, st) if args.artifact else ""

    if args.repro:
        if repro_blocked(st, load_receipts(ledger_dir)):
            fail("--repro must run before target-build verification on a pre-fix tree (cannot record after verification or CR)")
        live_tree = _snapshot_live_tree(st["worktree_dir"])
        log_path = next_fresh_path(ledger_dir, f"repro-{name}", ".log")
        rc, dur, timed_out, tail_text = _run_verify_cmd(cmd_tokens, st["worktree_dir"], log_path, args.timeout)
        status = "INCONCLUSIVE" if timed_out else ("REPRO_NOT_REPRODUCED" if rc == 0 else "REPRO_CONFIRMED")
        receipt = make_receipt(name, "repro", live_tree, st["round"], status, rc, dur, cmd=" ".join(shlex.quote(t) for t in cmd_tokens), summary=(args.summary or "").strip(), artifact=artifact, tail=tail_text)
        with ledger_lock(ledger_dir):
            cur_st = read_state_unlocked(ledger_dir)
            cur_items = load_receipts(ledger_dir)
            if repro_blocked(cur_st, cur_items):
                fail("--repro must run before target-build verification on a pre-fix tree (cannot record after verification or CR)")
            items = [r for r in cur_items if not (r.get("mode") == "repro" and r.get("name") == name)]
            items.append(receipt)
            save_receipts(ledger_dir, items)
        emit_kv_or_json({"VERIFY_NAME": name, "VERIFY_STATUS": status, "EXIT_CODE": rc, "DURATION_S": dur, "LOG_FILE": log_path, "TREE": live_tree}, args.json)
        if timed_out:
            sys.exit(124)
        if rc == 0:
            fail(f"repro '{name}' exited 0 (failure was not reproduced)")
        return

    tree_pre, gen_before = st.get("tree_pre_build", ""), st.get("pre_build_gen", 0)
    require_uncommitted(st, "verify")
    if not is_qa:
        require_no_active_adopted_ext(st, "verify")
    if not tree_pre:
        fail("TREE_PRE_BUILD is unset. Run 'scripts/triad pre-build --ledger <LEDGER_DIR>' first.")
    ro_fp, reviewed_tree = st.get("ro_fp_before_file", ""), st.get("reviewed_tree", "")
    if is_qa and (not ro_fp or not reviewed_tree or reviewed_tree != tree_pre):
        fail("--qa requires a frozen post-CR tree (run 'prepare-cr' and 'verify-ro' before Step 4 external QA).")
    if is_qa and req_tree != reviewed_tree:
        fail(f"--tree ({req_tree[:12]}) does not match current frozen REVIEWED_TREE ({reviewed_tree[:12]}); refusing stale/mismatched external QA receipt.")
    if ro_fp:
        enforce_frozen_ro(ledger_dir, st)
        if reviewed_tree != tree_pre:
            fail(f"reviewed tree ({reviewed_tree[:12]}) != TREE_PRE_BUILD ({tree_pre[:12]}); re-run pre-build and prepare-cr.")
        if is_qa and st.get("ro_verified_tree") != reviewed_tree:
            fail("RO integrity has not been verified for REVIEWED_TREE. Run 'scripts/triad verify-ro --ledger <LEDGER_DIR>' before recording --qa receipt.")
    else:
        verify_pre_freeze_tree(st["worktree_dir"], tree_pre)

    kind = "qa" if is_qa else ("e2e" if getattr(args, "e2e", False) else "check")
    if kind == "e2e" and ro_fp:
        check_no_open_human_e2e_dispatches(ledger_dir, st, "verify --e2e")
    if args.record_only:
        receipt = make_receipt(
            name, "record-only", tree_pre, st["round"], args.status,
            0 if args.status == "VERIFIED" else 1, 0.0,
            summary=args.summary.strip(), artifact=artifact, kind=kind, gen=gen_before,
        )
        _save_verified_receipt_checked(
            ledger_dir, tree_pre, gen_before, name, receipt,
            expected_ro_fp=ro_fp, expected_ro_verified=(reviewed_tree if is_qa else None),
        )
        out = {"VERIFY_NAME": name, "VERIFY_KIND": kind, "VERIFY_STATUS": receipt["status"], "TREE": tree_pre}
        if ro_fp:
            out["RO_INTEGRITY"] = "OK"
        emit_kv_or_json(out, args.json)
        return

    rnd = st["round"]
    b_pfx = cycle_prefix(st.get("batch", ""), st.get("ext_round", 1))
    log_path = next_fresh_path(ledger_dir, f"verify-{name}{b_pfx}-r{rnd}", ".log")
    attempt_id = _mark_verify_started(ledger_dir, tree_pre, gen_before, kind=kind, name=name)
    rc, dur, timed_out, tail_text = _run_verify_cmd(cmd_tokens, st["worktree_dir"], log_path, args.timeout)
    drift_err = ""
    if ro_fp:
        enforce_frozen_ro(ledger_dir, st, revoke_any=True)
    else:
        drift_err = check_pre_freeze_tree_drift(st["worktree_dir"], tree_pre)

    if drift_err:
        status = "INCONCLUSIVE"
        summary = ((args.summary or "").strip() + f" [{drift_err}]").strip()
    else:
        status = "INCONCLUSIVE" if timed_out else ("NOT_VERIFIED" if rc != 0 else (args.status or "VERIFIED"))
        summary = (args.summary or "").strip()
    receipt = make_receipt(name, "command", tree_pre, rnd, status, rc, dur, cmd=" ".join(shlex.quote(t) for t in cmd_tokens), summary=summary, artifact=artifact, tail=tail_text, kind=kind, gen=gen_before)
    _save_verified_receipt_checked(ledger_dir, tree_pre, gen_before, name, receipt, expected_ro_fp=ro_fp, attempt_id=attempt_id)
    if drift_err:
        fail(f"{drift_err}; receipt recorded as INCONCLUSIVE. Clean/restore worktree and re-run pre-build and verify.")
    out = {"VERIFY_NAME": name, "VERIFY_KIND": kind, "VERIFY_STATUS": status, "EXIT_CODE": rc, "DURATION_S": dur, "LOG_FILE": log_path, "TREE": tree_pre}
    if ro_fp:
        out["RO_INTEGRITY"] = "OK"
    emit_kv_or_json(out, args.json)
    if rc != 0:
        sys.exit(rc)


def cmd_hygiene(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    cmd = [sys.executable, "-B", HYGIENE_PY, "--max-lines", str(args.max_lines), "--ledger-dir", ledger_dir]
    cmd += (["--json"] if args.json else []) + (["--strict"] if args.strict else []) + (["--scan-workspace-nav"] if getattr(args, "scan_workspace_nav", False) else []) + [st["worktree_dir"], st["master_base_sha"]]
    sys.exit(norm_rc(subprocess.run(cmd, env=clean_git_env()).returncode))


def _invalidate_post_build_drift(ledger_dir, tree_pre, gen_before, ro_fp_before, vfp_before):
    with ledger_lock(ledger_dir):
        cur_st = read_state_unlocked(ledger_dir)
        if cur_st.get("commit_sha") or active_adopted_ext_reviewers(cur_st):
            return
        if cur_st.get("ro_fp_before_file", "") != ro_fp_before or cur_st.get("verified_fp_file", "") != vfp_before:
            return
        if cur_st.get("pre_build_gen", 0) == gen_before and cur_st.get("tree_pre_build") == tree_pre:
            invalidate_receipts_for_tree(ledger_dir, tree_pre, pre_build_gen=gen_before)
            cur_st["pre_build_gen"] = gen_before + 1
            for k in BUILD_AND_REVIEW_EPHEMERAL_KEYS:
                if k != "reviewed_tree":
                    cur_st[k] = ""
            write_state_unlocked(ledger_dir, cur_st)


def run_hygiene_gate(wt, base_sha, ledger_dir, max_lines=500, allow_hygiene_warn=False, scan_workspace_nav=False, allow_nav_warn=False, nav_only=False, context="CR dispatch", inspect_cmd=""):
    cmd = [sys.executable, "-B", HYGIENE_PY, "--json", "--ledger-dir", ledger_dir] + (["--scan-workspace-nav"] if scan_workspace_nav else []) + ["--max-lines", str(max_lines), wt, base_sha]
    hyg_res = run_capture(cmd, env=clean_git_env())
    if hyg_res.returncode != 0:
        fail(f"diff-hygiene.py failed (rc={hyg_res.returncode})")
    try:
        hyg = json.loads(hyg_res.stdout)
    except json.JSONDecodeError as exc:
        fail(f"failed to parse diff-hygiene.py output: {exc}")
    leaks = hyg.get("workspace_anchor_leaks", [])
    for kind, label in (("unsafe_nav_symlink", "unsafe/dangling nav symlink(s)"), ("workspace_anchor_leak", "workspace anchor leak(s)")):
        hits = [f"[{a['kind']}] {a['file']}:{a['line']}" for a in leaks if a.get("kind") == kind]
        if hits:
            fail(f"hygiene gate unconditionally blocked {label}: " + "; ".join(hits[:8]))
    untouched = [a for a in leaks if a.get("kind") == "untouched_workspace_anchor_leak"]
    hard_issues = [] if nav_only else ([f"[{s['kind']}] {s['file']}:{s['line']}" for s in hyg.get("test_smells", []) if s.get("kind") in HARD_HYGIENE_TEST_SMELLS] + [f"[{w['kind']}] {w['file']}:{w['line']}" for w in hyg.get("comment_weeds", []) if w.get("kind") in HARD_HYGIENE_WEEDS] + [f"[large-file] {lf['file']}:{lf['lines']}>limit({lf['limit']})" for lf in hyg.get("large_files", [])])
    if not nav_only and (sum(1 for w in hyg.get("comment_weeds", []) if w.get("kind") not in HARD_HYGIENE_WEEDS) + sum(1 for s in hyg.get("test_smells", []) if s.get("kind") not in HARD_HYGIENE_TEST_SMELLS) + int(bool(hyg.get("high_comment_ratio")))) > 0:
        sys.stderr.write(f"WARN: diff-hygiene reported advisory warning(s); run 'scripts/triad hygiene --ledger {ledger_dir}' to inspect.\n")
    if hard_issues and not allow_hygiene_warn:
        fail("hygiene gate blocked by deterministic breach(es): " + "; ".join(hard_issues[:8]) + " (fix and rerun pre-build, or pass --allow-hygiene-warn only for justified exceptions).")
    if untouched:
        sample = "; ".join(f"{x['file']}:{x['line']} ({x['snippet'][:60]})" for x in untouched[:3])
        if allow_nav_warn:
            sys.stderr.write(f"WARN: untouched AI-Ready workspace anchor leak(s) bypassed ({len(untouched)}): {sample}\n")
        else:
            hint = inspect_cmd or f"scripts/triad hygiene --scan-workspace-nav --ledger {ledger_dir}"
            fail(f"Untouched AI-Ready workspace anchor leak(s) detected before {context} ({len(untouched)}): {sample}. Run '{hint}' to inspect, or pass --allow-nav-warn only for justified untouched legacy exceptions.")
    return hyg


def execute_post_build(ledger_dir, st, max_lines=500, allow_hygiene_warn=False, allow_no_verify=False, e2e_policy="local_e2e", scan_workspace_nav=False, allow_nav_warn=False):
    require_uncommitted(st, "post-build")
    require_no_active_adopted_ext(st, "post-build")
    if e2e_policy not in ("local_e2e", "deferred_qa", "waived"):
        fail(f"invalid e2e_policy: {e2e_policy}")
    tree_pre, gen_before = st.get("tree_pre_build", ""), st.get("pre_build_gen", 0)
    ro_fp_before, vfp_before = st.get("ro_fp_before_file", ""), st.get("verified_fp_file", "")
    base_fp = ro_fp_before or vfp_before
    if not tree_pre:
        fail("TREE_PRE_BUILD is unset. Run 'scripts/triad pre-build --ledger <LEDGER_DIR>' first.")
    check_no_open_human_e2e_dispatches(ledger_dir, st, "post-build")

    cur_receipts = check_blocking_receipts(ledger_dir, tree_pre, allow_no_verify=allow_no_verify, e2e_policy=e2e_policy, stage="pre_cr", pre_build_gen=gen_before)
    if base_fp and check_frozen_ro_live(st["worktree_dir"], base_fp) != 0:
        _invalidate_post_build_drift(ledger_dir, tree_pre, gen_before, ro_fp_before=ro_fp_before, vfp_before=vfp_before)
        fail("worktree drifted from locked fingerprint (RO_FP_BEFORE_FILE/VERIFIED_FP_FILE; branch/index/files changed); refusing to adopt drifted baseline. Restore/fix worktree and start a new round via 'snapshot-pre-fix --from-reviewed' (or 'pre-build --round 1 --batch <tag>').")
    rnd = st["round"]
    b_pfx = cycle_prefix(st.get("batch", ""), st.get("ext_round", 1))
    report_path, vfp_path = allocate_post_build_paths(ledger_dir, b_pfx, rnd)
    published = False
    try:
        res = run_capture([require_bash(), LIFECYCLE_SH, "post-build", st["worktree_dir"], st["worktree_base_sha"], st["allowed_files_file"], report_path, tree_pre, vfp_path], env=clean_git_env())
        if res.returncode != 0:
            _invalidate_post_build_drift(ledger_dir, tree_pre, gen_before, ro_fp_before=ro_fp_before, vfp_before=vfp_before)
            sys.exit(norm_rc(res.returncode))
        if base_fp and not same_regular_files(vfp_path, base_fp):
            _invalidate_post_build_drift(ledger_dir, tree_pre, gen_before, ro_fp_before=ro_fp_before, vfp_before=vfp_before)
            fail("worktree drifted during post-build (branch/index/files changed); refusing to adopt drifted baseline.")
        vtree = parse_kv_lines(res.stdout).get("VERIFIED_TREE", "")
        hyg = run_hygiene_gate(st["worktree_dir"], st["master_base_sha"], ledger_dir, max_lines=max_lines, allow_hygiene_warn=allow_hygiene_warn, scan_workspace_nav=scan_workspace_nav, allow_nav_warn=allow_nav_warn)

        with ledger_lock(ledger_dir):
            cur_st = read_state_unlocked(ledger_dir)
            require_uncommitted(cur_st, "post-build")
            require_no_active_adopted_ext(cur_st, "post-build")
            check_no_open_human_e2e_dispatches(ledger_dir, cur_st, "post-build")
            if cur_st.get("pre_build_gen", 0) != gen_before or cur_st.get("tree_pre_build") != tree_pre or cur_st.get("ro_fp_before_file", "") != ro_fp_before or cur_st.get("verified_fp_file", "") != vfp_before:
                fail(f"pre-build or RO state changed during post-build (gen {gen_before}->{cur_st.get('pre_build_gen', 0)}); stale fingerprint discarded. Re-run post-build.")
            cur_receipts = check_blocking_receipts(ledger_dir, tree_pre, allow_no_verify=allow_no_verify, e2e_policy=e2e_policy, stage="pre_cr", pre_build_gen=gen_before)
            cur_st.update({
                "verified_fp_file": vfp_path, "verified_tree": vtree, "verify_started": True,
                "allow_no_verify_tree": tree_pre if allow_no_verify else "", "e2e_policy": e2e_policy, "e2e_policy_tree": tree_pre,
                "allow_no_e2e_tree": tree_pre if e2e_policy == "waived" else "", "last_reviewed_tree": cur_st.get("reviewed_tree") or cur_st.get("last_reviewed_tree") or "",
            })
            if e2e_policy == "deferred_qa":
                cur_st["qa_required"] = True
            for k in REVIEW_EPHEMERAL_KEYS:
                cur_st[k] = ""
            write_state_unlocked(ledger_dir, cur_st)
            updated, published = cur_st, True
    finally:
        if not published:
            _unlink_quiet(vfp_path)
    payload = {
        "ROUND": rnd, "VERIFIED_TREE": vtree, "VERIFIED_FP_FILE": vfp_path, "POST_BUILD_REPORT": report_path,
        "HYGIENE_CLEAN": bool(hyg.get("clean")), "E2E_POLICY": e2e_policy, "QA_REQUIRED": bool(updated.get("qa_required", False)),
        "VERIFY_RECEIPTS": len(cur_receipts), "E2E_RECEIPTS": sum(1 for r in cur_receipts if receipt_kind(r) == "e2e"), "QA_RECEIPTS": sum(1 for r in cur_receipts if receipt_kind(r) == "qa"),
    }
    return payload, updated


def cmd_post_build(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    cur_pol = active_e2e_policy(st, st.get("tree_pre_build", ""))
    payload, _ = execute_post_build(ledger_dir, st, max_lines=args.max_lines, allow_hygiene_warn=args.allow_hygiene_warn, allow_no_verify=args.allow_no_verify, e2e_policy=resolve_e2e_policy(args, default=cur_pol), allow_nav_warn=args.allow_nav_warn)
    emit_kv_or_json(payload, args.json)


def cmd_snapshot_pre_fix(args):
    ledger_dir = resolve_ledger(args.ledger)
    st = load_state(ledger_dir)
    require_uncommitted(st, "snapshot-pre-fix")
    require_no_active_adopted_ext(st, "snapshot-pre-fix")
    last_prep = st.get("last_prepared_round", 0)
    next_rnd = args.round if args.round is not None else (max(st["round"], last_prep) + 1 if st["round"] <= last_prep else st["round"])
    if next_rnd < 1:
        fail("--round must be >= 1")
    if next_rnd <= last_prep:
        fail(f"round ({next_rnd}) must exceed last_prepared_round ({last_prep}); use 'pre-build --round 1 --batch <tag>' for Controlled Reset.")
    check_round_breaker(next_rnd, last_prep, st, args.allow_after_breaker, args.local_closing)

    reviewed_tree = st.get("reviewed_tree") or st.get("pre_fix_consumed_tree") or st.get("last_reviewed_tree") or ""
    if args.from_reviewed:
        if not reviewed_tree:
            fail("--from-reviewed requires REVIEWED_TREE to be set from a prior prepare-cr.")
        if run_git(st["worktree_dir"], ["rev-parse", "--verify", f"{reviewed_tree}^{{tree}}"], quiet_stderr=True).returncode != 0:
            fail(f"recorded REVIEWED_TREE ({reviewed_tree}) is missing from git object DB")
        pre_fix = reviewed_tree
    else:
        res = run_capture([sys.executable, "-B", SNAPSHOT_PY, "tree", st["worktree_dir"]], env=clean_git_env())
        if res.returncode != 0:
            sys.exit(norm_rc(res.returncode))
        pre_fix = res.stdout.strip()
        if not pre_fix:
            fail("snapshot.py tree returned empty output")
        if reviewed_tree and pre_fix != reviewed_tree:
            fail(f"worktree already mutated after prior prepare-cr ({pre_fix[:12]} != REVIEWED_TREE {reviewed_tree[:12]}); snapshotting live tree would hide your repair edits from fix-delta.patch. Pass --from-reviewed to anchor PRE_FIX_TREE to the prior REVIEWED_TREE.")

    def _upd(s):
        require_uncommitted(s, "snapshot-pre-fix")
        require_no_active_adopted_ext(s, "snapshot-pre-fix")
        advancing = next_rnd > s["round"]
        s.update({"pre_fix_tree": pre_fix, "pre_fix_consumed_tree": "", "round": next_rnd})
        advance_local_closing(s, next_rnd, args.local_closing, args.allow_after_breaker)
        if advancing:
            s["last_reviewed_tree"] = s.get("reviewed_tree") or s.get("last_reviewed_tree") or pre_fix
            s["pre_build_gen"] = s.get("pre_build_gen", 0) + 1
            for k in BUILD_AND_REVIEW_EPHEMERAL_KEYS:
                s[k] = ""

    updated = mutate_state(ledger_dir, _upd)
    emit_kv_or_json({"ROUND": updated["round"], "PRE_FIX_TREE": pre_fix}, args.json)
