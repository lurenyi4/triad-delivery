#!/usr/bin/env bash
# Deterministic Step 2 & Step 3 lifecycle primitives for triad-delivery:
#   check-submodules   <worktree>
#   pre-build          <worktree> <worktree_base_sha> <allowed_files> <clean_pre_report>
#   post-build         <worktree> <worktree_base_sha> <allowed_files> <clean_post_report> <tree_pre_build> <verified_fp_out>
#   prepare-cr         <worktree> <verified_fp_file> <ro_fp_before_out> <master_base_sha> <input_full_dir> [pre_fix_tree input_focused_dir]
#   verify-ro          <worktree> <ro_fp_before_file>
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES MSYS_NO_PATHCONV MSYS2_ARG_CONV_EXCL
[ -d /usr/bin ] && case ":$PATH:" in *:/usr/bin:*) ;; *) PATH="$PATH:/usr/bin" ;; esac
safe_stderr() { (printf '%s\n' "$*" >&2) || true; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SNAPSHOT_PY="$SCRIPT_DIR/lib/snapshot.py"
CLEAN_SH="$SCRIPT_DIR/clean-out-of-scope.sh"
PYTHON_BIN="${TRIAD_PYTHON:-}"; if [ -z "$PYTHON_BIN" ]; then for _p in python3 python; do "$_p" -c 'import sys; raise SystemExit(0 if sys.version_info>=(3,9) else 1)' >/dev/null 2>&1 && { PYTHON_BIN="$_p"; break; }; done; PYTHON_BIN="${PYTHON_BIN:-python3}"; fi
BASH_BIN="${BASH:-bash}"
IS_WIN_SH=0; case "$(uname -s 2>/dev/null || true)" in MINGW*|MSYS*|CYGWIN*) IS_WIN_SH=1 ;; esac

TMP_CLEANUP=()
cleanup_tmps() {
  local p
  for p in "${TMP_CLEANUP[@]:-}"; do
    [ -n "$p" ] && rm -f "$p" 2>/dev/null || true
  done
}
trap cleanup_tmps EXIT
trap 'cleanup_tmps; exit 130' INT
trap 'cleanup_tmps; exit 143' TERM

validate_worktree_root() {
  local raw="$1"
  [ -n "$raw" ] || { safe_stderr "ERROR: worktree must be an existing directory: <empty>"; exit 2; }
  local wt_real wt_top
  wt_real="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" realpath-nolink "$raw")" || exit 2
  [ -d "$raw" ] || { safe_stderr "ERROR: worktree must be an existing directory: $raw"; exit 2; }
  wt_top="$(git -C "$wt_real" rev-parse --show-toplevel 2>/dev/null || true)"
  [ "$(git -C "$wt_real" rev-parse --is-inside-work-tree 2>/dev/null || true)" = "true" ] \
    && [ -n "$wt_top" ] && [ "$("$PYTHON_BIN" -B "$SNAPSHOT_PY" realpath "$wt_top")" = "$wt_real" ] \
    || { safe_stderr "ERROR: path must be a git worktree root: $wt_real"; exit 2; }
  printf '%s' "$wt_real"
}

check_submodules() {
  [ $# -eq 1 ] || { safe_stderr "Usage: cr-lifecycle.sh check-submodules <worktree>"; exit 2; }
  local wt
  wt="$(validate_worktree_root "$1")"
  "$PYTHON_BIN" -B - "$wt" "$SNAPSHOT_PY" <<'PY'
import importlib.util, os, subprocess, sys
wt = os.path.realpath(sys.argv[1])
spec = importlib.util.spec_from_file_location("triad_snapshot", sys.argv[2])
snap_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snap_mod)

drop = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"}
env = {k: v for k, v in os.environ.items() if k not in drop}
sub_raw = subprocess.run(
    ["git", "-c", "core.hooksPath=/dev/null", "-C", wt, "--no-optional-locks",
     "submodule", "foreach", "--quiet", "--recursive", 'printf "%s\\0" "$displaypath"'],
    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
).stdout
dirty = []
for item in sub_raw.split(b"\x00"):
    if not item:
        continue
    rel = os.fsdecode(item)
    full = os.path.join(wt, rel)
    if os.path.isdir(full) and os.path.exists(os.path.join(full, ".git")):
        if os.name == "nt":
            try:
                if snap_mod._load_compat().find_active_junctions(full, env=env):
                    dirty.append(rel)
                    continue
            except RuntimeError as exc:
                sys.stderr.write(f"ERROR: {exc}\n")
                sys.exit(2)
        st = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-C", full, "--no-optional-locks", "status", "--porcelain=v1"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
        ).stdout.strip()
        if st:
            dirty.append(rel)
            continue
        ht = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-C", full, "rev-parse", "--verify", "HEAD^{tree}"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        if ht.returncode == 0:
            try:
                live_tree = snap_mod.snapshot_tree(full)
            except RuntimeError as exc:
                sys.stderr.write(f"ERROR: {exc}\n")
                sys.exit(2)
            if live_tree != ht.stdout.decode("utf-8").strip():
                dirty.append(rel)
if dirty:
    sys.stderr.write("ERROR: dirty initialized submodule(s): " + ", ".join(dirty) + "\n")
    sys.exit(2)
PY
}

cmd_pre_build() {
  [ $# -eq 4 ] || { safe_stderr "Usage: cr-lifecycle.sh pre-build <worktree> <worktree_base_sha> <allowed_files> <clean_pre_report>"; exit 2; }
  local wt="$1" base_sha="$2" allowed="$3" report="$4"
  [ ! -e "$report" ] || { safe_stderr "ERROR: pre-build report path must be fresh (not pre-existing): $report"; exit 2; }
  "$BASH_BIN" "$CLEAN_SH" "$wt" "$base_sha" "$allowed" "$report" >&2
  check_submodules "$wt"
  local tree_pre
  tree_pre="$("$PYTHON_BIN" "$SNAPSHOT_PY" tree "$wt")"
  printf 'TREE_PRE_BUILD=%s\n' "$tree_pre"
}

cmd_post_build() {
  [ $# -eq 6 ] || { safe_stderr "Usage: cr-lifecycle.sh post-build <worktree> <worktree_base_sha> <allowed_files> <clean_post_report> <tree_pre_build> <verified_fp_out>"; exit 2; }
  local wt base_sha="$2" allowed="$3" report="$4" tree_pre="$5" fp_out="$6"
  wt="$(validate_worktree_root "$1")"
  [ ! -e "$report" ] || { safe_stderr "ERROR: post-build report path must be fresh (not pre-existing): $report"; exit 2; }
  [ -n "$fp_out" ] && [ "${fp_out%/}" = "$fp_out" ] && { [ "$IS_WIN_SH" -eq 0 ] || [ "${fp_out%\\}" = "$fp_out" ]; } && [ ! -d "$fp_out" ] || { safe_stderr "ERROR: verified_fp_out must be a regular file path: $fp_out"; exit 2; }
  "$PYTHON_BIN" -B "$SNAPSHOT_PY" assert-outside "$wt" "$fp_out"
  local clean_out
  clean_out="$("$BASH_BIN" "$CLEAN_SH" "$wt" "$base_sha" "$allowed" "$report")"
  printf '%s\n' "$clean_out" >&2
  if ! printf '%s\n' "$clean_out" | grep -Eq '^Scope check complete: violations_cleaned=0 report='; then
    safe_stderr "ERROR: post-build scope rescan detected violations_cleaned != 0 (build/test polluted out-of-scope files; previous test results are INVALID — re-run Step 2)"
    exit 2
  fi
  check_submodules "$wt"
  mkdir -p "$(dirname -- "$fp_out")"
  local fp_tmp verified_tree
  fp_tmp="$(mktemp "$(dirname -- "$fp_out")/.verified-fp.XXXXXX")"
  TMP_CLEANUP+=("$fp_tmp")
  if ! "$PYTHON_BIN" -B "$SNAPSHOT_PY" ro-fp "$wt" > "$fp_tmp"; then
    safe_stderr "FATAL: failed to capture VERIFIED_FP_FILE"
    exit 2
  fi
  verified_tree="$("$PYTHON_BIN" -B "$SNAPSHOT_PY" extract-root-tree "$fp_tmp")" || { safe_stderr "FATAL: failed to extract root tree from $fp_tmp"; exit 2; }
  if [ "$verified_tree" != "$tree_pre" ]; then
    safe_stderr "ERROR: VERIFIED_TREE ($verified_tree) != TREE_PRE_BUILD ($tree_pre); build/test mutated worktree — investigate and re-run Step 2"
    exit 2
  fi
  mv "$fp_tmp" "$fp_out"
  printf 'VERIFIED_TREE=%s\nVERIFIED_FP_FILE=%s\n' "$verified_tree" "$fp_out"
}

cmd_prepare_cr() {
  [ $# -eq 5 ] || [ $# -eq 7 ] || {
    safe_stderr "Usage: cr-lifecycle.sh prepare-cr <worktree> <verified_fp_file> <ro_fp_before_out> <master_base_sha> <input_full_dir> [pre_fix_tree input_focused_dir]"
    exit 2
  }
  local wt vfp="$2" ro_out="$3" master_sha="$4" full_dir="$5"
  local pre_fix="${6:-}" foc_dir="${7:-}"
  wt="$(validate_worktree_root "$1")"
  [ -f "$vfp" ] && [ -s "$vfp" ] || { safe_stderr "ERROR: missing or empty VERIFIED_FP_FILE: $vfp"; exit 2; }
  [ -n "$ro_out" ] && [ "${ro_out%/}" = "$ro_out" ] && { [ "$IS_WIN_SH" -eq 0 ] || [ "${ro_out%\\}" = "$ro_out" ]; } && [ ! -d "$ro_out" ] || { safe_stderr "ERROR: ro_fp_before_out must be a regular file path: $ro_out"; exit 2; }
  [ -n "$full_dir" ] && { [ ! -e "$full_dir" ] || [ -d "$full_dir" ]; } || { safe_stderr "ERROR: input_full_dir must be a directory path: $full_dir"; exit 2; }
  if [ $# -eq 7 ]; then
    [ -n "$pre_fix" ] || { safe_stderr "ERROR: pre_fix_tree must be non-empty when input_focused_dir is provided"; exit 2; }
    [ -n "$foc_dir" ] && { [ ! -e "$foc_dir" ] || [ -d "$foc_dir" ]; } || { safe_stderr "ERROR: input_focused_dir must be a directory path: $foc_dir"; exit 2; }
  fi

  "$PYTHON_BIN" -B "$SNAPSHOT_PY" assert-outside "$wt" "$vfp" "$ro_out" "$full_dir" ${foc_dir:+"$foc_dir"}
  "$PYTHON_BIN" -B - "$ro_out" "$full_dir" "${foc_dir:-}" <<'PY'
import os, sys
ro_out, d_full, d_foc = sys.argv[1], sys.argv[2], sys.argv[3]
def inside(p, root):
    nr, np = os.path.normcase(os.path.realpath(root)), os.path.normcase(os.path.realpath(p))
    if nr.endswith(os.sep):
        return np == nr or np.startswith(nr)
    return np == nr or np.startswith(nr + os.sep)
if inside(ro_out, d_full) or inside(d_full, ro_out):
    sys.stderr.write(f"ERROR: ro_fp_before_out ({ro_out}) must not overlap INPUT_FULL_DIR ({d_full})\n"); sys.exit(2)
if d_foc:
    if inside(ro_out, d_foc) or inside(d_foc, ro_out):
        sys.stderr.write(f"ERROR: ro_fp_before_out ({ro_out}) must not overlap INPUT_FOCUSED_DIR ({d_foc})\n"); sys.exit(2)
    if inside(d_full, d_foc) or inside(d_foc, d_full):
        sys.stderr.write(f"ERROR: INPUT_FULL_DIR ({d_full}) and INPUT_FOCUSED_DIR ({d_foc}) must not overlap\n"); sys.exit(2)
PY

  local live_fp
  live_fp="$(mktemp)"
  TMP_CLEANUP+=("$live_fp")
  "$PYTHON_BIN" "$SNAPSHOT_PY" ro-fp "$wt" > "$live_fp" || { safe_stderr "ERROR: failed to snapshot worktree"; exit 2; }
  if ! cmp -s "$vfp" "$live_fp"; then
    safe_stderr "ERROR: worktree/submodules drifted since Step 2 VERIFIED_FP_FILE ($vfp); re-run Step 2"
    exit 2
  fi

  mkdir -p "$(dirname -- "$ro_out")" "$full_dir"
  local ro_tmp reviewed_tree
  ro_tmp="$(mktemp "$(dirname -- "$ro_out")/.ro-fp.XXXXXX")"
  TMP_CLEANUP+=("$ro_tmp")
  cp "$vfp" "$ro_tmp"
  reviewed_tree="$("$PYTHON_BIN" "$SNAPSHOT_PY" extract-root-tree "$ro_tmp")" || { safe_stderr "ERROR: malformed VERIFIED_FP_FILE: $vfp"; exit 2; }
  rm -f "$full_dir/full.patch" 2>/dev/null || true

  if [ -n "$foc_dir" ]; then
    mkdir -p "$foc_dir"
    "$PYTHON_BIN" "$SNAPSHOT_PY" export-patch "$wt" "$pre_fix" "$reviewed_tree" "$foc_dir/fix-delta.patch" || { safe_stderr "ERROR: failed to export fix-delta.patch"; exit 2; }
  fi
  mv "$ro_tmp" "$ro_out"
  printf 'REVIEWED_TREE=%s\nRO_FP_BEFORE_FILE=%s\n' "$reviewed_tree" "$ro_out"
}

cmd_verify_ro() {
  [ $# -eq 2 ] || { safe_stderr "Usage: cr-lifecycle.sh verify-ro <worktree> <ro_fp_before_file>"; exit 2; }
  local wt before_fp="$2"
  wt="$(validate_worktree_root "$1")"
  if [ ! -f "$before_fp" ] || [ ! -s "$before_fp" ]; then
    safe_stderr "FATAL: RO_FP_BEFORE_FILE missing or empty: $before_fp"
    exit 3
  fi
  local tmp_fp
  tmp_fp="$(mktemp)" || exit 3
  TMP_CLEANUP+=("$tmp_fp")
  if ! "$PYTHON_BIN" "$SNAPSHOT_PY" ro-fp "$wt" > "$tmp_fp"; then
    safe_stderr "FATAL: post-review fingerprint collection failed"
    exit 3
  fi
  if ! cmp -s "$before_fp" "$tmp_fp"; then
    safe_stderr "FATAL: Read-only integrity violation! Worktree drifted from $before_fp"
    exit 3
  fi
  printf 'RO_INTEGRITY=OK\n'
}

[ $# -ge 1 ] || { safe_stderr "Usage: cr-lifecycle.sh <check-submodules|pre-build|post-build|prepare-cr|verify-ro> ..."; exit 2; }
SUB="$1"; shift
case "$SUB" in
  check-submodules)   check_submodules "$@" ;;
  pre-build)          cmd_pre_build "$@" ;;
  post-build)         cmd_post_build "$@" ;;
  prepare-cr)         cmd_prepare_cr "$@" ;;
  verify-ro)          cmd_verify_ro "$@" ;;
  *) safe_stderr "ERROR: unknown subcommand '$SUB'"; exit 2 ;;
esac
