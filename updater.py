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
APP_VERSION = "0.15.11"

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
    for candidate in (
        r"C:\Program Files\Git\cmd\git.exe",
        r"C:\Program Files (x86)\Git\cmd\git.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    safe_path = os.pathsep.join(
        p for p in os.environ.get("PATH", "").split(os.pathsep)
        if p.strip() and p.strip() != "."
    )
    found = shutil.which("git", path=safe_path)
    if found:
        try:
            if Path(found).resolve().parent != Path.cwd().resolve():
                return found
        except OSError:
            pass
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
        data = json.loads(resp.read(256 * 1024).decode("utf-8", errors="replace"))
    sha = str(data.get("sha") or "").strip()
    raw_msg = str((data.get("commit") or {}).get("message") or "").strip() if isinstance(data.get("commit"), dict) else ""
    commit_msg = raw_msg.splitlines()[0] if raw_msg else ""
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
MAX_ZIP_DOWNLOAD_BYTES = 25 * 1024 * 1024  # 25 MB download cap
_PROTECTED_FILES_LOWER = {f.lower() for f in PROTECTED_FILES}


def _extract_zip_safely(zip_bytes: bytes, app_dir: Path = APP_DIR) -> int:
    """Extract updated program files from a GitHub archive ZIP while preserving all user .json files."""
    updated = 0
    actual_total_bytes = 0
    base = app_dir.resolve()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            # Skip symlink entries (POSIX S_IFLNK = 0o120000)
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                continue
            parts = Path(info.filename).parts
            if len(parts) < 2:
                continue
            # Reject any explicit traversal segments or drive prefixes
            if any(p in ("..", "") or ":" in p for p in parts):
                continue
            # Strip GitHub's leading 'vector-main/' wrapper directory
            rel = Path(*parts[1:])
            dest = (base / rel).resolve()
            if not dest.is_relative_to(base) or dest == base:
                continue
            norm_rel = dest.relative_to(base)
            norm_parts_lower = [p.lower() for p in norm_rel.parts]
            # Block .git/ and protected files case-insensitively after full path normalization
            if ".git" in norm_parts_lower or norm_rel.name.lower() in _PROTECTED_FILES_LOWER:
                continue
            # Never overwrite an existing user .json file or existing plugin file
            if dest.suffix.lower() == ".json" and dest.exists():
                continue
            if norm_parts_lower[0] == "plugins" and dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Count ACTUAL decompressed bytes (cannot be bypassed by spoofed info.file_size header!)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    actual_total_bytes += len(chunk)
                    if actual_total_bytes > MAX_UNCOMPRESSED_BYTES:
                        dst.close()
                        try:
                            dest.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise RuntimeError("Update archive exceeds 50 MB safety limit; aborted.")
                    dst.write(chunk)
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

    # Path 2: Download pinned commit ZIP (prevents TOCTOU branch mismatch) and cap download size
    _emit("Downloading latest Vector package from GitHub...")
    try:
        import re

        download_url = (
            f"https://github.com/{REPO_OWNER}/{REPO_NAME}/archive/{remote_sha}.zip"
            if re.fullmatch(r"[0-9a-fA-F]{40}", remote_sha)
            else ZIP_URL
        )
        req = urllib.request.Request(
            download_url,
            headers={"User-Agent": "Vector-Desktop-Updater"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            zip_bytes = resp.read(MAX_ZIP_DOWNLOAD_BYTES + 1)
            if len(zip_bytes) > MAX_ZIP_DOWNLOAD_BYTES:
                raise RuntimeError("Update ZIP exceeds 25 MB download safety limit.")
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
