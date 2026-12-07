"""Built-in Chromium browser launcher for Vector (zero extra downloads / zero pip dependencies).

Discovers an installed Chromium engine on Windows (Chrome, Edge, Brave, or Chromium) and
launches a dedicated, cleanly isolated Vector Browser window with a dark Vector Start Page.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import glob
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tkinter as tk
from typing import Callable, Optional, Tuple
import urllib.parse

APP_DIR = Path(__file__).resolve().parent
PROFILE_DIR = APP_DIR / ".vector_browser_profile"
EXTERNAL_PROFILE_DIR = APP_DIR / ".vector_browser_external"
START_PAGE_PATH = PROFILE_DIR / "vector_start.html"

def _hex_to_rgb_tuple(hx: str, default: Tuple[int, int, int] = (56, 189, 248)) -> Tuple[int, int, int]:
    s = (hx or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except Exception:
            pass
    return default


def _sanitize_hex_color(val: str, default: str) -> str:
    """Ensure color strings are strictly '#RRGGBB' (prevents CSS/SVG/JS injection)."""
    s = (val or "").strip()
    if len(s) == 7 and s[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in s[1:]):
        return s.upper()
    return default


def _build_start_page_html(
    bg_panel: str = "#0D1117",
    bg_card: str = "#161B22",
    border: str = "#21262D",
    text_main: str = "#F0F6FC",
    text_muted: str = "#8B949E",
    accent: str = "#38BDF8",
    accent_light: str = "#BAE6FD",
    btn_fg: str = "#082F49",
    ambient_glow: bool = True,
) -> str:
    bg_panel = _sanitize_hex_color(bg_panel, "#0D1117")
    bg_card = _sanitize_hex_color(bg_card, "#161B22")
    border = _sanitize_hex_color(border, "#21262D")
    text_main = _sanitize_hex_color(text_main, "#F0F6FC")
    text_muted = _sanitize_hex_color(text_muted, "#8B949E")
    accent = _sanitize_hex_color(accent, "#38BDF8")
    accent_light = _sanitize_hex_color(accent_light, "#BAE6FD")
    btn_fg = _sanitize_hex_color(btn_fg, "#082F49")
    ar, ag, ab = _hex_to_rgb_tuple(accent)
    br, bg_g, bb = _hex_to_rgb_tuple(bg_panel, (13, 17, 23))
    is_light = (0.299 * br + 0.587 * bg_g + 0.114 * bb) > 140
    glow_alpha = (0.14 if is_light else 0.16) if ambient_glow else 0.0
    logo_bg = bg_card if is_light else "#0B0F17"
    shadow_a = 0.12 if is_light else 0.40
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Vector Browser</title>
<style>
  :root {{
    --bg: {bg_panel};
    --card: {bg_card};
    --border: {border};
    --text: {text_main};
    --muted: {text_muted};
    --accent: {accent};
    --accent2: {accent_light};
    --btn-fg: {btn_fg};
    --badge-bg: rgba({ar}, {ag}, {ab}, 0.14);
    --badge-border: rgba({ar}, {ag}, {ab}, 0.30);
    --glow: rgba({ar}, {ag}, {ab}, {glow_alpha});
    --logo-bg: {logo_bg};
    --shadow: rgba(0, 0, 0, {shadow_a});
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    overflow: hidden;
    overscroll-behavior: none;
    background: var(--bg);
  }}
  body {{
    height: 100vh;
    background: radial-gradient(circle at 50% 15%, var(--glow) 0%, var(--bg) 65%);
    color: var(--text);
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 18px 14px;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 16px;
  }}
  .logo {{
    width: 34px;
    height: 34px;
    border-radius: 10px;
    background: var(--logo-bg);
    border: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 6px 18px var(--shadow);
    flex-shrink: 0;
  }}
  h1 {{
    margin: 0;
    font-size: 20px;
    font-weight: 700;
    letter-spacing: -0.02em;
  }}
  .badge {{
    font-size: 10px;
    color: var(--accent);
    background: var(--badge-bg);
    border: 1px solid var(--badge-border);
    padding: 2px 7px;
    border-radius: 999px;
    margin-left: 5px;
    vertical-align: middle;
  }}
  form {{
    width: 100%;
    max-width: 520px;
    display: flex;
    gap: 6px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 6px 8px 6px 12px;
    box-shadow: 0 8px 24px var(--shadow);
  }}
  form:focus-within {{
    border-color: var(--accent);
  }}
  input {{
    flex: 1;
    min-width: 0;
    background: transparent;
    border: none;
    outline: none;
    color: var(--text);
    font-size: 13px;
  }}
  button {{
    background: var(--accent);
    color: var(--btn-fg);
    border: none;
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 700;
    font-size: 12px;
    cursor: pointer;
    flex-shrink: 0;
  }}
  button:hover {{ opacity: 0.92; }}
  .links {{
    margin-top: 16px;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
    width: 100%;
    max-width: 520px;
  }}
  @media (min-width: 560px) {{
    .links {{ grid-template-columns: repeat(4, minmax(0, 1fr)); }}
  }}
  .tile {{
    text-decoration: none;
    color: var(--text);
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 11px 8px;
    text-align: center;
    font-size: 12px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    transition: border-color 0.15s, transform 0.15s;
  }}
  .tile:hover {{
    border-color: var(--accent);
    transform: translateY(-2px);
  }}
  .sub {{
    margin-top: 16px;
    color: var(--muted);
    font-size: 11px;
    text-align: center;
    line-height: 1.4;
  }}
</style>
</head>
<body>
  <div class="brand">
    <div class="logo">
      <svg width="24" height="24" viewBox="0 0 22 24" fill="none">
        <path id="logoBody" d="M2 2 C2.2 6 3 16 4 21 C6.5 21.5 9.5 17.8 12.2 16.4 C15.8 15.8 19.6 15.2 20.6 13.6 C19.5 11.2 12 6 4.4 2.2 Z" fill="{accent}"/>
        <path id="logoSheen" d="M4.2 4.6 C4.6 10 5.4 15.5 6.8 14.5 C8.2 11.5 12.2 10.8 8.8 7.2 Z" fill="{accent_light}"/>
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
  document.getElementById('searchForm').addEventListener('submit', function(e) {{
    e.preventDefault();
    var v = document.getElementById('q').value.trim();
    if (!v) return;
    if (/^https?:\\/\\//i.test(v)) {{
      window.location.href = v;
    }} else if (/^[a-z0-9-]+(\\.[a-z0-9-]+)+(\\S*)$/i.test(v) && v.indexOf(' ') === -1) {{
      window.location.href = 'https://' + v;
    }} else {{
      window.location.href = 'https://www.google.com/search?q=' + encodeURIComponent(v);
    }}
  }});
</script>
</body>
</html>
"""


_CURRENT_THEME: dict[str, str] = {
    "bg_panel": "#0D1117",
    "bg_card": "#161B22",
    "border": "#21262D",
    "text_main": "#F0F6FC",
    "text_muted": "#8B949E",
    "accent": "#38BDF8",
    "accent_light": "#BAE6FD",
    "btn_fg": "#082F49",
}


def find_chromium_binary() -> Tuple[Optional[str], str]:
    """Locate an installed Chromium-based browser executable on Windows (trusted system installs first).

    Returns (executable_path, engine_name).
    """
    prog = os.environ.get("ProgramFiles", r"C:\Program Files")
    prog86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")

    disk_paths = [
        ("Chrome", os.path.join(prog, "Google", "Chrome", "Application", "chrome.exe")),
        ("Chrome", os.path.join(prog86, "Google", "Chrome", "Application", "chrome.exe")),
        ("Edge", os.path.join(prog86, "Microsoft", "Edge", "Application", "msedge.exe")),
        ("Edge", os.path.join(prog, "Microsoft", "Edge", "Application", "msedge.exe")),
        ("Brave", os.path.join(prog, "BraveSoftware", "Brave-Browser", "Application", "brave.exe")),
        ("Chrome", os.path.join(local, "Google", "Chrome", "Application", "chrome.exe")),
        ("Brave", os.path.join(local, "BraveSoftware", "Brave-Browser", "Application", "brave.exe")),
        ("Chromium", os.path.join(local, "Chromium", "Application", "chrome.exe")),
    ]
    for name, path in disk_paths:
        if path and Path(path).is_file():
            return str(Path(path)), name

    # Fallback to PATH excluding CWD ('.') to prevent binary planting
    cwd_res = Path.cwd().resolve()
    safe_path = os.pathsep.join(
        p for p in os.environ.get("PATH", "").split(os.pathsep)
        if p.strip() and p.strip() != "."
    )
    candidates = [
        ("Chromium", shutil.which("chromium", path=safe_path) or shutil.which("chromium.exe", path=safe_path) or ""),
        ("Chrome", shutil.which("chrome", path=safe_path) or shutil.which("chrome.exe", path=safe_path) or ""),
        ("Edge", shutil.which("msedge", path=safe_path) or shutil.which("msedge.exe", path=safe_path) or ""),
        ("Brave", shutil.which("brave", path=safe_path) or shutil.which("brave.exe", path=safe_path) or ""),
    ]
    for name, path in candidates:
        if path:
            try:
                fp = Path(path)
                if fp.is_file() and fp.resolve().parent != cwd_res:
                    return str(fp), name
            except OSError:
                continue
    return None, ""


def _ensure_start_page() -> Path:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    html = _build_start_page_html(**_CURRENT_THEME)
    START_PAGE_PATH.write_text(html, encoding="utf-8")
    return START_PAGE_PATH


def normalize_browser_target(raw: str) -> str:
    """Turn a user-provided URL or search phrase into a safe URL for Vector Browser."""
    target = "".join(ch for ch in (raw or "") if ord(ch) >= 32).strip()
    if not target:
        return _ensure_start_page().as_uri()
    low = target.lower()
    # Explicitly block script/data/arbitrary local file schemes and any non-http/https scheme
    if low.startswith(("javascript:", "vbscript:", "data:", "file:")):
        return _ensure_start_page().as_uri()
    if low.startswith(("http://", "https://")):
        return target
    if "://" in target:
        return _ensure_start_page().as_uri()
    if " " not in target and "." in target and not target.startswith("."):
        return "https://" + target
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(target)


def open_vector_browser(target: str = "", app_mode: bool = False) -> Tuple[bool, str]:
    """Launch a standalone Vector Browser Chromium window with its own profile (never locks WebView2)."""
    exe, engine = find_chromium_binary()
    if not exe:
        return False, "No Chromium browser (Edge, Chrome, Brave, or Chromium) was found on this PC."

    EXTERNAL_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    url = normalize_browser_target(target)

    args = [
        exe,
        f"--user-data-dir={EXTERNAL_PROFILE_DIR}",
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


# ---------------------------------------------------------------------------
# Native Embedded Chromium (Microsoft Edge WebView2) inside a Tkinter Frame
# ---------------------------------------------------------------------------

_QI_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
_AR_FN = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
_INV_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p)


class _COMHandlerVtbl(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", _QI_FN),
        ("AddRef", _AR_FN),
        ("Release", _AR_FN),
        ("Invoke", _INV_FN),
    ]


class _COMHandler(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(_COMHandlerVtbl))]


def _make_com_handler(callback: Callable[[int, int], None]) -> Tuple[_COMHandler, _COMHandlerVtbl, list]:
    def _qi(this, _riid, ppv):
        ppv[0] = this
        return 0

    def _addref(_this):
        return 1

    def _release(_this):
        return 1

    def _invoke(_this, hr, obj_ptr):
        try:
            callback(int(hr), int(obj_ptr or 0))
        except Exception:
            pass
        return 0

    f_qi = _QI_FN(_qi)
    f_ar = _AR_FN(_addref)
    f_rl = _AR_FN(_release)
    f_in = _INV_FN(_invoke)
    vtbl = _COMHandlerVtbl(f_qi, f_ar, f_rl, f_in)
    handler = _COMHandler(ctypes.pointer(vtbl))
    return handler, vtbl, [f_qi, f_ar, f_rl, f_in]


def _parse_version_tuple(dll_path: str) -> Tuple[int, ...]:
    """Extract numeric version tuple from WebView2 path (e.g. '131.0.2903.86' -> (131, 0, 2903, 86))."""
    for part in Path(dll_path).parts:
        if part and all(ch.isdigit() or ch == "." for ch in part) and "." in part:
            try:
                return tuple(int(x) for x in part.split(".") if x)
            except ValueError:
                pass
    return (0,)


def find_webview2_dll() -> Optional[str]:
    """Locate Microsoft Edge WebView2's built-in Chromium runtime DLL on Windows (system installs first)."""
    arch = "x64" if struct.calcsize("P") == 8 else "x86"
    # Search admin-protected system directories FIRST (prevents LOCALAPPDATA DLL planting!)
    system_roots = [
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
    ]
    user_roots = [os.environ.get("LOCALAPPDATA", "")]

    for group in (system_roots, user_roots):
        matches: list[str] = []
        for base in group:
            if not base:
                continue
            pattern = os.path.join(
                base, "Microsoft", "EdgeWebView", "Application", "*", "EBWebView", arch, "EmbeddedBrowserWebView.dll"
            )
            matches.extend(glob.glob(pattern))
        if matches:
            matches.sort(key=_parse_version_tuple)
            return matches[-1]
    return None


class EmbeddedChromiumView(tk.Frame):
    """Real Chromium browser embedded directly inside Vector's popup tab via Windows WebView2."""

    def __init__(
        self,
        parent: tk.Misc,
        bg_panel: str = "#0D1117",
        bg_card: str = "#161B22",
        border: str = "#21262D",
        text_main: str = "#F0F6FC",
        text_muted: str = "#7D8590",
        accent: str = "#38BDF8",
    ) -> None:
        super().__init__(parent, bg=bg_panel)
        self._bg_panel = bg_panel
        self._bg_card = bg_card
        self._border = border
        self._text_main = text_main
        self._text_muted = text_muted
        self._accent = accent

        self._dll = None
        self._env_ptr: int = 0
        self._ctrl_ptr: int = 0
        self._wv_ptr: int = 0
        self._started: bool = False
        self._ready: bool = False
        self._visible: bool = False
        self._pending_url: Optional[str] = None
        self._current_url: str = ""
        self._keepalive: list = []
        self._url_poll_job: Optional[str] = None
        self._pending_env: Optional[Tuple[int, int]] = None
        self._pending_ctrl: Optional[Tuple[int, int]] = None
        self._pump_job: Optional[str] = None
        self._zoom: float = 0.72  # Compact default zoom so websites fit cleanly without horizontal scrolling

        # 1. Compact Chromium Navigation Toolbar
        self._toolbar = tk.Frame(self, bg=bg_panel, padx=6, pady=5)
        self._toolbar.pack(side="top", fill="x")

        self._nav_btns: list[tk.Label] = []

        def _make_nav_btn(symbol: str, cmd: Callable[[], None], side: str = "left", padx=(0, 2)) -> tk.Label:
            b = tk.Label(
                self._toolbar,
                text=symbol,
                fg=text_main,
                bg=bg_card,
                font=("Segoe UI", 8, "bold"),
                width=2,
                pady=3,
                cursor="hand2",
            )
            b.pack(side=side, padx=padx)
            b.bind("<Button-1>", lambda _e: cmd())
            b.bind("<Enter>", lambda _e, btn=b: btn.configure(fg=self._accent))
            b.bind("<Leave>", lambda _e, btn=b: btn.configure(fg=self._text_main))
            self._nav_btns.append(b)
            return b

        _make_nav_btn("←", self.go_back)
        _make_nav_btn("→", self.go_forward)
        _make_nav_btn("↻", self.reload)
        _make_nav_btn("⌂", self.go_home, padx=(0, 4))

        self._popout_btn = _make_nav_btn("↗", self.pop_out, side="right", padx=(2, 0))
        self._zoom_in_btn = _make_nav_btn("+", self.zoom_in, side="right", padx=(2, 0))
        self._zoom_out_btn = _make_nav_btn("−", self.zoom_out, side="right", padx=(3, 0))

        self._url_var = tk.StringVar(value="")
        self._url_entry = tk.Entry(
            self._toolbar,
            textvariable=self._url_var,
            bg=bg_card,
            fg=text_main,
            insertbackground=accent,
            insertofftime=0,
            relief="flat",
            font=("Segoe UI", 8),
            highlightthickness=1,
            highlightbackground=border,
            highlightcolor=accent,
        )
        self._url_entry.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 2))
        self._url_entry.bind("<Return>", self._on_url_submit)

        # 2. Divider
        self._divider = tk.Frame(self, bg=border, height=1)
        self._divider.pack(side="top", fill="x")

        # 3. Native Chromium Host Container (its HWND hosts ICoreWebView2Controller)
        self._host = tk.Frame(self, bg=bg_panel)
        self._host.pack(side="top", fill="both", expand=True)
        self._host.bind("<Configure>", self._on_host_configure)

        self._status_lbl = tk.Label(
            self._host,
            text="Starting built-in Chromium...",
            fg=text_muted,
            bg=bg_panel,
            font=("Segoe UI", 9),
            justify="center",
            wraplength=280,
        )
        self._status_lbl.place(relx=0.5, rely=0.45, anchor="center")

    def apply_theme(
        self,
        bg_panel: str,
        bg_card: str,
        border: str,
        text_main: str,
        text_muted: str,
        accent: str,
        accent_light: str = "#BAE6FD",
        btn_fg: str = "#082F49",
        ambient_glow: bool = True,
    ) -> None:
        self._bg_panel = bg_panel
        self._bg_card = bg_card
        self._border = border
        self._text_main = text_main
        self._text_muted = text_muted
        self._accent = accent
        self._accent_light = accent_light
        self._btn_fg = btn_fg
        self._ambient_glow = bool(ambient_glow)

        _CURRENT_THEME.update(
            {
                "bg_panel": bg_panel,
                "bg_card": bg_card,
                "border": border,
                "text_main": text_main,
                "text_muted": text_muted,
                "accent": accent,
                "accent_light": accent_light,
                "btn_fg": btn_fg,
                "ambient_glow": self._ambient_glow,
            }
        )
        try:
            _ensure_start_page()
        except Exception:
            pass

        try:
            self.configure(bg=bg_panel)
            self._toolbar.configure(bg=bg_panel)
            self._divider.configure(bg=border)
            self._host.configure(bg=bg_panel)
            self._status_lbl.configure(bg=bg_panel, fg=text_muted)
            self._url_entry.configure(
                bg=bg_card,
                fg=text_main,
                insertbackground=accent,
                highlightbackground=border,
                highlightcolor=accent,
            )
            for b in self._nav_btns:
                b.configure(bg=bg_card, fg=text_main)
        except Exception:
            pass

        # Live-sync CSS variables & SVG logo colors strictly on Vector's Start Page (never arbitrary file:/// pages)
        if (
            self._ready
            and self._wv_ptr
            and self._current_url.lower() == START_PAGE_PATH.as_uri().lower()
        ):
            self._inject_start_page_theme_live()

    def _inject_start_page_theme_live(self) -> None:
        try:
            import json

            bg_panel = _sanitize_hex_color(self._bg_panel, "#0D1117")
            bg_card = _sanitize_hex_color(self._bg_card, "#161B22")
            border = _sanitize_hex_color(self._border, "#21262D")
            text_main = _sanitize_hex_color(self._text_main, "#F0F6FC")
            text_muted = _sanitize_hex_color(self._text_muted, "#8B949E")
            accent = _sanitize_hex_color(self._accent, "#38BDF8")
            accent_light = _sanitize_hex_color(getattr(self, "_accent_light", accent), "#BAE6FD")
            btn_fg = _sanitize_hex_color(getattr(self, "_btn_fg", "#082F49"), "#082F49")

            ar, ag, ab = _hex_to_rgb_tuple(accent)
            br, bg_g, bb = _hex_to_rgb_tuple(bg_panel, (13, 17, 23))
            is_light = (0.299 * br + 0.587 * bg_g + 0.114 * bb) > 140
            glow_a = (0.14 if is_light else 0.16) if getattr(self, "_ambient_glow", True) else 0.0
            logo_bg = bg_card if is_light else "#0B0F17"
            shadow_a = 0.12 if is_light else 0.40
            js = (
                "(function(){var r=document.documentElement.style;"
                f"r.setProperty('--bg',{json.dumps(bg_panel)});"
                f"r.setProperty('--card',{json.dumps(bg_card)});"
                f"r.setProperty('--border',{json.dumps(border)});"
                f"r.setProperty('--text',{json.dumps(text_main)});"
                f"r.setProperty('--muted',{json.dumps(text_muted)});"
                f"r.setProperty('--accent',{json.dumps(accent)});"
                f"r.setProperty('--accent2',{json.dumps(accent_light)});"
                f"r.setProperty('--btn-fg',{json.dumps(btn_fg)});"
                f"r.setProperty('--badge-bg','rgba({ar},{ag},{ab},0.14)');"
                f"r.setProperty('--badge-border','rgba({ar},{ag},{ab},0.30)');"
                f"r.setProperty('--glow','rgba({ar},{ag},{ab},{glow_a})');"
                f"r.setProperty('--logo-bg',{json.dumps(logo_bg)});"
                f"r.setProperty('--shadow','rgba(0,0,0,{shadow_a})');"
                f"var b=document.getElementById('logoBody');if(b)b.setAttribute('fill',{json.dumps(accent)});"
                f"var s=document.getElementById('logoSheen');if(s)s.setAttribute('fill',{json.dumps(accent_light)});"
                "})();"
            )
            exec_script = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p)(
                self._wv_vtbl()[29]
            )
            exec_script(self._wv_ptr, js, None)
        except Exception:
            pass

    def ensure_started(self, initial_target: Optional[str] = None) -> None:
        """Lazily initialize the embedded Chromium WebView2 controller on first use."""
        if initial_target is not None:
            self._pending_url = normalize_browser_target(initial_target)
        elif self._pending_url is None and not self._ready:
            self._pending_url = normalize_browser_target("")

        if self._started:
            if self._ready and initial_target is not None:
                self._navigate_now(self._pending_url or normalize_browser_target(""))
            return

        self._started = True
        dll_path = find_webview2_dll()
        if not dll_path:
            self._show_fallback("Microsoft Edge WebView2 Runtime not found.\nClick ↗ above to open external Chromium.")
            return

        try:
            ctypes.windll.ole32.OleInitialize(None)
        except Exception:
            pass

        try:
            self._dll = ctypes.WinDLL(dll_path)
            create_env = self._dll.CreateWebViewEnvironmentWithOptionsInternal
            create_env.argtypes = [ctypes.c_bool, ctypes.c_int, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
            create_env.restype = ctypes.c_long
        except Exception as exc:
            self._show_fallback(f"Could not load Chromium WebView2: {exc}\nClick ↗ to open external Chromium.")
            return

        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        self._host.update_idletasks()

        h_ctrl, v_ctrl, refs_ctrl = _make_com_handler(self._on_controller_created)
        h_env, v_env, refs_env = _make_com_handler(self._on_env_created)
        self._h_ctrl = h_ctrl
        self._keepalive.extend([h_ctrl, v_ctrl, h_env, v_env] + refs_ctrl + refs_env)

        hr = create_env(True, 0, str(PROFILE_DIR), None, ctypes.byref(h_env))
        if hr < 0:
            self._show_fallback(f"Chromium startup failed (0x{hr & 0xFFFFFFFF:08X}).\nClick ↗ to open external Chromium.")
            return
        self._start_com_pump()

    def _start_com_pump(self) -> None:
        if self._pump_job is not None:
            return

        def _pump() -> None:
            self._pump_job = None
            if self._pending_env is not None:
                hr, env_ptr = self._pending_env
                self._pending_env = None
                self._handle_env_ready(hr, env_ptr)
            if self._pending_ctrl is not None:
                hr, ctrl_ptr = self._pending_ctrl
                self._pending_ctrl = None
                self._handle_controller_ready(hr, ctrl_ptr)
            if self._started and not self._ready:
                try:
                    self._pump_job = self.after(30, _pump)
                except Exception:
                    pass

        try:
            self._pump_job = self.after(30, _pump)
        except Exception:
            pass

    def _show_fallback(self, msg: str) -> None:
        self._started = False  # Stop 30ms COM pump loop on unrecoverable init failure
        try:
            self._status_lbl.configure(text=msg)
            self._status_lbl.place(relx=0.5, rely=0.45, anchor="center")
        except Exception:
            pass

    def _on_env_created(self, hr: int, env_ptr: int) -> None:
        # Pure Python only (no Tcl/Tk calls inside COM DispatchMessage callback!)
        if hr >= 0 and env_ptr:
            try:
                vt_arr = ctypes.cast(
                    ctypes.cast(env_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                    ctypes.POINTER(ctypes.c_void_p),
                )
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt_arr[1])(env_ptr)
            except Exception:
                pass
        self._pending_env = (hr, env_ptr)

    def _handle_env_ready(self, hr: int, env_ptr: int) -> None:
        if hr < 0 or not env_ptr:
            self._show_fallback(f"Chromium environment error (0x{hr & 0xFFFFFFFF:08X}).")
            return
        self._env_ptr = env_ptr
        try:
            vt_arr = ctypes.cast(
                ctypes.cast(env_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                ctypes.POINTER(ctypes.c_void_p),
            )
            hwnd = int(self._host.winfo_id())
            create_ctrl = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND, ctypes.c_void_p)(vt_arr[3])
            hr2 = create_ctrl(env_ptr, hwnd, ctypes.byref(self._h_ctrl))
            if hr2 < 0:
                self._show_fallback(f"Chromium controller error (0x{hr2 & 0xFFFFFFFF:08X}).")
        except Exception as exc:
            self._show_fallback(f"Chromium init error: {exc}")

    def _on_controller_created(self, hr: int, ctrl_ptr: int) -> None:
        # Pure Python only (no Tcl/Tk calls inside COM DispatchMessage callback!)
        if hr >= 0 and ctrl_ptr:
            try:
                vt_arr = ctypes.cast(
                    ctypes.cast(ctrl_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                    ctypes.POINTER(ctypes.c_void_p),
                )
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt_arr[1])(ctrl_ptr)
            except Exception:
                pass
        self._pending_ctrl = (hr, ctrl_ptr)

    def _handle_controller_ready(self, hr: int, ctrl_ptr: int) -> None:
        if hr < 0 or not ctrl_ptr:
            self._show_fallback(f"Chromium attach error (0x{hr & 0xFFFFFFFF:08X}).")
            return
        self._ctrl_ptr = ctrl_ptr
        try:
            vt_arr = ctypes.cast(
                ctypes.cast(ctrl_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                ctypes.POINTER(ctypes.c_void_p),
            )
            wv = ctypes.c_void_p()
            hr2 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(vt_arr[25])(
                ctrl_ptr, ctypes.byref(wv)
            )
            if hr2 < 0 or not wv.value:
                self._show_fallback("Failed to obtain Chromium view.")
                return
            self._wv_ptr = int(wv.value)
            self._ready = True
            try:
                self._status_lbl.place_forget()
            except Exception:
                pass
            self.sync_bounds()
            self.set_zoom(self._zoom)
            self.set_visible(self._visible)
            target = self._pending_url or normalize_browser_target("")
            self._navigate_now(target)
            self._schedule_url_poll()
        except Exception as exc:
            self._show_fallback(f"Chromium error: {exc}")

    def _ctrl_vtbl(self):
        return ctypes.cast(
            ctypes.cast(self._ctrl_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
            ctypes.POINTER(ctypes.c_void_p),
        )

    def _wv_vtbl(self):
        return ctypes.cast(
            ctypes.cast(self._wv_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
            ctypes.POINTER(ctypes.c_void_p),
        )

    def _on_host_configure(self, _event: tk.Event) -> None:
        if self._visible:
            self.sync_bounds()

    def sync_bounds(self) -> None:
        if not self._ready or not self._ctrl_ptr:
            return
        try:
            w = max(1, int(self._host.winfo_width()))
            h = max(1, int(self._host.winfo_height()))
            vt = self._ctrl_vtbl()
            put_bounds = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.RECT)(vt[6])
            put_bounds(self._ctrl_ptr, wintypes.RECT(0, 0, w, h))
        except Exception:
            pass

    def set_zoom(self, factor: float) -> None:
        self._zoom = max(0.50, min(1.50, round(float(factor), 2)))
        if not self._ready or not self._ctrl_ptr:
            return
        try:
            vt = self._ctrl_vtbl()
            put_zoom = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_double)(vt[8])
            put_zoom(self._ctrl_ptr, self._zoom)
        except Exception:
            pass

    def zoom_out(self) -> None:
        self.set_zoom(self._zoom - 0.10)

    def zoom_in(self) -> None:
        self.set_zoom(self._zoom + 0.10)

    def set_visible(self, visible: bool) -> None:
        self._visible = bool(visible)
        if not self._ready or not self._ctrl_ptr:
            return
        try:
            vt = self._ctrl_vtbl()
            put_vis = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.BOOL)(vt[4])
            put_vis(self._ctrl_ptr, bool(visible))
            if visible:
                self.sync_bounds()
        except Exception:
            pass

    def _navigate_now(self, url: str) -> None:
        self._current_url = url
        if not url.startswith("file:///"):
            self._url_var.set(url)
        else:
            self._url_var.set("")
        if not self._ready or not self._wv_ptr:
            self._pending_url = url
            return
        try:
            vt = self._wv_vtbl()
            nav = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vt[5])
            nav(self._wv_ptr, url)
        except Exception:
            pass

    def navigate(self, raw_target: str = "") -> None:
        url = normalize_browser_target(raw_target)
        if not self._started:
            self.ensure_started(initial_target=raw_target)
        else:
            self._navigate_now(url)

    def _on_url_submit(self, _event: tk.Event) -> None:
        self.navigate(self._url_var.get())

    def go_back(self) -> None:
        if self._ready and self._wv_ptr:
            try:
                ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(self._wv_vtbl()[40])(self._wv_ptr)
            except Exception:
                pass

    def go_forward(self) -> None:
        if self._ready and self._wv_ptr:
            try:
                ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(self._wv_vtbl()[41])(self._wv_ptr)
            except Exception:
                pass

    def reload(self) -> None:
        if self._ready and self._wv_ptr:
            try:
                ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(self._wv_vtbl()[31])(self._wv_ptr)
            except Exception:
                pass

    def go_home(self) -> None:
        self.navigate("")

    def pop_out(self) -> None:
        url = self.get_current_url() or self._current_url
        if url.startswith("file:///"):
            url = ""
        open_vector_browser(target=url, app_mode=False)

    def get_current_url(self) -> str:
        if not self._ready or not self._wv_ptr:
            return self._current_url
        try:
            ole32 = ctypes.windll.ole32
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ole32.CoTaskMemFree.restype = None
            src = wintypes.LPWSTR()
            hr = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))(self._wv_vtbl()[4])(
                self._wv_ptr, ctypes.byref(src)
            )
            raw_ptr = ctypes.cast(src, ctypes.c_void_p).value
            try:
                if hr >= 0 and src.value:
                    return str(src.value)
            finally:
                if raw_ptr:
                    ole32.CoTaskMemFree(raw_ptr)
        except Exception:
            pass
        return self._current_url

    def _schedule_url_poll(self) -> None:
        if self._url_poll_job is not None:
            return

        def _poll() -> None:
            self._url_poll_job = None
            if not self._ready or not self._wv_ptr:
                return
            try:
                try:
                    focused = self.focus_get()
                except (KeyError, tk.TclError):
                    focused = None
                if self._visible and focused != self._url_entry:
                    src = self.get_current_url()
                    if src and src != self._current_url:
                        self._current_url = src
                        self._url_var.set("" if src.startswith("file:///") else src)
            except Exception:
                pass
            finally:
                if self._ready and self._wv_ptr:
                    try:
                        self._url_poll_job = self.after(700, _poll)
                    except Exception:
                        pass

        try:
            self._url_poll_job = self.after(700, _poll)
        except Exception:
            pass

    def close(self) -> None:
        self._started = False
        if self._pump_job is not None:
            try:
                self.after_cancel(self._pump_job)
            except Exception:
                pass
            self._pump_job = None
        if self._url_poll_job is not None:
            try:
                self.after_cancel(self._url_poll_job)
            except Exception:
                pass
            self._url_poll_job = None
        for pending_attr in ("_pending_ctrl", "_pending_env"):
            pending = getattr(self, pending_attr, None)
            setattr(self, pending_attr, None)
            if pending and pending[1]:
                try:
                    vt_p = ctypes.cast(
                        ctypes.cast(pending[1], ctypes.POINTER(ctypes.c_void_p))[0],
                        ctypes.POINTER(ctypes.c_void_p),
                    )
                    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt_p[2])(pending[1])
                except Exception:
                    pass
        if self._ctrl_ptr:
            try:
                vt = self._ctrl_vtbl()
                ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vt[24])(self._ctrl_ptr)  # Close()
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(self._ctrl_ptr)  # Release()
            except Exception:
                pass
            self._ctrl_ptr = 0
        if self._wv_ptr:
            try:
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(self._wv_vtbl()[2])(self._wv_ptr)
            except Exception:
                pass
            self._wv_ptr = 0
        if self._env_ptr:
            try:
                vt_e = ctypes.cast(
                    ctypes.cast(self._env_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                    ctypes.POINTER(ctypes.c_void_p),
                )
                ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt_e[2])(self._env_ptr)
            except Exception:
                pass
            self._env_ptr = 0
        self._ready = False
