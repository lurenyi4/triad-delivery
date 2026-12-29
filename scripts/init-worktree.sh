#!/usr/bin/env bash
# Step 0 deterministic initializer:
# - Unsets external Git locating/discovery env vars
# - Anchors WORKTREE_DIR & LEDGER_ROOT strictly inside WORKSPACE_ROOT (default: dirname "$REPO_DIR")
# - Atomically verifies/creates private LEDGER_ROOT & exclusive repo-scoped LEDGER_DIR via dir_fd (zero TOCTOU)
# - Handles Day 0 UNBORN empty repos via atomic CAS empty-tree commit (never `git commit --allow-empty`)
# - Creates linked Git worktree & records WORKTREE_DIR, WORKTREE_GITDIR, MASTER_BASE_SHA, WORKTREE_BASE_SHA, LEDGER_DIR, ALLOWED_FILES_FILE
set -euo pipefail
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CEILING_DIRECTORIES MSYS_NO_PATHCONV MSYS2_ARG_CONV_EXCL
export PYTHONUTF8=1
[ -d /usr/bin ] && case ":$PATH:" in *:/usr/bin:*) ;; *) PATH="$PATH:/usr/bin" ;; esac
safe_stderr() { (printf '%s\n' "$*" >&2) || true; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SNAPSHOT_PY="$SCRIPT_DIR/lib/snapshot.py"
PYTHON_BIN="${TRIAD_PYTHON:-}"; if [ -z "$PYTHON_BIN" ]; then for _p in python3 python; do "$_p" -c 'import sys; raise SystemExit(0 if sys.version_info>=(3,9) else 1)' >/dev/null 2>&1 && { PYTHON_BIN="$_p"; break; }; done; PYTHON_BIN="${PYTHON_BIN:-python3}"; fi

INIT_DONE=0
TMP_META=""
TMP_ROLLBACK=""
cleanup_on_exit() {
  local rc=$?
  if [ "$INIT_DONE" -eq 0 ] && [ -n "$TMP_ROLLBACK" ] && [ -f "$TMP_ROLLBACK" ]; then
    "$PYTHON_BIN" -B - "$TMP_ROLLBACK" <<'PY' || true
import errno, os, sys
try:
    data = open(sys.argv[1], "rb").read()
except OSError:
    sys.exit(0)
# Only process complete NUL-terminated entries (ignore any partial trailing record on ENOSPC)
if b"\x00" not in data:
    sys.exit(0)
head, _ = data.rsplit(b"\x00", 1)
items = [x.decode("utf-8", "surrogateescape") for x in head.split(b"\x00") if x]
for entry in reversed(items):
    kind, _, path = entry.partition(":")
    try:
        if kind == "F":
            os.unlink(path)
        elif kind == "D":
            os.rmdir(path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        if kind == "D" and exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
            continue
        sys.stderr.write(f"WARN: rollback failed to remove {path}: {exc}\n")
PY
  fi
  [ -n "$TMP_META" ] && rm -f "$TMP_META" 2>/dev/null || true
  [ -n "$TMP_ROLLBACK" ] && rm -f "$TMP_ROLLBACK" 2>/dev/null || true
  return "$rc"
}
trap cleanup_on_exit EXIT

usage() {
  safe_stderr "Usage: init-worktree.sh <repo_dir> <task_slug> [worktree_dir] [start_ref] [master_ref] [branch_name]"
  exit 2
}

[ $# -ge 2 ] && [ $# -le 6 ] || usage
REPO_DIR="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" realpath "$1")"
TASK_SLUG="$2"
RAW_WORKTREE_ARG="${3:-}"
START_REF="${4:-HEAD}"
MASTER_REF="${5:-$START_REF}"
BRANCH_NAME="${6:-}"

_REPO_TOP="$(git -C "$REPO_DIR" rev-parse --show-toplevel 2>/dev/null || true)"
[ -d "$REPO_DIR" ] && [ "$(git -C "$REPO_DIR" rev-parse --is-inside-work-tree 2>/dev/null || true)" = "true" ] \
  && [ -n "$_REPO_TOP" ] && [ "$("$PYTHON_BIN" -B "$SNAPSHOT_PY" realpath "$_REPO_TOP")" = "$REPO_DIR" ] \
  || { safe_stderr "ERROR: repo_dir must be a git worktree root: $REPO_DIR"; exit 2; }
[[ "$TASK_SLUG" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] && [[ "$TASK_SLUG" != *".."* ]] \
  || { safe_stderr "ERROR: task_slug must match ^[A-Za-z0-9][A-Za-z0-9._-]*$ without '..': $TASK_SLUG"; exit 2; }

REPO_COMMON_DIR="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" realpath "$(git -C "$REPO_DIR" rev-parse --path-format=absolute --git-common-dir)")"

# Phase 1: Pure read-only Git ref/branch & path validation BEFORE creating any directory or mutating Git
IS_UNBORN=0
NEED_UNBORN_CAS=0
HEAD_REF=""
if ! git -C "$REPO_DIR" rev-parse --verify HEAD >/dev/null 2>&1; then
  IS_UNBORN=1
  HEAD_REF="$(git -C "$REPO_DIR" symbolic-ref -q HEAD 2>/dev/null || true)"
  [ -n "$HEAD_REF" ] || { safe_stderr "ERROR: unborn repo has detached/unresolvable HEAD"; exit 2; }
  if [ "$START_REF" = "HEAD" ] || [ "$MASTER_REF" = "HEAD" ]; then
    NEED_UNBORN_CAS=1
  fi
  if [ "$START_REF" != "HEAD" ]; then
    git -C "$REPO_DIR" rev-parse --verify "${START_REF}^{commit}" >/dev/null 2>&1 \
      || { safe_stderr "ERROR: unresolvable start_ref commit on unborn repo: $START_REF"; exit 2; }
  fi
  if [ "$MASTER_REF" != "HEAD" ]; then
    git -C "$REPO_DIR" rev-parse --verify "${MASTER_REF}^{commit}" >/dev/null 2>&1 \
      || { safe_stderr "ERROR: unresolvable master_ref commit on unborn repo: $MASTER_REF"; exit 2; }
  fi
else
  git -C "$REPO_DIR" rev-parse --verify "${START_REF}^{commit}" >/dev/null 2>&1 \
    || { safe_stderr "ERROR: unresolvable start_ref commit: $START_REF"; exit 2; }
  git -C "$REPO_DIR" rev-parse --verify "${MASTER_REF}^{commit}" >/dev/null 2>&1 \
    || { safe_stderr "ERROR: unresolvable master_ref commit: $MASTER_REF"; exit 2; }
fi

if [ -n "$BRANCH_NAME" ]; then
  git -C "$REPO_DIR" check-ref-format --branch "$BRANCH_NAME" >/dev/null 2>&1 \
    || { safe_stderr "ERROR: invalid branch_name: $BRANCH_NAME"; exit 2; }
  if git -C "$REPO_DIR" show-ref --verify --quiet "refs/heads/$BRANCH_NAME"; then
    safe_stderr "ERROR: branch already exists: $BRANCH_NAME"
    exit 2
  fi
  # Guard against unborn HEAD_REF colliding with BRANCH_NAME (exact or D/F prefix) before CAS mutates HEAD
  if [ "$NEED_UNBORN_CAS" -eq 1 ]; then
    TARGET_REF="refs/heads/$BRANCH_NAME"
    if [ "$TARGET_REF" = "$HEAD_REF" ] || [[ "$TARGET_REF" == "$HEAD_REF/"* ]] || [[ "$HEAD_REF" == "$TARGET_REF/"* ]]; then
      safe_stderr "ERROR: branch_name ($BRANCH_NAME) conflicts with unborn HEAD ref ($HEAD_REF)"
      exit 2
    fi
  fi
fi

TMP_META="$(mktemp)"
TMP_ROLLBACK="$(mktemp)"
"$PYTHON_BIN" -B - "$SCRIPT_DIR/lib" "$REPO_DIR" "$REPO_COMMON_DIR" "$TASK_SLUG" "$RAW_WORKTREE_ARG" "${TRIAD_WORKSPACE_ROOT:-}" "${AGENT_LEDGER_DIR:-}" > "$TMP_META" <<'PY'
import hashlib, importlib.util, os, stat, subprocess, sys

lib_dir, repo_real, repo_common_dir, task_slug, raw_wt, env_ws, env_ledger = sys.argv[1:8]
_c_spec = importlib.util.spec_from_file_location("_triad_compat", os.path.join(lib_dir, "triad_compat.py"))
_compat = importlib.util.module_from_spec(_c_spec); _c_spec.loader.exec_module(_compat)
IS_WIN, is_fs_root, is_link_or_reparse, resolve_home_dir, strip_trailing_sep = (
    _compat.IS_WIN, _compat.is_fs_root, _compat.is_link_or_reparse, _compat.resolve_home_dir, _compat.strip_trailing_sep,
)


def err(msg):
    sys.stderr.write(f"ERROR: {msg}\n")
    sys.exit(2)


def is_sticky_shared(mode):
    return bool((mode & 0o1000) and (mode & 0o022))


def same_existing(a, b):
    if os.path.exists(a) and os.path.exists(b):
        try:
            return os.path.samefile(a, b)
        except OSError:
            pass
    return os.path.normcase(a) == os.path.normcase(b)


def inside(p, root):
    if os.path.exists(root):
        cur = os.path.abspath(p)
        while True:
            if os.path.exists(cur):
                try:
                    if os.path.samefile(cur, root):
                        return True
                except OSError:
                    pass
            par = os.path.dirname(cur)
            if par == cur:
                break
            cur = par
    nr, np = os.path.normcase(root), os.path.normcase(p)
    if is_fs_root(nr):
        return np == nr or np.startswith(nr)
    return np == nr or np.startswith(nr + os.sep)


def strictly_inside(p, root):
    return not same_existing(p, root) and inside(p, root)


def reanchor_to_ws(p, ws_real):
    """Rewrite a validated path inside ws_real onto ws_real's exact prefix (handles APFS case variants)."""
    parts = []
    cur = strip_trailing_sep(p)
    while True:
        if same_existing(cur, ws_real):
            return os.path.join(ws_real, *reversed(parts)) if parts else ws_real
        par = os.path.dirname(cur)
        if par == cur:
            err(f"path ({p}) could not be anchored onto workspace root ({ws_real})")
        parts.append(os.path.basename(cur))
        cur = par


def probe_without_lexical_collapse(raw):
    """Preserve '<symlink>/..' semantics instead of collapsing via normpath before realpath."""
    joined = raw if os.path.isabs(raw) else os.path.join(os.getcwd(), raw)
    return strip_trailing_sep(joined)


def nearest_existing_ancestor(path):
    cur = path
    while True:
        if os.path.lexists(cur):
            return cur
        par = os.path.dirname(cur)
        if par == cur:
            return cur
        cur = par


def check_writable_parent(path, label):
    anc = nearest_existing_ancestor(path)
    if is_link_or_reparse(anc) and not os.path.isdir(anc):
        err(f"{label} parent path traverses broken/non-directory symlink: {anc}")
    if not os.path.isdir(anc):
        err(f"{label} parent path is not a directory: {anc}")
    if not os.access(anc, os.W_OK | os.X_OK):
        err(f"{label} parent directory is not writable: {anc}")
    return anc


def check_outside_any_git_repo(path, label):
    anc = nearest_existing_ancestor(path)
    if not os.path.isdir(anc):
        return
    # 1. Direct filesystem ancestor walk for any .git marker (immune to GIT_CEILING_DIRECTORIES / mount flags)
    cur = os.path.realpath(anc)
    while True:
        if os.path.lexists(os.path.join(cur, ".git")):
            err(
                f"{label} ({path}) falls inside an existing Git repository ({cur}); "
                f"choose a directory outside all Git repositories "
                f"(for submodules, set TRIAD_WORKSPACE_ROOT above the enclosing repo)"
            )
        par = os.path.dirname(cur)
        if par == cur:
            break
        cur = par
    # 2. Git rev-parse with sanitized discovery env (also catches bare repos & inside-.git dirs)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k not in {
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_COMMON_DIR",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
            "GIT_CEILING_DIRECTORIES",
        }
    }
    clean_env["GIT_CEILING_DIRECTORIES"] = ""
    clean_env["GIT_DISCOVERY_ACROSS_FILESYSTEM"] = "1"
    res = subprocess.run(
        [
            "git",
            "-c", "core.hooksPath=/dev/null",
            "-c", "safe.directory=*",
            "-C", anc,
            "rev-parse", "--is-inside-work-tree", "--is-inside-git-dir",
        ],
        env=clean_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode == 0:
        flags = [line.strip().lower() for line in res.stdout.splitlines()]
        if "true" in flags:
            err(
                f"{label} ({path}) falls inside an existing Git repository or .git directory ({anc}); "
                f"choose a directory outside all Git repositories "
                f"(for submodules, set TRIAD_WORKSPACE_ROOT above the enclosing repo)"
            )
    elif res.returncode != 128:
        err(f"failed to probe Git repository boundary at {anc} (rc={res.returncode}): {res.stderr.strip()}")


repo_parent = os.path.dirname(repo_real)
repo_base = os.path.basename(repo_real)
if is_fs_root(repo_real) or is_fs_root(repo_parent) or not repo_base or repo_base in (".", ".."):
    err(f"repo_dir ({repo_real}) directly under filesystem root has no safe workspace parent directory")

common_base = os.path.basename(repo_common_dir)
canonical_repo_base = os.path.basename(os.path.dirname(repo_common_dir)) if common_base == ".git" else common_base
if not canonical_repo_base or canonical_repo_base in (".", "..") or os.sep in canonical_repo_base:
    canonical_repo_base = repo_base
repo_id = hashlib.sha256(os.path.normcase(repo_common_dir).encode("utf-8", "surrogateescape")).hexdigest()[:8]

home_env = resolve_home_dir()
home_real = os.path.realpath(home_env) if home_env and home_env != "~" and os.path.exists(home_env) else ""

if env_ws:
    if not env_ws.strip():
        err("TRIAD_WORKSPACE_ROOT must not be whitespace-only")
    if not os.path.isdir(env_ws):
        err(f"TRIAD_WORKSPACE_ROOT must be an existing directory: {env_ws}")
    ws_real = os.path.realpath(env_ws)
    if is_fs_root(ws_real):
        err("TRIAD_WORKSPACE_ROOT must not be a filesystem root")
    if not strictly_inside(repo_real, ws_real):
        err(f"TRIAD_WORKSPACE_ROOT ({ws_real}) must be a strict ancestor directory of repo_dir ({repo_real})")
    if home_real and strictly_inside(home_real, ws_real):
        err(f"TRIAD_WORKSPACE_ROOT ({ws_real}) must not broaden above HOME ({home_real})")
    if (
        home_real
        and inside(repo_real, home_real)
        and same_existing(ws_real, home_real)
        and not same_existing(repo_parent, home_real)
    ):
        err(
            f"TRIAD_WORKSPACE_ROOT ({ws_real}) must not broaden to HOME when repo_dir ({repo_real}) "
            f"already lives inside a subdirectory ({repo_parent})"
        )
else:
    ws_real = repo_parent

ws_st = os.lstat(ws_real)
is_sticky = (not IS_WIN) and is_sticky_shared(ws_st.st_mode)
if env_ws and is_sticky and not same_existing(ws_real, repo_parent):
    err(
        f"TRIAD_WORKSPACE_ROOT ({ws_real}) must not broaden to a sticky shared directory "
        f"beyond repo parent ({repo_parent})"
    )
my_uid = None if IS_WIN else os.getuid()

if env_ledger:
    if not env_ledger.strip():
        err("AGENT_LEDGER_DIR must not be whitespace-only")
    lroot_probe = probe_without_lexical_collapse(env_ledger)
else:
    default_lroot_name = f".agent-ledgers-{my_uid}" if is_sticky else ".agent-ledgers"
    lroot_probe = os.path.join(ws_real, default_lroot_name)

if is_link_or_reparse(lroot_probe):
    err(f"LEDGER_ROOT must not be a symlink: {lroot_probe}")

lroot_raw_real = os.path.realpath(lroot_probe)
if not strictly_inside(lroot_raw_real, ws_real):
    err(
        f"LEDGER_ROOT ({lroot_probe}) must be a dedicated subdirectory strictly inside workspace root ({ws_real}); "
        f"do not place ledgers outside the project working directory "
        f"(for nested repos, set TRIAD_WORKSPACE_ROOT to an ancestor workspace dir)"
    )
lroot_real = reanchor_to_ws(lroot_raw_real, ws_real)
if inside(repo_real, lroot_real) or inside(lroot_real, repo_real):
    err(f"LEDGER_ROOT ({lroot_real}) must not overlap repo_dir ({repo_real})")

if os.path.lexists(lroot_real):
    lst = os.lstat(lroot_real)
    if is_link_or_reparse(lroot_real) or stat.S_ISLNK(lst.st_mode) or not stat.S_ISDIR(lst.st_mode):
        err(f"LEDGER_ROOT exists and is not a real directory: {lroot_real}")
    if not IS_WIN and lst.st_uid != my_uid:
        err(f"LEDGER_ROOT owner uid {lst.st_uid} != current uid {my_uid}: {lroot_real}")
    if not IS_WIN and is_sticky and (lst.st_mode & 0o077):
        err(f"LEDGER_ROOT under sticky directory must have private 0700 permissions (got {oct(stat.S_IMODE(lst.st_mode))}): {lroot_real}")
    if not os.access(lroot_real, os.W_OK | os.X_OK):
        err(f"LEDGER_ROOT directory is not writable: {lroot_real}")
else:
    check_writable_parent(lroot_real, "LEDGER_ROOT")
check_outside_any_git_repo(lroot_real, "LEDGER_ROOT")

ledger_name = f"{canonical_repo_base}-{repo_id}-{task_slug}"
if os.sep in ledger_name or ledger_name in (".", ".."):
    err(f"invalid derived ledger directory name: {ledger_name}")
ledger_dir = os.path.join(lroot_real, ledger_name)
allowed_files = os.path.join(ledger_dir, "allowed-files.txt")

if os.path.lexists(ledger_dir):
    err(f"LEDGER_DIR already exists (use a fresh task_slug or remove finished ledger first): {ledger_dir}")
if not same_existing(os.path.dirname(os.path.realpath(ledger_dir)), lroot_real):
    err(f"LEDGER_DIR ({ledger_dir}) escaped LEDGER_ROOT ({lroot_real})")

default_wt = os.path.join(ws_real, f"{repo_base}-wt-{task_slug}")
if raw_wt:
    if not raw_wt.strip():
        err("worktree_dir must not be whitespace-only")
    wt_probe = probe_without_lexical_collapse(raw_wt)
else:
    wt_probe = default_wt

if os.path.lexists(wt_probe):
    err(f"worktree_dir already exists (or is a symlink): {wt_probe}")

wt_raw_real = os.path.realpath(wt_probe)
if not strictly_inside(wt_raw_real, ws_real):
    err(
        f"worktree_dir ({wt_probe}) must reside strictly inside workspace root ({ws_real}), "
        f"sibling to repo_dir ({repo_real}). Omit <worktree_dir> to auto-place at {default_wt}, "
        f"or pass a path inside {ws_real} (for nested repos, set TRIAD_WORKSPACE_ROOT to an ancestor workspace dir)"
    )
wt_real = reanchor_to_ws(wt_raw_real, ws_real)
if os.path.lexists(wt_real):
    err(f"worktree_dir already exists (or is a symlink): {wt_real}")
if inside(wt_real, repo_real) or inside(repo_real, wt_real):
    err(f"worktree_dir ({wt_real}) must not overlap repo_dir ({repo_real})")
if inside(wt_real, lroot_real) or inside(lroot_real, wt_real):
    err(
        f"worktree_dir ({wt_real}) and LEDGER_ROOT ({lroot_real}) must not overlap; "
        f"place worktree_dir directly under {ws_real} outside {lroot_real}"
    )
check_writable_parent(wt_real, "worktree_dir")
check_outside_any_git_repo(wt_real, "worktree_dir")

for val in (ws_real, wt_real, lroot_real, ledger_name, ledger_dir, allowed_files, "1" if is_sticky else "0"):
    sys.stdout.write(val + "\0")
PY

{
  IFS= read -r -d '' _WS_REAL
  IFS= read -r -d '' WORKTREE_DIR_ARG
  IFS= read -r -d '' LEDGER_ROOT
  IFS= read -r -d '' _LEDGER_NAME
  IFS= read -r -d '' LEDGER_DIR
  IFS= read -r -d '' ALLOWED_FILES_FILE
  IFS= read -r -d '' _IS_STICKY_SHARED
} < "$TMP_META"

# Validate WORKTREE_DIR, LEDGER_ROOT, LEDGER_DIR, and ALLOWED_FILES_FILE reside outside ALL registered repo worktrees & git dirs
"$PYTHON_BIN" -B "$SNAPSHOT_PY" assert-outside "$REPO_DIR" "$WORKTREE_DIR_ARG" "$LEDGER_ROOT" "$LEDGER_DIR" "$ALLOWED_FILES_FILE"

# Phase 2: Atomically verify/create trusted LEDGER_ROOT & exclusive LEDGER_DIR via dir_fd (POSIX) or compat helper (Windows)
"$PYTHON_BIN" -B - "$SCRIPT_DIR/lib" "$_WS_REAL" "$LEDGER_ROOT" "$_LEDGER_NAME" "$WORKTREE_DIR_ARG" "$_IS_STICKY_SHARED" "$TMP_ROLLBACK" <<'PY'
import importlib.util, os, stat, sys

lib_dir, ws_real, lroot_real, ledger_name, wt_real, sticky_flag, rb_path = sys.argv[1:8]
_c_spec = importlib.util.spec_from_file_location("_triad_compat", os.path.join(lib_dir, "triad_compat.py"))
_compat = importlib.util.module_from_spec(_c_spec); _c_spec.loader.exec_module(_compat)
IS_WIN = _compat.IS_WIN
is_sticky = (not IS_WIN) and (sticky_flag == "1")
my_uid = None if IS_WIN else os.getuid()


def append_rb(entry):
    try:
        _compat.append_rollback_entry(rb_path, entry)
    except RuntimeError as exc:
        err(str(exc))


def err(msg):
    sys.stderr.write(f"ERROR: {msg}\n")
    sys.exit(2)


rel_lroot = os.path.relpath(lroot_real, ws_real)
if rel_lroot in (".", "..") or rel_lroot.startswith(".." + os.sep):
    err(f"LEDGER_ROOT ({lroot_real}) must be strictly inside workspace root ({ws_real})")
parts = rel_lroot.split(os.sep)

if IS_WIN:
    _compat.init_ledger_dirs_win(ws_real, lroot_real, ledger_name, wt_real, parts, append_rb, err)
    sys.exit(0)

cur_fd = None
ledger_fd = None
try:
    cur_fd = os.open(ws_real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    ws_st = os.fstat(cur_fd)
    parent_sticky = bool((ws_st.st_mode & 0o1000) and (ws_st.st_mode & 0o022))
    cur_path = ws_real

    for idx, part in enumerate(parts):
        next_path = os.path.join(cur_path, part)
        try:
            os.mkdir(part, 0o700, dir_fd=cur_fd)
            append_rb("D:" + next_path)
        except FileExistsError:
            pass
        except OSError as exc:
            err(f"failed to create LEDGER_ROOT component {next_path}: {exc}")

        try:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
        except OSError as exc:
            err(f"LEDGER_ROOT component is not a real directory (symlink or inaccessible): {next_path} ({exc})")

        st = os.fstat(next_fd)
        if not stat.S_ISDIR(st.st_mode):
            os.close(next_fd)
            err(f"LEDGER_ROOT component is not a directory: {next_path}")
        if st.st_uid != my_uid:
            os.close(next_fd)
            err(f"LEDGER_ROOT component owner uid {st.st_uid} != current uid {my_uid}: {next_path}")
        if (parent_sticky or (is_sticky and idx == len(parts) - 1)) and (st.st_mode & 0o077):
            os.close(next_fd)
            err(
                f"LEDGER_ROOT under sticky directory must have private 0700 permissions "
                f"(got {oct(stat.S_IMODE(st.st_mode))}): {next_path}"
            )
        if (st.st_mode & 0o700) != 0o700:
            os.close(next_fd)
            err(f"LEDGER_ROOT component lacks owner rwx permissions: {next_path}")

        os.close(cur_fd)
        cur_fd = next_fd
        cur_path = next_path
        parent_sticky = bool((st.st_mode & 0o1000) and (st.st_mode & 0o022))

    # lroot_fd is now verified on disk; enforce kernel inode non-overlap against WORKTREE_DIR (e.g. macOS APFS case folding)
    lroot_st = os.fstat(cur_fd)
    lroot_id = (lroot_st.st_dev, lroot_st.st_ino)
    if os.path.lexists(wt_real):
        err(f"worktree_dir already exists or collides with LEDGER_ROOT path on this filesystem: {wt_real}")
    walk = wt_real
    while True:
        if os.path.exists(walk):
            try:
                wst = os.stat(walk)
                if (wst.st_dev, wst.st_ino) == lroot_id:
                    err(f"worktree_dir ({wt_real}) resolves inside LEDGER_ROOT ({lroot_real}); choose a non-overlapping path")
            except OSError:
                pass
        par = os.path.dirname(walk)
        if par == walk:
            break
        walk = par

    # Exclusively reserve per-task LEDGER_DIR, plan/, and allowed-files.txt via dir_fd
    ledger_dir = os.path.join(lroot_real, ledger_name)
    try:
        os.mkdir(ledger_name, 0o700, dir_fd=cur_fd)
    except FileExistsError:
        err(f"LEDGER_DIR already exists (concurrent or duplicate task_slug): {ledger_dir}")
    except OSError as exc:
        err(f"failed to create LEDGER_DIR ({ledger_dir}): {exc}")
    append_rb("D:" + ledger_dir)

    try:
        ledger_fd = os.open(ledger_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
        os.mkdir("plan", 0o700, dir_fd=ledger_fd)
        append_rb("D:" + os.path.join(ledger_dir, "plan"))

        af_fd = os.open("allowed-files.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=ledger_fd)
        os.close(af_fd)
        append_rb("F:" + os.path.join(ledger_dir, "allowed-files.txt"))
    except OSError as exc:
        err(f"failed to initialize LEDGER_DIR structure ({ledger_dir}): {exc}")

    # Ensure WORKTREE_DIR parent directory exists and record any newly created parent dirs for rollback
    wt_parent = os.path.dirname(wt_real)
    rel_wtp = os.path.relpath(wt_parent, ws_real)
    if rel_wtp != ".":
        if rel_wtp == ".." or rel_wtp.startswith(".." + os.sep):
            err(f"worktree_dir parent ({wt_parent}) escaped workspace root ({ws_real})")
        wtp_fd = None
        try:
            wtp_fd = os.open(ws_real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            wp_cur = ws_real
            for part in rel_wtp.split(os.sep):
                wp_next = os.path.join(wp_cur, part)
                try:
                    os.mkdir(part, 0o755, dir_fd=wtp_fd)
                    append_rb("D:" + wp_next)
                except FileExistsError:
                    pass
                next_wfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=wtp_fd)
                os.close(wtp_fd)
                wtp_fd = next_wfd
                wp_cur = wp_next
        except OSError as exc:
            err(f"failed to prepare worktree_dir parent ({wt_parent}): {exc}")
        finally:
            if wtp_fd is not None:
                os.close(wtp_fd)
finally:
    if ledger_fd is not None:
        os.close(ledger_fd)
    if cur_fd is not None:
        os.close(cur_fd)
PY

# Phase 3: Handle Day 0 UNBORN repo via atomic CAS empty-tree commit (only when HEAD is referenced; never `--allow-empty`)
if [ "$NEED_UNBORN_CAS" -eq 1 ]; then
  EMPTY_TREE="$(git -C "$REPO_DIR" hash-object -w -t tree /dev/null)"
  BASE_COMMIT="$(git -C "$REPO_DIR" commit-tree "$EMPTY_TREE" -m "chore: baseline")"
  if git -C "$REPO_DIR" update-ref "$HEAD_REF" "$BASE_COMMIT" "" 2>/dev/null; then
    [ "$(git -C "$REPO_DIR" rev-parse 'HEAD^{tree}')" = "$EMPTY_TREE" ] \
      || { safe_stderr "FATAL: created baseline HEAD^{tree} != EMPTY_TREE"; exit 2; }
  else
    # Concurrent CAS lost: re-read existing baseline without overwriting
    git -C "$REPO_DIR" rev-parse --verify HEAD >/dev/null 2>&1 \
      || { safe_stderr "FATAL: failed to initialize or read unborn baseline"; exit 2; }
  fi
fi

WORKTREE_BASE_SHA="$(git -C "$REPO_DIR" rev-parse --verify "${START_REF}^{commit}")"
MASTER_BASE_SHA="$(git -C "$REPO_DIR" rev-parse --verify "${MASTER_REF}^{commit}")"

if [ -e "$WORKTREE_DIR_ARG" ] || [ -L "$WORKTREE_DIR_ARG" ]; then
  safe_stderr "ERROR: worktree_dir already exists: $WORKTREE_DIR_ARG"
  exit 2
fi

if [ -n "$BRANCH_NAME" ]; then
  git -C "$REPO_DIR" worktree add -b "$BRANCH_NAME" "$WORKTREE_DIR_ARG" "$WORKTREE_BASE_SHA" >&2
else
  git -C "$REPO_DIR" worktree add --detach "$WORKTREE_DIR_ARG" "$WORKTREE_BASE_SHA" >&2
fi

WORKTREE_DIR="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" realpath "$WORKTREE_DIR_ARG")"
WORKTREE_GITDIR="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" realpath "$(git -C "$WORKTREE_DIR" rev-parse --path-format=absolute --git-dir)")"

INIT_DONE=1
printf 'WORKTREE_DIR=%s\nWORKTREE_GITDIR=%s\nMASTER_BASE_SHA=%s\nWORKTREE_BASE_SHA=%s\nLEDGER_DIR=%s\nALLOWED_FILES_FILE=%s\n' \
  "$WORKTREE_DIR" "$WORKTREE_GITDIR" "$MASTER_BASE_SHA" "$WORKTREE_BASE_SHA" "$LEDGER_DIR" "$ALLOWED_FILES_FILE"
