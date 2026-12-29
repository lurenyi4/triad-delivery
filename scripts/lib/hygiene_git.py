"""Read-only git diff, untracked scan, and rename-matching helpers for diff-hygiene.py."""

import difflib
import os
import re
import subprocess
import sys

DROP_GIT_ENV = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
}

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def clean_git_env():
    return {k: v for k, v in os.environ.items() if k not in DROP_GIT_ENV}


def run_git(wt, args):
    return subprocess.run(
        [
            "git", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false",
            "-C", wt, "--no-optional-locks",
        ] + args,
        env=clean_git_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def verify_base_ref(wt, base_sha):
    if not base_sha or base_sha.startswith("-"):
        sys.stderr.write(f"ERROR: invalid base_sha: {base_sha!r}\n")
        sys.exit(2)
    res = run_git(wt, ["rev-parse", "--verify", "--end-of-options", f"{base_sha}^{{tree}}"])
    if res.returncode != 0:
        sys.stderr.write(f"ERROR: invalid base_sha {base_sha!r}: {res.stderr.decode('utf-8', 'ignore').strip()}\n")
        sys.exit(2)
    return res.stdout.decode("utf-8", "ignore").strip()


def _git_check_ignore(wt, paths):
    if not paths:
        return set()
    inp = b"\x00".join(os.fsencode(p) for p in paths) + b"\x00"
    ci_env = {
        k: v for k, v in clean_git_env().items()
        if k not in ("GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS")
    }
    res = subprocess.run(
        [
            "git", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false",
            "-C", wt, "--no-optional-locks", "check-ignore", "--stdin", "-z",
        ],
        input=inp, env=ci_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if res.returncode == 0:
        return {os.fsdecode(b) for b in res.stdout.split(b"\x00") if b}
    if res.returncode == 1:
        return set()
    raise RuntimeError(f"git check-ignore failed ({res.returncode}): {res.stderr.decode('utf-8', 'ignore').strip()}")


def list_untracked_files(wt, tracked_set=None, is_link_fn=os.path.islink, key_fn=None, include_nested_git=False, ignore_scan_errors=False):
    """List untracked non-ignored repo-relative paths without traversing Windows NTFS junctions or symlinks."""
    if os.name != "nt":
        res = run_git(wt, ["ls-files", "--others", "--exclude-standard", "-z"])
        if res.returncode != 0:
            raise RuntimeError(f"git ls-files --others failed ({res.returncode}): {res.stderr.decode('utf-8', 'ignore').strip()}")
        return sorted({os.fsdecode(b) for b in res.stdout.split(b"\x00") if b})
    if tracked_set is None:
        r_c = run_git(wt, ["ls-files", "--cached", "-z"])
        if r_c.returncode != 0:
            raise RuntimeError(f"git ls-files --cached failed ({r_c.returncode}): {r_c.stderr.decode('utf-8', 'ignore').strip()}")
        tracked_set = {os.fsdecode(b).replace("\\", "/") for b in r_c.stdout.split(b"\x00") if b}
    kf = key_fn or (lambda p: p.replace("\\", "/").lower())
    tracked_keys = {kf(p) for p in tracked_set}
    out, frontier = [], [wt]
    while frontier:
        cand_files, cand_dirs = [], []
        for cur_dir in frontier:
            try:
                entries = sorted(os.scandir(cur_dir), key=lambda e: e.name)
            except OSError as exc:
                if ignore_scan_errors:
                    continue
                raise RuntimeError(f"failed to scan directory ({cur_dir}): {exc}") from exc
            for entry in entries:
                name = entry.name
                if name.lower() == ".git":
                    continue
                rel = os.path.relpath(entry.path, wt).replace("\\", "/")
                if entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()) or is_link_fn(entry.path):
                    if kf(rel) not in tracked_keys:
                        cand_files.append(rel)
                elif entry.is_dir(follow_symlinks=False):
                    if os.path.lexists(os.path.join(entry.path, ".git")):
                        if include_nested_git and kf(rel) not in tracked_keys:
                            cand_files.append(rel + "/")
                        continue
                    cand_dirs.append((rel, entry.path))
                elif entry.is_file(follow_symlinks=False):
                    if kf(rel) not in tracked_keys:
                        cand_files.append(rel)
        probe = cand_files + [r for r, _ in cand_dirs]
        ignored = _git_check_ignore(wt, probe) if probe else set()
        ignored_keys = {kf(p) for p in ignored}
        for rel in cand_files:
            if kf(rel) not in ignored_keys:
                out.append(rel)
        frontier = [p for r, p in cand_dirs if kf(r) not in ignored_keys]
    return sorted(set(out))


def _first_link_prefix(wt, rel, is_link_fn):
    cur, acc = wt, []
    segs = [p for p in (rel.replace("\\", "/") if os.name == "nt" else rel).split("/") if p]
    for seg in segs:
        cur = os.path.join(cur, seg)
        acc.append(seg)
        if is_link_fn(cur):
            return "/".join(acc)
    return None


def parse_diff(wt, base_tree, source_exts, is_link_fn=os.path.islink, key_fn=None):
    """Return (added_lines_by_file, changed_files_set, deleted_count, old_path_by_new, deleted_files)."""
    res = run_git(
        wt,
        [
            "diff", "-M", "--no-color", "--unified=0", "--no-ext-diff", "--no-textconv",
            "--src-prefix=a/", "--dst-prefix=b/", base_tree, "--",
        ],
    )
    if res.returncode != 0:
        sys.stderr.write(f"ERROR: git diff failed: {res.stderr.decode('utf-8', 'ignore')}\n")
        sys.exit(2)

    added_by_file = {}
    changed_files = set()
    old_path_by_new = {}
    deleted_files = []
    deleted_count = 0

    cur_file = None
    cur_old_file = None
    cur_rename_from = None
    cur_is_symlink = False
    old_rem = 0
    new_rem = 0
    cur_new_line = 0

    for raw in res.stdout.decode("utf-8", errors="ignore").splitlines():
        if old_rem > 0 or new_rem > 0:
            if raw.startswith("+"):
                if cur_file is not None and not cur_is_symlink:
                    added_by_file.setdefault(cur_file, []).append((cur_new_line, raw[1:]))
                cur_new_line += 1
                new_rem = max(0, new_rem - 1)
                continue
            if raw.startswith("-"):
                if not cur_is_symlink:
                    deleted_count += 1
                old_rem = max(0, old_rem - 1)
                continue
            if raw.startswith("\\"):
                continue
            if raw.startswith(" "):
                cur_new_line += 1
                old_rem = max(0, old_rem - 1)
                new_rem = max(0, new_rem - 1)
                continue
            old_rem = 0
            new_rem = 0

        if raw.startswith("diff --git "):
            cur_file = None
            cur_old_file = None
            cur_rename_from = None
            cur_is_symlink = False
        elif (
            raw.startswith("new file mode 120000")
            or raw.startswith("old mode 120000")
            or raw.startswith("deleted file mode 120000")
            or (raw.startswith("index ") and raw.endswith(" 120000"))
        ):
            cur_is_symlink = True
        elif raw.startswith("rename from "):
            p = raw[12:]
            cur_rename_from = p[:-1] if p.endswith("\t") else p
            changed_files.add(cur_rename_from)
        elif raw.startswith("rename to "):
            p = raw[10:]
            dst = p[:-1] if p.endswith("\t") else p
            changed_files.add(dst)
            added_by_file.setdefault(dst, [])
            if cur_rename_from is not None:
                old_path_by_new[dst] = cur_rename_from
        elif raw.startswith("--- a/"):
            p = raw[6:]
            cur_old_file = p[:-1] if p.endswith("\t") else p
            changed_files.add(cur_old_file)
        elif raw.startswith("--- /dev/null"):
            cur_old_file = None
        elif raw.startswith("+++ b/"):
            p = raw[6:]
            cur_file = p[:-1] if p.endswith("\t") else p
            changed_files.add(cur_file)
            added_by_file.setdefault(cur_file, [])
            if cur_old_file is not None:
                old_path_by_new[cur_file] = cur_old_file
        elif raw.startswith("+++ /dev/null"):
            if cur_old_file is not None and not cur_is_symlink:
                deleted_files.append(cur_old_file)
            cur_file = None
        else:
            hm = HUNK_RE.match(raw)
            if hm:
                old_rem = int(hm.group(2)) if hm.group(2) is not None else 1
                cur_new_line = int(hm.group(3))
                new_rem = int(hm.group(4)) if hm.group(4) is not None else 1

    tracked_set = None
    if os.name == "nt":
        r_c = run_git(wt, ["ls-files", "--cached", "-z"])
        if r_c.returncode != 0:
            sys.stderr.write(f"ERROR: git ls-files --cached failed ({r_c.returncode})\n")
            sys.exit(2)
        tracked_set = {os.fsdecode(b).replace("\\", "/") for b in r_c.stdout.split(b"\x00") if b}
    try:
        untracked_rels = list_untracked_files(wt, tracked_set=tracked_set, is_link_fn=is_link_fn, key_fn=key_fn)
    except RuntimeError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        sys.exit(2)
    for rel in untracked_rels:
        link_pfx = _first_link_prefix(wt, rel, is_link_fn)
        if link_pfx is not None:
            changed_files.add(link_pfx)
            added_by_file.setdefault(link_pfx, [])
            continue
        full = os.path.join(wt, rel)
        if not os.path.isfile(full):
            continue
        changed_files.add(rel)
        try:
            with open(full, "rb") as fh:
                head = fh.read(4096)
                if b"\x00" in head:
                    continue
                ext = os.path.splitext(rel)[1].lower()
                if ext not in source_exts:
                    rest = fh.read()
                    buf = head + rest
                    n_lines = buf.count(b"\n") + (1 if buf and not buf.endswith(b"\n") else 0)
                    added_by_file[rel] = [(i + 1, "") for i in range(n_lines)]
                    continue
                data = head + fh.read()
        except OSError:
            continue
        lines = data.decode("utf-8", errors="ignore").splitlines()
        added_by_file[rel] = [(i + 1, ln) for i, ln in enumerate(lines)]

    return added_by_file, changed_files, deleted_count, old_path_by_new, deleted_files


def base_file_lines(wt, base_tree, rel):
    """Return lines list of rel at base_tree, or None if absent."""
    if not rel:
        return None
    res = run_git(wt, ["show", f"{base_tree}:{rel}"])
    if res.returncode != 0:
        return None
    return res.stdout.decode("utf-8", errors="ignore").splitlines()


def match_unstaged_rename_base(wt, base_tree, ext, full_lines, deleted_pool, deleted_cache):
    """Match an unstaged renamed oversized file against deleted base files (>= 0.5 line similarity)."""
    best_old = None
    best_ratio = 0.5
    best_len = 0
    for old_rel in deleted_pool:
        if os.path.splitext(old_rel)[1].lower() != ext:
            continue
        if old_rel not in deleted_cache:
            deleted_cache[old_rel] = base_file_lines(wt, base_tree, old_rel) or []
        old_lines = deleted_cache[old_rel]
        if not old_lines:
            continue
        ratio = difflib.SequenceMatcher(None, old_lines, full_lines).quick_ratio()
        if ratio >= best_ratio:
            exact = difflib.SequenceMatcher(None, old_lines, full_lines).ratio()
            if exact >= best_ratio:
                best_ratio = exact
                best_old = old_rel
                best_len = len(old_lines)
    if best_old is not None:
        deleted_pool.remove(best_old)
        return best_len
    return 0
