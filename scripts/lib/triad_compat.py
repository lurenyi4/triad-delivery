"""Cross-platform OS primitives (locking, bash discovery, path roots, HOME, reparse links) for triad CLI."""

import contextlib
import errno
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

IS_WIN = os.name == "nt"


def configure_utf8_stdio(errors="replace"):
    """Force UTF-8 stdout/stderr encoding on Windows pipes when PYTHONUTF8 is unset."""
    if not IS_WIN:
        return
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors=errors)
            except Exception:
                pass


_WIN_EXEC_EXTS = frozenset({".com", ".exe", ".bat", ".cmd"})


def _match_pathext(base_path, pathext, pe_lower):
    _, ext = os.path.splitext(base_path)
    if ext and ext.lower() in pe_lower:
        return base_path if os.path.isfile(base_path) else ""
    for pe in pathext:
        if os.path.isfile(base_path + pe):
            return base_path + pe
    return ""


def resolve_executable(cmd0, env=None, cwd=None):
    """Resolve CreateProcessW-executable commands via PATHEXT on Windows (.com/.exe/.bat/.cmd)."""
    if not IS_WIN or not cmd0:
        return cmd0
    cur_env = os.environ if env is None else env
    raw_pe = cur_env.get("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    pathext = [e.strip() for e in raw_pe.split(os.pathsep) if e.strip().lower() in _WIN_EXEC_EXTS]
    pe_lower = {e.lower() for e in pathext}
    if any(sep in cmd0 for sep in ("/", "\\")):
        target = os.path.normpath(cmd0 if os.path.isabs(cmd0) else (os.path.join(cwd, cmd0) if cwd else cmd0))
        return _match_pathext(target, pathext, pe_lower) or cmd0
    dirs = ([os.path.abspath(cwd)] if cwd else []) + [
        d.strip().strip('"') for d in cur_env.get("PATH", "").split(os.pathsep) if d.strip().strip('"')
    ]
    for pdir in dirs:
        hit = _match_pathext(os.path.join(pdir, cmd0), pathext, pe_lower)
        if hit:
            return os.path.abspath(hit)
    return cmd0


def is_dir_link(path):
    """Return True if path is a directory symlink or Windows NTFS junction (excludes dangling file symlinks)."""
    if not path:
        return False
    p_str = os.fsdecode(path) if isinstance(path, bytes) else path
    norm = strip_trailing_sep(p_str)
    if is_ntfs_junction(norm):
        return True
    if not os.path.islink(norm):
        return False
    if IS_WIN:
        try:
            return bool(getattr(os.lstat(norm), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_DIRECTORY", 0x10))
        except OSError:
            return os.path.isdir(norm)
    return os.path.isdir(norm)


def is_ntfs_junction(path):
    """Return True strictly for Windows NTFS directory junctions (IO_REPARSE_TAG_MOUNT_POINT)."""
    if not IS_WIN or not path:
        return False
    p_str = os.fsdecode(path) if isinstance(path, bytes) else path
    norm = strip_trailing_sep(p_str)
    if hasattr(os.path, "isjunction"):
        return os.path.isjunction(norm)
    try:
        return getattr(os.lstat(norm), "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    except OSError:
        return False


_PATHSPEC_MAGIC_ENV = frozenset({
    "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS",
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
})


def find_active_junctions(wt, env=None, include_ignored=False):
    """Return sorted repo-relative paths of Windows NTFS junctions inside wt (active only, or all when include_ignored)."""
    if not IS_WIN:
        return []
    ci_env = {k: v for k, v in (env if env is not None else os.environ).items() if k not in _PATHSPEC_MAGIC_ENV}
    gcmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false", "-C", wt, "--no-optional-locks"]
    kfn = tracked = tracked_dirs = None
    def _load_tracked():
        nonlocal kfn, tracked, tracked_dirs
        if tracked is not None:
            return
        g1, g2 = os.path.join(wt, ".git"), os.path.join(wt, ".GIT")
        try:
            is_ci = os.path.lexists(g1) and os.path.lexists(g2) and os.path.samefile(g1, g2)
        except OSError:
            is_ci = False
        if not is_ci:
            is_ci = subprocess.run(gcmd + ["config", "--bool", "--get", "core.ignorecase"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ci_env).stdout.strip() == b"true"
        kfn = (lambda s: s.lower()) if is_ci else (lambda s: s)
        r_tr = subprocess.run(gcmd + ["ls-files", "--cached", "-z"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ci_env)
        if r_tr.returncode != 0:
            raise RuntimeError(f"git ls-files --cached failed ({r_tr.returncode}): {r_tr.stderr.decode('utf-8', 'ignore').strip()}")
        tracked, tracked_dirs = set(), set()
        for b in r_tr.stdout.split(b"\x00"):
            if b:
                rel_t = kfn(os.fsdecode(b).replace("\\", "/"))
                tracked.add(rel_t)
                parts_t = rel_t.split("/")
                tracked_dirs.update("/".join(parts_t[:i]) for i in range(1, len(parts_t)))
    found, frontier = [], [wt]
    while frontier:
        juncs, dirs = [], []
        for cur in frontier:
            try:
                entries = sorted(os.scandir(cur), key=lambda e: e.name)
            except OSError:
                continue
            for entry in entries:
                if entry.name.lower() == ".git":
                    continue
                rel = os.path.relpath(entry.path, wt).replace("\\", "/")
                if is_ntfs_junction(entry.path):
                    juncs.append(rel)
                elif not entry.is_symlink() and entry.is_dir(follow_symlinks=False) and (include_ignored or not os.path.lexists(os.path.join(entry.path, ".git"))):
                    dirs.append((rel, entry.path))
        if include_ignored:
            found.extend(juncs)
            frontier = [p for _, p in dirs]
            continue
        probe, ignored = juncs + [r for r, _ in dirs], set()
        if probe:
            res = subprocess.run(gcmd + ["check-ignore", "-z", "--stdin"], input=b"\x00".join(p.encode("utf-8", "surrogateescape") for p in probe) + b"\x00", stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ci_env)
            if res.returncode == 0:
                ignored = {os.fsdecode(b).replace("\\", "/") for b in res.stdout.split(b"\x00") if b}
            elif res.returncode != 1:
                raise RuntimeError(f"git check-ignore failed ({res.returncode}): {res.stderr.decode('utf-8', 'ignore').strip()}")
        if not ignored:
            found.extend(juncs); frontier = [p for _, p in dirs]
        else:
            _load_tracked()
            ign_k = {kfn(p) for p in ignored}
            found.extend(rel for rel in juncs if kfn(rel) not in ign_k or kfn(rel) in tracked or kfn(rel) in tracked_dirs)
            frontier = [p for r, p in dirs if kfn(r) not in ign_k or kfn(r) in tracked_dirs]
    return sorted(set(found))


def strip_trailing_sep(path):
    """Strip trailing separators while preserving filesystem roots ('/', 'C:\\', '\\\\server\\share\\')."""
    if not path:
        return ""
    if IS_WIN:
        norm = path.replace("/", "\\")
        drive, tail = os.path.splitdrive(norm)
        if not tail:
            return drive or "\\"
        stripped = tail.rstrip("\\")
        return ((drive + "\\") if drive else "\\") if not stripped else (drive + stripped)
    return path.rstrip("/") or "/"


def is_fs_root(path):
    """Return True if path is an absolute filesystem root ('/', 'C:\\', '\\\\server\\share\\')."""
    if not path:
        return False
    s = strip_trailing_sep(path)
    return os.path.isabs(s) and os.path.dirname(s) == s


def is_link_or_reparse(path):
    """Return True for symlinks on POSIX/Windows and NTFS directory junctions on Windows."""
    if not path:
        return False
    norm = strip_trailing_sep(os.fsdecode(path) if isinstance(path, bytes) else path)
    return os.path.islink(norm) or is_ntfs_junction(norm)


def resolve_home_dir():
    """Resolve user home directory, honoring explicit HOME overrides on Windows (Git Bash & tests)."""
    if IS_WIN:
        env_home = (os.environ.get("HOME") or "").strip()
        if env_home:
            return env_home
    return os.path.expanduser("~")


def expand_user_path(path):
    """Expand leading '~' using resolve_home_dir() semantics with normalized separators across POSIX and Windows."""
    if not path:
        return path
    if path == "~":
        return resolve_home_dir()
    if path.startswith("~/") or (IS_WIN and path.startswith("~\\")):
        home = resolve_home_dir()
        if home and home != "~":
            rest = path[2:].lstrip("/\\" if IS_WIN else "/")
            if IS_WIN:
                rest = rest.replace("/", os.sep)
            return os.path.join(home, rest) if rest else home
    return os.path.expanduser(path)


@contextlib.contextmanager
def file_lock(lock_path):
    """Exclusive cross-process advisory/byte-range file lock (fcntl on POSIX, msvcrt on Windows)."""
    if IS_WIN:
        import msvcrt

        with open(lock_path, "a+b") as fh:
            while True:
                fh.seek(0)
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EDEADLK, errno.EAGAIN):
                        raise
                    time.sleep(0.01)
            try:
                yield
            finally:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
    else:
        import fcntl

        with open(lock_path, "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _is_windows_bash_stub(path):
    low = os.path.normcase(os.path.realpath(path))
    return any(tok in low for tok in ("\\system32\\bash.exe", "\\syswow64\\bash.exe", "\\windowsapps\\"))


def find_bash():
    """Locate a usable Bash executable (prefers TRIAD_BASH, then Git for Windows Bash on Windows)."""
    override = (os.environ.get("TRIAD_BASH") or "").strip()
    if override:
        if os.path.isfile(override):
            return override
        raise RuntimeError(f"TRIAD_BASH does not point to an existing file: {override}")
    if not IS_WIN:
        return shutil.which("bash") or "/bin/bash"
    roots_to_probe = []
    git_exe = shutil.which("git")
    if git_exe:
        p1 = os.path.dirname(os.path.realpath(git_exe))
        p2, p3 = os.path.dirname(p1), os.path.dirname(os.path.dirname(p1))
        roots_to_probe.extend((p2, p3, p1))
    for env_k in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(env_k):
            roots_to_probe.append(os.path.join(os.environ[env_k], "Git"))
    if os.environ.get("LOCALAPPDATA"):
        roots_to_probe.append(os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Git"))
    for root in roots_to_probe:
        for rel_b in (("bin", "bash.exe"), ("usr", "bin", "bash.exe")):
            cand = os.path.join(root, *rel_b)
            if os.path.isfile(cand):
                return cand
    for pdir in os.environ.get("PATH", "").split(os.pathsep):
        pdir = pdir.strip().strip('"')
        cand = os.path.join(pdir, "bash.exe") if pdir else ""
        if cand and os.path.isfile(cand) and not _is_windows_bash_stub(cand):
            return cand
    raise RuntimeError("Git Bash (bash.exe) not found on Windows. Install Git for Windows or set TRIAD_BASH=/path/to/bash.exe.")


def platform_forbidden_roots():
    """Return exact root directories that safe_to_remove must never delete."""
    roots = {os.sep, os.path.realpath(resolve_home_dir()), os.path.realpath(tempfile.gettempdir())}
    if IS_WIN:
        sys_drive = (os.environ.get("SystemDrive") or "C:").rstrip("\\/") + "\\"
        roots.update({sys_drive, os.path.join(sys_drive, "Users"), "/tmp", os.path.realpath("/tmp")})
        for env_k in ("SystemRoot", "WINDIR", "ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "USERPROFILE", "PUBLIC", "APPDATA", "LOCALAPPDATA"):
            val = (os.environ.get(env_k) or "").strip()
            if val:
                roots.add(val)
                if os.path.exists(val):
                    roots.add(os.path.realpath(val))
    else:
        roots.update({os.path.realpath("/tmp"), "/tmp", "/private/tmp", "/var", "/private/var", "/private", "/Users", "/home", "/etc", "/usr", "/System"})
    return roots


def platform_temp_parents(ledger_dir):
    """Return allowed parent directories for cleanup of recorded temporary artifacts."""
    parents = [os.path.realpath(tempfile.gettempdir()), ledger_dir]
    if not IS_WIN:
        parents.insert(0, os.path.realpath("/tmp"))
    return parents


def has_trailing_sep(path):
    """Return True if path ends with a platform path separator."""
    return bool(path) and (path.endswith("/") or (IS_WIN and path.endswith("\\")))


def check_parent_components_are_dirs(path):
    """Return offending non-directory parent path component if one exists, else empty string."""
    if IS_WIN:
        norm = path.replace("/", "\\")
        drive, tail = os.path.splitdrive(norm)
        parts = tail.split("\\")
        cur_raw = (drive + "\\") if tail.startswith("\\") else drive
    else:
        parts = path.split("/")
        cur_raw = "/" if path.startswith("/") else ""
    for seg in parts[:-1]:
        if not seg or seg == ".":
            continue
        cur_raw = os.path.join(cur_raw, seg) if cur_raw else seg
        if seg == "..":
            continue
        if os.path.lexists(cur_raw) and not os.path.isdir(cur_raw):
            return cur_raw
    return ""


def kill_process_group_or_proc(proc, grace=3.0):
    """Terminate child process group on POSIX (os.killpg) or process tree on Windows."""
    if not hasattr(os, "killpg"):
        killed = False
        try:
            res = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            )
            killed = res.returncode == 0
        except Exception:
            killed = False
        if not killed and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=grace)
                return
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
            except OSError:
                return
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        return
    pgid = proc.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        proc.poll()
        return
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        proc.poll()
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            if proc.poll() is not None:
                return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=2)
    except Exception:
        pass
    kill_dl = time.monotonic() + 0.5
    while time.monotonic() < kill_dl:
        try:
            os.killpg(pgid, 0)
        except (ProcessLookupError, PermissionError):
            break
        time.sleep(0.05)


def append_rollback_entry(rb_path, entry):
    """Append a NUL-terminated rollback record, rolling back immediately if log write fails."""
    try:
        with open(rb_path, "ab") as fh:
            fh.write(entry.encode("utf-8", "surrogateescape") + b"\x00")
            fh.flush()
    except OSError as exc:
        kind, _, path = entry.partition(":")
        try:
            if kind == "F":
                os.unlink(path)
            elif kind == "D":
                os.rmdir(path)
        except OSError:
            pass
        raise RuntimeError(f"failed to append rollback log ({rb_path}): {exc}") from exc


def init_ledger_dirs_win(ws_real, lroot_real, ledger_name, wt_real, parts, append_rb, err):
    """Windows Phase 2 ledger/worktree-parent initializer with reparse-link & inode overlap checks."""
    if is_link_or_reparse(ws_real) or not os.path.isdir(ws_real):
        err(f"workspace root is not a real directory: {ws_real}")
    cur_path = ws_real
    for part in parts:
        next_path = os.path.join(cur_path, part)
        try:
            os.mkdir(next_path)
            append_rb("D:" + next_path)
        except FileExistsError:
            pass
        except OSError as exc:
            err(f"failed to create LEDGER_ROOT component {next_path}: {exc}")
        if is_link_or_reparse(next_path) or not os.path.isdir(next_path):
            err(f"LEDGER_ROOT component is not a real directory (symlink/junction or inaccessible): {next_path}")
        cur_path = next_path
    if os.path.lexists(wt_real):
        err(f"worktree_dir already exists or collides with LEDGER_ROOT path on this filesystem: {wt_real}")
    walk = wt_real
    while True:
        if os.path.exists(walk):
            try:
                if os.path.samefile(walk, lroot_real):
                    err(f"worktree_dir ({wt_real}) resolves inside LEDGER_ROOT ({lroot_real}); choose a non-overlapping path")
            except OSError:
                pass
        par = os.path.dirname(walk)
        if par == walk:
            break
        walk = par
    ledger_dir = os.path.join(lroot_real, ledger_name)
    try:
        os.mkdir(ledger_dir)
    except FileExistsError:
        err(f"LEDGER_DIR already exists (concurrent or duplicate task_slug): {ledger_dir}")
    except OSError as exc:
        err(f"failed to create LEDGER_DIR ({ledger_dir}): {exc}")
    append_rb("D:" + ledger_dir)
    if is_link_or_reparse(ledger_dir) or not os.path.isdir(ledger_dir):
        err(f"LEDGER_DIR is not a real directory: {ledger_dir}")
    try:
        plan_dir = os.path.join(ledger_dir, "plan")
        os.mkdir(plan_dir)
        append_rb("D:" + plan_dir)
        af_path = os.path.join(ledger_dir, "allowed-files.txt")
        af_fd = os.open(af_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(af_fd)
        append_rb("F:" + af_path)
    except OSError as exc:
        err(f"failed to initialize LEDGER_DIR structure ({ledger_dir}): {exc}")
    wt_parent = os.path.dirname(wt_real)
    rel_wtp = os.path.relpath(wt_parent, ws_real)
    if rel_wtp != ".":
        if rel_wtp == ".." or rel_wtp.startswith(".." + os.sep):
            err(f"worktree_dir parent ({wt_parent}) escaped workspace root ({ws_real})")
        wp_cur = ws_real
        for part in rel_wtp.split(os.sep):
            wp_next = os.path.join(wp_cur, part)
            try:
                os.mkdir(wp_next)
                append_rb("D:" + wp_next)
            except FileExistsError:
                pass
            except OSError as exc:
                err(f"failed to prepare worktree_dir parent ({wt_parent}): {exc}")
            if is_link_or_reparse(wp_next) or not os.path.isdir(wp_next):
                err(f"worktree_dir parent component is not a real directory: {wp_next}")
            wp_cur = wp_next
