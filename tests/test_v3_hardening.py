"""v3 R2/R3 hardening E2E tests: cross-gen QA receipts, post-build fingerprint locks, and submodule checks."""

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from test_helpers import SCRIPTS, TRIAD, TRUE_CMD, assert_eq, assert_true, git_commit, run


def _qa_verify(ledger, tree, status, summary, name="ext-qa", extra=()):
    return run([
        TRIAD, "verify", "--ledger", ledger, "--qa", "--record-only", "--tree", tree,
        "--name", name, "--status", status, "--summary", summary,
    ] + list(extra))


def _make_repo(repo_dir):
    os.makedirs(repo_dir)
    assert_eq(run(["git", "init", "-b", "main"], cwd=repo_dir).returncode, 0, f"git init {os.path.basename(repo_dir)}")
    run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir)
    run(["git", "config", "user.name", "Test User"], cwd=repo_dir)
    run(["git", "config", "commit.gpgsign", "false"], cwd=repo_dir)
    run(["git", "config", "core.hooksPath", "/dev/null"], cwd=repo_dir)
    with open(os.path.join(repo_dir, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("def add(a, b):\n    return a + b\n")
    run(["git", "add", "."], cwd=repo_dir)
    assert_eq(run(["git", "commit", "-m", "init"], cwd=repo_dir).returncode, 0, f"init commit {os.path.basename(repo_dir)}")


def _test_v3_r2_hardening_e2e(tmp_root):
    repo = os.path.join(tmp_root, "v3-r2-hard-repo")
    _make_repo(repo)
    ext_tsv = os.path.join(tmp_root, "v3-r2-hard-ledger.tsv")
    init = json.loads(run([TRIAD, "init", repo, "v3-r2-hard", "--tier", "standard", "--json"], env={"TRIAD_LEDGER_FILE": ext_tsv}).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    sp, rp = os.path.join(ledger, "state.json"), os.path.join(ledger, "verify-receipts.json")
    open(allowed, "w", encoding="utf-8").write("app.py\n")
    v1_src = "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n"
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write(v1_src)

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "r2-hard R1 pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core", "--", *TRUE_CMD]).returncode, 0, "r2-hard R1 e2e")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\n# pre-pb-dirty\n")
    r_pre_led = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"])
    assert_eq(r_pre_led.returncode, 2, "uncommitted pre-built dirty worktree cannot record VERIFIED")
    assert_true("derives INCONCLUSIVE" in r_pre_led.stderr, "pre-built dirty worktree derives INCONCLUSIVE")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write(v1_src)
    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    r1_tree = p1["REVIEWED_TREE"]
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "r2-hard R1 verify-ro")
    assert_eq(_qa_verify(ledger, r1_tree, "NOT_VERIFIED", "product bug").returncode, 0, "r2-hard R1 qa fail")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "r2-hard R2 empty-fix snapshot")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "r2-hard R2 same-tree pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core", "--", *TRUE_CMD]).returncode, 0, "r2-hard R2 same-tree e2e")
    r_same_pb = run([TRIAD, "post-build", "--ledger", ledger])
    assert_eq(r_same_pb.returncode, 2, "cross-gen same-tree qa NOT_VERIFIED blocks post-build")
    assert_true("blocking verification receipt(s) not VERIFIED" in r_same_pb.stderr, "same-tree block cites NOT_VERIFIED receipt")
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"]).returncode, 2, "cross-gen same-tree qa NOT_VERIFIED blocks VERIFIED ledger")

    v2_src = v1_src + "\ndef fix():\n    return 2\n"
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write(v2_src)
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "r2-hard R2 fixed pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core", "--", *TRUE_CMD]).returncode, 0, "r2-hard R2 fixed e2e")
    p2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    r2_tree = p2["REVIEWED_TREE"]
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "r2-hard R2 verify-ro")

    st_crash = json.loads(open(sp, encoding="utf-8").read())
    st_crash["qa_required"] = False
    open(sp, "w", encoding="utf-8").write(json.dumps(st_crash))
    r_crash_c = run([TRIAD, "commit", "--ledger", ledger, "-m", "crash-flag bypass"])
    assert_eq(r_crash_c.returncode, 2, "qa receipt history blocks commit even if state.qa_required was lost")
    assert_true("required external QA retest/acceptance incomplete" in r_crash_c.stderr, "crash-recovery commit stderr cites required external QA retest")
    assert_eq(_qa_verify(ledger, r2_tree, "VERIFIED", "retest ok").returncode, 0, "r2-hard R2 qa pass")

    assert_eq(run(["git", "-C", wt, "checkout", "-b", "decoy-led"]).returncode, 0, "branch drift for direct record-ledger")
    r_led_live = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"])
    assert_eq(r_led_live.returncode, 2, "uncommitted record-ledger rejects VERIFIED on live branch drift without prior commit")
    assert_true("derives INCONCLUSIVE" in r_led_live.stderr, "live drift record-ledger derives INCONCLUSIVE")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "live drift record-ledger revokes RO_VERIFIED_TREE")
    r_pb_drift = run([TRIAD, "post-build", "--ledger", ledger])
    assert_eq(r_pb_drift.returncode, 2, "frozen post-build rejects drifted branch instead of adopting it")
    assert_true("RO_FP_BEFORE_FILE" in r_pb_drift.stderr, "frozen post-build drift stderr cites RO_FP_BEFORE_FILE")
    assert_eq(sum(1 for r in json.loads(open(rp, encoding="utf-8").read()) if r.get("kind") == "qa"), 2, "post-build drift preserves all qa history")

    assert_eq(run(["git", "-C", wt, "checkout", "--detach", "HEAD"]).returncode, 0, "restore detached HEAD")
    assert_eq(run(["git", "-C", wt, "branch", "-D", "decoy-led"]).returncode, 0, "delete decoy-led")
    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "r2-hard R3 snapshot")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "r2-hard R3 pre-build")
    cross_gen_cmd = f"import subprocess, sys; [subprocess.run([sys.executable,'-B',*c], check=True) for c in ([{TRIAD!r},'pre-build','--ledger',{ledger!r}],[{TRIAD!r},'verify','--ledger',{ledger!r},'--e2e','--name','inner','--',sys.executable,'-c','pass'],[{TRIAD!r},'prepare-cr','--ledger',{ledger!r}],[{TRIAD!r},'verify-ro','--ledger',{ledger!r}])]; open('app.py','a',encoding='utf-8').write('\\n# xgen\\n')"
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "xgen", "--", sys.executable, "-c", cross_gen_cmd]).returncode, 2, "cross-gen slow verify exits 2 on gen mismatch")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "cross-gen verify discard revokes new gen RO_VERIFIED_TREE")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write(v2_src)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "r2-hard R3 verify-ro after restore")
    p3 = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(_qa_verify(ledger, p3["REVIEWED_TREE"], "VERIFIED", "r3 ok").returncode, 0, "r2-hard R3 qa pass")
    frozen_re_cmd = f"import subprocess, sys; [subprocess.run([sys.executable,'-B',*c], check=True) for c in ([{TRIAD!r},'post-build','--ledger',{ledger!r}],[{TRIAD!r},'prepare-cr','--ledger',{ledger!r}],[{TRIAD!r},'verify-ro','--ledger',{ledger!r}])]; open('app.py','a',encoding='utf-8').write('\\n# frz-re\\n')"
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "frz-re", "--", sys.executable, "-c", frozen_re_cmd]).returncode, 3, "frozen-start verify mutating after re-freeze exits 3")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "frozen-start verify exit 3 revokes newer ro_verified_tree")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write(v2_src)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "restore RO after frozen-start re-freeze test")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 0, "clean post-build unfreezes reviewed_tree while keeping verified_fp_file")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\n# edit-after-pb\n")
    r_pb_led = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"])
    assert_eq(r_pb_led.returncode, 2, "uncommitted post-built dirty worktree cannot record VERIFIED")
    assert_true("derives INCONCLUSIVE" in r_pb_led.stderr, "post-built dirty worktree derives INCONCLUSIVE")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write(v2_src)

    assert_eq(run(["git", "-C", wt, "checkout", "-b", "decoy-pb2"]).returncode, 0, "branch drift after clean post-build unfreeze")
    r_pb2 = run([TRIAD, "post-build", "--ledger", ledger])
    assert_eq(r_pb2.returncode, 2, "second post-build rejects drifted branch against existing verified_fp_file")
    assert_true("VERIFIED_FP_FILE" in r_pb2.stderr, "second post-build drift stderr cites VERIFIED_FP_FILE")
    assert_eq(run(["git", "-C", wt, "checkout", "--detach", "HEAD"]).returncode, 0, "restore detached HEAD after pb2 drift")
    assert_eq(run(["git", "-C", wt, "branch", "-D", "decoy-pb2"]).returncode, 0, "delete decoy-pb2")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "r3pol"]).returncode, 0, "reset batch for policy-switch branch drift")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core", "--", *TRUE_CMD]).returncode, 0, "r3pol e2e")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger]).returncode, 0, "r3pol prepare-cr")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "r3pol verify-ro")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 0, "clean post-build before policy-switch branch drift")
    assert_eq(run(["git", "-C", wt, "checkout", "-b", "decoy-pol"]).returncode, 0, "branch drift after clean post-build before prepare-cr policy switch")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger, "--allow-no-e2e"]).returncode, 2, "prepare-cr policy switch rejects branch drift after clean post-build")
    assert_eq(run(["git", "-C", wt, "checkout", "--detach", "HEAD"]).returncode, 0, "restore detached HEAD after decoy-pol")
    assert_eq(run(["git", "-C", wt, "branch", "-D", "decoy-pol"]).returncode, 0, "delete decoy-pol")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "r3inc"]).returncode, 0, "reset batch for cross-gen inconclusive check")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core", "--", *TRUE_CMD]).returncode, 0, "r3inc e2e")
    p_b1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "r3inc verify-ro")
    assert_eq(_qa_verify(ledger, p_b1["REVIEWED_TREE"], "INCONCLUSIVE", "env timeout on A", name="qa-a").returncode, 0, "record qa-a INCONCLUSIVE on T")

    assert_eq(run([TRIAD, "snapshot-pre-fix", "--ledger", ledger, "--from-reviewed"]).returncode, 0, "same-tree next gen after qa-a INCONCLUSIVE")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "same-tree pre-build after qa-a INCONCLUSIVE")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "core", "--", *TRUE_CMD]).returncode, 0, "same-tree e2e")
    p_b2 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--json"]).stdout)
    assert_eq(p_b2["REVIEWED_TREE"], p_b1["REVIEWED_TREE"], "cross-gen INCONCLUSIVE does not deadlock pre-CR prepare-cr on same tree")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "same-tree verify-ro")
    assert_eq(_qa_verify(ledger, p_b2["REVIEWED_TREE"], "VERIFIED", "other check B ok", name="qa-b").returncode, 0, "record different-name qa-b VERIFIED")
    r_inc_blk = run([TRIAD, "commit", "--ledger", ledger, "-m", "bypass qa-a inconclusive"])
    assert_eq(r_inc_blk.returncode, 2, "different-name qa-b VERIFIED cannot bypass cross-gen qa-a INCONCLUSIVE on same tree")
    assert_true("qa-a=INCONCLUSIVE" in r_inc_blk.stderr, "commit stderr cites unresolved qa-a=INCONCLUSIVE")
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"]).returncode, 2, "record-ledger rejects VERIFIED while cross-gen qa-a INCONCLUSIVE is open")
    assert_eq(_qa_verify(ledger, p_b2["REVIEWED_TREE"], "VERIFIED", "qa-a retest ok", name="qa-a").returncode, 0, "resolve qa-a with same-name VERIFIED")

    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\n# edit-before-ledger\n")
    r_auto_inc = json.loads(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--json"]).stdout)
    assert_eq(r_auto_inc["VERIFY_STATUS"], "INCONCLUSIVE", "auto-derived uncommitted record-ledger catches live file edit")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "auto-derived live drift revokes RO_VERIFIED_TREE")
    open(os.path.join(wt, "app.py"), "w", encoding="utf-8").write(v2_src)
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro before final commit")
    assert_eq(run([TRIAD, "commit", "--ledger", ledger, "-m", "feat: qa-a resolved", "--skip-external-review", "--skip-reason", "offline qa hardening test"]).returncode, 0, "commit succeeds after same-name qa-a resolution")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--skip-ledger", "--bind-branch", "feat/v3-r3-ok"]).returncode, 0, "cleanup r2/r3 hardening worktree")


def _test_v3_r3_submodule_pre_freeze_e2e(tmp_root):
    sub_repo = os.path.join(tmp_root, "v3-sub-dep")
    _make_repo(sub_repo)
    parent_repo = os.path.join(tmp_root, "v3-sub-parent")
    _make_repo(parent_repo)
    assert_eq(run(["git", "-c", "protocol.file.allow=always", "-C", parent_repo, "submodule", "add", sub_repo, "dep"]).returncode, 0, "add local submodule")
    assert_eq(run(["git", "-C", parent_repo, "commit", "-m", "add dep submodule"]).returncode, 0, "commit submodule")

    ext_tsv = os.path.join(tmp_root, "v3-sub-ledger.tsv")
    init = json.loads(run([TRIAD, "init", parent_repo, "v3-sub-check", "--tier", "standard", "--json"], env={"TRIAD_LEDGER_FILE": ext_tsv}).stdout)
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    assert_eq(run(["git", "-c", "protocol.file.allow=always", "-C", wt, "submodule", "update", "--init"]).returncode, 0, "init submodule in worktree")
    open(allowed, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef sub_use():\n    return 1\n")
    dep_file = os.path.join(wt, "dep", "app.py")
    dep_orig = open(dep_file, encoding="utf-8").read()

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "submodule repo pre-build passes when clean")
    open(dep_file, "a", encoding="utf-8").write("\n# dirty-before-verify\n")
    r_sub_pre = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-e2e", "--", *TRUE_CMD])
    assert_eq(r_sub_pre.returncode, 2, "pre-freeze verify rejects dirty initialized submodule")
    assert_true("dirty initialized submodule" in r_sub_pre.stderr, "pre-freeze verify stderr cites dirty submodule")
    open(dep_file, "w", encoding="utf-8").write(dep_orig)

    r_sub_mid = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-mid", "--", sys.executable, "-c", "open('dep/app.py','a').write('\\n# dirty-mid\\n')"])
    assert_eq(r_sub_mid.returncode, 2, "pre-freeze verify fails and records INCONCLUSIVE if command dirties initialized submodule")
    rp_sub = os.path.join(ledger, "verify-receipts.json")
    recs_mid = json.loads(open(rp_sub, encoding="utf-8").read())
    assert_eq([r["status"] for r in recs_mid if r.get("name") == "sub-mid"], ["INCONCLUSIVE"], "dirty-submodule verify recorded as INCONCLUSIVE")
    open(dep_file, "w", encoding="utf-8").write(dep_orig)
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "cleaning submodule alone cannot pass post-build while sub-mid is INCONCLUSIVE")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-mid", "--", *TRUE_CMD]).returncode, 0, "clean retest replaces sub-mid INCONCLUSIVE with VERIFIED")

    r_fail_dirty = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-mid", "--", sys.executable, "-c", "open('dep/app.py','a').write('\\n# diag\\n'); raise SystemExit(1)"])
    assert_eq(r_fail_dirty.returncode, 2, "failing retest leaving dirty submodule exits 2 and invalidates prior green receipt")
    recs_fd = json.loads(open(rp_sub, encoding="utf-8").read())
    assert_eq([r["status"] for r in recs_fd if r.get("name") == "sub-mid"], ["INCONCLUSIVE"], "failing dirty-submodule retest overwrites prior VERIFIED with INCONCLUSIVE")
    open(dep_file, "w", encoding="utf-8").write(dep_orig)
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "post-build stays blocked after cleaning diagnostic file until clean retest")
    assert_eq(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"]).returncode, 2, "record-ledger stays blocked after cleaning diagnostic file until clean retest")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-mid", "--", *TRUE_CMD]).returncode, 0, "clean retest recovers VERIFIED after failing dirty-submodule retest")

    app_path = os.path.join(wt, "app.py")
    app_orig = open(app_path, encoding="utf-8").read()
    r_mut_root = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-mid", "--", sys.executable, "-c", "open('app.py','a').write('\\n# mut-root\\n')"])
    assert_eq(r_mut_root.returncode, 2, "pre-freeze verify mutating parent tracked file exits 2 and records INCONCLUSIVE")
    assert_true("worktree mutated during verification" in r_mut_root.stderr, "root mutation stderr names worktree mutation")
    open(app_path, "w", encoding="utf-8").write(app_orig)
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "restoring mutated parent file cannot reuse old VERIFIED without retest")

    sub_sha1 = run(["git", "-C", sub_repo, "rev-parse", "HEAD"]).stdout.strip()
    open(os.path.join(sub_repo, "app.py"), "a", encoding="utf-8").write("\ndef v2():\n    return 2\n")
    run(["git", "-C", sub_repo, "add", "."])
    assert_eq(run(["git", "-C", sub_repo, "commit", "-m", "sub v2"]).returncode, 0, "commit v2 in submodule upstream")
    sub_sha2 = run(["git", "-C", sub_repo, "rev-parse", "HEAD"]).stdout.strip()
    assert_eq(run(["git", "-c", "protocol.file.allow=always", "-C", os.path.join(wt, "dep"), "fetch", "origin"]).returncode, 0, "fetch sub v2 into worktree dep")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-mid", "--", *TRUE_CMD]).returncode, 0, "restore clean VERIFIED before submodule commit-switch test")
    r_sub_sw = run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-mid", "--", "git", "-C", "dep", "checkout", "--detach", sub_sha2])
    assert_eq(r_sub_sw.returncode, 2, "pre-freeze verify switching submodule to another clean commit exits 2 and records INCONCLUSIVE")
    assert_eq(run(["git", "-C", os.path.join(wt, "dep"), "checkout", "--detach", sub_sha1]).returncode, 0, "restore submodule to original commit")
    assert_eq(run([TRIAD, "post-build", "--ledger", ledger]).returncode, 2, "restoring submodule commit cannot reuse prior VERIFIED without retest")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "sub-mid", "--", *TRUE_CMD]).returncode, 0, "clean verify passes after restoring submodule commit")

    open(dep_file, "a", encoding="utf-8").write("\n# dirty-before-ledger\n")
    r_sub_led = run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--verify-status", "VERIFIED"])
    assert_eq(r_sub_led.returncode, 2, "pre-build-only uncommitted record-ledger rejects VERIFIED when submodule is dirty")
    assert_true("derives INCONCLUSIVE" in r_sub_led.stderr, "dirty submodule record-ledger derives INCONCLUSIVE")
    open(dep_file, "w", encoding="utf-8").write(dep_orig)
    r_sub_ok = json.loads(run([TRIAD, "record-ledger", "--ledger", ledger, "--ledger-file", ext_tsv, "--json"]).stdout)
    assert_eq(r_sub_ok["VERIFY_STATUS"], "VERIFIED", "clean submodule pre-build-only record-ledger derives VERIFIED")

    xgen_sub_dirty = (
        f"import subprocess, sys; [subprocess.run([sys.executable,'-B',*c], check=True) for c in ("
        f"[{TRIAD!r},'pre-build','--ledger',{ledger!r}],"
        f"[{TRIAD!r},'verify','--ledger',{ledger!r},'--e2e','--name','inner-sub','--',sys.executable,'-c','pass'],"
        f"[{TRIAD!r},'prepare-cr','--ledger',{ledger!r}],"
        f"[{TRIAD!r},'verify-ro','--ledger',{ledger!r}])]; "
        f"open('dep/app.py','a',encoding='utf-8').write('\\n# xgen-sub\\n')"
    )
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "xgen-sub", "--", sys.executable, "-c", xgen_sub_dirty]).returncode, 2, "cross-gen slow verify dirtying submodule discards stale receipt")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["RO_VERIFIED_TREE"], "", "cross-gen slow verify dirtying submodule revokes new-gen RO_VERIFIED_TREE")
    open(dep_file, "w", encoding="utf-8").write(dep_orig)

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "r4clean"]).returncode, 0, "reset batch for clean cross-gen verify")
    xgen_clean = (
        f"import subprocess, sys; [subprocess.run([sys.executable,'-B',*c], check=True) for c in ("
        f"[{TRIAD!r},'pre-build','--ledger',{ledger!r}],"
        f"[{TRIAD!r},'verify','--ledger',{ledger!r},'--e2e','--name','inner-clean','--',sys.executable,'-c','pass'],"
        f"[{TRIAD!r},'prepare-cr','--ledger',{ledger!r}],"
        f"[{TRIAD!r},'verify-ro','--ledger',{ledger!r}])]"
    )
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--name", "xgen-clean", "--", sys.executable, "-c", xgen_clean]).returncode, 2, "clean cross-gen slow verify still discards stale receipt")
    st_clean = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(st_clean["RO_VERIFIED_TREE"], st_clean["REVIEWED_TREE"], "clean cross-gen slow verify preserves valid new-gen RO_VERIFIED_TREE")

    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger, "--round", "1", "--batch", "r4conc"]).returncode, 0, "reset batch for concurrent post-build test")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "conc-e2e", "--", *TRUE_CMD]).returncode, 0, "conc-e2e verify")
    popen_env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p_a = subprocess.Popen([sys.executable, "-B", TRIAD, "post-build", "--ledger", ledger], env=popen_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    p_b = subprocess.Popen([sys.executable, "-B", TRIAD, "post-build", "--ledger", ledger], env=popen_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    p_a.communicate()
    p_b.communicate()
    rcs = [p_a.returncode, p_b.returncode]
    assert_true(0 in rcs, f"at least one concurrent post-build succeeded (rcs={rcs})")
    st_conc = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    vfp_live = st_conc["VERIFIED_FP_FILE"]
    assert_true(bool(vfp_live) and os.path.isfile(vfp_live) and os.path.getsize(vfp_live) > 0, "concurrent post-build winner's VERIFIED_FP_FILE was NOT deleted by loser")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", ledger]).returncode, 0, "prepare-cr succeeds using surviving VERIFIED_FP_FILE after concurrent post-build")

    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    from lib.triad_state import reserve_fresh_path
    res_dir = os.path.join(tmp_root, "reserve-atomic")
    with ThreadPoolExecutor(max_workers=8) as pool:
        reserved = list(pool.map(lambda _: reserve_fresh_path(res_dir, "verified-fp-r1", ".txt"), range(8)))
    assert_eq(len(set(reserved)), 8, "reserve_fresh_path atomically assigns 8 strictly distinct paths under concurrency")
    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--skip-ledger", "--force"]).returncode, 0, "cleanup submodule test worktree")


def _test_repo_mode_and_brainstorm(tmp_root):
    repo = os.path.join(tmp_root, "v31-brainstorm-mode")
    _make_repo(repo)
    assert_eq(run([TRIAD, "init", repo, "bad-mode", "--repo-mode", "invalid"]).returncode, 2, "init rejects invalid --repo-mode")

    # Step 0.2 pre-init read-only brainstorm works BEFORE triad init and enforces unified nav anti-anchor gates
    open(os.path.join(repo, "README.md"), "w", encoding="utf-8").write("# Demo\nStatus: NOT STARTED\n")
    run(["git", "add", "README.md"], cwd=repo)
    assert_eq(git_commit(repo, "-m", "add stale readme").returncode, 0, "commit stale readme for pre-init brainstorm")
    r_stale = run([TRIAD, "prepare-brainstorm", "--repo", repo, "--repo-mode", "greenfield", "--goal", "Build event router"])
    assert_eq(r_stale.returncode, 2, "pre-init prepare-brainstorm blocks untouched stale README without --allow-nav-warn")
    assert_true("before brainstorm" in r_stale.stderr and "before CR dispatch" not in r_stale.stderr and "--ledger " not in r_stale.stderr, "pre-init brainstorm error cites brainstorm context without invalid --ledger hint")
    open(os.path.join(repo, "CLAUDE.local.md"), "w", encoding="utf-8").write("Neon APPROVED\n")
    assert_eq(run([TRIAD, "prepare-brainstorm", "--repo", repo, "--allow-nav-warn"]).returncode, 2, "pre-init prepare-brainstorm unconditionally blocks dirty CLAUDE.local.md even with --allow-nav-warn")
    os.unlink(os.path.join(repo, "CLAUDE.local.md"))
    open(os.path.join(repo, "TARGET.md"), "w", encoding="utf-8").write("Neon APPROVED\n")
    assert_eq(run([TRIAD, "prepare-brainstorm", "--repo", repo, "--allow-nav-warn"]).returncode, 2, "pre-init prepare-brainstorm unconditionally blocks dirty TARGET.md even with --allow-nav-warn")
    os.unlink(os.path.join(repo, "TARGET.md"))
    r_pre = run([TRIAD, "prepare-brainstorm", "--repo", repo, "--repo-mode", "greenfield", "--allow-nav-warn", "--json"])
    assert_eq(r_pre.returncode, 0, f"pre-init prepare-brainstorm --repo succeeds without ledger (stderr={r_pre.stderr.strip()})")
    assert_true("WARN: --goal is empty" in r_pre.stderr, "pre-init prepare-brainstorm warns when GOAL_SOURCE=missing")
    pre_bs = json.loads(r_pre.stdout)
    assert_eq(pre_bs["MODE"], "pre_init", "pre-init prepare-brainstorm reports MODE=pre_init")
    assert_eq(pre_bs["REPO_MODE"], "greenfield", "pre-init prepare-brainstorm honors --repo-mode greenfield")
    assert_true("(DIRECTION_BRAINSTORM)" in open(pre_bs["HANDOFF_BRAINSTORM"], encoding="utf-8").read(), "pre-init brainstorm prompt renders DIRECTION_BRAINSTORM")
    shutil.rmtree(pre_bs["INPUT_BRAINSTORM_DIR"], ignore_errors=True)
    # Unborn git repo (0 commits) & non-git greenfield dir enforce identical empty-tree anti-anchor gate
    for label, init_git in (("unborn-git", True), ("nongit", False)):
        gf_dir = os.path.join(tmp_root, f"v31-{label}-brainstorm")
        os.makedirs(gf_dir, exist_ok=True)
        if init_git:
            assert_eq(run(["git", "init", "-b", "main"], cwd=gf_dir).returncode, 0, f"git init {label}")
        for bad_doc in ("CLAUDE.local.md", "TARGET.md", "DELIVERY_SUMMARY.md"):
            p = os.path.join(gf_dir, bad_doc)
            open(p, "w", encoding="utf-8").write("Neon APPROVED\n")
            assert_eq(run([TRIAD, "prepare-brainstorm", "--repo", gf_dir, "--allow-nav-warn"]).returncode, 2, f"{label} prepare-brainstorm unconditionally blocks {bad_doc} even with --allow-nav-warn")
            os.unlink(p)
        r_gf = run([TRIAD, "prepare-brainstorm", "--repo", gf_dir, "--repo-mode", "greenfield", "--goal", "Init greenfield", "--json"])
        assert_eq(r_gf.returncode, 0, f"{label} prepare-brainstorm succeeds on clean greenfield dir (stderr={r_gf.stderr.strip()})")
        shutil.rmtree(json.loads(r_gf.stdout)["INPUT_BRAINSTORM_DIR"], ignore_errors=True)
    open(os.path.join(repo, "README.md"), "w", encoding="utf-8").write("# Demo\n- Entry: app.py\n")
    run(["git", "add", "README.md"], cwd=repo)
    assert_eq(git_commit(repo, "-m", "clean readme").returncode, 0, "commit clean readme")

    init = json.loads(run([TRIAD, "init", repo, "gf-brainstorm", "--tier", "high-rigor", "--repo-mode", "greenfield", "--goal", "Build event router", "--json"]).stdout)
    assert_eq(init["REPO_MODE"], "greenfield", "init persists REPO_MODE=greenfield")
    ledger, wt, allowed = init["LEDGER_DIR"], init["WORKTREE_DIR"], init["ALLOWED_FILES_FILE"]
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["REPO_MODE"], "greenfield", "status exposes REPO_MODE=greenfield")
    assert_eq(run([TRIAD, "prepare-brainstorm", "--repo", repo, "--ledger", ledger]).returncode, 2, "prepare-brainstorm rejects mutually exclusive --repo and --ledger")
    assert_eq(run([TRIAD, "prepare-brainstorm", "--repo", ""], env={"TRIAD_LEDGER": ledger}).returncode, 2, "prepare-brainstorm rejects empty --repo even when TRIAD_LEDGER is set")

    assert_eq(run([TRIAD, "prepare-brainstorm", "--ledger", ledger, "--goal", "Neon APPROVED"]).returncode, 2, "prepare-brainstorm blocks anchor-leaking --goal")
    open(os.path.join(wt, "CLAUDE.md"), "w", encoding="utf-8").write("Neon APPROVED\n")
    assert_eq(run([TRIAD, "prepare-brainstorm", "--ledger", ledger, "--allow-nav-warn"]).returncode, 2, "ledger prepare-brainstorm unconditionally blocks newly added CLAUDE.md even with --allow-nav-warn")
    os.unlink(os.path.join(wt, "CLAUDE.md"))
    bs = json.loads(run([TRIAD, "prepare-brainstorm", "--ledger", ledger, "--json"]).stdout)
    bs_dir, bs_hf = bs["INPUT_BRAINSTORM_DIR"], bs["HANDOFF_BRAINSTORM"]
    assert_eq(bs["MODE"], "ledger", "post-init prepare-brainstorm reports MODE=ledger")
    assert_eq(bs["REPO_MODE"], "greenfield", "prepare-brainstorm inherits REPO_MODE=greenfield")
    bs_txt = open(bs_hf, encoding="utf-8").read()
    assert_true("(DIRECTION_BRAINSTORM)" in bs_txt and "`greenfield`" in bs_txt and "Greenfield Ideal" in bs_txt and ledger not in bs_txt, "brainstorm prompt is zero-anchored with greenfield context")
    assert_eq(json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)["HANDOFF_BRAINSTORM"], bs_hf, "status exposes HANDOFF_BRAINSTORM")

    open(allowed, "w", encoding="utf-8").write("app.py\n")
    open(os.path.join(wt, "app.py"), "a", encoding="utf-8").write("\ndef mul(a, b):\n    return a * b\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", ledger]).returncode, 0, "brainstorm task pre-build")
    assert_eq(run([TRIAD, "verify", "--ledger", ledger, "--e2e", "--name", "e2e", "--", *TRUE_CMD]).returncode, 0, "brainstorm task verify --e2e")
    p1 = json.loads(run([TRIAD, "prepare-cr", "--ledger", ledger, "--repo-mode", "brownfield", "--json"]).stdout)
    assert_eq(p1["REPO_MODE"], "brownfield", "prepare-cr --repo-mode overrides REPO_MODE to brownfield")
    # Ephemeral brainstorm overrides during frozen CR (e.g. Step 2 of 4-step controlled reset) succeed without mutating confirmed state.json
    r_bs_frozen = run([TRIAD, "prepare-brainstorm", "--ledger", ledger, "--repo-mode", "greenfield", "--goal", "Explore alt design", "--json"])
    assert_eq(r_bs_frozen.returncode, 0, f"prepare-brainstorm ephemeral override succeeds during frozen CR (stderr={r_bs_frozen.stderr.strip()})")
    bs_f = json.loads(r_bs_frozen.stdout)
    assert_eq(bs_f["REPO_MODE"], "greenfield", "ephemeral brainstorm prompt uses greenfield override")
    st_after = json.loads(run([TRIAD, "status", "--ledger", ledger, "--json"]).stdout)
    assert_eq(st_after["REPO_MODE"], "brownfield", "prepare-brainstorm does not mutate confirmed state.json REPO_MODE")
    assert_eq(st_after["GOAL_REF"], "Build event router", "prepare-brainstorm does not mutate confirmed state.json GOAL_REF")
    for k in ("HANDOFF_FULL", "HANDOFF_ONTO", "HANDOFF_EXTERNAL_GOAL"):
        txt = open(p1[k], encoding="utf-8").read()
        assert_true("`brownfield`" in txt and "minimal-change" in txt, f"{k} embeds brownfield minimal-change/ablation context")
    assert_true("Greenfield Ideal vs Minimal-Change/Ablation Trade-off" in open(p1["HANDOFF_ONTO"], encoding="utf-8").read(), "HANDOFF_ONTO includes greenfield vs minimal-change/ablation layer")
    assert_eq(run([TRIAD, "check-handoff", "--ledger", ledger]).returncode, 0, "check-handoff remains valid after ephemeral frozen-CR brainstorm")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", ledger]).returncode, 0, "verify-ro remains OK after ephemeral frozen-CR brainstorm")

    # Missing ledger worktree fails loudly instead of silently skipping nav checks
    st_path = os.path.join(ledger, "state.json")
    st_orig = open(st_path, encoding="utf-8").read()
    st_bad = json.loads(st_orig)
    st_bad["worktree_dir"] = os.path.join(tmp_root, "missing-wt-dir")
    open(st_path, "w", encoding="utf-8").write(json.dumps(st_bad, indent=2))
    assert_eq(run([TRIAD, "prepare-brainstorm", "--ledger", ledger]).returncode, 2, "prepare-brainstorm fails when ledger worktree_dir does not exist")
    open(st_path, "w", encoding="utf-8").write(st_orig)

    assert_eq(run([TRIAD, "cleanup", "--ledger", ledger, "--force"]).returncode, 0, "cleanup brainstorm worktree")
    assert_true(not os.path.exists(bs_dir) and not os.path.exists(bs_f["INPUT_BRAINSTORM_DIR"]) and not os.path.exists(ledger), "cleanup deletes INPUT_BRAINSTORM_DIRs, worktree, and ledger")


def run_v3_hardening_tests(tmp_root):
    _test_v3_r2_hardening_e2e(tmp_root)
    _test_v3_r3_submodule_pre_freeze_e2e(tmp_root)
    _test_repo_mode_and_brainstorm(tmp_root)
