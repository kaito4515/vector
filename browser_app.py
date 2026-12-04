"""Built-in Chromium browser launcher for Vector (zero extra downloads / zero pip dependencies).

Discovers an installed Chromium engine on Windows (Chrome, Edge, Brave, or Chromium) and
launches a dedicated, cleanly isolated Vector Browser window with a dark Vector Start Page.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from typing import Optional, Tuple
import urllib.parse

APP_DIR = Path(__file__).resolve().parent
PROFILE_DIR = APP_DIR / ".vector_browser_profile"
START_PAGE_PATH = PROFILE_DIR / "vector_start.html"

_START_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Vector Browser</title>
<style>
  :root {
    --bg: #0D1117;
    --card: #161B22;
    --border: #21262D;
    --text: #F0F6FC;
    --muted: #8B949E;
    --accent: #38BDF8;
    --accent2: #BAE6FD;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    background: radial-gradient(circle at 50% 20%, #111b2b 0%, var(--bg) 65%);
    color: var(--text);
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 32px 20px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-bottom: 24px;
  }
  .logo {
    width: 44px;
    height: 44px;
    border-radius: 12px;
    background: #0B0F17;
    border: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 8px 24px rgba(0,0,0,0.45);
  }
  h1 {
    margin: 0;
    font-size: 28px;
    font-weight: 700;
    letter-spacing: -0.02em;
  }
  .badge {
    font-size: 11px;
    color: var(--accent);
    background: rgba(56, 189, 248, 0.12);
    border: 1px solid rgba(56, 189, 248, 0.25);
    padding: 3px 9px;
    border-radius: 999px;
    margin-left: 6px;
    vertical-align: middle;
  }
  form {
    width: 100%;
    max-width: 600px;
    display: flex;
    gap: 10px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 8px 10px 8px 16px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.35);
  }
  form:focus-within {
    border-color: var(--accent);
  }
  input {
    flex: 1;
    background: transparent;
    border: none;
    outline: none;
    color: var(--text);
    font-size: 15px;
  }
  button {
    background: var(--accent);
    color: #082F49;
    border: none;
    border-radius: 10px;
    padding: 9px 18px;
    font-weight: 700;
    font-size: 13px;
    cursor: pointer;
  }
  button:hover { opacity: 0.92; }
  .links {
    margin-top: 26px;
    display: grid;
    grid-template-columns: repeat(4, minmax(110px, 1fr));
    gap: 12px;
    width: 100%;
    max-width: 600px;
  }
  .tile {
    text-decoration: none;
    color: var(--text);
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 12px;
    text-align: center;
    font-size: 13px;
    font-weight: 600;
    transition: border-color 0.15s, transform 0.15s;
  }
  .tile:hover {
    border-color: var(--accent);
    transform: translateY(-2px);
  }
  .sub {
    margin-top: 24px;
    color: var(--muted);
    font-size: 12px;
  }
</style>
</head>
<body>
  <div class="brand">
    <div class="logo">
      <svg width="24" height="24" viewBox="0 0 22 24" fill="none">
        <path d="M2 2 C2.2 6 3 16 4 21 C6.5 21.5 9.5 17.8 12.2 16.4 C15.8 15.8 19.6 15.2 20.6 13.6 C19.5 11.2 12 6 4.4 2.2 Z" fill="#38BDF8"/>
        <path d="M4.2 4.6 C4.6 10 5.4 15.5 6.8 14.5 C8.2 11.5 12.2 10.8 8.8 7.2 Z" fill="#BAE6FD"/>
      </svg>
    </div>
    <h1>Vector Browser <span class="badge">Chromium</span></h1>
  </div>
  <form id="searchForm">
    <input id="q" type="text" placeholder="Search Google or enter a website URL..." autofocus />
    <button type="submit">Go</button>
  </form>
  <div class="links">
    <a class="tile" href="https://www.google.com">Google</a>
    <a class="tile" href="https://www.youtube.com">YouTube</a>
    <a class="tile" href="https://github.com/kaito4515/vector">Vector GitHub</a>
    <a class="tile" href="https://speed.cloudflare.com">Speed Test</a>
    <a class="tile" href="https://discord.com/app">Discord</a>
    <a class="tile" href="https://web.whatsapp.com">WhatsApp</a>
    <a class="tile" href="https://docs.google.com">Google Docs</a>
    <a class="tile" href="https://www.wikipedia.org">Wikipedia</a>
  </div>
  <div class="sub">Vector isolated Chromium profile • Tip: Use <code>/browse &lt;url&gt;</code> or <code>/speedtest</code> in Vector chat</div>
<script>
  document.getElementById('searchForm').addEventListener('submit', function(e) {
    e.preventDefault();
    var v = document.getElementById('q').value.trim();
    if (!v) return;
    if (/^https?:\\/\\//i.test(v)) {
      window.location.href = v;
    } else if (/^[a-z0-9-]+(\\.[a-z0-9-]+)+(\\S*)$/i.test(v) && v.indexOf(' ') === -1) {
      window.location.href = 'https://' + v;
    } else {
      window.location.href = 'https://www.google.com/search?q=' + encodeURIComponent(v);
    }
  });
</script>
</body>
</html>
"""


def find_chromium_binary() -> Tuple[Optional[str], str]:
    """Locate an installed Chromium-based browser executable on Windows.

    Returns (executable_path, engine_name).
    """
    candidates = [
        ("Chromium", shutil.which("chromium") or shutil.which("chromium.exe") or ""),
        ("Chrome", shutil.which("chrome") or shutil.which("chrome.exe") or ""),
        ("Edge", shutil.which("msedge") or shutil.which("msedge.exe") or ""),
        ("Brave", shutil.which("brave") or shutil.which("brave.exe") or ""),
    ]

    prog = os.environ.get("ProgramFiles", r"C:\Program Files")
    prog86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")

    disk_paths = [
        ("Chrome", os.path.join(prog, "Google", "Chrome", "Application", "chrome.exe")),
        ("Chrome", os.path.join(prog86, "Google", "Chrome", "Application", "chrome.exe")),
        ("Chrome", os.path.join(local, "Google", "Chrome", "Application", "chrome.exe")),
        ("Edge", os.path.join(prog86, "Microsoft", "Edge", "Application", "msedge.exe")),
        ("Edge", os.path.join(prog, "Microsoft", "Edge", "Application", "msedge.exe")),
        ("Brave", os.path.join(prog, "BraveSoftware", "Brave-Browser", "Application", "brave.exe")),
        ("Brave", os.path.join(local, "BraveSoftware", "Brave-Browser", "Application", "brave.exe")),
        ("Chromium", os.path.join(local, "Chromium", "Application", "chrome.exe")),
    ]

    for name, path in candidates + disk_paths:
        if path and Path(path).is_file():
            return str(Path(path)), name
    return None, ""


def _ensure_start_page() -> Path:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    START_PAGE_PATH.write_text(_START_PAGE_HTML, encoding="utf-8")
    return START_PAGE_PATH


def normalize_browser_target(raw: str) -> str:
    """Turn a user-provided URL or search phrase into a valid URL for Vector Browser."""
    target = (raw or "").strip()
    if not target:
        return _ensure_start_page().as_uri()
    low = target.lower()
    if low.startswith(("http://", "https://", "file://")):
        return target
    if " " not in target and "." in target and not target.startswith("."):
        return "https://" + target
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(target)


def open_vector_browser(target: str = "", app_mode: bool = False) -> Tuple[bool, str]:
    """Launch Vector's built-in Chromium browser window (isolated profile + dark Start Page)."""
    exe, engine = find_chromium_binary()
    if not exe:
        return False, "No Chromium browser (Edge, Chrome, Brave, or Chromium) was found on this PC."

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    url = normalize_browser_target(target)

    args = [
        exe,
        f"--user-data-dir={PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1140,740",
    ]
    if app_mode:
        args.append(f"--app={url}")
    else:
        args.extend(["--new-window", url])

    try:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(args, close_fds=True, creationflags=flags)
        display = target.strip() or "Vector Start Page"
        return True, f"Opened Vector Browser ({engine} Chromium) → {display}"
    except Exception as exc:
        return False, f"Failed to launch Vector Browser: {exc}"
