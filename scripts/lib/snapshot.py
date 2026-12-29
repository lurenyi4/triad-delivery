#!/usr/bin/env python3
"""Shared lossless Git tree snapshot, read-only integrity fingerprint, and atomic patch primitives."""

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

DROP_GIT_ENV = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
}


def _clean_env():
    return {k: v for k, v in os.environ.items() if k not in DROP_GIT_ENV}


def _rg(wt, args, env=None, inp=None):
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", wt] + args,
        env=env if env is not None else _clean_env(),
        input=inp,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )


def _reject_linked_worktree(wt):
    if not wt or _load_compat().is_link_or_reparse(wt):
        raise RuntimeError(f"refusing symlinked/junctioned worktree_dir: {wt}")


def snapshot_tree(wt):
    _reject_linked_worktree(wt)
    clean = _clean_env()
    if os.name == "nt":
        juncs = _load_compat().find_active_junctions(wt, env=clean)
        if juncs:
            raise RuntimeError(f"refusing to snapshot worktree containing NTFS junction(s): {', '.join(juncs)}")
    fd, tmp_idx = tempfile.mkstemp(prefix="triad-idx-")
    os.close(fd)
    try:
        real_idx = _rg(wt, ["rev-parse", "--path-format=absolute", "--git-path", "index"], env=clean).stdout.decode("utf-8").strip()
        if os.path.isfile(real_idx):
            shutil.copy2(real_idx, tmp_idx)
        else:
            os.unlink(tmp_idx)
        env = dict(clean, GIT_INDEX_FILE=tmp_idx, GIT_LITERAL_PATHSPECS="1")
        is_sparse = (
            subprocess.run(
                ["git", "-c", "core.hooksPath=/dev/null", "-C", wt, "config", "--bool", "--get", "core.sparseCheckout"],
                env=clean,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ).stdout.strip()
            == b"true"
        )
        if os.path.isfile(tmp_idx):
            ls_v = _rg(wt, ["ls-files", "-v", "-z"], env=env).stdout
            assume_c, skip_c = [], []
            for e in ls_v.split(b"\x00"):
                if len(e) > 2 and e[1:2] == b" ":
                    if e[0:1].islower():
                        assume_c.append(e[2:])
                    if e[0:1] in (b"S", b"s") and (not is_sparse or os.path.lexists(os.path.join(wt, os.fsdecode(e[2:])))):
                        skip_c.append(e[2:])
            if assume_c:
                _rg(wt, ["update-index", "--no-assume-unchanged", "-z", "--stdin"], env=env, inp=b"\x00".join(assume_c) + b"\x00")
            if skip_c:
                _rg(wt, ["update-index", "--no-skip-worktree", "-z", "--stdin"], env=env, inp=b"\x00".join(skip_c) + b"\x00")
            for e in _rg(wt, ["ls-files", "-v", "-z"], env=env).stdout.split(b"\x00"):
                if len(e) > 2 and e[1:2] == b" " and (
                    e[0:1].islower()
                    or (e[0:1] in (b"S", b"s") and (not is_sparse or os.path.lexists(os.path.join(wt, os.fsdecode(e[2:])))))
                ):
                    raise RuntimeError(f"failed to clear hidden index flag on {os.fsdecode(e[2:])}")
        _rg(wt, ["add", "--sparse", "-A"] if is_sparse else ["add", "-A"], env=env)
        return _rg(wt, ["write-tree"], env=env).stdout.decode("utf-8").strip()
    finally:
        for p in (tmp_idx, tmp_idx + ".lock"):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass


def _snap_repo(wt):
    clean = _clean_env()
    tree = snapshot_tree(wt)
    sr = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", wt, "symbolic-ref", "-q", "HEAD"],
        env=clean,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if sr.returncode == 0:
        head_ref = sr.stdout.decode("utf-8").strip()
    elif sr.returncode == 1:
        head_ref = "DETACHED"
    else:
        raise RuntimeError(f"symbolic-ref HEAD failed (rc={sr.returncode}) in {wt}")

    hr = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", wt, "rev-parse", "--verify", "HEAD"],
        env=clean,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if hr.returncode == 0:
        head_sha = hr.stdout.decode("utf-8").strip()
    elif head_ref != "DETACHED":
        head_sha = "UNBORN"
    else:
        raise RuntimeError(f"failed to resolve HEAD in {wt} (rc={hr.returncode})")

    idx_ls = _rg(wt, ["--no-optional-locks", "ls-files", "-s"], env=clean).stdout.decode("utf-8", "surrogateescape")
    idx_v = _rg(wt, ["--no-optional-locks", "ls-files", "-v"], env=clean).stdout.decode("utf-8", "surrogateescape")
    wt_st = _rg(wt, ["--no-optional-locks", "status", "--porcelain=v1"], env=clean).stdout.decode("utf-8", "surrogateescape")
    return f"head={head_sha}\nref={head_ref}\ntree={tree}\n--index--\n{idx_ls}\n--flags--\n{idx_v}\n--status--\n{wt_st}\n"


def _load_sibling(name):
    if __package__:
        return __import__(f"{__package__}.{name}", fromlist=[name])
    p = os.path.join(os.path.dirname(os.path.realpath(__file__)), f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"_triad_snapshot_{name}", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_COMPAT = None


def _load_compat():
    global _COMPAT
    if _COMPAT is None:
        _COMPAT = _load_sibling("triad_compat")
    return _COMPAT


_AA = _load_sibling("anti_anchor")
LOCAL_AI_NAV_DOCS = _AA.FROZEN_LOCAL_AI_NAV_DOCS


def _hash_bytes_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _hash_link_chain(link_chain):
    raw = b"\x00".join(b for h, t in link_chain for b in (os.fsencode(h), os.fsencode(t)))
    return hashlib.sha256(raw).hexdigest()


def _snap_local_nav(root_wt):
    lines = ["===LOCAL_NAV===\n"]
    wt_real = os.path.realpath(root_wt)
    ci = _AA.path_key_fn(root_wt) is _AA.norm_rel_path
    for rel in _AA.discover_local_ai_nav_docs(root_wt, include_root_absent=True):
        st, real_full, target_rel, _, link_chain = _AA.resolve_nav_detail(root_wt, wt_real, rel, ci=ci)
        chain_h = _hash_link_chain(link_chain) if link_chain else ""
        if st == "unsafe_symlink":
            status = f"UNSAFE_SYMLINK:{chain_h}"
        elif st == "ok":
            if link_chain:
                rel_h = hashlib.sha256(os.fsencode(target_rel)).hexdigest()
                body_h = _hash_bytes_file(real_full) if os.path.isfile(real_full) else "DIR"
                status = f"SYMLINK:{chain_h}:{rel_h}:{body_h}"
            elif os.path.isfile(real_full):
                status = "FILE:" + _hash_bytes_file(real_full)
            else:
                status = "DIR"
        elif chain_h:
            status = f"ABSENT:{chain_h}"
        else:
            full = os.path.join(wt_real, *rel.split("/"))
            status = "DIR" if (not _AA.is_reparse_link(full) and os.path.isdir(full)) else "ABSENT"
        lines.append(f"{rel}={status}\n")
    return "".join(lines)


def snapshot_ro_fp(root_wt):
    _reject_linked_worktree(root_wt)
    clean = _clean_env()
    out = ["===ROOT===\n", _snap_repo(root_wt)]
    sub_raw = _rg(
        root_wt,
        ["--no-optional-locks", "submodule", "foreach", "--quiet", "--recursive", 'printf "%s\\0" "$displaypath"'],
        env=clean,
    ).stdout
    for item in sub_raw.split(b"\x00"):
        if not item:
            continue
        sub_rel = os.fsdecode(item)
        sub_full = os.path.join(root_wt, sub_rel)
        if os.path.isdir(sub_full) and os.path.lexists(os.path.join(sub_full, ".git")):
            out.append(f"===SUBMODULE:{sub_rel}===\n")
            out.append(_snap_repo(sub_full))
    out.append(_snap_local_nav(root_wt))
    return "".join(out)


def extract_root_tree(fp_file):
    in_root = False
    with open(fp_file, encoding="utf-8", errors="surrogateescape") as fh:
        for ln in fh:
            s = ln.strip()
            if s == "===ROOT===":
                in_root = True
                continue
            if in_root and s.startswith("==="):
                break
            if in_root and s.startswith("tree="):
                val = s[5:]
                if val:
                    return val
    return None


def _verify_tree_ref(wt, ref, label, env):
    if not ref or ref.startswith("-"):
        raise RuntimeError(f"invalid {label} ref: {ref!r}")
    res = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", wt, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{tree}}"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if res.returncode != 0:
        raise RuntimeError(f"invalid {label} tree ref {ref!r}: {res.stderr.decode('utf-8', 'ignore').strip()}")
    return res.stdout.decode("utf-8", "ignore").strip()


def export_patch_atomic(wt, from_ref, to_ref, dst):
    if not dst or dst.endswith("/") or (os.name == "nt" and dst.endswith("\\")) or os.path.isdir(dst):
        raise RuntimeError(f"patch destination must be a regular file path: {dst}")
    clean = _clean_env()
    from_tree = _verify_tree_ref(wt, from_ref, "from_ref", clean)
    to_tree = _verify_tree_ref(wt, to_ref, "to_ref", clean)
    parent = os.path.dirname(os.path.abspath(dst))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_p = tempfile.mkstemp(prefix=".patch.", dir=parent)
    os.close(fd)
    try:
        res = subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-C",
                wt,
                "diff",
                "--no-color",
                "--ignore-submodules=none",
                "--no-textconv",
                "--no-ext-diff",
                "--binary",
                "--full-index",
                from_tree,
                to_tree,
                "--",
            ],
            env=clean,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if res.returncode != 0:
            raise RuntimeError(res.stderr.decode("utf-8", "ignore").strip() or f"git diff failed (rc={res.returncode})")
        with open(tmp_p, "wb") as fh:
            fh.write(res.stdout)
        os.replace(tmp_p, dst)
    except Exception:
        try:
            os.unlink(tmp_p)
        except FileNotFoundError:
            pass
        raise


def assert_outside_repo(wt, targets):
    clean = _clean_env()
    wt_real = os.path.realpath(wt)
    gd = os.path.realpath(_rg(wt_real, ["rev-parse", "--path-format=absolute", "--git-dir"], env=clean).stdout.decode("utf-8").strip())
    gc = os.path.realpath(_rg(wt_real, ["rev-parse", "--path-format=absolute", "--git-common-dir"], env=clean).stdout.decode("utf-8").strip())
    roots = [("worktree", wt_real), ("git-dir", gd), ("git-common-dir", gc)]
    seen = {os.path.normcase(r) for _, r in roots}
    wt_res = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", wt_real, "worktree", "list", "--porcelain", "-z"],
        env=clean,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if wt_res.returncode != 0:
        raise RuntimeError(f"failed to enumerate repository worktrees (rc={wt_res.returncode})")
    for tok in wt_res.stdout.split(b"\x00"):
        if tok.startswith(b"worktree "):
            cand = os.path.realpath(os.fsdecode(tok[9:]))
            key = os.path.normcase(cand)
            if key not in seen:
                seen.add(key)
                roots.append(("repo-worktree", cand))

    def inside(p, root):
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
        nr, np = os.path.normcase(os.path.realpath(root)), os.path.normcase(os.path.realpath(p))
        if nr.endswith(os.sep):
            return np == nr or np.startswith(nr)
        return np == nr or np.startswith(nr + os.sep)

    for t in targets:
        if not t:
            continue
        t_real = os.path.realpath(t)
        for lbl, r in roots:
            if inside(t, r) or inside(t_real, r) or inside(r, t) or inside(r, t_real):
                sys.stderr.write(f"ERROR: path ({t}) must not overlap or contain {lbl} ({r})\n")
                sys.exit(2)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="surrogateescape", newline="\n")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    if len(sys.argv) < 2:
        sys.stderr.write("Usage: snapshot.py <tree|ro-fp|extract-root-tree|export-patch|realpath|realpath-nolink|assert-outside> ...\n")
        sys.exit(2)
    cmd = sys.argv[1]
    args = sys.argv[2:]
    if cmd == "tree" and len(args) == 1:
        try:
            print(snapshot_tree(args[0]))
        except RuntimeError as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            sys.exit(1)
    elif cmd == "ro-fp" and len(args) == 1:
        try:
            sys.stdout.write(snapshot_ro_fp(args[0]))
        except RuntimeError as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            sys.exit(1)
    elif cmd == "extract-root-tree" and len(args) == 1:
        val = extract_root_tree(args[0])
        if not val:
            sys.exit(1)
        print(val)
    elif cmd == "export-patch" and len(args) == 4:
        export_patch_atomic(args[0], args[1], args[2], args[3])
    elif cmd == "realpath" and len(args) == 1:
        print(os.path.realpath(args[0]))
    elif cmd == "realpath-nolink" and len(args) == 1:
        raw_p = args[0]
        if not raw_p:
            sys.stderr.write("ERROR: refusing empty path\n")
            sys.exit(2)
        if _load_compat().is_link_or_reparse(raw_p):
            sys.stderr.write(f"ERROR: refusing symlinked/junctioned worktree_dir: {raw_p}\n")
            sys.exit(2)
        print(os.path.realpath(raw_p))
    elif cmd == "assert-outside" and len(args) >= 2:
        assert_outside_repo(args[0], args[1:])
    else:
        sys.stderr.write(f"ERROR: invalid arguments for subcommand '{cmd}'\n")
        sys.exit(2)


if __name__ == "__main__":
    main()
