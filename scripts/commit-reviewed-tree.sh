#!/usr/bin/env bash
# Step 5 reviewed-tree-bound commit with pre-commit drift safe soft-reset:
# - Verifies PRE_COMMIT_HEAD == WORKTREE_BASE_SHA
# - Clears hidden assume-unchanged / skip-worktree index flags before staging
# - Stages all changes and verifies write-tree == REVIEWED_TREE BEFORE commit
# - Commits and re-verifies HEAD^{tree} == REVIEWED_TREE AFTER commit
# - On pre-commit hook drift: verifies HEAD^ == PRE_COMMIT_HEAD, runs `git reset --soft "$PRE_COMMIT_HEAD"` and exits 4
set -euo pipefail
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES MSYS_NO_PATHCONV MSYS2_ARG_CONV_EXCL
export PYTHONUTF8=1
[ -d /usr/bin ] && case ":$PATH:" in *:/usr/bin:*) ;; *) PATH="$PATH:/usr/bin" ;; esac
safe_stderr() { (printf '%s\n' "$*" >&2) || true; }

MSG_FROM_STDIN=0
if [ "${1:-}" = "--msg-stdin" ]; then
  MSG_FROM_STDIN=1
  shift
fi
if { [ "$MSG_FROM_STDIN" -eq 1 ] && [ $# -ne 3 ]; } || { [ "$MSG_FROM_STDIN" -eq 0 ] && [ $# -ne 4 ]; }; then
  safe_stderr "Usage: commit-reviewed-tree.sh [--msg-stdin] <worktree_dir> <worktree_base_sha> <reviewed_tree> [<commit_msg>]"
  exit 2
fi
WT="$1"
WORKTREE_BASE_SHA="$2"
REVIEWED_TREE="$3"
COMMIT_MSG="${4:-}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SNAPSHOT_PY="$SCRIPT_DIR/lib/snapshot.py"
PYTHON_BIN="${TRIAD_PYTHON:-}"; if [ -z "$PYTHON_BIN" ]; then for _p in python3 python; do "$_p" -c 'import sys; raise SystemExit(0 if sys.version_info>=(3,9) else 1)' >/dev/null 2>&1 && { PYTHON_BIN="$_p"; break; }; done; PYTHON_BIN="${PYTHON_BIN:-python3}"; fi

IDX_BAK=""
MSG_TMP=""
REAL_IDX=""
HAD_IDX=0
COMMIT_DONE=0
RESTORE_IDX_ON_FAIL=0
restore_index_on_exit() {
  local ec=$?
  if [ "$ec" -ne 0 ] && [ "$COMMIT_DONE" -eq 0 ] && [ "$RESTORE_IDX_ON_FAIL" -eq 1 ] && [ -n "$REAL_IDX" ]; then
    local cur_head cur_tree
    cur_head="$(git -c core.hooksPath=/dev/null -C "$WT" rev-parse --verify HEAD 2>/dev/null || true)"
    cur_tree="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" tree "$WT" 2>/dev/null || true)"
    if [ "$cur_head" = "$PRE_COMMIT_HEAD" ] && [ "$cur_tree" = "$REVIEWED_TREE" ]; then
      if [ "$HAD_IDX" -eq 1 ] && [ -n "$IDX_BAK" ] && [ -f "$IDX_BAK" ]; then
        cp -p "$IDX_BAK" "${REAL_IDX}.triad-restore.$$" 2>/dev/null \
          && mv -f "${REAL_IDX}.triad-restore.$$" "$REAL_IDX" 2>/dev/null || true
      elif [ "$HAD_IDX" -eq 0 ]; then
        rm -f "$REAL_IDX" 2>/dev/null || true
      fi
    fi
  fi
  rm -f "$IDX_BAK" "$MSG_TMP" ${REAL_IDX:+"${REAL_IDX}.triad-restore.$$"} 2>/dev/null || true
}
trap restore_index_on_exit EXIT

[ -n "$WT" ] || { safe_stderr "ERROR: invalid worktree_dir: <empty>"; exit 2; }
WT="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" realpath-nolink "$WT")" || exit 2
[ -d "$WT" ] && [ "$(git -C "$WT" rev-parse --is-inside-work-tree 2>/dev/null || true)" = "true" ] \
  || { safe_stderr "ERROR: invalid worktree_dir: $WT"; exit 2; }
if [ "$MSG_FROM_STDIN" -eq 1 ]; then
  MSG_TMP="$(mktemp "${TMPDIR:-${TEMP:-${TMP:-/tmp}}}/triad-msg.XXXXXX")"
  cat > "$MSG_TMP"
  LC_ALL=C grep -q '[^[:space:]]' "$MSG_TMP" || { safe_stderr "ERROR: commit_msg must be non-empty"; exit 2; }
else
  case "$COMMIT_MSG" in *[![:space:]]*) ;; *) safe_stderr "ERROR: commit_msg must be non-empty"; exit 2 ;; esac
fi

PRE_COMMIT_HEAD="$(git -C "$WT" rev-parse --verify HEAD)"
if [ "$PRE_COMMIT_HEAD" != "$WORKTREE_BASE_SHA" ]; then
  safe_stderr "ERROR: PRE_COMMIT_HEAD ($PRE_COMMIT_HEAD) != WORKTREE_BASE_SHA ($WORKTREE_BASE_SHA)"
  exit 2
fi

REAL_IDX="$(git -c core.hooksPath=/dev/null -C "$WT" rev-parse --path-format=absolute --git-path index)"
if [ -f "$REAL_IDX" ]; then
  HAD_IDX=1
  IDX_BAK="$(mktemp "${TMPDIR:-${TEMP:-${TMP:-/tmp}}}/triad-idx-bak.XXXXXX")"
  cp -p "$REAL_IDX" "$IDX_BAK"
fi
RESTORE_IDX_ON_FAIL=1

# Clear hidden assume-unchanged / skip-worktree flags on existing tracked files before staging
"$PYTHON_BIN" -B - "$SCRIPT_DIR/lib" "$WT" <<'PY'
import importlib.util, os, subprocess, sys
lib_dir, wt = sys.argv[1], sys.argv[2]
drop = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"}
env = {k: v for k, v in os.environ.items() if k not in drop}
if os.name == "nt":
    cs = importlib.util.spec_from_file_location("_tc", os.path.join(lib_dir, "triad_compat.py"))
    tc = importlib.util.module_from_spec(cs); cs.loader.exec_module(tc)
    try:
        juncs = tc.find_active_junctions(wt, env=env)
    except RuntimeError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        sys.exit(2)
    if juncs:
        sys.stderr.write(f"ERROR: refusing to stage worktree containing NTFS junction(s): {', '.join(juncs)}\n")
        sys.exit(2)
env["GIT_LITERAL_PATHSPECS"] = "1"
def rg(args, inp=None):
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-C", wt] + args, env=env, input=inp, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
is_sparse = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-C", wt, "config", "--bool", "--get", "core.sparseCheckout"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip() == b"true"
assume_c, skip_c = [], []
for e in rg(["ls-files", "-v", "-z"]).stdout.split(b"\x00"):
    if len(e) > 2 and e[1:2] == b" ":
        if e[0:1].islower():
            assume_c.append(e[2:])
        if e[0:1] in (b"S", b"s") and (not is_sparse or os.path.lexists(os.path.join(wt, os.fsdecode(e[2:])))):
            skip_c.append(e[2:])
if assume_c:
    rg(["update-index", "--no-assume-unchanged", "-z", "--stdin"], inp=b"\x00".join(assume_c) + b"\x00")
if skip_c:
    rg(["update-index", "--no-skip-worktree", "-z", "--stdin"], inp=b"\x00".join(skip_c) + b"\x00")
PY

IS_SPARSE="$(git -C "$WT" config --bool --get core.sparseCheckout 2>/dev/null || true)"
if [ "$IS_SPARSE" = "true" ]; then
  git -C "$WT" add --sparse -A
else
  git -C "$WT" add -A
fi

STAGED_TREE="$(git -C "$WT" write-tree)"
if [ "$STAGED_TREE" != "$REVIEWED_TREE" ]; then
  safe_stderr "ERROR: staged write-tree ($STAGED_TREE) != REVIEWED_TREE ($REVIEWED_TREE); aborting commit"
  exit 2
fi

if [ "$MSG_FROM_STDIN" -eq 1 ]; then
  git -C "$WT" commit -F "$MSG_TMP" >&2
else
  printf '%s\n' "$COMMIT_MSG" | git -C "$WT" commit -F - >&2
fi

COMMITTED_TREE="$(git -C "$WT" rev-parse 'HEAD^{tree}')"
POST_WT_TREE="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" tree "$WT" || true)"
if [ "$COMMITTED_TREE" != "$REVIEWED_TREE" ] || [ "$POST_WT_TREE" != "$REVIEWED_TREE" ]; then
  RESTORE_IDX_ON_FAIL=0
  safe_stderr "WARN: post-commit HEAD^{tree} ($COMMITTED_TREE) or worktree ($POST_WT_TREE) != REVIEWED_TREE ($REVIEWED_TREE) (likely pre-commit hook mutation)"
  PARENT_SHA="$(git -C "$WT" rev-parse --verify 'HEAD^' 2>/dev/null || true)"
  if [ "$PARENT_SHA" != "$PRE_COMMIT_HEAD" ]; then
    safe_stderr "FATAL: HEAD^ ($PARENT_SHA) != PRE_COMMIT_HEAD ($PRE_COMMIT_HEAD); refusing automatic reset"
    exit 3
  fi
  git -C "$WT" reset --soft "$PRE_COMMIT_HEAD" >&2
  safe_stderr "ROLLBACK: soft-reset HEAD to PRE_COMMIT_HEAD ($PRE_COMMIT_HEAD) preserving hook edits; re-run Step 2 + Step 3"
  exit 4
fi

COMMIT_DONE=1
COMMIT_SHA="$(git -C "$WT" rev-parse HEAD)"
printf 'COMMIT_SHA=%s\nCOMMITTED_TREE=%s\n' "$COMMIT_SHA" "$COMMITTED_TREE"
