"""Local configuration storage and basic color presets for the Local Cursor Agent."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


# Popup size presets: (default_width, browser_width, height)
POPUP_SIZE_PRESETS: Dict[str, Dict[str, object]] = {
    "small": {
        "label": "Small",
        "subtitle": "Compact (Default)",
        "width": 392,
        "browser_width": 480,
        "height": 510,
    },
    "medium": {
        "label": "Medium",
        "subtitle": "Balanced",
        "width": 460,
        "browser_width": 580,
        "height": 585,
    },
    "big": {
        "label": "Big",
        "subtitle": "Spacious",
        "width": 540,
        "browser_width": 700,
        "height": 670,
    },
}

TRANSITION_PRESETS: Tuple[Tuple[int, str], ...] = (
    (0, "Instant"),
    (160, "Fast"),
    (280, "Normal"),
    (420, "Smooth"),
    (600, "Slow"),
)


# Harmonious basic color themes for both the floating cursor and widget UI
COLOR_PRESETS: Dict[str, Dict[str, object]] = {
    "blue": {
        "label": "Blue",
        "primary": "#38BDF8",
        "mid": "#0EA5E9",
        "light": "#BAE6FD",
        "bubble": "#0C4A6E",
        "btn_fg": "#082F49",
        "rgb": (56, 189, 248),
    },
    "green": {
        "label": "Green",
        "primary": "#22C55E",
        "mid": "#16A34A",
        "light": "#BBF7D0",
        "bubble": "#14532D",
        "btn_fg": "#052E16",
        "rgb": (34, 197, 94),
    },
    "purple": {
        "label": "Purple",
        "primary": "#A855F7",
        "mid": "#9333EA",
        "light": "#E9D5FF",
        "bubble": "#4C1D95",
        "btn_fg": "#FFFFFF",
        "rgb": (168, 85, 247),
    },
    "red": {
        "label": "Red",
        "primary": "#EF4444",
        "mid": "#DC2626",
        "light": "#FECACA",
        "bubble": "#7F1D1D",
        "btn_fg": "#FFFFFF",
        "rgb": (239, 68, 68),
    },
    "orange": {
        "label": "Orange",
        "primary": "#F97316",
        "mid": "#EA580C",
        "light": "#FED7AA",
        "bubble": "#7C2D12",
        "btn_fg": "#FFFFFF",
        "rgb": (249, 115, 22),
    },
    "yellow": {
        "label": "Yellow",
        "primary": "#EAB308",
        "mid": "#CA8A04",
        "light": "#FEF08A",
        "bubble": "#713F12",
        "btn_fg": "#1C1917",
        "rgb": (234, 179, 8),
    },
    "pink": {
        "label": "Pink",
        "primary": "#EC4899",
        "mid": "#DB2777",
        "light": "#FBCFE8",
        "bubble": "#831843",
        "btn_fg": "#FFFFFF",
        "rgb": (236, 72, 153),
    },
    "white": {
        "label": "White",
        "primary": "#F8FAFC",
        "mid": "#CBD5E1",
        "light": "#FFFFFF",
        "bubble": "#334155",
        "btn_fg": "#0F172A",
        "rgb": (248, 250, 252),
    },
}


def normalize_hex_color(raw: str) -> Optional[str]:
    """Parse '#RRGGBB', 'RRGGBB', '#RGB', or 'RGB' into canonical '#RRGGBB'."""
    s = (raw or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{3}", s):
        s = "".join(ch * 2 for ch in s)
    if re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return f"#{s.upper()}"
    return None


def build_custom_palette(hex_color: str) -> Optional[Dict[str, object]]:
    """Generate a harmonious UI & cursor palette from any valid hex color code."""
    norm = normalize_hex_color(hex_color)
    if not norm:
        return None
    r = int(norm[1:3], 16)
    g = int(norm[3:5], 16)
    b = int(norm[5:7], 16)

    def _hex(rv: int, gv: int, bv: int) -> str:
        return f"#{max(0, min(255, rv)):02X}{max(0, min(255, gv)):02X}{max(0, min(255, bv)):02X}"

    mid = _hex(int(r * 0.82), int(g * 0.82), int(b * 0.82))
    light = _hex(int(r + (255 - r) * 0.62), int(g + (255 - g) * 0.62), int(b + (255 - b) * 0.62))
    bubble = _hex(int(r * 0.34), int(g * 0.34), int(b * 0.34))
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    btn_fg = "#0F172A" if luminance > 0.58 else "#FFFFFF"
    return {
        "label": "Custom",
        "primary": norm,
        "mid": mid,
        "light": light,
        "bubble": bubble,
        "btn_fg": btn_fg,
        "rgb": (r, g, b),
    }


def get_theme_palette(theme_name: str, custom_hex: str = "") -> Dict[str, object]:
    if (theme_name or "").lower() == "custom" and custom_hex:
        custom_pal = build_custom_palette(custom_hex)
        if custom_pal:
            return custom_pal
    return COLOR_PRESETS.get((theme_name or "blue").lower(), COLOR_PRESETS["blue"])


@dataclass
class AgentConfig:
    # Local AI engine mode:
    # - "python": Built-in Python engine only (100% offline, instant, zero LLM calls)
    # - "hybrid": Python engine handles ALL desktop commands; Ollama handles chat, writing & doc Q&A (no clashing)
    # - "llm":    Ollama plans desktop actions AND handles chat, writing & doc Q&A (best for 7B+ models)
    ai_mode: str = "hybrid"
    use_local_llm: bool = True
    llm_provider: str = "ollama"  # "ollama", "lmstudio", "openai", "gemini", "anthropic", "groq", "openrouter", "deepseek", "openai_compat"
    llm_url: str = "http://localhost:11434/api/chat"
    llm_model: str = "llama3.2"
    llm_api_key: str = ""  # Optional for local servers; required for cloud APIs (or set provider env var)
    llm_timeout: float = 180.0

    # Appearance & cursor settings
    ui_mode: str = "dark"  # "dark" or "light"
    theme_color: str = "blue"
    custom_color_hex: str = ""
    rgb_mode: bool = False
    ambient_glow: bool = True
    cursor_color: str = "#38BDF8"
    cursor_accent: str = "#BAE6FD"
    move_real_cursor: bool = False
    hide_on_idle: bool = True
    idle_hide_delay_ms: int = 1200
    cursor_speed_px_per_sec: float = 1400.0

    # Widget & feature settings
    popup_size: str = "small"  # "small" (default), "medium", "big"
    transition_duration_ms: int = 280  # 0 (instant) to 1000 ms for popup & tab transitions
    hover_open_delay_ms: int = 350
    hover_close_delay_ms: int = 360
    safe_mode: bool = True
    global_hotkey: str = "ctrl+shift+a"  # "ctrl+shift+a", "alt+space", "ctrl+alt+a", "off"
    track_clipboard: bool = True
    use_text_labels: bool = False
    notif_volume: int = 70  # 0 (muted) to 100
    notif_sound: str = "chime"  # "chime", "bell", "marimba", "pop", "custom"
    notif_sound_path: str = ""
    record_duration_sec: int = 10  # Default screen recording length in seconds
    record_fps: int = 12  # Default screen recording FPS
    replay_buffer_enabled: bool = True  # Lightweight rolling RAM buffer for /record playback
    replay_max_seconds: int = 60  # Max seconds kept in replay buffer (~20 MB RAM at 12 FPS)
    replay_fps: int = 12  # Smooth & lightweight default FPS for background replay buffer
    start_with_windows: bool = False  # Auto-launch Vector on Windows sign-in (HKCU Run)
    disabled_plugins: List[str] = field(default_factory=list)  # Plugin IDs toggled off in Settings

    def apply_theme_color(self, color_name: str) -> None:
        key = (color_name or "blue").lower()
        if key == "custom" and self.custom_color_hex:
            pal = build_custom_palette(self.custom_color_hex)
            if pal:
                self.theme_color = "custom"
                self.cursor_color = str(pal["primary"])
                self.cursor_accent = str(pal["light"])
                return
        if key not in COLOR_PRESETS:
            key = "blue"
        pal = COLOR_PRESETS[key]
        self.theme_color = key
        self.cursor_color = str(pal["primary"])
        self.cursor_accent = str(pal["light"])

    def apply_custom_color(self, hex_code: str) -> bool:
        norm = normalize_hex_color(hex_code)
        if not norm:
            return False
        self.custom_color_hex = norm
        self.apply_theme_color("custom")
        return True

    def get_palette(self) -> Dict[str, object]:
        return get_theme_palette(self.theme_color, self.custom_color_hex)

    def set_ai_mode(self, mode: str) -> None:
        m = (mode or "python").strip().lower()
        if m not in ("python", "hybrid", "llm"):
            m = "hybrid" if self.use_local_llm else "python"
        self.ai_mode = m
        self.use_local_llm = m in ("hybrid", "llm")

    @classmethod
    def load(cls) -> "AgentConfig":
        if CONFIG_PATH.exists():
            try:
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("config.json root must be a JSON object")
                valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
                filtered = {k: v for k, v in data.items() if k in valid_fields}
                cfg = cls(**filtered)
                # Backward-compatible migration if older config.json only had use_local_llm
                if "ai_mode" not in data:
                    cfg.set_ai_mode("hybrid" if cfg.use_local_llm else "python")
                else:
                    cfg.set_ai_mode(cfg.ai_mode)
                cfg.apply_theme_color(cfg.theme_color)
                if (cfg.popup_size or "").lower() not in POPUP_SIZE_PRESETS:
                    cfg.popup_size = "small"
                else:
                    cfg.popup_size = cfg.popup_size.lower()
                try:
                    cfg.transition_duration_ms = max(0, min(1000, int(cfg.transition_duration_ms)))
                except Exception:
                    cfg.transition_duration_ms = 280
                try:
                    cfg.replay_fps = max(1, min(30, int(cfg.replay_fps)))
                except Exception:
                    cfg.replay_fps = 12
                try:
                    cfg.replay_max_seconds = max(5, min(300, int(cfg.replay_max_seconds)))
                except Exception:
                    cfg.replay_max_seconds = 60
                return cfg
            except Exception:
                # Preserve corrupt config.json as a timestamped backup before falling back to defaults
                try:
                    import time as _t

                    backup = CONFIG_PATH.with_name(f"config.corrupt.{int(_t.time())}.json")
                    CONFIG_PATH.replace(backup)
                except Exception:
                    pass
        cfg = cls()
        cfg.save()
        return cfg

    def save(self) -> None:
        import os as _os
        import tempfile as _tempfile
        import threading as _threading

        lock = getattr(AgentConfig, "_save_lock", None)
        if lock is None:
            lock = _threading.RLock()
            AgentConfig._save_lock = lock  # type: ignore[attr-defined]
        with lock:
            tmp_path: Optional[Path] = None
            try:
                payload = json.dumps(asdict(self), indent=2)
                CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = _tempfile.mkstemp(dir=str(CONFIG_PATH.parent), prefix=".config_", suffix=".tmp")
                tmp_path = Path(tmp_name)
                with _os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                    fh.flush()
                    _os.fsync(fh.fileno())
                _os.replace(str(tmp_path), str(CONFIG_PATH))
            except Exception:
                if tmp_path is not None:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
