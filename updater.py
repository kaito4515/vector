"""Zero-dependency 1-click updater for Vector (supports both Git clones and ZIP installs)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from typing import Any, Callable, Dict, Optional

APP_DIR = Path(__file__).resolve().parent
VERSION_FILE = APP_DIR / ".vector_version"
APP_VERSION = "0.15.1"

REPO_OWNER = "kaito4515"
REPO_NAME = "vector"
BRANCH = "main"
API_COMMIT_URL = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/commits/{BRANCH}"
ZIP_URL = f"https://github.com/{REPO_OWNER}/{REPO_NAME}/archive/refs/heads/{BRANCH}.zip"

# User data files that must NEVER be overwritten by an update.
PROTECTED_FILES = {
    "config.json",
    "chat_history.json",
    "clipboard_history.json",
    "notes.json",
    "reminders.json",
    ".vector_version",
}


def _find_git_exe() -> Optional[str]:
    found = shutil.which("git")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Git\cmd\git.exe",
        r"C:\Program Files (x86)\Git\cmd\git.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def get_local_version(app_dir: Path = APP_DIR) -> str:
    """Return the locally installed commit SHA (from Git if cloned, else .vector_version)."""
    if (app_dir / ".git").exists():
        git_exe = _find_git_exe()
        if git_exe:
            try:
                out = subprocess.check_output(
                    [git_exe, "-C", str(app_dir), "rev-parse", "HEAD"],
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                sha = out.decode("utf-8", errors="ignore").strip()
                if sha:
                    return sha
            except Exception:
                pass

    ver_file = app_dir / ".vector_version"
    if ver_file.is_file():
        try:
            return ver_file.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    return ""


def get_display_version(app_dir: Path = APP_DIR) -> str:
    """Return a user-friendly version string like 'v0.7.0 (59e5f42)'."""
    sha = get_local_version(app_dir)
    if sha:
        return f"v{APP_VERSION} ({sha[:7]})"
    return f"v{APP_VERSION}"


def _save_local_version(sha: str, app_dir: Path = APP_DIR) -> None:
    if not sha:
        return
    try:
        (app_dir / ".vector_version").write_text(sha.strip() + "\n", encoding="utf-8")
    except Exception:
        pass


def fetch_remote_commit(timeout: float = 6.0) -> Dict[str, str]:
    """Fetch latest commit SHA and summary message from GitHub."""
    req = urllib.request.Request(
        API_COMMIT_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Vector-Desktop-Updater",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    sha = str(data.get("sha") or "").strip()
    commit_msg = str(((data.get("commit") or {}).get("message")) or "").strip().splitlines()[0] if isinstance(data.get("commit"), dict) else ""
    return {"sha": sha, "message": commit_msg}


def check_for_update(timeout: float = 6.0, app_dir: Path = APP_DIR) -> Dict[str, Any]:
    """Compare local version against latest GitHub commit on main."""
    local_sha = get_local_version(app_dir)
    try:
        remote = fetch_remote_commit(timeout=timeout)
        remote_sha = remote["sha"]
        if not remote_sha:
            return {"ok": False, "update_available": False, "error": "Could not read latest GitHub version."}
        update_available = (not local_sha) or (local_sha != remote_sha)
        return {
            "ok": True,
            "update_available": update_available,
            "local_sha": local_sha,
            "remote_sha": remote_sha,
            "message": remote.get("message", ""),
            "error": "",
        }
    except Exception as exc:
        return {
            "ok": False,
            "update_available": False,
            "local_sha": local_sha,
            "remote_sha": "",
            "message": "",
            "error": str(exc),
        }


MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MB zip-bomb safety cap


def _extract_zip_safely(zip_bytes: bytes, app_dir: Path = APP_DIR) -> int:
    """Extract updated program files from a GitHub archive ZIP while preserving all user .json files."""
    updated = 0
    total_bytes = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            # Skip symlink entries (POSIX S_IFLNK = 0o120000)
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                continue
            total_bytes += max(0, int(info.file_size))
            if total_bytes > MAX_UNCOMPRESSED_BYTES:
                raise RuntimeError("Update archive exceeds 50 MB safety limit; aborted.")
            parts = Path(info.filename).parts
            if len(parts) < 2:
                continue
            # Strip GitHub's leading 'vector-main/' wrapper directory
            rel = Path(*parts[1:])
            rel_posix = rel.as_posix()
            if rel_posix.startswith(".git/") or rel.name in PROTECTED_FILES:
                continue
            # Prevent path traversal
            dest = (app_dir / rel).resolve()
            if app_dir.resolve() not in dest.parents and dest != app_dir.resolve():
                continue
            # Never overwrite an existing user .json file or existing plugin file
            if dest.suffix.lower() == ".json" and dest.exists():
                continue
            if rel_posix.startswith("plugins/") and dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            updated += 1
    return updated


def apply_update(
    on_progress: Optional[Callable[[str], None]] = None,
    timeout: float = 30.0,
    app_dir: Path = APP_DIR,
) -> Dict[str, Any]:
    """Download and install the latest Vector update, preserving all user data."""
    def _emit(msg: str) -> None:
        if on_progress:
            try:
                on_progress(msg)
            except Exception:
                pass

    _emit("Checking GitHub for the latest Vector release...")
    check = check_for_update(timeout=min(10.0, timeout), app_dir=app_dir)
    if not check["ok"]:
        return {"ok": False, "updated": False, "error": check["error"]}

    remote_sha = str(check["remote_sha"])
    if not check["update_available"]:
        return {
            "ok": True,
            "updated": False,
            "method": "none",
            "remote_sha": remote_sha,
            "message": "Vector is already up to date!",
        }

    # Path 1: Git clone with git installed -> fast `git pull --ff-only`
    if (app_dir / ".git").exists():
        git_exe = _find_git_exe()
        if git_exe:
            _emit("Pulling latest update via Git...")
            try:
                proc = subprocess.run(
                    [git_exe, "-C", str(app_dir), "pull", "--ff-only", "origin", BRANCH],
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if proc.returncode == 0:
                    _save_local_version(remote_sha, app_dir)
                    return {
                        "ok": True,
                        "updated": True,
                        "method": "git",
                        "remote_sha": remote_sha,
                        "message": f"Updated Vector to {remote_sha[:7]} via Git!",
                    }
            except Exception:
                pass  # Fall through to ZIP download if git pull couldn't fast-forward

    # Path 2: Download GitHub ZIP and replace program files while keeping user .json files safe
    _emit("Downloading latest Vector package from GitHub...")
    try:
        req = urllib.request.Request(
            ZIP_URL,
            headers={"User-Agent": "Vector-Desktop-Updater"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            zip_bytes = resp.read()
        _emit("Installing updated files (keeping your settings & data safe)...")
        count = _extract_zip_safely(zip_bytes, app_dir=app_dir)
        _save_local_version(remote_sha, app_dir)
        return {
            "ok": True,
            "updated": True,
            "method": "zip",
            "updated_files": count,
            "remote_sha": remote_sha,
            "message": f"Updated {count} files to {remote_sha[:7]}!",
        }
    except Exception as exc:
        return {"ok": False, "updated": False, "error": f"Update failed: {exc}"}


def relaunch_vector(app_dir: Path = APP_DIR) -> bool:
    """Launch a fresh instance of Vector detached from the current process."""
    try:
        main_py = app_dir / "main.py"
        exe = Path(sys.executable)
        # Prefer pythonw.exe on Windows so no console window flashes
        pythonw = exe.with_name("pythonw.exe")
        launcher = str(pythonw if pythonw.is_file() else exe)
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            [launcher, str(main_py)],
            cwd=str(app_dir),
            close_fds=True,
            creationflags=flags,
        )
        return True
    except Exception:
        return False
