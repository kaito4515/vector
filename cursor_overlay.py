"""Visual second cursor overlay that glides smoothly across the screen and hides when idle."""

from __future__ import annotations

import math
import random
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from typing import Optional, Tuple

from config import AgentConfig
import win32_utils


TRANSPARENT_KEY = "#010203"  # Unlikely chroma-key color for transparent overlay

# Motion engine tuning constants
FRAME_INTERVAL_MS = 13  # ~77 FPS smooth stepping
FITTS_BASE_MS = 95.0
FITTS_K_MS = 72.0
FITTS_TARGET_W = 18.0
FITTS_MIN_MS = 110
FITTS_MAX_MS = 620
OVERSHOOT_THRESHOLD_PX = 420.0
OVERSHOOT_SPLIT_T = 0.83


def minimum_jerk(t: float) -> float:
    """Quintic minimum-jerk S-curve s(t) = 10t^3 - 15t^4 + 6t^5 with zero velocity/accel at endpoints."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    t2 = t * t
    t3 = t2 * t
    return t3 * (10.0 + t * (-15.0 + 6.0 * t))


def compute_fitts_duration_ms(dist: float, speed_px_per_sec: float = 1400.0) -> int:
    """Compute natural human movement duration via Fitts's Law: base + k * log2(1 + dist / W)."""
    safe_dist = max(0.0, float(dist))
    raw_ms = FITTS_BASE_MS + FITTS_K_MS * math.log2(1.0 + safe_dist / FITTS_TARGET_W)
    # Respect user speed setting gently around the 1400 px/s default
    speed = max(400.0, float(speed_px_per_sec))
    speed_scale = max(0.55, min(1.8, 1400.0 / speed))
    scaled_ms = raw_ms * speed_scale
    min_ms = int(round(FITTS_MIN_MS * min(1.0, speed_scale)))
    max_ms = int(round(FITTS_MAX_MS * max(1.0, speed_scale)))
    return int(round(max(min_ms, min(max_ms, scaled_ms))))


@dataclass(frozen=True)
class CursorTrajectory:
    """Human-like cubic Bezier trajectory with minimum-jerk timing, micro-drift, and precision settle."""

    sx: float
    sy: float
    tx: float
    ty: float
    p1x: float
    p1y: float
    p2x: float
    p2y: float
    over_x: float
    over_y: float
    nx: float
    ny: float
    drift_amp: float
    drift_freq: float
    drift_phase: float
    overshoot_px: float
    duration_ms: int
    dist: float

    def _eval_bezier(self, u: float, end_x: float, end_y: float) -> Tuple[float, float]:
        inv = 1.0 - u
        inv2 = inv * inv
        u2 = u * u
        b0 = inv2 * inv
        b1 = 3.0 * inv2 * u
        b2 = 3.0 * inv * u2
        b3 = u2 * u
        px = b0 * self.sx + b1 * self.p1x + b2 * self.p2x + b3 * end_x
        py = b0 * self.sy + b1 * self.p1y + b2 * self.p2y + b3 * end_y
        return px, py

    def sample(self, t: float) -> Tuple[float, float]:
        """Sample exact cursor position at normalized time t in [0.0, 1.0]."""
        if t <= 0.0:
            return self.sx, self.sy
        if t >= 1.0:
            return self.tx, self.ty

        if self.overshoot_px > 0.0:
            if t <= OVERSHOOT_SPLIT_T:
                phase_t = t / OVERSHOOT_SPLIT_T
                u = minimum_jerk(phase_t)
                px, py = self._eval_bezier(u, self.over_x, self.over_y)
                # Subtle organic micro-drift that strictly vanishes at phase endpoints
                env = math.sin(math.pi * phase_t) * ((1.0 - phase_t) ** 1.5)
                drift = self.drift_amp * env * math.sin(
                    2.0 * math.pi * self.drift_freq * phase_t + self.drift_phase
                )
                return px + self.nx * drift, py + self.ny * drift
            # Precision micro-correction settle from overshoot peak back to exact target
            settle_t = (t - OVERSHOOT_SPLIT_T) / (1.0 - OVERSHOOT_SPLIT_T)
            s = minimum_jerk(settle_t)
            px = self.over_x + (self.tx - self.over_x) * s
            py = self.over_y + (self.ty - self.over_y) * s
            return px, py

        u = minimum_jerk(t)
        px, py = self._eval_bezier(u, self.tx, self.ty)
        # Organic micro-drift that fades strictly to 0.0 as t -> 1.0
        env = math.sin(math.pi * t) * ((1.0 - t) ** 1.5)
        drift = self.drift_amp * env * math.sin(
            2.0 * math.pi * self.drift_freq * t + self.drift_phase
        )
        return px + self.nx * drift, py + self.ny * drift


def build_trajectory(
    sx: float,
    sy: float,
    tx: float,
    ty: float,
    duration_ms: Optional[int] = None,
    speed_px_per_sec: float = 1400.0,
    rng: Optional[random.Random] = None,
) -> CursorTrajectory:
    """Build a natural cubic Bezier cursor trajectory from (sx, sy) to exact (tx, ty)."""
    rand = rng if rng is not None else random
    dx = tx - sx
    dy = ty - sy
    dist = math.hypot(dx, dy)

    if duration_ms is None:
        resolved_ms = compute_fitts_duration_ms(dist, speed_px_per_sec=speed_px_per_sec)
    else:
        resolved_ms = max(16, int(duration_ms))

    if dist < 1e-6:
        return CursorTrajectory(
            sx=sx, sy=sy, tx=tx, ty=ty,
            p1x=tx, p1y=ty, p2x=tx, p2y=ty,
            over_x=tx, over_y=ty,
            nx=0.0, ny=0.0,
            drift_amp=0.0, drift_freq=1.0, drift_phase=0.0,
            overshoot_px=0.0, duration_ms=resolved_ms, dist=0.0,
        )

    ux, uy = dx / dist, dy / dist
    nx, ny = -uy, ux

    # Gentle wrist-arc lateral curvature proportional to distance, capped to prevent loops
    arc_sign = rand.choice((-1.0, 1.0))
    if dist < 35.0:
        arc_mag = dist * rand.uniform(0.03, 0.06)
    else:
        arc_mag = min(56.0, dist * rand.uniform(0.055, 0.115))

    t1 = rand.uniform(0.24, 0.34)
    t2 = rand.uniform(0.66, 0.78)
    lat1 = arc_sign * arc_mag * rand.uniform(0.85, 1.15)
    lat2 = arc_sign * arc_mag * rand.uniform(0.50, 0.90)

    p1x = sx + dx * t1 + nx * lat1
    p1y = sy + dy * t1 + ny * lat1
    p2x = sx + dx * t2 + nx * lat2
    p2y = sy + dy * t2 + ny * lat2

    # Subtle 3-6px overshoot + precision micro-settle for long fast sweeps (>420px)
    if dist > OVERSHOOT_THRESHOLD_PX:
        overshoot_px = rand.uniform(3.0, 6.0)
        # Overshoot along final approach tangent (P3 - P2) for natural momentum
        ax, ay = tx - p2x, ty - p2y
        alen = math.hypot(ax, ay)
        if alen > 1e-6:
            aux, auy = ax / alen, ay / alen
        else:
            aux, auy = ux, uy
        over_x = tx + aux * overshoot_px
        over_y = ty + auy * overshoot_px
    else:
        overshoot_px = 0.0
        over_x = tx
        over_y = ty

    # Tiny smooth organic micro-drift (max ~2.4px mid-flight, 0.0 at endpoints)
    drift_amp = 0.0 if dist < 24.0 else min(2.4, dist * 0.008)
    drift_freq = rand.uniform(1.2, 2.2)
    drift_phase = rand.uniform(0.0, 2.0 * math.pi)

    return CursorTrajectory(
        sx=sx, sy=sy, tx=tx, ty=ty,
        p1x=p1x, p1y=p1y, p2x=p2x, p2y=p2y,
        over_x=over_x, over_y=over_y,
        nx=nx, ny=ny,
        drift_amp=drift_amp, drift_freq=drift_freq, drift_phase=drift_phase,
        overshoot_px=overshoot_px, duration_ms=resolved_ms, dist=dist,
    )


class GhostCursorOverlay:
    """Click-through, always-on-top second cursor with floating action badge and idle auto-hide."""

    CANVAS_W = 280
    CANVAS_H = 92
    HOTSPOT_X = 18
    HOTSPOT_Y = 18

    def __init__(self, root: tk.Tk, config: AgentConfig) -> None:
        self.root = root
        self.config = config

        self._visible = False
        self._idle_timer_id: Optional[str] = None
        self._anim_timer_id: Optional[str] = None
        self._ripple_timer_id: Optional[str] = None
        self._active_move_event: Optional[threading.Event] = None

        work_l, work_t, work_r, work_b = win32_utils.get_work_area()
        self.x: float = float(work_r - 90)
        self.y: float = float(work_b - 60)
        self._label_text: str = ""

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=TRANSPARENT_KEY)
        try:
            self.win.wm_attributes("-transparentcolor", TRANSPARENT_KEY)
        except tk.TclError:
            pass

        self.canvas = tk.Canvas(
            self.win,
            width=self.CANVAS_W,
            height=self.CANVAS_H,
            bg=TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        self._draw_cursor()
        self._position_window(self.x, self.y)

        # Apply Win32 click-through & no-activate flags after window is realized
        self.win.update_idletasks()
        hwnd = self._get_hwnd()
        win32_utils.make_window_click_through(hwnd)

        # Start hidden if hide_on_idle is enabled
        if self.config.hide_on_idle:
            self.win.withdraw()
            self._visible = False
        else:
            self._visible = True

    def _get_hwnd(self) -> int:
        try:
            # For overrideredirect Toplevel on Windows, winfo_id() is the top-level HWND
            return int(self.win.winfo_id())
        except Exception:
            return 0

    def _draw_cursor(self) -> None:
        self.canvas.delete("all")
        ox, oy = self.HOTSPOT_X, self.HOTSPOT_Y
        pal = self.config.get_palette()
        color = str(pal["primary"])
        highlight = str(pal["light"])
        mid_tone = str(pal["mid"])

        # Soft click ripple ring (hidden by default)
        self._ripple_id = self.canvas.create_oval(
            ox - 2, oy - 2, ox + 2, oy + 2,
            outline=color,
            width=1.5,
            state="hidden",
        )

        # Curved, modern aerodynamic pointer (no harsh outline)
        def _curved_pointer_pts(dx: float, dy: float, scale: float = 1.0) -> list[float]:
            raw = [
                (0.0, 0.0),     # Soft rounded tip
                (0.2, 2.5),
                (0.8, 12.5),
                (2.0, 21.5),    # Lower-left rounded tip
                (4.6, 22.2),
                (7.8, 18.2),    # Gentle concave notch
                (10.8, 16.4),
                (16.8, 15.6),   # Right rounded wing
                (19.6, 13.8),
                (18.2, 11.2),
                (10.5, 5.4),
                (2.4, 0.4),
            ]
            out: list[float] = []
            for px, py in raw:
                out.append(ox + dx + px * scale)
                out.append(oy + dy + py * scale)
            return out

        # Subtle soft drop shadow (no outline)
        self.canvas.create_polygon(
            _curved_pointer_pts(2.2, 2.8, 1.02),
            fill="#0B1220",
            outline="",
            smooth=True,
            splinesteps=36,
        )

        # Deeper base layer for soft dimensional edge
        self.canvas.create_polygon(
            _curved_pointer_pts(0.6, 0.8, 1.01),
            fill=mid_tone,
            outline="",
            smooth=True,
            splinesteps=36,
        )

        # Main sleek curved cursor body (borderless — zero harsh outline)
        self._arrow_id = self.canvas.create_polygon(
            _curved_pointer_pts(0.0, 0.0, 1.0),
            fill=color,
            outline="",
            smooth=True,
            splinesteps=36,
        )

        # Soft glossy inner sheen along upper-left curve
        sheen_raw = [
            (2.2, 2.8),
            (2.6, 10.2),
            (3.6, 16.5),
            (5.4, 15.0),
            (6.8, 11.4),
            (11.6, 10.6),
            (7.4, 6.2),
        ]
        sheen_pts = [coord for px, py in sheen_raw for coord in (ox + px, oy + py)]
        self.canvas.create_polygon(
            sheen_pts,
            fill=highlight,
            outline="",
            smooth=True,
            splinesteps=28,
        )

        # Rounded floating status pill next to cursor (soft border)
        self._badge_bg = self.canvas.create_polygon(
            ox + 22, oy + 16, ox + 116, oy + 16, ox + 116, oy + 38, ox + 22, oy + 38,
            fill="#0F172A",
            outline="#1E3A5F",
            width=1,
            smooth=True,
            splinesteps=20,
            state="hidden",
        )
        self._badge_txt = self.canvas.create_text(
            ox + 32, oy + 27,
            text="",
            anchor="w",
            fill="#F1F5F9",
            font=("Segoe UI Semibold", 8),
            state="hidden",
        )
        if getattr(self, "_label_text", ""):
            self._set_badge_ui(self._label_text)

    def _position_window(self, x: float, y: float) -> None:
        if getattr(self, "_closed", False):
            return
        try:
            wx = int(round(x - self.HOTSPOT_X))
            wy = int(round(y - self.HOTSPOT_Y))
            self.win.geometry(f"{self.CANVAS_W}x{self.CANVAS_H}+{wx}+{wy}")
        except tk.TclError:
            pass

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer_id is not None:
            try:
                self.root.after_cancel(self._idle_timer_id)
            except Exception:
                pass
            self._idle_timer_id = None

    def close(self) -> None:
        """Cancel all pending timers, unblock any waiting move_to(), and hide cleanly on shutdown."""
        self._closed = True
        self._cancel_idle_timer()
        for attr in ("_anim_timer_id", "_ripple_timer_id"):
            tid = getattr(self, attr, None)
            setattr(self, attr, None)
            if tid is not None:
                try:
                    self.root.after_cancel(tid)
                except Exception:
                    pass
        ev = getattr(self, "_active_move_event", None)
        if ev is not None:
            try:
                ev.set()
            except Exception:
                pass
        try:
            if self.win.winfo_exists():
                self.win.withdraw()
        except Exception:
            pass
        self._visible = False

    def _safe_after(self, fn: Callable[[], None]) -> bool:
        if getattr(self, "_closed", False):
            return False
        try:
            self.root.after(0, fn)
            return True
        except Exception:
            return False

    def show(self, label: str = "") -> None:
        """Show the second cursor immediately (safe to call from any thread)."""
        self._safe_after(lambda: self._show_ui(label))

    def _show_ui(self, label: str = "") -> None:
        if getattr(self, "_closed", False) or not self.win.winfo_exists():
            return
        self._cancel_idle_timer()
        if not self._visible:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.win.update_idletasks()
            try:
                self.win.wm_attributes("-transparentcolor", TRANSPARENT_KEY)
            except tk.TclError:
                pass
            win32_utils.make_window_click_through(self._get_hwnd(), transparent_rgb=(1, 2, 3))
            win32_utils.keep_window_topmost(self._get_hwnd())
            self._visible = True
        if label is not None:
            self._set_badge_ui(label)

    def set_label(self, label: str) -> None:
        self._safe_after(lambda: self._set_badge_ui(label))

    def _set_badge_ui(self, label: str) -> None:
        if getattr(self, "_closed", False) or not self.win.winfo_exists():
            return
        self._label_text = (label or "").strip()
        if not self._label_text:
            self.canvas.itemconfigure(self._badge_bg, state="hidden")
            self.canvas.itemconfigure(self._badge_txt, state="hidden")
            return
        display = self._label_text if len(self._label_text) <= 28 else self._label_text[:25] + "..."
        self.canvas.itemconfigure(self._badge_txt, text=display, state="normal")
        bbox = self.canvas.bbox(self._badge_txt)
        if bbox:
            x1, y1, x2, y2 = bbox
            bx1, by1 = x1 - 10, y1 - 4
            bx2, by2 = min(x2 + 12, self.CANVAS_W - 4), y2 + 4
            r = max(1, min(9, (bx2 - bx1) / 2, (by2 - by1) / 2))
            pill_pts = [
                bx1 + r, by1, bx2 - r, by1, bx2, by1, bx2, by1 + r,
                bx2, by2 - r, bx2, by2, bx2 - r, by2, bx1 + r, by2,
                bx1, by2, bx1, by2 - r, bx1, by1 + r, bx1, by1,
            ]
            self.canvas.coords(self._badge_bg, *pill_pts)
            self.canvas.itemconfigure(self._badge_bg, state="normal")

    def mark_idle(self) -> None:
        """Schedule hiding the cursor after the configured idle delay."""
        self._safe_after(self._mark_idle_ui)

    def _mark_idle_ui(self) -> None:
        if getattr(self, "_closed", False) or not self.win.winfo_exists():
            return
        self._set_badge_ui("")
        self._cancel_idle_timer()
        if not self.config.hide_on_idle:
            return
        delay = max(200, int(self.config.idle_hide_delay_ms))
        self._idle_timer_id = self.root.after(delay, self._hide_ui)

    def hide_now(self) -> None:
        self._safe_after(self._hide_ui)

    def _hide_ui(self) -> None:
        if getattr(self, "_closed", False) or not self.win.winfo_exists():
            self._visible = False
            return
        self._cancel_idle_timer()
        self._set_badge_ui("")
        if self._visible:
            self.win.withdraw()
            self._visible = False

    def move_to(
        self,
        target_x: int,
        target_y: int,
        label: str = "",
        duration_ms: Optional[int] = None,
        wait: bool = True,
    ) -> None:
        """Smoothly glide the second cursor to (target_x, target_y) with a natural curve."""
        done = threading.Event()
        if not self._safe_after(
            lambda: self._start_move_ui(float(target_x), float(target_y), label, duration_ms, done)
        ):
            done.set()
            return
        # Never deadlock the Tk main thread if move_to(wait=True) is called from main thread
        if wait and threading.current_thread() is not threading.main_thread():
            done.wait(timeout=10.0)

    def _start_move_ui(
        self,
        tx: float,
        ty: float,
        label: str,
        duration_ms: Optional[int],
        done: threading.Event,
    ) -> None:
        if self._anim_timer_id is not None:
            try:
                self.root.after_cancel(self._anim_timer_id)
            except Exception:
                pass
            self._anim_timer_id = None
        if self._active_move_event is not None:
            self._active_move_event.set()

        self._active_move_event = done
        was_hidden = not self._visible
        if was_hidden and self.config.move_real_cursor:
            # Start smoothly from wherever the real OS cursor currently is
            rx, ry = win32_utils.get_real_cursor_pos()
            self.x, self.y = float(rx), float(ry)
            self._position_window(self.x, self.y)

        self._show_ui(label)

        sx, sy = self.x, self.y
        dist = math.hypot(tx - sx, ty - sy)
        if dist < 1.5:
            self.x, self.y = tx, ty
            if self.config.move_real_cursor:
                win32_utils.set_real_cursor_pos(int(round(tx)), int(round(ty)))
            self._position_window(tx, ty)
            done.set()
            return

        traj = build_trajectory(
            sx=sx,
            sy=sy,
            tx=tx,
            ty=ty,
            duration_ms=duration_ms,
            speed_px_per_sec=float(self.config.cursor_speed_px_per_sec),
        )
        duration_sec = traj.duration_ms / 1000.0
        start_time = time.perf_counter()

        def tick() -> None:
            elapsed = time.perf_counter() - start_time
            t = 1.0 if duration_sec <= 0.0 else min(1.0, elapsed / duration_sec)
            if t >= 1.0:
                px, py = tx, ty
            else:
                px, py = traj.sample(t)

            self.x, self.y = px, py
            try:
                if self.config.move_real_cursor:
                    win32_utils.set_real_cursor_pos(int(round(px)), int(round(py)))
                self._position_window(px, py)
            except tk.TclError:
                self._anim_timer_id = None
                done.set()
                return

            if t < 1.0:
                remaining_ms = (duration_sec - elapsed) * 1000.0
                next_delay = max(1, min(FRAME_INTERVAL_MS, int(round(remaining_ms))))
                self._anim_timer_id = self.root.after(next_delay, tick)
            else:
                self._anim_timer_id = None
                done.set()

        tick()

    def pulse_click(self, color: Optional[str] = None) -> None:
        """Animate a click ripple at the cursor hotspot."""
        self.root.after(0, lambda: self._start_ripple_ui(color or self.config.cursor_color))

    def _start_ripple_ui(self, color: str) -> None:
        if self._ripple_timer_id is not None:
            try:
                self.root.after_cancel(self._ripple_timer_id)
            except Exception:
                pass
            self._ripple_timer_id = None

        ox, oy = self.HOTSPOT_X, self.HOTSPOT_Y
        try:
            self.canvas.itemconfigure(self._ripple_id, outline=color, width=2.2, state="normal")
        except tk.TclError:
            return

        ripple_duration_sec = 0.17
        start_time = time.perf_counter()

        def step() -> None:
            elapsed = time.perf_counter() - start_time
            p = min(1.0, elapsed / ripple_duration_sec)
            try:
                if p >= 1.0:
                    self.canvas.itemconfigure(self._ripple_id, state="hidden")
                    self._ripple_timer_id = None
                    return
                # Crisp ease-out ring expansion strictly centered on cursor tip hotspot
                eased = 1.0 - (1.0 - p) ** 3
                r = 3.0 + 14.0 * eased
                w = max(1.0, 2.2 - 1.2 * p)
                self.canvas.coords(self._ripple_id, ox - r, oy - r, ox + r, oy + r)
                self.canvas.itemconfigure(self._ripple_id, width=w)
            except tk.TclError:
                self._ripple_timer_id = None
                return
            self._ripple_timer_id = self.root.after(FRAME_INTERVAL_MS, step)

        step()

    def get_position(self) -> Tuple[int, int]:
        return int(round(self.x)), int(round(self.y))

    def refresh_style(self) -> None:
        self.root.after(0, self._draw_cursor)
