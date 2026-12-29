"""Cross-platform and Windows compatibility unit + integration tests for triad-delivery."""

import json
import os
import subprocess
import sys
import time

from test_helpers import (
    CAN_SYMLINK, REAL_SKILL, SCRIPTS, TRIAD, TRUE_CMD,
    assert_eq, assert_true, get_bash, git_commit, make_dir_link, rm_dir_link, run,
)


def _init_mini_repo(repo_dir):
    os.makedirs(repo_dir, exist_ok=True)
    assert_eq(run(["git", "init", "-b", "main"], cwd=repo_dir).returncode, 0, f"git init {os.path.basename(repo_dir)}")
    for k, v in (("user.email", "t@e.com"), ("user.name", "T"), ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")):
        run(["git", "config", k, v], cwd=repo_dir)
    open(os.path.join(repo_dir, "a.py"), "w", encoding="utf-8", newline="\n").write("A = 1\n")
    run(["git", "add", "."], cwd=repo_dir)
    assert_eq(git_commit(repo_dir, "-m", "init").returncode, 0, f"commit {os.path.basename(repo_dir)}")


def run_win_compat_tests(triad_mod, tmp_root, repo):
    compat = triad_mod._triad_compat
    bash_exe = get_bash()

    assert_true(os.path.isfile(bash_exe), f"find_bash resolves existing executable ({bash_exe})")
    old_tb = os.environ.get("TRIAD_BASH")
    try:
        os.environ["TRIAD_BASH"] = os.path.join(tmp_root, "no-such-bash.exe")
        raised = False
        try:
            compat.find_bash()
        except RuntimeError:
            raised = True
        assert_true(raised, "find_bash raises RuntimeError when TRIAD_BASH points to missing file")
    finally:
        if old_tb is None:
            os.environ.pop("TRIAD_BASH", None)
        else:
            os.environ["TRIAD_BASH"] = old_tb

    r_nobash_unit = run(
        [sys.executable, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import test_helpers; print('LAZY_OK')", os.path.join(REAL_SKILL, "tests")],
        env={"TRIAD_BASH": os.path.join(tmp_root, "no-such-bash.exe")},
    )
    assert_eq(r_nobash_unit.returncode, 0, f"importing test_helpers does not require Bash eagerly (stderr={r_nobash_unit.stderr.strip()})")
    assert_true("LAZY_OK" in r_nobash_unit.stdout, "test_helpers lazy bash import succeeded")

    r_bad_bash = run([TRIAD, "init", repo, "bad-bash-env"], env={"TRIAD_BASH": os.path.join(tmp_root, "no-such-bash.exe")})
    assert_eq(r_bad_bash.returncode, 2, "CLI init exits 2 cleanly when TRIAD_BASH is invalid")
    assert_true("ERROR:" in r_bad_bash.stderr and "TRIAD_BASH" in r_bad_bash.stderr, "invalid TRIAD_BASH emits ERROR without traceback")

    lock_path = os.path.join(tmp_root, "compat-test.lock")
    order_log = os.path.join(tmp_root, "lock-order.log")
    child_code = (
        "import importlib.util, sys\n"
        "spec = importlib.util.spec_from_file_location('tc', sys.argv[1])\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "with mod.file_lock(sys.argv[2]):\n"
        "    with open(sys.argv[3], 'a', encoding='utf-8') as fh:\n"
        "        fh.write('CHILD\\n')\n"
    )
    compat_py = os.path.join(SCRIPTS, "lib", "triad_compat.py")
    with compat.file_lock(lock_path):
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", child_code, compat_py, lock_path, order_log],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(0.25)
        assert_true(proc.poll() is None, "child process blocks while parent holds cross-platform file_lock")
        with open(order_log, "a", encoding="utf-8") as fh:
            fh.write("PARENT\n")
    _, err = proc.communicate(timeout=10)
    assert_eq(proc.returncode, 0, f"contended child acquired lock after parent release (stderr={err.strip()})")
    with open(order_log, encoding="utf-8") as fh:
        assert_eq(fh.read().splitlines(), ["PARENT", "CHILD"], "file_lock enforces strict cross-process ordering")

    fake_home = os.path.join(tmp_root, "compat-home")
    old_home = os.environ.get("HOME")
    try:
        os.environ["HOME"] = fake_home
        assert_eq(compat.resolve_home_dir(), fake_home, "resolve_home_dir honors explicit HOME override")
        assert_eq(
            compat.expand_user_path("~/.local/state/triad-delivery/delivery-ledger.tsv"),
            os.path.join(fake_home, ".local", "state", "triad-delivery", "delivery-ledger.tsv"),
            "expand_user_path honors explicit HOME override with normalized separators",
        )
        assert_eq(
            compat.expand_user_path("~//nested/file.txt"),
            os.path.join(fake_home, "nested", "file.txt"),
            "expand_user_path strips duplicate leading slashes after ~/",
        )
        lib_dir = os.path.join(SCRIPTS, "lib")
        if lib_dir not in sys.path:
            sys.path.insert(0, lib_dir)
        import nav_patterns as np_mod
        sample_p = os.path.join(fake_home, ".agent-ledgers", "demo-task")
        assert_true("~/".join(("", ".agent-ledgers/demo-task")) in np_mod.path_aliases(sample_p), "nav_patterns.path_aliases generates ~/ alias for explicit HOME")
    finally:
        if old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = old_home

    gitattr_path = os.path.join(REAL_SKILL, ".gitattributes")
    assert_true(os.path.isfile(gitattr_path), ".gitattributes exists in repository root")
    gitattr_txt = open(gitattr_path, encoding="utf-8").read()
    for token in ("eol=lf", "*.sh", "*.py", "*.md", "scripts/triad"):
        assert_true(token in gitattr_txt, f".gitattributes enforces LF rule containing {token}")
    for lf_rel in ("SKILL.md", "scripts/triad", "scripts/init-worktree.sh", "scripts/cr-lifecycle.sh", "scripts/commit-reviewed-tree.sh", "scripts/clean-out-of-scope.sh"):
        raw = open(os.path.join(REAL_SKILL, *lf_rel.split("/")), "rb").read()
        assert_true(b"\r\n" not in raw, f"{lf_rel} uses LF line endings (no CRLF)")

    blocker_file = os.path.join(tmp_root, "not-a-dir.txt")
    open(blocker_file, "w", encoding="utf-8").write("x\n")
    assert_true(compat.has_trailing_sep("a/"), "has_trailing_sep detects trailing '/'")
    assert_true(bool(compat.check_parent_components_are_dirs(os.path.join(blocker_file, "report.md"))), "check_parent_components_are_dirs catches file parent component")
    assert_eq(compat.check_parent_components_are_dirs(os.path.join(tmp_root, "ok", "report.md")), "", "check_parent_components_are_dirs allows valid/new parent dir")
    sleep_kw = {"start_new_session": True} if hasattr(os, "killpg") else {}
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **sleep_kw)
    compat.kill_process_group_or_proc(sleeper, grace=1.0)
    assert_true(sleeper.poll() is not None, "kill_process_group_or_proc terminates child cleanly on current OS")

    standalone_env = {"MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*", "TRIAD_PYTHON": ""}
    r_sh = run([os.path.join(SCRIPTS, "cr-lifecycle.sh"), "check-submodules", repo], env=standalone_env)
    assert_eq(r_sh.returncode, 0, f"standalone cr-lifecycle.sh succeeds under MSYS_NO_PATHCONV=1 (stderr={r_sh.stderr.strip()})")

    utf_ws = os.path.join(tmp_root, "utf8-测试-ws")
    utf_repo = os.path.join(utf_ws, "中文仓库")
    _init_mini_repo(utf_repo)
    utf_env = {"PYTHONUTF8": "0", "MSYS_NO_PATHCONV": "1"}
    r_uinit = run([TRIAD, "init", utf_repo, "utf-task", "--goal", "支持中文目标—验证编码", "--json"], env=utf_env)
    assert_eq(r_uinit.returncode, 0, f"triad init handles non-ASCII path & Chinese goal under PYTHONUTF8=0 (stderr={r_uinit.stderr.strip()})")
    u_data = json.loads(r_uinit.stdout)
    assert_eq(u_data["GOAL_REF"], "支持中文目标—验证编码", "Chinese --goal round-trips cleanly under PYTHONUTF8=0")
    u_wt, u_led, u_allow = u_data["WORKTREE_DIR"], u_data["LEDGER_DIR"], u_data["ALLOWED_FILES_FILE"]

    if os.name == "nt":
        for bad_entry in ("sub\\a.py\n", "C:/outside/a.py\n", "C:\\outside\\a.py\n"):
            open(u_allow, "w", encoding="utf-8", newline="\n").write(bad_entry)
            assert_eq(run([TRIAD, "pre-build", "--ledger", u_led], env=utf_env).returncode, 2, f"Windows allowlist rejects {bad_entry.strip()!r}")

    open(u_allow, "w", encoding="utf-8", newline="\n").write("a.py\n")
    open(os.path.join(u_wt, "a.py"), "a", encoding="utf-8", newline="\n").write("B = 2\n")
    assert_eq(run([TRIAD, "pre-build", "--ledger", u_led], env=utf_env).returncode, 0, "pre-build succeeds under PYTHONUTF8=0 on non-ASCII worktree")
    assert_eq(run([TRIAD, "verify", "--ledger", u_led, "--e2e", "--name", "utf-e2e", "--", *TRUE_CMD], env=utf_env).returncode, 0, "verify --e2e succeeds under PYTHONUTF8=0")
    assert_eq(run([TRIAD, "prepare-cr", "--ledger", u_led, "--scope", "full"], env=utf_env).returncode, 0, "prepare-cr succeeds under PYTHONUTF8=0")
    assert_eq(run([TRIAD, "verify-ro", "--ledger", u_led], env=utf_env).returncode, 0, "verify-ro succeeds under PYTHONUTF8=0")
    slash_msg = "/correct: preserve /api/v1 & foo:/bar in commit message"
    r_cmsg = run([TRIAD, "commit", "--ledger", u_led, "-m", slash_msg, "--json"], env=utf_env)
    assert_eq(r_cmsg.returncode, 0, f"triad commit preserves leading-slash message (stderr={r_cmsg.stderr.strip()})")
    actual_msg = run(["git", "-C", u_wt, "log", "-1", "--format=%s"]).stdout.strip()
    assert_eq(actual_msg, slash_msg, "commit message starting with '/' was not mangled by MSYS2 pathconv")

    if os.name == "nt":
        assert_true(compat.has_trailing_sep("C:\\foo\\"), "Windows has_trailing_sep detects trailing '\\'")
        assert_eq(compat.strip_trailing_sep(""), "", "strip_trailing_sep preserves empty string")
        assert_eq(compat.strip_trailing_sep("C:\\"), "C:\\", "Windows strip_trailing_sep preserves drive root C:\\")
        assert_eq(compat.strip_trailing_sep("C:/"), "C:\\", "Windows strip_trailing_sep normalizes C:/ to C:\\")
        assert_eq(compat.strip_trailing_sep("C:\\foo\\bar\\"), "C:\\foo\\bar", "Windows strip_trailing_sep strips trailing sep")
        assert_eq(compat.strip_trailing_sep("\\\\srv\\share\\"), "\\\\srv\\share\\", "Windows strip_trailing_sep preserves UNC root")
        assert_true(compat.is_fs_root("C:\\") and compat.is_fs_root("\\\\srv\\share\\"), "is_fs_root detects Windows drive & UNC roots")
        assert_true(not compat.is_fs_root("C:\\Users") and not compat.is_fs_root("C:"), "is_fs_root rejects non-roots and drive-relative C:")
        assert_true(triad_mod.path_inside("Z:\\demo", "Z:\\"), "path_inside handles Windows drive root Z:\\")
        assert_true(not triad_mod.path_inside("D:\\demo", "C:\\"), "path_inside separates distinct Windows drives")
        win_aliases = np_mod.path_aliases(r"C:\Users\Demo\custom-ledger")
        assert_true("/c/Users/Demo/custom-ledger" in win_aliases, "nav_patterns.path_aliases emits MSYS2 /c/... alias for Windows path")
        msys_aliases = np_mod.path_aliases("/d/work/custom-ledger")
        assert_true("D:/work/custom-ledger" in msys_aliases and r"D:\work\custom-ledger" in msys_aliases, "nav_patterns.path_aliases emits Windows drive aliases for MSYS2 /d/... path")
        assert_true(compat._is_windows_bash_stub(r"C:\Windows\System32\bash.exe"), "_is_windows_bash_stub detects System32 WSL stub")
        assert_true(not compat._is_windows_bash_stub(bash_exe), "resolved Git Bash is not flagged as WSL stub")

        usr_bash = os.path.join(os.path.dirname(os.path.dirname(bash_exe)), "usr", "bin", "bash.exe")
        if os.path.isfile(usr_bash):
            r_ub = run([usr_bash, os.path.join(SCRIPTS, "cr-lifecycle.sh"), "check-submodules", repo], env=standalone_env)
            assert_eq(r_ub.returncode, 0, f"usr/bin/bash.exe runs cr-lifecycle.sh cleanly with self-bootstrapped /usr/bin PATH (stderr={r_ub.stderr.strip()})")

        shim_dir = os.path.join(tmp_root, "cmd-shims")
        os.makedirs(shim_dir, exist_ok=True)
        open(os.path.join(shim_dir, "triad_shim_ok.cmd"), "w", encoding="utf-8", newline="\r\n").write("@echo SHIM_OK\n@exit /b 0\n")
        open(os.path.join(shim_dir, "rel_tool"), "w", encoding="utf-8", newline="\n").write("#!/bin/sh\necho posix\n")
        open(os.path.join(shim_dir, "rel_tool.cmd"), "w", encoding="utf-8", newline="\r\n").write("@echo REL_OK\n@exit /b 0\n")
        assert_eq(
            os.path.normcase(compat.resolve_executable("./rel_tool", cwd=shim_dir)),
            os.path.normcase(os.path.join(shim_dir, "rel_tool.cmd")),
            "resolve_executable prefers PATHEXT .cmd over extensionless POSIX sh for relative commands",
        )
        shim_env = {"PATH": shim_dir + os.pathsep + os.environ.get("PATH", "")}

        junc_ws = os.path.join(tmp_root, "junc-ws")
        junc_repo = os.path.join(junc_ws, "jrepo")
        ext_target = os.path.join(tmp_root, "ext-ledger-target")
        os.makedirs(ext_target, exist_ok=True)
        _init_mini_repo(junc_repo)
        open(os.path.join(junc_repo, ".gitignore"), "w", encoding="utf-8", newline="\n").write("node_modules/\n")
        run(["git", "add", ".gitignore"], cwd=junc_repo)
        assert_eq(git_commit(junc_repo, "-m", "ignore node_modules").returncode, 0, "commit gitignore for junction test")
        junc_path = os.path.join(junc_ws, ".agent-ledgers")
        make_dir_link(ext_target, junc_path)
        try:
            r_j = run([TRIAD, "init", junc_repo, "junc-blocked"])
            assert_eq(r_j.returncode, 2, "triad init rejects NTFS junction LEDGER_ROOT on Windows")
            assert_true("symlink" in r_j.stderr.lower() or "real directory" in r_j.stderr.lower(), "NTFS junction init rejection explains unsafe LEDGER_ROOT")
        finally:
            rm_dir_link(junc_path)

        j_init = json.loads(run([TRIAD, "init", junc_repo, "junc-wt-check", "--json"]).stdout)
        j_wt, j_led, j_allow = j_init["WORKTREE_DIR"], j_init["LEDGER_DIR"], j_init["ALLOWED_FILES_FILE"]
        open(j_allow, "w", encoding="utf-8-sig", newline="\n").write("a.py\n")
        a_path = os.path.join(j_wt, "a.py")
        a_before_bom = open(a_path, encoding="utf-8").read()
        open(a_path, "a", encoding="utf-8", newline="\n").write("BOM_OK = 1\n")
        try:
            assert_eq(run([TRIAD, "pre-build", "--ledger", j_led]).returncode, 0, "pre-build accepts UTF-8 BOM allowlist for modified in-scope file")
            assert_true("BOM_OK = 1" in open(a_path, encoding="utf-8").read(), "UTF-8 BOM allowlist preserves modified a.py without reverting")
        finally:
            open(a_path, "w", encoding="utf-8", newline="\n").write(a_before_bom)
        probe_file = os.path.join(j_wt, "hygiene_probe.txt")
        open(probe_file, "w", encoding="utf-8", newline="\n").write("probe\n")
        try:
            assert_eq(run([TRIAD, "hygiene", "--ledger", j_led], env={"GIT_LITERAL_PATHSPECS": "1"}).returncode, 0, "diff-hygiene succeeds with untracked probe when GIT_LITERAL_PATHSPECS=1 is set")
        finally:
            if os.path.exists(probe_file):
                os.unlink(probe_file)
        decoy_bare = os.path.join(j_wt, "triad_shim_ok")
        decoy_js = os.path.join(j_wt, "triad_shim_ok.js")
        open(decoy_bare, "w", encoding="utf-8", newline="\n").write("#!/bin/sh\nexit 1\n")
        open(decoy_js, "w", encoding="utf-8", newline="\n").write("throw new Error('decoy');\n")
        open(j_allow, "w", encoding="utf-8", newline="\n").write("a.py\ntriad_shim_ok\ntriad_shim_ok.js\n")
        try:
            assert_eq(run([TRIAD, "pre-build", "--ledger", j_led]).returncode, 0, "pre-build locks tree with cwd decoys for PATHEXT verify test")
            shadow_env = dict(shim_env, PATHEXT=".COM;.EXE;.BAT;.CMD;.JS;.VBS;.PY")
            assert_eq(
                os.path.normcase(compat.resolve_executable("triad_shim_ok", env=shadow_env, cwd=j_wt)),
                os.path.normcase(os.path.join(shim_dir, "triad_shim_ok.cmd")),
                "resolve_executable skips cwd extensionless and .js decoys to resolve PATH .cmd",
            )
            assert_true(os.path.normcase(compat.resolve_executable("git", env=None, cwd=j_wt)) != "git", "resolve_executable finds host PATH git when env is None")
            assert_eq(compat.resolve_executable("git", env={}, cwd=j_wt), "git", "resolve_executable honors explicit empty env={} without leaking host PATH")
            assert_eq(run([TRIAD, "verify", "--ledger", j_led, "--name", "cmd-pathext", "--", "triad_shim_ok"], env=shadow_env).returncode, 0, "triad verify resolves PATH .cmd despite cwd extensionless/.js decoys")
            assert_eq(run([TRIAD, "verify", "--ledger", j_led, "--name", "rel-pathext", "--", os.path.join(shim_dir, "rel_tool")]).returncode, 0, "triad verify resolves path-qualified .cmd over POSIX sh")
        finally:
            for dp in (decoy_bare, decoy_js):
                if os.path.exists(dp):
                    os.unlink(dp)
            open(j_allow, "w", encoding="utf-8", newline="\n").write("a.py\n")
        assert_eq(
            os.path.normcase(compat.resolve_executable("rel_tool", env={"PATH": ""}, cwd=shim_dir)),
            os.path.normcase(os.path.join(shim_dir, "rel_tool.cmd")),
            "resolve_executable resolves bare .cmd from explicit cwd without leaking caller CWD",
        )

        nested_repo = os.path.join(j_wt, "nested_untracked_repo")
        _init_mini_repo(nested_repo)
        try:
            r_nested = run([TRIAD, "pre-build", "--ledger", j_led])
            assert_eq(r_nested.returncode, 2, "pre-build aborts on untracked nested git repo on Windows")
            assert_true("nested git" in r_nested.stderr.lower() or "untracked directory" in r_nested.stderr.lower(), "nested git repo abort explains nested repository")
        finally:
            import shutil as _sh
            def _rm_ro(fn, p, _ei):
                os.chmod(p, 0o700)
                fn(p)
            _sh.rmtree(nested_repo, onerror=_rm_ro)

        ext_sec_dir = os.path.join(tmp_root, "ext-junc-secret")
        ext_empty_dir = os.path.join(tmp_root, "ext-junc-empty")
        os.makedirs(ext_sec_dir, exist_ok=True)
        os.makedirs(ext_empty_dir, exist_ok=True)
        ext_sec_file = os.path.join(ext_sec_dir, "keep.txt")
        open(ext_sec_file, "w", encoding="utf-8").write("DO_NOT_DELETE\n")

        os.makedirs(os.path.join(j_wt, "node_modules"), exist_ok=True)
        ign_junc = os.path.join(j_wt, "node_modules", "pkg_link")
        make_dir_link(ext_sec_dir, ign_junc)
        try:
            assert_eq(run([TRIAD, "pre-build", "--ledger", j_led]).returncode, 0, "gitignored node_modules NTFS junction does not falsely trigger pre-build abort")
            r_cl_ign = run([TRIAD, "cleanup", "--ledger", j_led, "--force"])
            assert_eq(r_cl_ign.returncode, 2, "triad cleanup --force refuses removing worktree with gitignored NTFS junction")
            assert_true("NTFS junction" in r_cl_ign.stderr, "cleanup refusal stderr names Windows NTFS junction")
            assert_true(os.path.isfile(ext_sec_file) and open(ext_sec_file, encoding="utf-8").read().strip() == "DO_NOT_DELETE", "refused cleanup --force preserves external file behind gitignored NTFS junction")
        finally:
            rm_dir_link(ign_junc)
            os.rmdir(os.path.join(j_wt, "node_modules"))

        forced_dir = os.path.join(j_wt, "node_modules")
        forced_file = os.path.join(forced_dir, "forced_link")
        os.makedirs(forced_dir, exist_ok=True)
        open(forced_file, "w", encoding="utf-8", newline="\n").write("tracked\n")
        assert_eq(run(["git", "-C", j_wt, "add", "-f", "node_modules/forced_link"]).returncode, 0, "force-stage file under ignored node_modules")
        os.unlink(forced_file)
        make_dir_link(ext_sec_dir, forced_file)
        try:
            assert_eq(compat.find_active_junctions(j_wt), ["node_modules/forced_link"], "find_active_junctions catches force-tracked path replaced by NTFS junction inside ignored dir")
        finally:
            rm_dir_link(forced_file)
            run(["git", "-C", j_wt, "rm", "-f", "--cached", "node_modules/forced_link"])

        pkg_dir = os.path.join(forced_dir, "pkg")
        os.makedirs(pkg_dir, exist_ok=True)
        open(os.path.join(pkg_dir, "index.js"), "w", encoding="utf-8", newline="\n").write("module.exports = 1;\n")
        assert_eq(run(["git", "-C", j_wt, "add", "-f", "node_modules/pkg/index.js"]).returncode, 0, "force-stage nested file under ignored node_modules/pkg")
        os.unlink(os.path.join(pkg_dir, "index.js"))
        os.rmdir(pkg_dir)
        make_dir_link(ext_sec_dir, pkg_dir)
        try:
            assert_eq(compat.find_active_junctions(j_wt), ["node_modules/pkg"], "find_active_junctions catches tracked parent dir replaced by NTFS junction inside ignored dir")
        finally:
            rm_dir_link(pkg_dir)
            run(["git", "-C", j_wt, "rm", "-f", "--cached", "node_modules/pkg/index.js"])

        ci_blob = run(["git", "-C", j_wt, "hash-object", "-w", "a.py"]).stdout.strip()
        assert_eq(run(["git", "-C", j_wt, "update-index", "--add", "--cacheinfo", f"100644,{ci_blob},Node_Modules/Case_Dir/item.txt"]).returncode, 0, "stage mixed-case tracked path under ignored dir")
        case_dir = os.path.join(forced_dir, "case_dir")
        make_dir_link(ext_sec_dir, case_dir)
        try:
            assert_eq(compat.find_active_junctions(j_wt), ["node_modules/case_dir"], "find_active_junctions folds case for tracked_dirs on case-insensitive Windows NTFS")
        finally:
            rm_dir_link(case_dir)
            run(["git", "-C", j_wt, "rm", "-f", "--cached", "Node_Modules/Case_Dir/item.txt"])
            os.rmdir(forced_dir)

        if CAN_SYMLINK:
            dir_sym = os.path.join(j_wt, "sym_dir_probe")
            os.symlink(ext_sec_dir, dir_sym, target_is_directory=True)
            try:
                assert_eq(compat.find_active_junctions(j_wt), [], "find_active_junctions does not misclassify NTFS directory symlink as junction")
            finally:
                os.rmdir(dir_sym)

        j_cases = (
            ("populated", ext_sec_dir),
            ("empty", ext_empty_dir),
            ("dangling", os.path.join(tmp_root, "nonexistent-junc-tgt")),
        )
        assert_eq(len(j_cases), 3, "j_cases non-empty")
        for j_label, j_target in j_cases:
            wt_j = os.path.join(j_wt, f"junc_{j_label}")
            make_dir_link(j_target, wt_j)
            try:
                assert_eq(run([TRIAD, "pre-build", "--ledger", j_led]).returncode, 2, f"pre-build aborts safely on {j_label} untracked NTFS junction")
                assert_eq(run([sys.executable, "-B", os.path.join(SCRIPTS, "lib", "snapshot.py"), "tree", j_wt]).returncode, 1, f"snapshot.py tree refuses {j_label} active NTFS junction")
            finally:
                rm_dir_link(wt_j)
        assert_true(os.path.isfile(ext_sec_file) and open(ext_sec_file, encoding="utf-8").read().strip() == "DO_NOT_DELETE", "untracked NTFS junction checks preserve external file untouched")

        a_orig = open(os.path.join(j_wt, "a.py"), encoding="utf-8").read()
        open(j_allow, "w", encoding="utf-8", newline="\n").write(".gitignore\n")
        os.unlink(os.path.join(j_wt, "a.py"))
        make_dir_link(ext_sec_dir, os.path.join(j_wt, "a.py"))
        try:
            assert_eq(run([TRIAD, "pre-build", "--ledger", j_led]).returncode, 2, "pre-build aborts when tracked file is replaced by NTFS junction")
            assert_true(os.path.isfile(ext_sec_file) and open(ext_sec_file, encoding="utf-8").read().strip() == "DO_NOT_DELETE", "tracked-replaced NTFS junction abort preserves external file untouched")
        finally:
            rm_dir_link(os.path.join(j_wt, "a.py"))
            open(os.path.join(j_wt, "a.py"), "w", encoding="utf-8", newline="\n").write(a_orig)
        assert_eq(run([TRIAD, "cleanup", "--ledger", j_led, "--force"]).returncode, 0, "cleanup junction test worktree")

        sys_drive = (os.environ.get("SystemDrive") or "C:").rstrip("\\/") + "\\"
        for bad_root in (sys_drive, os.environ.get("SystemRoot", r"C:\Windows"), os.path.join(sys_drive, "Users")):
            assert_true(not triad_mod.safe_to_remove(bad_root, repo, []), f"safe_to_remove rejects Windows protected root {bad_root}")
    else:
        assert_eq(compat.strip_trailing_sep("/"), "/", "POSIX strip_trailing_sep preserves /")
        assert_eq(compat.strip_trailing_sep("/tmp/a/"), "/tmp/a", "POSIX strip_trailing_sep strips trailing /")
        assert_true(compat.is_fs_root("/") and not compat.is_fs_root("/tmp"), "POSIX is_fs_root matches only /")

    assert_eq(run([TRIAD, "cleanup", "--ledger", u_led, "--skip-ledger", "--bind-branch", "feat/utf-ok"], env=utf_env).returncode, 0, "cleanup non-ASCII worktree under PYTHONUTF8=0")
