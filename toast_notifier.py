"""Sleek themed local toast notifications with volume-adjustable presets & custom WAV sound."""

from __future__ import annotations

import io
import math
from pathlib import Path
import struct
import threading
import tkinter as tk
from typing import Callable, Dict, Optional, Tuple
import wave
import winsound

from config import AgentConfig
import win32_utils


BG_TOAST = "#0D1117"
TEXT_MAIN = "#F0F6FC"
TEXT_MUTED = "#7D8590"

SOUND_PRESETS: Dict[str, str] = {
    "chime": "Chime",
    "bell": "Bell",
    "marimba": "Marimba",
    "pop": "Pop",
    "custom": "Custom",
}


def _build_preset_wav(preset: str, volume_pct: int) -> bytes:
    """Synthesize a clean notification sound preset in memory scaled by volume (0-100)."""
    vol = max(0.0, min(1.0, volume_pct / 100.0))
    sample_rate = 22050
    p = (preset or "chime").lower()

    if p == "bell":
        notes = [(1046.50, 0.24)]  # C6 crystal bell
        decay_rate = 10.0
    elif p == "marimba":
        notes = [(440.0, 0.08), (554.37, 0.08), (659.25, 0.14)]  # A4-C#5-E5 warm triad
        decay_rate = 16.0
    elif p == "pop":
        notes = [(740.0, 0.06), (987.77, 0.08)]  # Snappy B5 pop
        decay_rate = 24.0
    else:
        notes = [(587.33, 0.09), (880.00, 0.16)]  # D5 -> A5 soft chime
        decay_rate = 14.0

    frames = bytearray()
    for freq, dur in notes:
        n_samples = int(sample_rate * dur)
        for i in range(n_samples):
            t = i / sample_rate
            attack = min(1.0, i / (sample_rate * 0.01))
            decay = math.exp(-t * decay_rate)
            # Add a subtle 2nd harmonic for warmth
            tone = math.sin(2.0 * math.pi * freq * t) + 0.18 * math.sin(4.0 * math.pi * freq * t)
            sample = (tone / 1.18) * attack * decay * vol * 0.45
            val = max(-32767, min(32767, int(sample * 32767)))
            frames.extend(struct.pack("<h", val))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


MAX_CUSTOM_WAV_BYTES = 5 * 1024 * 1024  # 5 MB safety cap against OOM


def _scale_custom_wav(wav_path: Path, volume_pct: int) -> Optional[bytes]:
    """Load a user-selected 16-bit PCM .wav file and scale it in-place with array('h') (low RAM)."""
    import array

    try:
        if wav_path.stat().st_size > MAX_CUSTOM_WAV_BYTES:
            return None
        with wave.open(str(wav_path), "rb") as wf:
            params = wf.getparams()
            if params.sampwidth != 2 or params.nchannels not in (1, 2):
                return wav_path.read_bytes()
            max_frames = min(params.nframes, MAX_CUSTOM_WAV_BYTES // max(2, params.nchannels * 2))
            raw = wf.readframes(max_frames)
        scale = max(0.0, min(1.0, volume_pct / 100.0))
        if scale >= 0.99:
            return wav_path.read_bytes()
        even_len = (len(raw) // 2) * 2
        if even_len <= 0:
            return None
        arr = array.array("h")
        arr.frombytes(memoryview(raw)[:even_len])
        scaled = array.array("h", (max(-32767, min(32767, int(s * scale))) for s in arr))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:
            out.setnchannels(params.nchannels)
            out.setsampwidth(2)
            out.setframerate(params.framerate)
            out.writeframes(scaled.tobytes())
        return buf.getvalue()
    except Exception:
        return None


def play_notification_sound(volume_pct: int, preset: str = "chime", custom_path: str = "") -> None:
    """Play the configured notification sound asynchronously without blocking UI (0 = muted).

    Note: Python's winsound.PlaySound forbids combining SND_MEMORY with SND_ASYNC
    ('Cannot play asynchronously from memory'), so we play synchronously on a daemon thread.
    """
    if volume_pct <= 0:
        return

    def _play_worker() -> None:
        try:
            if preset == "custom" and custom_path:
                p = Path(custom_path)
                if p.exists() and p.is_file():
                    wav_bytes = _scale_custom_wav(p, volume_pct)
                    if wav_bytes:
                        winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
                        return
                    # Fallback for non-16bit WAVs
                    winsound.PlaySound(str(p), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
                    return

            wav_bytes = _build_preset_wav(preset, volume_pct)
            winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:
                pass

    threading.Thread(target=_play_worker, daemon=True).start()


class ToastNotifier:
    """Shows clean, themed, smoothly animated toast notifications anchored above the widget."""

    TOAST_W = 330

    def __init__(
        self,
        root: tk.Tk,
        config: AgentConfig,
        anchor_provider: Optional[Callable[[], Tuple[int, int, int, int]]] = None,
    ) -> None:
        self.root = root
        self.config = config
        self._anchor_provider = anchor_provider
        self._active_toasts: list[tk.Toplevel] = []
        self._closed = False

    def set_anchor_provider(self, provider: Optional[Callable[[], Tuple[int, int, int, int]]]) -> None:
        self._anchor_provider = provider

    def close_all(self) -> None:
        """Dismiss and destroy all active toast windows cleanly on shutdown."""
        self._closed = True
        for win in list(self._active_toasts):
            try:
                if win.winfo_exists():
                    win.destroy()
            except Exception:
                pass
        self._active_toasts.clear()

    def show(self, title: str, message: str, duration_ms: int = 5500) -> None:
        if self._closed:
            return
        try:
            self.root.after(0, lambda: self._show_ui(title, message, duration_ms))
        except Exception:
            pass

    def _show_ui(self, title: str, message: str, duration_ms: int) -> None:
        if self._closed:
            return
        # Prune any externally destroyed toasts to prevent memory leaks
        self._active_toasts = [t for t in self._active_toasts if t.winfo_exists()]
        play_notification_sound(
            int(self.config.notif_volume),
            preset=self.config.notif_sound,
            custom_path=self.config.notif_sound_path,
        )

        pal = self.config.get_palette()
        accent = str(pal["primary"])
        rgb = pal["rgb"]

        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=BG_TOAST)

        body = tk.Frame(win, bg=BG_TOAST)
        body.pack(fill="both", expand=True)

        tk.Frame(body, bg=accent, width=4).pack(side="left", fill="y")

        content = tk.Frame(body, bg=BG_TOAST, padx=12, pady=10)
        content.pack(side="left", fill="both", expand=True)

        top_row = tk.Frame(content, bg=BG_TOAST)
        top_row.pack(fill="x")

        bell_cv = tk.Canvas(top_row, width=16, height=16, bg=BG_TOAST, highlightthickness=0, bd=0)
        bell_cv.pack(side="left", padx=(0, 6))
        bell_cv.create_line(
            3.5, 11.0, 4.3, 9.2, 4.5, 6.0, 6.0, 3.4, 8.0, 2.8, 10.0, 3.4, 11.5, 6.0, 11.7, 9.2, 12.5, 11.0,
            fill=accent, width=1.5, smooth=True, capstyle=tk.ROUND,
        )
        bell_cv.create_line(2.8, 11.0, 13.2, 11.0, fill=accent, width=1.5, capstyle=tk.ROUND)
        bell_cv.create_arc(6.2, 11.2, 9.8, 14.2, start=180, extent=180, style=tk.ARC, outline=accent, width=1.5)

        tk.Label(
            top_row,
            text=title,
            fg=accent,
            bg=BG_TOAST,
            font=("Segoe UI Semibold", 9),
        ).pack(side="left")

        dismiss_lbl = tk.Canvas(top_row, width=16, height=16, bg=BG_TOAST, highlightthickness=0, bd=0, cursor="hand2")
        dismiss_lbl.pack(side="right")
        dismiss_lbl.create_line(4.5, 4.5, 11.5, 11.5, fill=TEXT_MUTED, width=1.4, capstyle=tk.ROUND)
        dismiss_lbl.create_line(11.5, 4.5, 4.5, 11.5, fill=TEXT_MUTED, width=1.4, capstyle=tk.ROUND)

        msg_lbl = tk.Label(
            content,
            text=message,
            fg=TEXT_MAIN,
            bg=BG_TOAST,
            font=("Segoe UI", 9),
            wraplength=self.TOAST_W - 44,
            justify="left",
            anchor="w",
        )
        msg_lbl.pack(fill="x", pady=(4, 0))

        win.update_idletasks()
        h = max(68, win.winfo_reqheight())
        sw, sh = win32_utils.get_screen_size()
        stack_h = sum((t.winfo_reqheight() + 8) for t in self._active_toasts if t.winfo_exists())

        if self._anchor_provider is not None:
            try:
                ax, ay, aw, _ah = self._anchor_provider()
                x = max(8, min(sw - self.TOAST_W - 12, ax + aw - self.TOAST_W))
                target_y = max(8, ay - h - 10 - stack_h)
            except Exception:
                x = sw - self.TOAST_W - 16
                target_y = max(8, sh - h - 72 - stack_h)
        else:
            x = sw - self.TOAST_W - 16
            target_y = max(8, sh - h - 72 - stack_h)

        start_y = target_y + 16
        try:
            win.attributes("-alpha", 0.0)
        except Exception:
            pass
        win.geometry(f"{self.TOAST_W}x{h}+{x}+{start_y}")

        hwnd = int(win.winfo_id())
        win32_utils.make_window_toolwindow(hwnd)
        win32_utils.apply_win11_rounded_corners(hwnd, border_rgb=rgb)  # type: ignore[arg-type]
        win32_utils.keep_window_topmost(hwnd)

        self._active_toasts.append(win)
        state: dict[str, object] = {"timer": None, "anim": None, "closing": False}

        def _cancel_jobs() -> None:
            for key in ("timer", "anim"):
                jid = state.get(key)
                if jid is not None:
                    try:
                        self.root.after_cancel(str(jid))
                    except Exception:
                        pass
                    state[key] = None

        # Smooth slide-up + fade-in animation
        in_steps = 10

        def _animate_in(step: int = 1) -> None:
            if self._closed or state["closing"] or not win.winfo_exists():
                return
            t = step / in_steps
            ease = 1.0 - (1.0 - t) ** 3
            cur_y = int(round(start_y - 16 * ease))
            try:
                win.geometry(f"{self.TOAST_W}x{h}+{x}+{cur_y}")
                win.attributes("-alpha", min(0.97, 0.97 * ease))
            except Exception:
                return
            if step < in_steps:
                state["anim"] = self.root.after(16, lambda: _animate_in(step + 1))
            else:
                state["anim"] = None

        # Smooth slide-down + fade-out animation before destroying
        out_steps = 9

        def _animate_out(step: int = 1) -> None:
            if self._closed or not win.winfo_exists():
                if win in self._active_toasts:
                    self._active_toasts.remove(win)
                return
            t = step / out_steps
            ease = t * t
            cur_y = int(round(target_y + 14 * ease))
            try:
                win.geometry(f"{self.TOAST_W}x{h}+{x}+{cur_y}")
                win.attributes("-alpha", max(0.0, 0.97 * (1.0 - ease)))
            except Exception:
                if win in self._active_toasts:
                    self._active_toasts.remove(win)
                return
            if step < out_steps:
                state["anim"] = self.root.after(15, lambda: _animate_out(step + 1))
            else:
                state["anim"] = None
                if win in self._active_toasts:
                    self._active_toasts.remove(win)
                try:
                    win.destroy()
                except Exception:
                    pass

        def close(_e: Optional[tk.Event] = None) -> None:
            if state["closing"]:
                return
            state["closing"] = True
            _cancel_jobs()
            _animate_out(1)

        for w in (win, body, content, top_row, dismiss_lbl, msg_lbl):
            w.bind("<Button-1>", close)

        _animate_in(1)
        state["timer"] = self.root.after(max(1800, duration_ms), close)
