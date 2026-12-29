"""Shared AI-Ready workspace discovery, unified file/dir symlink invariant, and anti-anchor facade."""

import importlib.util
import os
import subprocess
import sys

sys.dont_write_bytecode = True


def _load_sibling(name):
    if __package__:
        return __import__(f"{__package__}.{name}", fromlist=[name])
    p = os.path.join(os.path.dirname(os.path.realpath(__file__)), f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"_triad_{name}", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_np = _load_sibling("nav_patterns")
_hg = _load_sibling("hygiene_git")
for _sym in dir(_np):
    if not _sym.startswith("__"):
        globals()[_sym] = getattr(_np, _sym)

_GIT_STRIP_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX",
)
_DOT_AI_DIR_NAMES = frozenset({".claude", ".gemini"})
_DOC_AI_DIR_NAMES = frozenset({"docs", "doc"})
_AI_NAV_DIR_NAMES = _DOT_AI_DIR_NAMES | _DOC_AI_DIR_NAMES
_MAX_SYMLINK_HOPS = 16


def _entry_is_link(entry):
    if entry.is_symlink():
        return True
    if os.name == "nt":
        return entry.is_junction() if hasattr(entry, "is_junction") else is_reparse_link(entry.path)
    return False


def _is_active_ai_dir_link(parts):
    if not parts:
        return False
    base = parts[-1].lower()
    if base in _DOT_AI_DIR_NAMES:
        return not any(seg.lower() in HARD_EXCLUDED_DIRS for seg in parts[:-1])
    if base in _DOC_AI_DIR_NAMES:
        return not any(seg.lower() in EXCLUDED_NAV_DIRS for seg in parts[:-1])
    return False


def _dir_visit_key(path, ci):
    try:
        st = os.stat(path)
        if st.st_ino:
            return ("ino", st.st_dev, st.st_ino)
    except OSError:
        pass
    rp = os.path.realpath(path)
    return ("path", rp.lower() if ci else rp)


def _list_worktree_files(worktree_dir, key_fn=None):
    """List repo-relative files obeying .gitignore/.git/info/exclude without probing Windows junctions/submodules."""
    is_nt = os.name == "nt"
    if os.path.lexists(os.path.join(worktree_dir, ".git")):
        env = {k: v for k, v in os.environ.items() if k not in _GIT_STRIP_ENV}
        git_base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false", "-C", worktree_dir, "--no-optional-locks", "ls-files", "-z"]
        if not is_nt:
            res = subprocess.run(git_base + ["--cached", "--others", "--exclude-standard"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
            if res.returncode == 0:
                return sorted({os.fsdecode(b) for b in res.stdout.split(b"\x00") if b})
        else:
            r_c = subprocess.run(git_base + ["--cached"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
            if r_c.returncode == 0:
                tracked = {os.fsdecode(b).replace("\\", "/") for b in r_c.stdout.split(b"\x00") if b}
                kf = key_fn or path_key_fn(worktree_dir)
                try:
                    untracked = _hg.list_untracked_files(worktree_dir, tracked_set=tracked, is_link_fn=is_reparse_link, key_fn=kf, ignore_scan_errors=True)
                    return sorted(tracked | set(untracked))
                except RuntimeError:
                    pass
    rels = []
    stack = [worktree_dir]
    while stack:
        cur_dir = stack.pop()
        try:
            entries = sorted(os.scandir(cur_dir), key=lambda e: e.name)
        except OSError:
            continue
        sub_dirs = []
        for entry in entries:
            name = entry.name
            if name.lower() == ".git":
                continue
            rel = os.path.relpath(entry.path, worktree_dir)
            if is_nt:
                rel = rel.replace("\\", "/")
            if _entry_is_link(entry):
                rels.append(rel)
            elif entry.is_dir(follow_symlinks=False):
                if name.lower() in HARD_EXCLUDED_DIRS or os.path.lexists(os.path.join(entry.path, ".git")):
                    continue
                sub_dirs.append(entry.path)
            elif entry.is_file(follow_symlinks=False):
                rels.append(rel)
        stack.extend(reversed(sub_dirs))
    return sorted(rels)


def _resolve_hops(wt_real, rel, ci, expect_dir=False, is_nt=None):
    """Pure token-stream hop-by-hop resolver enforcing wt_real, .git & submodule boundaries on EVERY segment/hop."""
    nt = (os.name == "nt") if is_nt is None else is_nt
    parts = [p for p in canon_rel_path(rel, is_nt=nt).split("/") if p]
    if not parts:
        return "skip", None, "", [], []
    queue, cur_rel_parts, hops, link_chain = [(p, False) for p in parts], [], [], []
    had_symlink, last_from_link, hop_count = False, False, 0
    _fail = lambda unsafe: ("unsafe_symlink" if unsafe else "skip", None, "", hops, link_chain)
    while queue:
        seg, from_link = queue.pop(0)
        last_from_link = from_link
        if seg == ".":
            if cur_rel_parts and not os.path.isdir(os.path.join(wt_real, *cur_rel_parts)):
                return _fail(had_symlink or from_link)
            continue
        if seg == "..":
            if not cur_rel_parts:
                return _fail(had_symlink or from_link)
            cur_rel_parts.pop()
            continue
        seg_norm = seg.rstrip(". ") if nt else seg
        if (nt and (":" in seg or seg_norm in ("", ".", ".."))) or seg_norm.lower() == ".git":
            return _fail(had_symlink or from_link)
        cur_rel_parts.append(seg)
        cur_posix = "/".join(cur_rel_parts)
        cur_abs = os.path.join(wt_real, *cur_rel_parts)
        if is_reparse_link(cur_abs):
            had_symlink = True
            last_from_link = True
            hop_count += 1
            if hop_count > _MAX_SYMLINK_HOPS:
                return _fail(True)
            try:
                link_tgt = os.readlink(cur_abs)
            except OSError:
                return _fail(True)
            hops.append(cur_posix)
            link_chain.append((cur_posix, link_tgt))
            is_abs, raw_segs = _split_raw_link_target(wt_real, link_tgt, ci, is_nt=nt)
            if raw_segs is None:
                return _fail(True)
            cur_rel_parts = [] if is_abs else cur_rel_parts[:-1]
            queue = [(s, True) for s in raw_segs] + queue
            continue
        if not os.path.lexists(cur_abs):
            return _fail(from_link)
        if nt:
            git_sib = os.path.join(os.path.dirname(cur_abs), ".git")
            if os.path.lexists(git_sib):
                try:
                    st_a, st_g = os.lstat(cur_abs), os.lstat(git_sib)
                    if st_a.st_ino and st_g.st_ino and os.path.samestat(st_a, st_g):
                        return _fail(had_symlink or from_link)
                except OSError:
                    pass
        if queue or expect_dir:
            if os.path.lexists(os.path.join(cur_abs, ".git")) or (queue and not os.path.isdir(cur_abs)):
                return _fail(had_symlink or from_link)
    target_rel = "/".join(cur_rel_parts)
    real_full = os.path.join(wt_real, *cur_rel_parts) if cur_rel_parts else wt_real
    if target_rel:
        hops.append(target_rel)
    if expect_dir:
        if not is_reparse_link(real_full) and os.path.isdir(real_full):
            return "ok", real_full, (target_rel or "."), hops, link_chain
        if not is_reparse_link(real_full) and os.path.isfile(real_full):
            return "skip", None, "", hops, link_chain
        return _fail(last_from_link)
    if not is_reparse_link(real_full) and os.path.isfile(real_full):
        return "ok", real_full, target_rel, hops, link_chain
    return _fail(last_from_link)


def resolve_nav_detail(worktree_dir, wt_real, rel, ci=None):
    """Single-source nav path resolver returning (status, real_full, target_rel, hops, link_chain)."""
    parts = [p for p in canon_rel_path(rel).split("/") if p]
    if not parts:
        return "skip", None, "", [], []
    if ci is None:
        ci = path_key_fn(worktree_dir) is norm_rel_path
    expect_dir = parts[-1].lower() in _AI_NAV_DIR_NAMES and not parts[-1].lower().endswith(".md")
    return _resolve_hops(wt_real, rel, ci, expect_dir=expect_dir)


def resolve_nav_path(worktree_dir, wt_real, rel, ci=None):
    """Unified file/dir symlink invariant: allow & resolve in-repo targets; reject escaping/dangling/looping symlinks."""
    status, real_full, target_rel, _, _ = resolve_nav_detail(worktree_dir, wt_real, rel, ci=ci)
    return status, real_full, target_rel


def scan_nav_doc_entry(worktree_dir, wt_real, rel, ledger_dir=""):
    """Scan a single nav/goal/local doc under the unified symlink invariant."""
    status, real_full, _ = resolve_nav_path(worktree_dir, wt_real, rel)
    if status == "unsafe_symlink":
        return [{"file": rel, "line": 0, "snippet": "escaping or dangling symlinked AI-Ready/local nav doc is forbidden", "unsafe_symlink": True}]
    if status != "ok" or not os.path.isfile(real_full):
        return []
    try:
        with open(real_full, "rb") as fh:
            raw = fh.read()
    except OSError:
        return []
    if b"\x00" in raw[:4096]:
        return []
    forb = path_aliases(ledger_dir) if ledger_dir else ()
    return [
        {"file": rel, "line": lineno, "snippet": raw_line.strip()[:120]}
        for lineno, raw_line in scan_workspace_nav_lines(raw.decode("utf-8-sig", errors="ignore").splitlines(), forbidden_tokens=forb)
    ]


def _active_dirs(listed_files, excluded_dirs):
    dirs = set()
    for rel in listed_files:
        parts = [p for p in rel.split("/") if p][:-1]
        cur = []
        for seg in parts:
            if seg.lower() in excluded_dirs:
                break
            cur.append(seg)
            dirs.add("/".join(cur))
    return sorted(dirs)


def path_key_fn(worktree_dir):
    """Return case-aware path identity key function matching the worktree's real filesystem semantics."""
    try:
        for name in sorted(os.listdir(worktree_dir)):
            swapped = name.swapcase()
            if swapped != name:
                p1 = os.path.join(worktree_dir, name)
                p2 = os.path.join(worktree_dir, swapped)
                if os.path.lexists(p1):
                    if os.path.lexists(p2) and os.path.samestat(os.lstat(p1), os.lstat(p2)):
                        return norm_rel_path
                    return canon_rel_path
    except OSError:
        pass
    return norm_rel_path if (os.name == "nt" or sys.platform == "darwin") else canon_rel_path


def _walk_safe_dir_nav_docs(prefix_rel, real_dir, wt_real, ci):
    """Walk a confirmed in-repo directory via os.scandir (zero symlink/junction stat) using is_ai_ready_nav_doc as SSOT."""
    hits = []
    stack = [(prefix_rel, real_dir)]
    _in_excl = lambda p: any(s.lower() in EXCLUDED_NAV_DIRS for s in p.split("/"))
    visited_real = {(_in_excl(prefix_rel), _dir_visit_key(real_dir, ci))}

    def _enqueue(cand, target_dir, sub_dirs):
        rk, ex = _dir_visit_key(target_dir, ci), _in_excl(cand)
        if (False, rk) not in visited_real and (ex, rk) not in visited_real:
            visited_real.add((ex, rk))
            sub_dirs.append((cand, target_dir))

    while stack:
        cur_pfx, cur_dir = stack.pop()
        try:
            entries = sorted(os.scandir(cur_dir), key=lambda e: e.name)
        except OSError:
            continue
        sub_dirs = []
        for entry in entries:
            name = entry.name
            cand = f"{cur_pfx}/{name}"
            if _entry_is_link(entry):
                if is_ai_ready_nav_doc(cand, include_stems="active"):
                    hits.append(cand)
                elif name.lower() != ".git" and name.lower() not in HARD_EXCLUDED_DIRS:
                    st_sub, real_sub, _, _, _ = _resolve_hops(wt_real, cand, ci, expect_dir=True)
                    if st_sub == "ok" and real_sub:
                        _enqueue(cand, real_sub, sub_dirs)
                    elif st_sub == "unsafe_symlink" and _is_active_ai_dir_link(cand.split("/")):
                        hits.append(cand)
            elif entry.is_dir(follow_symlinks=False):
                if name.lower() == ".git" or name.lower() in HARD_EXCLUDED_DIRS or os.path.lexists(os.path.join(entry.path, ".git")):
                    continue
                _enqueue(cand, entry.path, sub_dirs)
            elif entry.is_file(follow_symlinks=False):
                if is_ai_ready_nav_doc(cand, include_stems="active"):
                    hits.append(cand)
        stack.extend(reversed(sub_dirs))
    return hits


def _has_unsafe_parent_link(wt_real, rel, ci):
    parts = [p for p in canon_rel_path(rel).split("/") if p]
    cur, acc = wt_real, []
    for seg in parts[:-1]:
        cur = os.path.join(cur, seg)
        acc.append(seg)
        if is_reparse_link(cur):
            st, _, _, _, _ = _resolve_hops(wt_real, "/".join(acc), ci, expect_dir=True)
            if st != "ok":
                return True
    return False


def discover_local_ai_nav_docs(worktree_dir, include_root_absent=False, listed_files=None):
    """Discover root + active-subdir local/override/fixed AI docs and active nav symlinks (SSOT for hygiene & snapshot)."""
    if not worktree_dir or not os.path.isdir(worktree_dir):
        return []
    wt_real = os.path.realpath(worktree_dir)
    key_fn = path_key_fn(worktree_dir)
    ci = key_fn is norm_rel_path
    listed = _list_worktree_files(worktree_dir) if listed_files is None else listed_files
    found, seen = [], set()

    def _add(p):
        k = key_fn(p)
        if k not in seen:
            found.append(p)
            seen.add(k)

    def _scan_dir_links(pfx, base_dir, include_docs=True):
        unsafe = set()
        names = (".claude", ".gemini", "docs", "doc") if include_docs else (".claude", ".gemini")
        for dn in names:
            if is_reparse_link(os.path.join(base_dir, dn)):
                rel_d = f"{pfx}/{dn}" if pfx else dn
                st, real_d, _, _, _ = _resolve_hops(wt_real, rel_d, ci, expect_dir=True)
                if st == "unsafe_symlink":
                    _add(rel_d)
                    unsafe.add(dn)
                elif st == "ok":
                    for cand in _walk_safe_dir_nav_docs(rel_d, real_d, wt_real, ci):
                        _add(cand)
        return unsafe

    unsafe_root_dots = _scan_dir_links("", wt_real, include_docs=True)
    for rel in FROZEN_LOCAL_AI_NAV_DOCS:
        if rel.split("/", 1)[0] in unsafe_root_dots:
            continue
        if include_root_absent or os.path.lexists(os.path.join(wt_real, *rel.split("/"))):
            _add(rel)

    all_ai_names = SUBDIR_LOCAL_AI_NAMES + SUBDIR_FIXED_AI_NAMES + SUBDIR_DOT_AI_RELS
    local_override_names = SUBDIR_LOCAL_AI_NAMES + (".claude/CLAUDE.local.md", ".claude/CLAUDE.override.md", ".gemini/GEMINI.local.md", ".gemini/GEMINI.override.md")
    nav_dirs = set(_active_dirs(listed, EXCLUDED_NAV_DIRS))
    for d in _active_dirs(listed, HARD_EXCLUDED_DIRS):
        if _has_unsafe_parent_link(wt_real, d, ci):
            if _is_active_ai_dir_link(d.split("/")):
                _add(d)
            continue
        d_full = os.path.join(wt_real, *d.split("/"))
        if is_reparse_link(d_full):
            parts_d = d.split("/")
            st, real_d, _, _, _ = _resolve_hops(wt_real, d, ci, expect_dir=True)
            if st == "ok":
                for cand in _walk_safe_dir_nav_docs(d, real_d, wt_real, ci):
                    _add(cand)
            elif st == "unsafe_symlink" and _is_active_ai_dir_link(parts_d):
                _add(d)
            continue
        if not os.path.isdir(d_full):
            continue
        unsafe_sub_dots = _scan_dir_links(d, d_full, include_docs=(d in nav_dirs))
        names = all_ai_names if d in nav_dirs else local_override_names
        for fn in names:
            if fn.split("/", 1)[0] in unsafe_sub_dots:
                continue
            rel = f"{d}/{fn}"
            if not _has_unsafe_parent_link(wt_real, rel, ci) and os.path.lexists(os.path.join(d_full, *fn.split("/"))):
                _add(rel)

    for rel in listed:
        if _has_unsafe_parent_link(wt_real, rel, ci):
            if is_ai_ready_nav_doc(rel, include_stems="active"):
                _add(rel)
            continue
        full = os.path.join(wt_real, *rel.split("/"))
        if not is_reparse_link(full):
            continue
        if is_ai_ready_nav_doc(rel, include_stems="active"):
            _add(rel)
            continue
        parts = [p for p in canon_rel_path(rel).split("/") if p]
        if any(seg.lower() in HARD_EXCLUDED_DIRS for seg in parts):
            continue
        st, real_d, _, _, _ = _resolve_hops(wt_real, rel, ci, expect_dir=True)
        if st == "ok":
            for cand in _walk_safe_dir_nav_docs(rel, real_d, wt_real, ci):
                _add(cand)
        elif st == "unsafe_symlink" and _is_active_ai_dir_link(parts):
            _add(rel)
    return found


def has_goal_truth_doc(worktree_dir, ledger_dir=""):
    """Return True if worktree contains a non-empty, clean, tracked/unignored goal truth doc (TARGET/GOAL)."""
    if not worktree_dir or not os.path.isdir(worktree_dir):
        return False
    wt_real = os.path.realpath(worktree_dir)
    ci = path_key_fn(worktree_dir) is norm_rel_path
    forb = path_aliases(ledger_dir) if ledger_dir else ()
    listed = _list_worktree_files(worktree_dir)
    listed_keys = {norm_rel_path(r) for r in listed}
    cands = [r for r in listed if norm_rel_path(r) in GOAL_TRUTH_DOCS]
    for r in discover_local_ai_nav_docs(worktree_dir, include_root_absent=False, listed_files=listed):
        nr = norm_rel_path(r)
        if nr in GOAL_TRUTH_DOCS and r not in cands and (nr in listed_keys or nr.split("/", 1)[0] in listed_keys):
            cands.append(r)
    for rel in cands:
        status, real_full, _ = resolve_nav_path(worktree_dir, wt_real, rel, ci=ci)
        if status != "ok":
            continue
        try:
            with open(real_full, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            continue
        txt = raw.decode("utf-8-sig", errors="ignore")
        if txt.strip() and not scan_workspace_nav_lines(txt.splitlines(), forbidden_tokens=forb):
            return True
    return False


def goal_source(worktree_dir, goal_ref="", ledger_dir=""):
    """Classify active goal provenance: 'cli', 'workspace_doc', or 'missing'."""
    if (goal_ref or "").strip():
        return "cli"
    return "workspace_doc" if has_goal_truth_doc(worktree_dir, ledger_dir=ledger_dir) else "missing"


def scan_local_ai_nav_docs(worktree_dir, touched_files=(), listed_files=None, ledger_dir=""):
    """Scan gitignored/local/override AI docs, nav docs whose symlink hop or target is touched/gitignored, and unsafe symlinks."""
    if not worktree_dir or not os.path.isdir(worktree_dir):
        return []
    wt_real = os.path.realpath(worktree_dir)
    key_fn = path_key_fn(worktree_dir)
    ci = key_fn is norm_rel_path
    listed = _list_worktree_files(worktree_dir) if listed_files is None else listed_files
    listed_keys = {key_fn(r) for r in listed}
    touched_keys = {key_fn(p) for p in (touched_files or ())}
    leaks, seen_pairs = [], set()
    for rel in discover_local_ai_nav_docs(worktree_dir, include_root_absent=False, listed_files=listed):
        status, _, _, hops, _ = resolve_nav_detail(worktree_dir, wt_real, rel, ci=ci)
        rel_k = key_fn(rel)
        hop_keys = [key_fn(h) for h in hops] if hops else [rel_k]
        if status == "unsafe_symlink" or rel_k in touched_keys or any(hk not in listed_keys or hk in touched_keys for hk in hop_keys):
            for item in scan_nav_doc_entry(worktree_dir, wt_real, rel, ledger_dir=ledger_dir):
                key = (key_fn(item["file"]), item["line"])
                if key not in seen_pairs:
                    seen_pairs.add(key)
                    leaks.append(item)
    return leaks


def scan_worktree_nav_docs(worktree_dir, exclude_files=(), include_local=True, ledger_dir="", include_stems="active"):
    """Scan AI-Ready nav/goal docs (git-aware) plus local/override AI docs when include_local=True."""
    if not worktree_dir or not os.path.isdir(worktree_dir):
        return []
    wt_real = os.path.realpath(worktree_dir)
    key_fn = path_key_fn(worktree_dir)
    ci = key_fn is norm_rel_path
    ex_keys = {key_fn(p) for p in (exclude_files or ())}
    listed = _list_worktree_files(worktree_dir)
    cands = [r for r in listed if is_ai_ready_nav_doc(r, include_stems=include_stems) and key_fn(r) not in ex_keys]
    for rel in discover_local_ai_nav_docs(worktree_dir, include_root_absent=False, listed_files=listed):
        if key_fn(rel) in ex_keys:
            continue
        status, _, target_rel = resolve_nav_path(worktree_dir, wt_real, rel, ci=ci)
        if status == "ok" and target_rel and not is_ai_ready_nav_doc(target_rel, include_stems=include_stems):
            cands.append(rel)
    leaks, seen_pairs = [], set()
    for rel in sorted(set(cands)):
        for item in scan_nav_doc_entry(worktree_dir, wt_real, rel, ledger_dir=ledger_dir):
            key = (key_fn(item["file"]), item["line"])
            if key not in seen_pairs:
                seen_pairs.add(key)
                leaks.append(item)
    if include_local:
        for item in scan_local_ai_nav_docs(worktree_dir, listed_files=listed, ledger_dir=ledger_dir):
            k = key_fn(item["file"])
            if k not in ex_keys and (k, item["line"]) not in seen_pairs:
                seen_pairs.add((k, item["line"]))
                leaks.append(item)
    return leaks
