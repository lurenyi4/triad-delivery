#!/usr/bin/env bash
# clean-out-of-scope.sh
# 检测独立隔离 linked Git worktree 中相对于明确基线 BASE_SHA 的所有改动（含工作区、暂存区、重命名、子模块、未跟踪文件），
# 将不在 ALLOWED_FILES_FILE 白名单内的越权改动记录到 REPORT_FILE，并按 BASE_SHA 精确还原。
# 安全护栏：默认拒绝主工作区与 HEAD != BASE_SHA；用逐级 samefile 校验防 macOS 大小写不敏感别名（同时禁止白名单与报告落入仓根）；
# 拒绝白名单含绝对路径/`..`/非法条目；用清位 assume-unchanged 与 skip-worktree 的临时索引扫描工作区防漏报；
# --ignore-submodules=none 强制暴露脏子模块；open('x') 独占创建报告、exec python3 直收信号、清理后强制二次复扫。

set -euo pipefail
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES MSYS_NO_PATHCONV MSYS2_ARG_CONV_EXCL
export GIT_LITERAL_PATHSPECS=1 PYTHONUTF8=1
[ -d /usr/bin ] && case ":$PATH:" in *:/usr/bin:*) ;; *) PATH="$PATH:/usr/bin" ;; esac

ALLOW_MAIN_WORKTREE=0
ALLOW_DIVERGED_BASE=0
while [ "$#" -gt 0 ]; do
  case "${1:-}" in
    --allow-main-worktree)
      ALLOW_MAIN_WORKTREE=1
      shift
      ;;
    --allow-diverged-base)
      ALLOW_DIVERGED_BASE=1
      shift
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "Unknown option: $1" >&2
      echo "Usage: $0 [--allow-main-worktree] [--allow-diverged-base] <worktree_dir> <base_sha> <allowed_files_file> <report_file>" >&2
      exit 2
      ;;
    *)
      break
      ;;
  esac
done

if [ "$#" -ne 4 ]; then
  echo "Usage: $0 [--allow-main-worktree] [--allow-diverged-base] <worktree_dir> <base_sha> <allowed_files_file> <report_file>" >&2
  exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${TRIAD_PYTHON:-}"; if [ -z "$PYTHON_BIN" ]; then for _p in python3 python; do "$_p" -c 'import sys; raise SystemExit(0 if sys.version_info>=(3,9) else 1)' >/dev/null 2>&1 && { PYTHON_BIN="$_p"; break; }; done; PYTHON_BIN="${PYTHON_BIN:-python3}"; fi

realpath_py() {
  "$PYTHON_BIN" -B -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1"
}

WORKTREE_INPUT="$1"
BASE_SHA="$2"
ALLOWED_RAW="$3"
REPORT_RAW="$4"
ALLOWED_FILES_FILE="$(realpath_py "$ALLOWED_RAW")"
REPORT_FILE="$(realpath_py "$REPORT_RAW")"

if [ ! -d "$WORKTREE_INPUT" ]; then
  echo "ERROR: worktree_dir does not exist: $WORKTREE_INPUT" >&2
  exit 2
fi

if [ "$(git -C "$WORKTREE_INPUT" rev-parse --is-inside-work-tree 2>/dev/null || true)" != "true" ]; then
  echo "ERROR: worktree_dir is not a git worktree: $WORKTREE_INPUT" >&2
  exit 2
fi

WORKTREE_REAL="$(realpath_py "$WORKTREE_INPUT")"
_TOP_RAW="$(git -C "$WORKTREE_REAL" rev-parse --show-toplevel 2>/dev/null || true)"
if [ -z "$_TOP_RAW" ]; then
  echo "ERROR: failed to resolve git worktree root for: $WORKTREE_REAL" >&2
  exit 2
fi
TOPLEVEL_REAL="$(realpath_py "$_TOP_RAW")"
if [ "$WORKTREE_REAL" != "$TOPLEVEL_REAL" ]; then
  echo "ERROR: worktree_dir must be the git worktree root ($TOPLEVEL_REAL), got: $WORKTREE_REAL" >&2
  exit 2
fi

GIT_DIR_REAL="$(realpath_py "$(git -C "$WORKTREE_REAL" rev-parse --path-format=absolute --git-dir)")"
GIT_COMMON_REAL="$(realpath_py "$(git -C "$WORKTREE_REAL" rev-parse --path-format=absolute --git-common-dir)")"
if [ "$ALLOW_MAIN_WORKTREE" -eq 0 ] && [ "$GIT_DIR_REAL" = "$GIT_COMMON_REAL" ]; then
  echo "ERROR: refusing to run destructive cleanup on primary checkout ($WORKTREE_REAL). Use an isolated linked worktree (or pass --allow-main-worktree explicitly)." >&2
  exit 2
fi

if ! BASE_COMMIT="$(git -C "$WORKTREE_REAL" rev-parse --verify "${BASE_SHA}^{commit}" 2>/dev/null)"; then
  echo "ERROR: base_sha is not a valid commit in $WORKTREE_REAL: $BASE_SHA" >&2
  exit 2
fi

HEAD_COMMIT="$(git -C "$WORKTREE_REAL" rev-parse --verify HEAD 2>/dev/null || true)"
if [ "$ALLOW_DIVERGED_BASE" -eq 0 ] && [ "$HEAD_COMMIT" != "$BASE_COMMIT" ]; then
  echo "ERROR: worktree HEAD ($HEAD_COMMIT) != base_sha ($BASE_COMMIT). Pass worktree start commit as base_sha (or --allow-diverged-base explicitly) to avoid reverting pre-existing branch commits." >&2
  exit 2
fi

if [ -z "$REPORT_RAW" ]; then
  echo "ERROR: report_file must not be empty" >&2
  exit 2
fi
if [ ! -f "$ALLOWED_FILES_FILE" ]; then
  echo "ERROR: allowed_files_file does not exist (pass a file path, not inline paths): $ALLOWED_FILES_FILE" >&2
  exit 2
fi

# 逐级 samefile 校验（免疫 macOS APFS 大小写不敏感路径别名）：要求白名单与报告均位于本仓全部 worktree/gitdir/common-dir 外，且报告路径尚不存在
"$PYTHON_BIN" -B - "$SCRIPT_DIR/lib" "$TOPLEVEL_REAL" "$GIT_DIR_REAL" "$GIT_COMMON_REAL" "$ALLOWED_FILES_FILE" "$REPORT_FILE" "$ALLOWED_RAW" "$REPORT_RAW" <<'PY'
import importlib.util, os, subprocess, sys
lib_dir, wt, git_dir, git_common, allow, rep, allow_raw, rep_raw = sys.argv[1:9]
_cs = importlib.util.spec_from_file_location("_tc", os.path.join(lib_dir, "triad_compat.py"))
_tc = importlib.util.module_from_spec(_cs); _cs.loader.exec_module(_tc)

def is_inside_or_same(path_str, root_dir):
    cur = os.path.abspath(path_str)
    while True:
        if os.path.exists(cur):
            try:
                if os.path.samefile(cur, root_dir):
                    return True
            except OSError:
                pass
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    nr, np = os.path.normcase(os.path.realpath(root_dir)), os.path.normcase(os.path.realpath(path_str))
    return (np == nr or np.startswith(nr)) if nr.endswith(os.sep) else (np == nr or np.startswith(nr + os.sep))

if _tc.has_trailing_sep(rep_raw):
    sys.stderr.write(f"ERROR: report_file must be a regular file path without trailing separator: {rep_raw}\n")
    sys.exit(2)

for cand_p in (rep_raw, rep):
    bad = _tc.check_parent_components_are_dirs(cand_p)
    if bad:
        sys.stderr.write(f"ERROR: report_file parent path component is not a directory: {bad}\n")
        sys.exit(2)
    cur = os.path.dirname(os.path.abspath(cand_p))
    while cur:
        if os.path.lexists(cur):
            if not os.path.isdir(cur):
                sys.stderr.write(f"ERROR: report_file parent path component is not a directory: {cur}\n")
                sys.exit(2)
            break
        par = os.path.dirname(cur)
        if par == cur:
            break
        cur = par

roots = [("worktree", wt), ("git-dir", git_dir), ("git-common-dir", git_common)]
seen_roots = {os.path.normcase(os.path.realpath(r)) for _, r in roots}
wt_res = subprocess.run(
    ["git", "-c", "core.hooksPath=/dev/null", "-C", wt, "worktree", "list", "--porcelain", "-z"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
)
if wt_res.returncode != 0:
    sys.stderr.write(f"ERROR: failed to enumerate repository worktrees (rc={wt_res.returncode})\n")
    sys.exit(2)
wt_found_self = False
for tok in wt_res.stdout.split(b"\x00"):
    if tok.startswith(b"worktree "):
        cand = os.path.realpath(os.fsdecode(tok[9:]))
        if os.path.exists(cand) and os.path.samefile(cand, wt):
            wt_found_self = True
        key = os.path.normcase(cand)
        if key not in seen_roots:
            seen_roots.add(key)
            roots.append(("repo-worktree", cand))
if not wt_found_self:
    sys.stderr.write(f"ERROR: repository worktree list did not include current worktree: {wt}\n")
    sys.exit(2)

for root_label, root_dir in roots:
    if is_inside_or_same(allow_raw, root_dir) or is_inside_or_same(allow, root_dir):
        sys.stderr.write(f"ERROR: allowed_files_file must reside outside {root_label} ({root_dir}), got: {allow_raw}\n")
        sys.exit(2)
    if is_inside_or_same(rep_raw, root_dir) or is_inside_or_same(rep, root_dir):
        sys.stderr.write(f"ERROR: report_file must reside outside {root_label} ({root_dir}), got: {rep_raw}\n")
        sys.exit(2)
if os.path.normcase(rep) == os.path.normcase(allow):
    sys.stderr.write(f"ERROR: report_file must not alias allowed_files_file: {rep}\n")
    sys.exit(2)
if os.path.lexists(rep_raw) or os.path.lexists(rep):
    sys.stderr.write(f"ERROR: report_file already exists (use a fresh unique report path per scan): {rep_raw}\n")
    sys.exit(2)
PY

mkdir -p "$(dirname -- "$REPORT_FILE")"

# exec python3 替换 Bash 进程，确保外层发往脚本 PID 的 SIGTERM/SIGINT 直达 Python 信号处理器并终止整个子进程组后立即落盘中断
exec "$PYTHON_BIN" -B - "$SCRIPT_DIR/lib" "$WORKTREE_REAL" "$BASE_COMMIT" "$ALLOWED_FILES_FILE" "$REPORT_FILE" <<'PY'
import importlib.util, os, shutil, signal, subprocess, sys, tempfile, unicodedata

lib_dir, wt, base_sha, allow_path, report_path = sys.argv[1:6]
_cs = importlib.util.spec_from_file_location("_tc", os.path.join(lib_dir, "triad_compat.py"))
_tc = importlib.util.module_from_spec(_cs); _cs.loader.exec_module(_tc)
_hs = importlib.util.spec_from_file_location("_hg", os.path.join(lib_dir, "hygiene_git.py"))
_hg = importlib.util.module_from_spec(_hs); _hs.loader.exec_module(_hg)
drop_git = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"}
base_env = {k: v for k, v in os.environ.items() if k not in drop_git}
base_env["GIT_LITERAL_PATHSPECS"] = "1"

proc_state = {"proc": None, "spawning": False, "pending_sig": None, "rep_fh": None}
kill_active_pg = _tc.kill_process_group_or_proc
is_link = _tc.is_link_or_reparse

def handle_term(signum, _frame):
    if proc_state["spawning"]:
        proc_state["pending_sig"] = signum
        return
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    proc = proc_state["proc"]
    if proc is not None:
        kill_active_pg(proc, grace=3.0)
        proc_state["proc"] = None
    rfh = proc_state["rep_fh"]
    if rfh is not None and not rfh.closed:
        rfh.write(f"\n- **Status**: `INTERRUPTED_SIGNAL_{signum}`\n")
        rfh.flush()
        os.fsync(rfh.fileno())
        rfh.close()
    sys.exit(128 + signum)

def run_git(args, cwd=wt, check=True, env=None, input_bytes=None):
    proc_state["spawning"] = True
    popen_kw = {"start_new_session": True} if hasattr(os, "killpg") else {}
    p = subprocess.Popen(
        ["git", "-c", "core.hooksPath=/dev/null"] + args,
        cwd=cwd,
        env=env if env is not None else base_env,
        stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **popen_kw,
    )
    proc_state["proc"] = p
    proc_state["spawning"] = False
    if proc_state["pending_sig"] is not None:
        sig = proc_state["pending_sig"]
        proc_state["pending_sig"] = None
        handle_term(sig, None)
    try:
        out, err = p.communicate(input=input_bytes)
    finally:
        proc_state["proc"] = None
    res = subprocess.CompletedProcess(p.args, p.returncode, out, err)
    if check and res.returncode != 0:
        raise subprocess.CalledProcessError(res.returncode, res.args, output=out, stderr=err)
    return res

def load_allowlist(path):
    allowed = set()
    glob_chars = (b"*", b"?", b"[", b"]")
    with open(path, "rb") as fh:
        for lineno, raw in enumerate(fh.read().splitlines(), 1):
            if lineno == 1 and raw.startswith(b"\xef\xbb\xbf"):
                raw = raw[3:]
            if raw.endswith(b"\r"):
                raw = raw[:-1]
            # 与 SKILL.md 规格一致：严禁空行、绝对路径、~、尾斜杠、通配符、NUL 及空/./.. 路径段
            if not raw or not raw.strip():
                sys.stderr.write(f"ERROR: blank line not allowed in allowed_files_file at {path}:{lineno}\n")
                sys.exit(2)
            bad_win = _tc.IS_WIN and (b"\\" in raw or (len(raw) >= 2 and raw[0:1].isalpha() and raw[1:2] == b":"))
            if raw.startswith(b"/") or raw.startswith(b"~") or raw.endswith(b"/") or b"\x00" in raw or bad_win:
                sys.stderr.write(
                    f"ERROR: invalid repo-relative path at {path}:{lineno}: {os.fsdecode(raw)!r} (must be canonical POSIX repo-relative file path without leading /, ~, or trailing /)\n"
                )
                sys.exit(2)
            if any(ch in raw for ch in glob_chars):
                sys.stderr.write(
                    f"ERROR: wildcards are forbidden in allowed_files_file at {path}:{lineno}: {os.fsdecode(raw)!r}\n"
                )
                sys.exit(2)
            parts = raw.split(b"/")
            if any(part in (b"", b".", b"..") for part in parts):
                sys.stderr.write(
                    f"ERROR: invalid path segment (empty/./..) at {path}:{lineno}: {os.fsdecode(raw)!r}\n"
                )
                sys.exit(2)
            allowed.add(raw)
    if not allowed:
        sys.stderr.write(f"ERROR: allowed_files_file contains no valid paths: {path}\n")
        sys.exit(2)
    return allowed

def diff_with_cleared_tmp_index(repo_dir, diff_args):
    fd, tmp_idx = tempfile.mkstemp(prefix="triad-clean-idx-")
    os.close(fd)
    try:
        real_idx = run_git(["rev-parse", "--path-format=absolute", "--git-path", "index"], cwd=repo_dir).stdout.decode("utf-8").strip()
        if os.path.isfile(real_idx):
            shutil.copy2(real_idx, tmp_idx)
        else:
            os.unlink(tmp_idx)
        idx_env = dict(base_env, GIT_INDEX_FILE=tmp_idx)
        if os.path.isfile(tmp_idx):
            is_sparse = run_git(["config", "--bool", "--get", "core.sparseCheckout"], cwd=repo_dir, check=False).stdout.strip() == b"true"
            ls_v = run_git(["ls-files", "-v", "-z"], cwd=repo_dir, env=idx_env).stdout
            assume_clear = []
            skip_clear = []
            for e in ls_v.split(b"\x00"):
                if len(e) > 2 and e[1:2] == b" ":
                    tag = e[0:1]
                    path_b = e[2:]
                    if tag.islower():
                        assume_clear.append(path_b)
                    if tag in (b"S", b"s"):
                        if not is_sparse or os.path.lexists(os.path.join(repo_dir, os.fsdecode(path_b))):
                            skip_clear.append(path_b)
            if assume_clear:
                run_git(["update-index", "--no-assume-unchanged", "-z", "--stdin"], cwd=repo_dir, env=idx_env, input_bytes=b"\x00".join(assume_clear) + b"\x00")
            if skip_clear:
                run_git(["update-index", "--no-skip-worktree", "-z", "--stdin"], cwd=repo_dir, env=idx_env, input_bytes=b"\x00".join(skip_clear) + b"\x00")
            ls_after = run_git(["ls-files", "-v", "-z"], cwd=repo_dir, env=idx_env).stdout
            for e in ls_after.split(b"\x00"):
                if len(e) > 2 and e[1:2] == b" ":
                    tag = e[0:1]
                    path_b = e[2:]
                    if tag.islower() or (tag in (b"S", b"s") and (not is_sparse or os.path.lexists(os.path.join(repo_dir, os.fsdecode(path_b))))):
                        raise RuntimeError(f"failed to clear hidden index flag on {os.fsdecode(path_b)} in {repo_dir}")
        return run_git(diff_args, cwd=repo_dir, env=idx_env).stdout
    finally:
        for p in (tmp_idx, tmp_idx + ".lock"):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass

def submodule_is_dirty(sub_dir):
    if _tc.IS_WIN:
        if _tc.find_active_junctions(sub_dir, env=base_env):
            return True
        sub_kf = None if detect_case_insensitive_fs(sub_dir) else (lambda p: p.replace("\\", "/"))
        if _hg.list_untracked_files(sub_dir, is_link_fn=is_link, key_fn=sub_kf, include_nested_git=True):
            return True
    elif run_git(["ls-files", "--others", "--exclude-standard", "-z"], cwd=sub_dir).stdout:
        return True
    head_ok = run_git(["rev-parse", "--verify", "HEAD"], cwd=sub_dir, check=False).returncode == 0
    if head_ok:
        if run_git(["diff", "--cached", "--ignore-submodules=none", "--name-only", "-z", "HEAD"], cwd=sub_dir).stdout:
            return True
        if diff_with_cleared_tmp_index(sub_dir, ["diff", "--ignore-submodules=none", "--name-only", "-z", "HEAD"]):
            return True
    else:
        if run_git(["status", "--porcelain=v1"], cwd=sub_dir).stdout.strip():
            return True
    return False

def collect_untracked(ignore_case_flag=None):
    if _tc.IS_WIN:
        ci = detect_case_insensitive_fs() if ignore_case_flag is None else ignore_case_flag
        kf = None if ci else (lambda p: p.replace("\\", "/"))
        return [os.fsencode(p) for p in _hg.list_untracked_files(wt, is_link_fn=is_link, key_fn=kf, include_nested_git=True)]
    untracked_raw = run_git(["ls-files", "--others", "--exclude-standard", "-z"]).stdout
    return [p for p in untracked_raw.split(b"\x00") if p]

def collect_changes():
    untracked = collect_untracked()

    # 使用清除 assume-unchanged 与 skip-worktree（分两次调用防 Git 2.52 update_one 早退）的临时索引扫描工作树差异，
    # 防止带隐藏标志的越权文件仅改磁盘内容被漏报；同时保留对真实索引的 --cached 扫描。
    seen = set()
    tracked = []
    wt_raw = diff_with_cleared_tmp_index(wt, ["diff", "--no-renames", "--ignore-submodules=none", "--name-only", "-z", base_sha])
    cached_raw = run_git(["diff", "--cached", "--no-renames", "--ignore-submodules=none", "--name-only", "-z", base_sha]).stdout
    for raw in (wt_raw, cached_raw):
        for p in raw.split(b"\x00"):
            if p and p not in seen:
                seen.add(p)
                tracked.append(p)
    return untracked, tracked

def ls_tree_mode(path_bytes):
    path_str = os.fsdecode(path_bytes)
    res = run_git(["ls-tree", "--full-tree", "-z", "--", base_sha, path_str])
    entries = [e for e in res.stdout.split(b"\x00") if e]
    for entry in entries:
        meta, _, name = entry.partition(b"\t")
        if name == path_bytes:
            return meta.split(b" ", 1)[0]
    return None

def index_mode(path_bytes):
    path_str = os.fsdecode(path_bytes)
    res = run_git(["ls-files", "-s", "-z", "--", path_str])
    entries = [e for e in res.stdout.split(b"\x00") if e]
    for entry in entries:
        meta, _, name = entry.partition(b"\t")
        if name == path_bytes:
            return meta.split(b" ", 1)[0]
    return None

def norm_fold(path_bytes):
    return unicodedata.normalize("NFC", os.fsdecode(path_bytes)).casefold()

def has_allowed_under(dir_bytes, allowed, ignore_case_flag=False, allowed_fold_set=None):
    prefix = dir_bytes.rstrip(b"/") + b"/"
    if any(a.startswith(prefix) for a in allowed):
        return True
    if ignore_case_flag and allowed_fold_set:
        f_prefix = norm_fold(dir_bytes.rstrip(b"/")) + "/"
        return any(fa.startswith(f_prefix) for fa in allowed_fold_set)
    return False

def has_allowed_ancestor(path_bytes, allowed, ignore_case_flag=False, allowed_fold_set=None):
    cur = os.path.dirname(path_bytes.rstrip(b"/"))
    while cur and cur != b".":
        if cur in allowed:
            return True
        if ignore_case_flag and allowed_fold_set and norm_fold(cur) in allowed_fold_set:
            return True
        cur = os.path.dirname(cur)
    return False

def has_non_dir_ancestor(path_bytes):
    wt_b = os.fsencode(wt)
    cur = os.path.dirname(path_bytes.rstrip(b"/"))
    parts = []
    while cur and cur != b".":
        parts.append(cur)
        cur = os.path.dirname(cur)
    for anc in reversed(parts):
        full_anc = os.path.join(wt_b, anc)
        if os.path.lexists(full_anc) and not os.path.isdir(full_anc):
            return os.fsdecode(anc)
    return None

def has_symlink_ancestor(path_bytes):
    wt_b = os.fsencode(wt)
    cur = os.path.dirname(path_bytes.rstrip(b"/"))
    parts = []
    while cur and cur != b".":
        parts.append(cur)
        cur = os.path.dirname(cur)
    for anc in reversed(parts):
        full_anc = os.path.join(wt_b, anc)
        if is_link(full_anc):
            return os.fsdecode(anc)
    return None

def is_nested_git_dir(path_bytes):
    stripped = path_bytes.rstrip(b"/")
    full = os.path.join(os.fsencode(wt), stripped)
    return os.path.isdir(full) and not is_link(full) and os.path.exists(os.path.join(full, b".git"))

def prune_empty_parents(path_bytes):
    if has_symlink_ancestor(path_bytes) is not None:
        return
    wt_b = os.fsencode(wt)
    cur = os.path.dirname(path_bytes.rstrip(b"/"))
    while cur and cur != b".":
        full = os.path.join(wt_b, cur)
        if is_link(full):
            break
        try:
            os.rmdir(full)
        except OSError:
            break
        cur = os.path.dirname(cur)

# 先校验白名单再独占创建报告文件，防止无效白名单留空报告
allowed = load_allowlist(allow_path)

try:
    rep_fh = open(report_path, "x", encoding="utf-8")
except OSError as exc:
    sys.stderr.write(f"ERROR: cannot exclusively create report_file ({report_path}): {exc}\n")
    sys.exit(2)
proc_state["rep_fh"] = rep_fh

def log_rep(line):
    rep_fh.write(line + "\n")
    rep_fh.flush()
    os.fsync(rep_fh.fileno())

log_rep("# Scope Check & Out-of-Scope Cleanup Report\n")
log_rep(f"- **Worktree**: `{wt}`")
log_rep(f"- **Baseline SHA**: `{base_sha}`")
log_rep(f"- **Allowlist File**: `{allow_path}`\n")

signal.signal(signal.SIGTERM, handle_term)
signal.signal(signal.SIGINT, handle_term)

def abort_precheck(reason):
    log_rep("- **Status**: `ABORTED_PRECHECK`")
    log_rep(f"- **Abort Reason**: {reason}")
    rep_fh.close()
    sys.stderr.write(f"ERROR: {reason}\n")
    sys.exit(2)

def detect_case_insensitive_fs(repo_dir=wt):
    if run_git(["config", "--bool", "--get", "core.ignorecase"], cwd=repo_dir, check=False).stdout.strip() == b"true":
        return True
    g1, g2 = os.path.join(repo_dir, ".git"), os.path.join(repo_dir, ".GIT")
    try:
        if os.path.lexists(g1) and os.path.lexists(g2) and os.path.samefile(g1, g2):
            return True
    except OSError:
        pass
    return False

def is_gitignore_path(p_bytes, ignore_case_flag):
    base = os.path.basename(p_bytes)
    return base.lower() == b".gitignore" if ignore_case_flag else base == b".gitignore"

def build_allowlist_alias_index(allowed_set):
    ignore_case_flag = detect_case_insensitive_fs()
    fold_map = {}
    inode_map = {}
    for a in allowed_set:
        a_dec = os.fsdecode(a)
        fold_map[unicodedata.normalize("NFC", a_dec).casefold()] = a
        full_a = os.path.join(wt, a_dec)
        if os.path.lexists(full_a):
            try:
                st_a = os.lstat(full_a)
                if st_a.st_ino:
                    inode_map[(st_a.st_dev, st_a.st_ino)] = a
            except OSError:
                pass
    return ignore_case_flag, fold_map, inode_map

def find_allowlist_alias(p_bytes, ignore_case_flag, fold_map, inode_map):
    p_dec = os.fsdecode(p_bytes)
    full_p = os.path.join(wt, p_dec)
    if os.path.lexists(full_p):
        try:
            st_p = os.lstat(full_p)
            cand = inode_map.get((st_p.st_dev, st_p.st_ino)) if st_p.st_ino else None
            if cand is not None:
                return cand
        except OSError:
            pass
    key = unicodedata.normalize("NFC", p_dec).casefold()
    cand = fold_map.get(key)
    if cand is not None:
        if ignore_case_flag:
            return cand
        full_a = os.path.join(wt, os.fsdecode(cand))
        if os.path.lexists(full_p) and os.path.lexists(full_a):
            try:
                if os.path.samefile(full_p, full_a):
                    return cand
            except OSError:
                pass
    return None

try:
    if _tc.IS_WIN:
        active_juncs = _tc.find_active_junctions(wt, env=base_env)
        if active_juncs:
            abort_precheck(f"refusing to clean worktree containing Windows NTFS junction(s): {', '.join(active_juncs)}")
    untracked, tracked = collect_changes()
    tracked_set = set(tracked)
    ignore_case_flag, allowed_fold_map, allowed_inode_map = build_allowlist_alias_index(allowed)
    allowed_fold_set = set(allowed_fold_map.keys())

    for p in untracked + tracked:
        if b"\n" in p or b"\r" in p:
            abort_precheck(f"path contains CR/LF and cannot be safely matched by line-based allowlist: {p!r}")

    in_scope_list = []

    out_untracked = []
    for p in untracked:
        if p in tracked_set:
            continue
        if p in allowed:
            in_scope_list.append(f"{os.fsdecode(p)} (untracked)")
            continue
        alias_a = find_allowlist_alias(p, ignore_case_flag, allowed_fold_map, allowed_inode_map)
        if alias_a is not None:
            abort_precheck(f"filesystem case/inode alias ambiguity between untracked '{os.fsdecode(p)}' and allowlist entry '{os.fsdecode(alias_a)}'; fix spelling manually")
        sym_anc = has_symlink_ancestor(p)
        if sym_anc is not None:
            abort_precheck(f"refusing to clean untracked path '{os.fsdecode(p)}' under symlink ancestor '{sym_anc}'")
        full_u = os.path.join(os.fsencode(wt), p.rstrip(b"/"))
        if _tc.IS_WIN and _tc.is_dir_link(full_u):
            abort_precheck(f"refusing to auto-delete untracked directory symlink/junction: {os.fsdecode(p)}")
        if p.endswith(b"/") or is_nested_git_dir(p):
            abort_precheck(f"refusing to auto-delete untracked directory/nested git repository: {os.fsdecode(p)}")
        if has_allowed_under(p, allowed, ignore_case_flag, allowed_fold_set) or has_allowed_ancestor(p, allowed, ignore_case_flag, allowed_fold_set):
            abort_precheck(f"D/F conflict between untracked path '{os.fsdecode(p)}' and allowlist entries")
        out_untracked.append(p)

    out_remove = []
    out_restore = []
    out_gitlink = []

    for p in tracked:
        if p in allowed:
            in_scope_list.append(os.fsdecode(p))
            continue
        p_str = os.fsdecode(p)
        alias_a = find_allowlist_alias(p, ignore_case_flag, allowed_fold_map, allowed_inode_map)
        if alias_a is not None:
            abort_precheck(f"filesystem case/inode alias ambiguity between tracked '{p_str}' and allowlist entry '{os.fsdecode(alias_a)}'; fix spelling manually")
        sym_anc = has_symlink_ancestor(p)
        if sym_anc is not None:
            abort_precheck(f"refusing to modify/restore tracked path '{p_str}' under symlink ancestor '{sym_anc}'")
        b_mode = ls_tree_mode(p)
        i_mode = index_mode(p)
        full = os.path.join(wt, p_str)

        if _tc.IS_WIN and _tc.is_dir_link(full):
            abort_precheck(f"refusing to modify/restore tracked path '{p_str}' replaced by directory symlink/junction")

        if b_mode != b"160000" and (i_mode == b"160000" or is_nested_git_dir(p)):
            abort_precheck(f"refusing to auto-delete out-of-scope added/replaced submodule or nested git repo: {p_str}")

        if has_allowed_ancestor(p, allowed, ignore_case_flag, allowed_fold_set):
            abort_precheck(f"D/F conflict: out-of-scope path '{p_str}' has an authorized file as ancestor")
        if has_allowed_under(p, allowed, ignore_case_flag, allowed_fold_set):
            abort_precheck(f"D/F conflict: out-of-scope path '{p_str}' overlaps authorized subpaths under it")

        if b_mode is None:
            if os.path.isdir(full) and not is_link(full):
                abort_precheck(f"D/F conflict: staged non-baseline file '{p_str}' is a directory on disk; resolve manually")
            out_remove.append((p, "REMOVED_STAGED_NEW_FILE"))
        elif b_mode == b"040000":
            if os.path.isdir(full) and not is_link(full):
                abort_precheck(f"unexpected directory on disk for D/F entry '{p_str}'; resolve manually")
            out_remove.append((p, "REMOVED_DF_CONFLICT_FILE"))
        elif b_mode == b"160000":
            if os.path.lexists(full) and (not os.path.isdir(full) or is_link(full)):
                abort_precheck(f"type conflict: baseline gitlink '{p_str}' is blocked on disk by non-directory/symlink; resolve manually")
            out_gitlink.append(p)
        else:
            if is_gitignore_path(p, ignore_case_flag):
                if os.path.isdir(full) and not is_link(full) and os.listdir(full):
                    abort_precheck(f"baseline '.gitignore' path '{p_str}' is blocked by non-empty directory on disk; resolve manually before cleanup")
                file_anc = has_non_dir_ancestor(p)
                if file_anc is not None:
                    abort_precheck(f"baseline '.gitignore' path '{p_str}' has non-directory blocking ancestor '{file_anc}'; resolve manually before cleanup")
            out_restore.append(p)

    # 递归核查全部已初始化子模块（含被 assume-unchanged/skip-worktree 隐藏的工作树改动），任何脏子模块均在清理前安全中止
    checked_subs = set()
    sub_raw = run_git(["--no-optional-locks", "submodule", "foreach", "--quiet", "--recursive", 'printf "%s\\0" "$displaypath"']).stdout
    for item in sub_raw.split(b"\x00"):
        if not item:
            continue
        sub_rel = os.fsdecode(item)
        sub_full = os.path.join(wt, sub_rel)
        checked_subs.add(sub_rel)
        if os.path.isdir(sub_full) and os.path.exists(os.path.join(sub_full, ".git")):
            if submodule_is_dirty(sub_full):
                abort_precheck(f"initialized submodule '{sub_rel}' has dirty local changes (including hidden index flags); refusing to proceed")

    for p in out_gitlink:
        p_str = os.fsdecode(p)
        if p_str in checked_subs:
            continue
        sub_full = os.path.join(wt, p_str)
        if os.path.isdir(sub_full) and os.path.exists(os.path.join(sub_full, ".git")):
            if submodule_is_dirty(sub_full):
                abort_precheck(f"out-of-scope submodule '{p_str}' has dirty local changes; refusing to discard automatically")
except SystemExit:
    raise
except Exception as exc:
    msg = (
        f"precheck git command failed (rc={exc.returncode}): {' '.join(exc.cmd)}: {exc.stderr.decode('utf-8', 'ignore').strip()}"
        if isinstance(exc, subprocess.CalledProcessError)
        else f"precheck failed: {exc}"
    )
    abort_precheck(msg)

log_rep("## Out-of-Scope Files Recorded & Cleaned")
violation_count = 0

def do_remove_entry(p, label):
    global violation_count
    p_str = os.fsdecode(p)
    full = os.path.join(wt, p_str)
    log_rep(f"- PLANNED {label}: {p_str}")
    if index_mode(p) is not None:
        run_git(["update-index", "--no-assume-unchanged", "--", p_str])
        run_git(["update-index", "--no-skip-worktree", "--", p_str])
    run_git(["rm", "-f", "--sparse", "--ignore-unmatch", "--", p_str])
    if os.path.lexists(full) and (not os.path.isdir(full) or is_link(full)):
        run_git(["clean", "-f", "--", p_str])
    prune_empty_parents(p)
    violation_count += 1
    log_rep(f"  - DONE {label}: {p_str}")

def do_restore_entry(p):
    global violation_count
    p_str = os.fsdecode(p)
    full = os.path.join(wt, p_str)
    log_rep(f"- PLANNED RESTORED_TO_BASE ({base_sha}): {p_str}")
    if os.path.isdir(full) and not is_link(full):
        try:
            os.rmdir(full)
        except OSError:
            raise RuntimeError(f"cannot restore baseline file '{p_str}': non-empty blocking directory exists")
    # 若该越权文件原带 assume-unchanged/skip-worktree，先对现存索引条目严格清位再 checkout，并复核真实索引无残留标志
    if index_mode(p) is not None:
        run_git(["update-index", "--no-assume-unchanged", "--", p_str])
        run_git(["update-index", "--no-skip-worktree", "--", p_str])
    run_git(["checkout", base_sha, "--", p_str])
    ls_chk = run_git(["ls-files", "-v", "-z", "--", p_str]).stdout
    for e in ls_chk.split(b"\x00"):
        if len(e) > 2 and e[1:2] == b" " and e[2:] == p and (e[0:1].islower() or e[0:1] in (b"S", b"s")):
            raise RuntimeError(f"hidden index flag remained on restored file '{p_str}'")
    violation_count += 1
    log_rep(f"  - DONE RESTORED_TO_BASE ({base_sha}): {p_str}")

try:
    # 先复原/移除全部已跟踪或暂存的越权 .gitignore（含空目录占位场景，非空占位目录已在预检阶段中止），立即重滤未跟踪清单后再清理未跟踪 .gitignore 并二次过滤
    gitignore_tracked_touched = False
    rem_remove = []
    for p, label in out_remove:
        if is_gitignore_path(p, ignore_case_flag):
            do_remove_entry(p, label)
            gitignore_tracked_touched = True
        else:
            rem_remove.append((p, label))
    rem_restore = []
    for p in out_restore:
        if is_gitignore_path(p, ignore_case_flag):
            do_restore_entry(p)
            gitignore_tracked_touched = True
        else:
            rem_restore.append(p)
    if gitignore_tracked_touched and out_untracked:
        still_untracked = set(collect_untracked(ignore_case_flag))
        out_untracked = [p for p in out_untracked if p in still_untracked]
    gitignore_untracked_touched = False
    rem_untracked = []
    for p in out_untracked:
        if is_gitignore_path(p, ignore_case_flag):
            p_str = os.fsdecode(p)
            full = os.path.join(wt, p_str)
            log_rep(f"- PLANNED REMOVED_UNTRACKED_FILE: {p_str}")
            if os.path.isdir(full) and not is_link(full):
                raise RuntimeError(f"unexpected directory at untracked file path: {p_str}")
            run_git(["clean", "-f", "--", p_str])
            prune_empty_parents(p)
            violation_count += 1
            log_rep(f"  - DONE REMOVED_UNTRACKED_FILE: {p_str}")
            gitignore_untracked_touched = True
        else:
            rem_untracked.append(p)
    out_untracked = rem_untracked
    if gitignore_untracked_touched and out_untracked:
        still_untracked = set(collect_untracked(ignore_case_flag))
        out_untracked = [p for p in out_untracked if p in still_untracked]

    for p in out_untracked:
        p_str = os.fsdecode(p)
        full = os.path.join(wt, p_str)
        log_rep(f"- PLANNED REMOVED_UNTRACKED_FILE: {p_str}")
        if os.path.isdir(full) and not is_link(full):
            raise RuntimeError(f"unexpected directory at untracked file path: {p_str}")
        run_git(["clean", "-f", "--", p_str])
        prune_empty_parents(p)
        violation_count += 1
        log_rep(f"  - DONE REMOVED_UNTRACKED_FILE: {p_str}")

    for p, label in rem_remove:
        do_remove_entry(p, label)

    for p in rem_restore:
        do_restore_entry(p)

    for p in out_gitlink:
        p_str = os.fsdecode(p)
        log_rep(f"- PLANNED RESTORED_GITLINK_TO_BASE ({base_sha}): {p_str}")
        run_git(["reset", base_sha, "--", p_str])
        sub_full = os.path.join(wt, p_str)
        if os.path.isdir(sub_full) and os.path.exists(os.path.join(sub_full, ".git")):
            run_git(["submodule", "update", "--checkout", "--recursive", "--", p_str])
        violation_count += 1
        log_rep(f"  - DONE RESTORED_GITLINK_TO_BASE ({base_sha}): {p_str}")

    post_untracked, post_tracked = collect_changes()
    remaining = sorted({os.fsdecode(p) for p in (post_untracked + post_tracked) if p not in allowed})
    if remaining:
        raise RuntimeError("out-of-scope paths still remain after cleanup: " + ", ".join(remaining))

    if violation_count == 0:
        log_rep("- None (0 out-of-scope files touched)")
    log_rep("\n## Retained In-Scope Modified Files")
    if not in_scope_list:
        log_rep("- None")
    else:
        for item in in_scope_list:
            log_rep(f"- `{item}`")
    log_rep(f"\n- **Out-of-scope violation count**: `{violation_count}`")
    log_rep("- **Status**: `OK`")
except Exception as exc:
    msg = (
        f"git command failed (rc={exc.returncode}): {' '.join(exc.cmd)}: {exc.stderr.decode('utf-8', 'ignore').strip()}"
        if isinstance(exc, subprocess.CalledProcessError)
        else str(exc)
    )
    log_rep(f"\n- **Out-of-scope violation count**: `{violation_count}`")
    log_rep("- **Status**: `FAILED_OR_PARTIAL`")
    log_rep(f"- **Error**: {msg}")
    rep_fh.close()
    sys.stderr.write(f"ERROR: {msg}\n")
    sys.exit(1)

rep_fh.close()
print(f"Scope check complete: violations_cleaned={violation_count} report={report_path}")
PY
