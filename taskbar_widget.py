"""Polished bottom-right taskbar widget with modern AI chat UI, custom toggle switches,
scrollable settings, live basic color themes, and auto-hide taskbar tracking."""

from __future__ import annotations

import colorsys
from pathlib import Path
import random
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, font as tkfont
from typing import Callable, Dict, List, Optional, Tuple

from config import AgentConfig, COLOR_PRESETS, POPUP_SIZE_PRESETS, TRANSITION_PRESETS, normalize_hex_color
from llm_client import LLM_PROVIDERS, detect_local_llms
from local_store import ClipItem, LocalStore, ReminderItem, parse_due_time
from toast_notifier import SOUND_PRESETS, play_notification_sound
import win32_utils


# Modern Raycast / Copilot-inspired surfaces (Dark & Light modes)
TRANSPARENT_KEY = "#010203"
DARK_SURFACE = {
    "BG_DOCK": "#0D1117",
    "BG_DOCK_HOVER": "#161B22",
    "BG_PANEL": "#0D1117",
    "BG_HEADER": "#0D1117",
    "BG_CARD": "#161B22",
    "BG_CARD_HOVER": "#1F2631",
    "BG_INPUT": "#161B22",
    "BG_BUBBLE_AGENT": "#161B22",
    "BG_BUBBLE_ERR": "#2E151B",
    "BG_BUBBLE_WARN": "#2D2211",
    "BORDER_SUBTLE": "#21262D",
    "TEXT_MAIN": "#F0F6FC",
    "TEXT_SUB": "#C9D1D9",
    "TEXT_MUTED": "#7D8590",
}
LIGHT_SURFACE = {
    "BG_DOCK": "#F8FAFC",
    "BG_DOCK_HOVER": "#F1F5F9",
    "BG_PANEL": "#F8FAFC",
    "BG_HEADER": "#F8FAFC",
    "BG_CARD": "#FFFFFF",
    "BG_CARD_HOVER": "#E2E8F0",
    "BG_INPUT": "#FFFFFF",
    "BG_BUBBLE_AGENT": "#E2E8F0",
    "BG_BUBBLE_ERR": "#FEE2E2",
    "BG_BUBBLE_WARN": "#FEF3C7",
    "BORDER_SUBTLE": "#CBD5E1",
    "TEXT_MAIN": "#0F172A",
    "TEXT_SUB": "#334155",
    "TEXT_MUTED": "#64748B",
}

BG_DOCK = DARK_SURFACE["BG_DOCK"]
BG_DOCK_HOVER = DARK_SURFACE["BG_DOCK_HOVER"]
BG_PANEL = DARK_SURFACE["BG_PANEL"]
BG_HEADER = DARK_SURFACE["BG_HEADER"]
BG_CARD = DARK_SURFACE["BG_CARD"]
BG_CARD_HOVER = DARK_SURFACE["BG_CARD_HOVER"]
BG_INPUT = DARK_SURFACE["BG_INPUT"]
BG_BUBBLE_AGENT = DARK_SURFACE["BG_BUBBLE_AGENT"]
BG_BUBBLE_ERR = DARK_SURFACE["BG_BUBBLE_ERR"]
BG_BUBBLE_WARN = DARK_SURFACE["BG_BUBBLE_WARN"]
BORDER_SUBTLE = DARK_SURFACE["BORDER_SUBTLE"]
TEXT_MAIN = DARK_SURFACE["TEXT_MAIN"]
TEXT_SUB = DARK_SURFACE["TEXT_SUB"]
TEXT_MUTED = DARK_SURFACE["TEXT_MUTED"]
STATUS_WORK = "#22C55E"
STATUS_ERR = "#F87171"

FONT_UI = ("Segoe UI", 9)
FONT_UI_BOLD = ("Segoe UI Semibold", 9)
FONT_TITLE = ("Segoe UI Semibold", 10)
FONT_SMALL = ("Segoe UI", 8)
FONT_MICRO = ("Segoe UI Semibold", 7)
FONT_INPUT = ("Consolas", 10)

PLACEHOLDER = "Message Local Agent..."

WELCOME_GREETINGS = [
    "Hello user, how can I help you?",
    "Hey there! What can I help you with today?",
    "Hi! Ready whenever you are — what's the plan?",
    "Welcome back! What are we working on today?",
    "Hello! Need me to open an app, take a note, or just chat?",
    "Hey! How's it going? Let me know what you need.",
    "Hi there, how can I assist you right now?",
    "Good to see you! What can I do for you?",
    "Hello! Standing by — ask me anything or give me a task.",
    "Hey! Fresh slate — what would you like to get done?",
]


def _smootherstep(t: float) -> float:
    """Quintic C2-continuous ease-in-out (zero velocity & acceleration jerk at both ends)."""
    x = max(0.0, min(1.0, float(t)))
    return x * x * x * (x * (6.0 * x - 15.0) + 10.0)


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    """Linearly interpolate between two #RRGGBB hex colors (t in 0.0..1.0)."""
    t = max(0.0, min(1.0, float(t)))
    s1 = c1.lstrip("#")
    s2 = c2.lstrip("#")
    if len(s1) != 6 or len(s2) != 6:
        return c2 if t >= 0.5 else c1
    try:
        r = int(round(int(s1[0:2], 16) + (int(s2[0:2], 16) - int(s1[0:2], 16)) * t))
        g = int(round(int(s1[2:4], 16) + (int(s2[2:4], 16) - int(s1[2:4], 16)) * t))
        b = int(round(int(s1[4:6], 16) + (int(s2[4:6], 16) - int(s1[4:6], 16)) * t))
        return f"#{r:02x}{g:02x}{b:02x}"
    except ValueError:
        return c2 if t >= 0.5 else c1


def _wheel_scroll_units(delta: int) -> int:
    """Convert MouseWheel delta into scroll units (handles Windows precision touchpads with |delta| < 120)."""
    if delta == 0:
        return 0
    steps = int(-1 * (delta / 120))
    if steps == 0:
        steps = -1 if delta > 0 else 1
    return steps


def _draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    **kwargs,
) -> int:
    r = min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0)
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kwargs)


class ToggleSwitch(tk.Canvas):
    """Sleek modern pill toggle switch (replaces boxy tk.Checkbutton)."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.BooleanVar,
        accent: str,
        bg: str = BG_CARD,
        command: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent, width=38, height=20, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._var = variable
        self._accent = accent
        self._command = command
        self._track = _draw_rounded_rect(self, 1, 1, 37, 19, r=9, fill="#30363D", outline="")
        self._knob = self.create_oval(3, 3, 17, 17, fill="#F0F6FC", outline="")
        self.bind("<Button-1>", self._toggle)
        self.redraw()

    def set_accent(self, accent: str) -> None:
        self._accent = accent
        self.redraw()

    def _toggle(self, _event: Optional[tk.Event] = None) -> None:
        self._var.set(not self._var.get())
        self.redraw()
        if self._command:
            self._command()

    def redraw(self) -> None:
        if self._var.get():
            self.itemconfigure(self._track, fill=self._accent)
            self.coords(self._knob, 21, 3, 35, 17)
        else:
            off_fill = "#CBD5E1" if BG_PANEL == LIGHT_SURFACE["BG_PANEL"] else "#30363D"
            self.itemconfigure(self._track, fill=off_fill)
            self.coords(self._knob, 3, 3, 17, 17)


class PillButton(tk.Canvas):
    """Smooth rounded pill button with hover state."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None],
        bg_parent: str,
        fill: str,
        hover_fill: str,
        fg: str,
        width: int = 72,
        height: int = 28,
        radius: int = 12,
        font=FONT_SMALL,
    ) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=bg_parent,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._command = command
        self._fill = fill
        self._hover_fill = hover_fill
        self._fg = fg
        self._radius = radius
        self._hovered = False

        self._bg_id = _draw_rounded_rect(self, 1, 1, width - 1, height - 1, r=radius, fill=fill, outline="")
        self._txt_id = self.create_text(width / 2, height / 2, text=text, fill=fg, font=font)

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Configure>", self._on_resize)

    def _on_resize(self, event: tk.Event) -> None:
        w = max(24, int(event.width))
        h = max(18, int(event.height))
        r = min(float(self._radius), (w - 2) / 2.0, (h - 2) / 2.0)
        pts = [
            1 + r, 1, w - 1 - r, 1, w - 1, 1, w - 1, 1 + r,
            w - 1, h - 1 - r, w - 1, h - 1, w - 1 - r, h - 1, 1 + r, h - 1,
            1, h - 1, 1, h - 1 - r, 1, 1 + r, 1, 1,
        ]
        self.coords(self._bg_id, *pts)
        self.coords(self._txt_id, w / 2.0, h / 2.0)

    def _on_enter(self, _e: tk.Event) -> None:
        self._hovered = True
        self.itemconfigure(self._bg_id, fill=self._hover_fill)

    def _on_leave(self, _e: tk.Event) -> None:
        self._hovered = False
        self.itemconfigure(self._bg_id, fill=self._fill)

    def _on_click(self, _e: tk.Event) -> None:
        self._command()

    def set_colors(self, fill: str, hover_fill: str, fg: Optional[str] = None) -> None:
        self._fill = fill
        self._hover_fill = hover_fill
        if fg is not None:
            self._fg = fg
            self.itemconfigure(self._txt_id, fill=fg)
        self.itemconfigure(self._bg_id, fill=hover_fill if self._hovered else fill)

    def set_text(self, text: str) -> None:
        self.itemconfigure(self._txt_id, text=text)


def draw_vector_icon(
    canvas: tk.Canvas,
    name: str,
    cx: float,
    cy: float,
    color: str,
    size: float = 14.0,
) -> List[int]:
    """Draw a minimalist Lucide/Feather-style vector icon centered at (cx, cy)."""
    s = size / 14.0
    w = max(1.4, 1.5 * s)
    ids: List[int] = []

    def pt(x: float, y: float) -> Tuple[float, float]:
        return cx + x * s, cy + y * s

    if name == "close":
        x1, y1 = pt(-4.2, -4.2)
        x2, y2 = pt(4.2, 4.2)
        x3, y3 = pt(4.2, -4.2)
        x4, y4 = pt(-4.2, 4.2)
        ids.append(canvas.create_line(x1, y1, x2, y2, fill=color, width=w, capstyle=tk.ROUND))
        ids.append(canvas.create_line(x3, y3, x4, y4, fill=color, width=w, capstyle=tk.ROUND))

    elif name == "globe":
        r = 5.4 * s
        ids.append(canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=w))
        ids.append(canvas.create_oval(cx - r * 0.48, cy - r, cx + r * 0.48, cy + r, outline=color, width=max(1.1, w * 0.85)))
        ids.append(canvas.create_line(cx - r, cy, cx + r, cy, fill=color, width=max(1.1, w * 0.85)))

    elif name == "back":
        ids.append(canvas.create_line(*pt(4.5, 0), *pt(-4.5, 0), fill=color, width=w, capstyle=tk.ROUND))
        ids.append(
            canvas.create_line(
                *pt(-0.5, -4.2), *pt(-4.8, 0), *pt(-0.5, 4.2),
                fill=color, width=w, capstyle=tk.ROUND, joinstyle=tk.ROUND,
            )
        )

    elif name == "sliders":
        # Modern 3-line settings sliders icon
        for y_off, knob_x in ((-4.2, -1.8), (0.0, 2.2), (4.2, -1.0)):
            ids.append(canvas.create_line(*pt(-5.5, y_off), *pt(5.5, y_off), fill=color, width=w, capstyle=tk.ROUND))
            kx, ky = pt(knob_x, y_off)
            r = 2.0 * s
            ids.append(canvas.create_oval(kx - r, ky - r, kx + r, ky + r, fill=color, outline=""))

    elif name == "bell":
        # Smooth modern notification bell
        pts = [
            *pt(-4.6, 2.8), *pt(-3.8, 1.0), *pt(-3.6, -2.2),
            *pt(-2.2, -4.8), *pt(0.0, -5.4), *pt(2.2, -4.8),
            *pt(3.6, -2.2), *pt(3.8, 1.0), *pt(4.6, 2.8),
        ]
        ids.append(canvas.create_line(*pts, fill=color, width=w, smooth=True, capstyle=tk.ROUND))
        ids.append(canvas.create_line(*pt(-5.2, 2.8), *pt(5.2, 2.8), fill=color, width=w, capstyle=tk.ROUND))
        ids.append(canvas.create_arc(*pt(-1.8, 3.2), *pt(1.8, 6.2), start=180, extent=180, style=tk.ARC, outline=color, width=w))

    elif name == "clipboard":
        # Minimalist clipboard with top clip
        ids.append(
            canvas.create_line(
                *pt(-2.2, -4.6), *pt(-4.6, -4.6), *pt(-4.6, 5.6),
                *pt(4.6, 5.6), *pt(4.6, -4.6), *pt(2.2, -4.6),
                fill=color, width=w, capstyle=tk.ROUND, joinstyle=tk.ROUND,
            )
        )
        ids.append(
            canvas.create_rectangle(
                *pt(-2.2, -6.0), *pt(2.2, -3.4),
                outline=color, width=w, fill="",
            )
        )
        ids.append(canvas.create_line(*pt(-2.2, 0.2), *pt(2.2, 0.2), fill=color, width=w, capstyle=tk.ROUND))
        ids.append(canvas.create_line(*pt(-2.2, 2.8), *pt(1.2, 2.8), fill=color, width=w, capstyle=tk.ROUND))

    elif name == "trash":
        # Crisp minimalist trash can
        ids.append(canvas.create_line(*pt(-5.0, -3.4), *pt(5.0, -3.4), fill=color, width=w, capstyle=tk.ROUND))
        ids.append(canvas.create_line(*pt(-2.0, -3.4), *pt(-2.0, -5.2), *pt(2.0, -5.2), *pt(2.0, -3.4), fill=color, width=w, joinstyle=tk.ROUND))
        ids.append(
            canvas.create_line(
                *pt(-3.8, -3.2), *pt(-3.2, 5.2), *pt(3.2, 5.2), *pt(3.8, -3.2),
                fill=color, width=w, capstyle=tk.ROUND, joinstyle=tk.ROUND,
            )
        )
        ids.append(canvas.create_line(*pt(-1.3, -0.8), *pt(-1.1, 2.8), fill=color, width=w, capstyle=tk.ROUND))
        ids.append(canvas.create_line(*pt(1.3, -0.8), *pt(1.1, 2.8), fill=color, width=w, capstyle=tk.ROUND))

    elif name == "paperclip":
        # Sleek angled paperclip
        pts = [
            *pt(3.2, -1.0), *pt(-1.6, 3.8), *pt(-3.6, 3.6), *pt(-4.0, 1.6),
            *pt(1.2, -3.6), *pt(3.4, -4.2), *pt(4.6, -2.2), *pt(-0.6, 3.0),
        ]
        ids.append(canvas.create_line(*pts, fill=color, width=w, smooth=True, capstyle=tk.ROUND))

    elif name == "send":
        # Clean upward arrow
        ids.append(canvas.create_line(*pt(0, 4.8), *pt(0, -4.6), fill=color, width=w + 0.3, capstyle=tk.ROUND))
        ids.append(
            canvas.create_line(
                *pt(-4.2, -0.8), *pt(0, -5.0), *pt(4.2, -0.8),
                fill=color, width=w + 0.3, capstyle=tk.ROUND, joinstyle=tk.ROUND,
            )
        )

    elif name == "stop":
        # Clean rounded stop square
        x1, y1 = pt(-3.6, -3.6)
        x2, y2 = pt(3.6, 3.6)
        ids.append(_draw_rounded_rect(canvas, x1, y1, x2, y2, r=2.0 * s, fill=color, outline=""))

    elif name == "chat":
        # Clean minimalist rounded speech bubble
        pts = [
            *pt(-4.8, -4.4), *pt(4.8, -4.4), *pt(5.4, -3.6),
            *pt(5.4, 2.2), *pt(4.8, 3.0), *pt(-1.0, 3.0),
            *pt(-4.4, 5.4), *pt(-3.8, 3.0), *pt(-4.8, 3.0),
            *pt(-5.4, 2.2), *pt(-5.4, -3.6), *pt(-4.8, -4.4),
        ]
        ids.append(canvas.create_line(*pts, fill=color, width=w, joinstyle=tk.ROUND, capstyle=tk.ROUND))
        ids.append(canvas.create_line(*pt(-2.4, -1.4), *pt(2.4, -1.4), fill=color, width=w, capstyle=tk.ROUND))
        ids.append(canvas.create_line(*pt(-2.4, 0.8), *pt(0.8, 0.8), fill=color, width=w, capstyle=tk.ROUND))

    elif name == "copy":
        # Minimalist stacked-squares copy icon
        ids.append(
            canvas.create_rectangle(
                *pt(-1.6, -1.6), *pt(4.8, 4.8),
                outline=color, width=w, fill="",
            )
        )
        ids.append(
            canvas.create_line(
                *pt(-1.6, 1.8), *pt(-4.8, 1.8), *pt(-4.8, -4.8),
                *pt(1.8, -4.8), *pt(1.8, -1.6),
                fill=color, width=w, joinstyle=tk.ROUND, capstyle=tk.ROUND,
            )
        )

    elif name == "check":
        # Clean checkmark icon (shown briefly after copying)
        ids.append(
            canvas.create_line(
                *pt(-4.4, 0.2), *pt(-1.2, 3.6), *pt(4.8, -3.6),
                fill=color, width=w + 0.2, capstyle=tk.ROUND, joinstyle=tk.ROUND,
            )
        )

    elif name == "file":
        # Minimalist document icon
        ids.append(
            canvas.create_line(
                *pt(-3.6, -5.2), *pt(1.0, -5.2), *pt(3.8, -2.4),
                *pt(3.8, 5.2), *pt(-3.6, 5.2), *pt(-3.6, -5.2),
                fill=color, width=w, joinstyle=tk.ROUND,
            )
        )
        ids.append(canvas.create_line(*pt(1.0, -5.2), *pt(1.0, -2.4), *pt(3.8, -2.4), fill=color, width=w, joinstyle=tk.ROUND))

    return ids


class IconButton(tk.Canvas):
    """Modern rounded vector-icon button that can also display clean text labels."""

    def __init__(
        self,
        parent: tk.Misc,
        icon: str,
        command: Callable[[], None],
        bg_parent: str,
        fill: str,
        hover_fill: str,
        fg: str,
        hover_fg: Optional[str] = None,
        width: int = 30,
        height: int = 28,
        radius: int = 10,
        icon_size: float = 13.0,
        text_label: str = "",
        text_width: Optional[int] = None,
        text_mode: bool = False,
        text_font=FONT_SMALL,
    ) -> None:
        init_w = (text_width or width) if (text_mode and text_label) else width
        super().__init__(
            parent,
            width=init_w,
            height=height,
            bg=bg_parent,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._icon = icon
        self._command = command
        self._fill = fill
        self._hover_fill = hover_fill
        self._fg = fg
        self._hover_fg = hover_fg or TEXT_MAIN
        self._icon_w = width
        self._text_w = text_width or width
        self._btn_w = init_w
        self._btn_h = height
        self._radius = radius
        self._icon_size = icon_size
        self._text_label = text_label
        self._text_mode = text_mode
        self._text_font = text_font
        self._hovered = False
        self._active = False
        self._underline_accent = TEXT_MAIN

        self._bg_id = _draw_rounded_rect(self, 1, 1, init_w - 1, height - 1, r=radius, fill=fill, outline="")
        self._underline_id = self.create_line(
            5, height - 2.0, max(6, init_w - 5), height - 2.0,
            fill=self._underline_accent, width=2.2, capstyle=tk.ROUND, state="hidden",
        )
        self._icon_ids: List[int] = []
        self._redraw_icon()

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _redraw_bg(self) -> None:
        self.delete(self._bg_id)
        fill = self._hover_fill if self._hovered else self._fill
        self._bg_id = _draw_rounded_rect(self, 1, 1, self._btn_w - 1, self._btn_h - 1, r=self._radius, fill=fill, outline="")
        self.tag_lower(self._bg_id)
        self._redraw_underline()

    def _redraw_underline(self) -> None:
        pad = 5 if self._btn_w >= 26 else 3
        self.coords(
            self._underline_id,
            pad, self._btn_h - 2.0, max(pad + 2, self._btn_w - pad), self._btn_h - 2.0,
        )
        self.itemconfigure(
            self._underline_id,
            fill=self._underline_accent,
            state="normal" if self._active else "hidden",
        )
        self.tag_raise(self._underline_id)

    def set_active(self, active: bool, accent: Optional[str] = None) -> None:
        self._active = active
        if accent is not None:
            self._underline_accent = accent
        self._redraw_underline()

    def _redraw_icon(self) -> None:
        for iid in self._icon_ids:
            self.delete(iid)
        col = self._hover_fg if self._hovered else self._fg
        if self._text_mode and self._text_label:
            self._icon_ids = [
                self.create_text(
                    self._btn_w / 2.0,
                    self._btn_h / 2.0,
                    text=self._text_label,
                    fill=col,
                    font=self._text_font,
                )
            ]
        else:
            self._icon_ids = draw_vector_icon(self, self._icon, self._btn_w / 2.0, self._btn_h / 2.0, col, self._icon_size)

    def _on_enter(self, _e: tk.Event) -> None:
        self._hovered = True
        self.itemconfigure(self._bg_id, fill=self._hover_fill)
        self._redraw_icon()

    def _on_leave(self, _e: tk.Event) -> None:
        self._hovered = False
        self.itemconfigure(self._bg_id, fill=self._fill)
        self._redraw_icon()

    def _on_click(self, _e: tk.Event) -> None:
        self._command()

    def set_icon(self, icon: str) -> None:
        self._icon = icon
        self._redraw_icon()

    def set_text_label(self, label: str) -> None:
        self._text_label = label
        if self._text_mode:
            self._redraw_icon()

    def set_text_mode(self, enabled: bool) -> None:
        self._text_mode = enabled
        new_w = self._text_w if (enabled and self._text_label) else self._icon_w
        if new_w != self._btn_w:
            self._btn_w = new_w
            self.configure(width=new_w)
            self._redraw_bg()
        self._redraw_icon()
        self._redraw_underline()

    def set_colors(
        self,
        fill: str,
        hover_fill: str,
        fg: Optional[str] = None,
        hover_fg: Optional[str] = None,
    ) -> None:
        self._fill = fill
        self._hover_fill = hover_fill
        if fg is not None:
            self._fg = fg
        if hover_fg is not None:
            self._hover_fg = hover_fg
        self.itemconfigure(self._bg_id, fill=hover_fill if self._hovered else fill)
        self._redraw_icon()

    def set_fade(self, alpha: float, bg_surface: str) -> None:
        """Smoothly blend this button's fill, icon, and active underline against bg_surface."""
        u = max(0.0, min(1.0, float(alpha)))
        target_bg = self._hover_fill if self._hovered else self._fill
        target_fg = self._hover_fg if self._hovered else self._fg
        self.itemconfigure(self._bg_id, fill=_lerp_hex(bg_surface, target_bg, u))
        if self._active:
            self.itemconfigure(self._underline_id, fill=_lerp_hex(bg_surface, self._underline_accent, u))
        fg_col = _lerp_hex(bg_surface, target_fg, u)
        for iid in self._icon_ids:
            try:
                itype = self.type(iid)
                if itype in ("line", "text", "polygon"):
                    self.itemconfigure(iid, fill=fg_col)
                elif itype in ("oval", "rectangle", "arc"):
                    if str(self.itemcget(iid, "fill") or ""):
                        self.itemconfigure(iid, fill=fg_col)
                    if str(self.itemcget(iid, "outline") or ""):
                        self.itemconfigure(iid, outline=fg_col)
            except Exception:
                pass


class SlimScrollbar(tk.Canvas):
    """Sleek dark-themed rounded scrollbar that pairs with any scrollable tk.Canvas."""

    def __init__(self, parent: tk.Misc, canvas: tk.Canvas, bg: str = BG_PANEL, width: int = 8) -> None:
        super().__init__(parent, width=width, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._target = canvas
        self._bar_w = width
        self._first = 0.0
        self._last = 1.0
        self._hovered = False
        self._dragging = False
        self._drag_offset = 0.0
        self._thumb_color = "#30363D"
        self._thumb_hover = "#4B5563"

        self._thumb_id = _draw_rounded_rect(self, 1, 2, width - 1, 20, r=3, fill=self._thumb_color, outline="")
        self._target.configure(yscrollcommand=self.set)

        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    def set(self, first: str | float, last: str | float) -> None:
        self._first = float(first)
        self._last = float(last)
        self._redraw()

    def set_accent(self, accent: str) -> None:
        self._thumb_hover = accent
        self._redraw()

    def _set_hover(self, state: bool) -> None:
        self._hovered = state
        self._redraw()

    def _redraw(self) -> None:
        h = max(20, self.winfo_height())
        if self._last - self._first >= 0.999:
            self.itemconfigure(self._thumb_id, state="hidden")
            return
        self.itemconfigure(self._thumb_id, state="normal")
        y1 = max(2.0, self._first * (h - 4) + 2)
        y2 = min(h - 2.0, max(y1 + 22.0, self._last * (h - 4) + 2))
        if y2 > h - 2.0:
            y2 = h - 2.0
            y1 = max(2.0, y2 - 22.0)
        x1, x2 = 1.5, self._bar_w - 1.5
        r = 2.5
        pts = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        self.coords(self._thumb_id, *pts)
        col = self._thumb_hover if (self._hovered or self._dragging) else self._thumb_color
        self.itemconfigure(self._thumb_id, fill=col)

    def _on_press(self, event: tk.Event) -> None:
        h = max(20, self.winfo_height())
        y1 = self._first * h
        y2 = self._last * h
        if y1 <= event.y <= y2:
            self._dragging = True
            self._drag_offset = event.y - y1
        else:
            frac = max(0.0, min(1.0, (event.y - (y2 - y1) / 2.0) / h))
            self._target.yview_moveto(frac)
        self._redraw()

    def _on_drag(self, event: tk.Event) -> None:
        if not self._dragging:
            return
        h = max(20, self.winfo_height())
        frac = max(0.0, min(1.0, (event.y - self._drag_offset) / h))
        self._target.yview_moveto(frac)

    def _on_release(self, _event: tk.Event) -> None:
        self._dragging = False
        self._redraw()


class VolumeSlider(tk.Frame):
    """Sleek modern volume bar with clickable Mute toggle, draggable track, and % readout."""

    def __init__(
        self,
        parent: tk.Misc,
        initial_volume: int,
        accent: str,
        bg: str = BG_CARD,
        on_change: Optional[Callable[[int], None]] = None,
        on_preview: Optional[Callable[[int], None]] = None,
    ) -> None:
        super().__init__(parent, bg=bg)
        self._vol = max(0, min(100, int(initial_volume)))
        self._last_nonzero = self._vol if self._vol > 0 else 70
        self._accent = accent
        self._on_change = on_change
        self._on_preview = on_preview

        self._mute_btn = PillButton(
            self,
            text="Mute" if self._vol == 0 else "Sound",
            command=self._toggle_mute,
            bg_parent=bg,
            fill=BG_PANEL,
            hover_fill=BG_CARD_HOVER,
            fg=TEXT_MUTED if self._vol == 0 else TEXT_MAIN,
            width=50,
            height=24,
            radius=9,
            font=("Segoe UI", 8),
        )
        self._mute_btn.pack(side="left", padx=(0, 8))

        self._bar = tk.Canvas(self, width=180, height=22, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._bar.pack(side="left", fill="x", expand=True)

        self._pct_lbl = tk.Label(self, text=f"{self._vol}%", fg=TEXT_SUB, bg=bg, font=("Consolas", 9), width=5, anchor="e")
        self._pct_lbl.pack(side="right", padx=(8, 0))

        self._track_bg = self._bar.create_line(8, 11, 172, 11, fill="#30363D", width=6, capstyle=tk.ROUND)
        self._track_fill = self._bar.create_line(8, 11, 40, 11, fill=accent, width=6, capstyle=tk.ROUND)
        self._knob = self._bar.create_oval(34, 5, 46, 17, fill="#F0F6FC", outline="")

        self._bar.bind("<Configure>", lambda _e: self._redraw())
        self._bar.bind("<Button-1>", self._on_drag)
        self._bar.bind("<B1-Motion>", self._on_drag)
        self._bar.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

    def get_volume(self) -> int:
        return self._vol

    def set_accent(self, accent: str) -> None:
        self._accent = accent
        self._redraw()

    def _toggle_mute(self) -> None:
        if self._vol > 0:
            self._last_nonzero = self._vol
            self._vol = 0
        else:
            self._vol = self._last_nonzero
        self._redraw()
        if self._on_change:
            self._on_change(self._vol)
        if self._vol > 0:
            if self._on_preview:
                self._on_preview(self._vol)
            else:
                play_notification_sound(self._vol)

    def _on_drag(self, event: tk.Event) -> None:
        w = max(40, self._bar.winfo_width())
        pad = 8
        frac = max(0.0, min(1.0, (event.x - pad) / max(1, w - 2 * pad)))
        self._vol = int(round(frac * 100))
        if self._vol > 0:
            self._last_nonzero = self._vol
        self._redraw()

    def _on_release(self, _event: tk.Event) -> None:
        if self._on_change:
            self._on_change(self._vol)
        if self._vol > 0:
            if self._on_preview:
                self._on_preview(self._vol)
            else:
                play_notification_sound(self._vol)

    def _redraw(self) -> None:
        w = max(40, self._bar.winfo_width())
        pad = 8
        usable = max(10, w - 2 * pad)
        knob_x = pad + (self._vol / 100.0) * usable

        # Update background track and active fill line
        self._bar.coords(self._track_bg, pad, 11, w - pad, 11)
        fill_end = max(pad + 1, knob_x)
        self._bar.coords(self._track_fill, pad, 11, fill_end, 11)
        self._bar.itemconfigure(
            self._track_fill,
            fill="#4B5563" if self._vol == 0 else self._accent,
            state="hidden" if self._vol == 0 else "normal",
        )
        self._bar.coords(self._knob, knob_x - 6, 5, knob_x + 6, 17)

        self._pct_lbl.configure(text="Muted" if self._vol == 0 else f"{self._vol}%")
        self._mute_btn.set_text("Muted" if self._vol == 0 else "Sound")
        self._mute_btn.set_colors(BG_PANEL, BG_CARD_HOVER, TEXT_MUTED if self._vol == 0 else TEXT_MAIN)


class RoundedBubble(tk.Canvas):
    """Smoothly rounded AI chat message bubble with one-click copy & right-click copy."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        bg_parent: str,
        fill: str,
        fg: str,
        role_text: Optional[str] = None,
        role_fg: Optional[str] = None,
        on_copy: Optional[Callable[[str], None]] = None,
        show_copy_btn: bool = False,
        text_mode: bool = False,
        max_width: int = 250,
        radius: int = 16,
        pad_x: int = 14,
        pad_y: int = 9,
    ) -> None:
        super().__init__(parent, bg=bg_parent, highlightthickness=0, bd=0)
        self._text = text
        self._on_copy = on_copy
        self._role_id: Optional[int] = None
        self._copy_btn: Optional[IconButton] = None
        self._copy_reset_id: Optional[str] = None

        y_cursor = pad_y
        if role_text:
            self._role_id = self.create_text(
                pad_x,
                y_cursor,
                text=role_text,
                anchor="nw",
                fill=role_fg or fg,
                font=FONT_MICRO,
            )
            rb = self.bbox(self._role_id)
            y_cursor = (rb[3] + 4) if rb else (y_cursor + 15)

        self._text_id = self.create_text(
            pad_x,
            y_cursor,
            text=text,
            anchor="nw",
            fill=fg,
            font=FONT_UI,
            width=max_width,
        )

        # Compute tight bounding box for both role label and message text
        tb = self.bbox(self._text_id)
        rb = self.bbox(self._role_id) if self._role_id else None
        min_w = (126 if text_mode else 110) if show_copy_btn else 44
        right = max(tb[2] if tb else pad_x + 40, (rb[2] + (48 if text_mode else 28)) if rb else 0) + pad_x
        bottom = (tb[3] if tb else y_cursor + 18) + pad_y
        w = max(min_w, int(right))
        h = max(32, int(bottom))

        self.configure(width=w, height=h)
        self._bg_id = _draw_rounded_rect(self, 1, 1, w - 1, h - 1, r=radius, fill=fill, outline="")
        self.tag_lower(self._bg_id)

        if show_copy_btn and on_copy is not None:
            self._copy_btn = IconButton(
                self,
                icon="copy",
                command=self._do_copy,
                bg_parent=fill,
                fill=fill,
                hover_fill=BG_CARD_HOVER,
                fg=TEXT_MUTED,
                hover_fg=TEXT_MAIN,
                width=20,
                height=20,
                radius=6,
                icon_size=10.0,
                text_label="Copy",
                text_width=38,
                text_mode=text_mode,
                text_font=("Segoe UI", 7),
            )
            self.create_window(w - 10, pad_y + 6, window=self._copy_btn, anchor="e")

        # Right-click or double-click anywhere on bubble copies full text
        if on_copy is not None:
            self.bind("<Button-3>", lambda _e: self._do_copy())
            self.bind("<Double-Button-1>", lambda _e: self._do_copy())
        self.bind("<Destroy>", self._on_destroy)

    def _on_destroy(self, _e: Optional[tk.Event] = None) -> None:
        if self._copy_reset_id is not None:
            try:
                self.after_cancel(self._copy_reset_id)
            except Exception:
                pass
            self._copy_reset_id = None

    def _do_copy(self) -> None:
        if self._on_copy:
            self._on_copy(self._text)
        if self._copy_btn is not None:
            if self._copy_reset_id is not None:
                try:
                    self.after_cancel(self._copy_reset_id)
                except Exception:
                    pass
            self._copy_btn.set_icon("check")
            self._copy_btn.set_text_label("Copied")
            self._copy_btn.set_colors(self._copy_btn._fill, BG_CARD_HOVER, STATUS_WORK, STATUS_WORK)
            self._copy_reset_id = self.after(1200, self._reset_copy_icon)

    def _reset_copy_icon(self) -> None:
        self._copy_reset_id = None
        if not self.winfo_exists():
            return
        if self._copy_btn is not None and self._copy_btn.winfo_exists():
            self._copy_btn.set_icon("copy")
            self._copy_btn.set_text_label("Copy")
            self._copy_btn.set_colors(self._copy_btn._fill, BG_CARD_HOVER, TEXT_MUTED, TEXT_MAIN)

    def set_text_mode(self, enabled: bool) -> None:
        if self._copy_btn is not None:
            self._copy_btn.set_text_mode(enabled)

    def set_fill(self, fill: str) -> None:
        self.itemconfigure(self._bg_id, fill=fill)

    def set_role_color(self, color: str) -> None:
        if self._role_id is not None:
            self.itemconfigure(self._role_id, fill=color)


class TaskbarWidget:
    """Floating bottom-right pill widget with an AI-chat popup and scrollable Settings view."""

    DOCK_W = 128
    DOCK_H = 38
    MENU_W = 392
    MENU_W_DEFAULT = 392
    MENU_W_BROWSER = 480
    MENU_H = 510

    def __init__(
        self,
        root: tk.Tk,
        config: AgentConfig,
        store: LocalStore,
        on_submit: Callable[[str, Optional[str]], bool],
        on_cancel: Callable[[], None],
        on_config_changed: Callable[[], None],
        on_quit: Callable[[], None],
        on_notify: Optional[Callable[[str, str], None]] = None,
        on_clear_chat: Optional[Callable[[], None]] = None,
        plugin_manager=None,
    ) -> None:
        self.root = root
        self.config = config
        self.store = store
        self.on_submit = on_submit
        self.on_cancel = on_cancel
        self.on_config_changed = on_config_changed
        self.on_quit = on_quit
        self.on_notify = on_notify
        self.on_clear_chat = on_clear_chat
        self.plugin_manager = plugin_manager

        # Resolve popup size preset (small/medium/big) and clamp gracefully to screen size
        def_w, br_w, preset_h = self._resolve_popup_dimensions(getattr(self.config, "popup_size", "small"))
        self.MENU_W_DEFAULT = def_w
        self.MENU_W_BROWSER = br_w
        self.MENU_W = def_w
        self.menu_h = preset_h

        self._menu_open = False
        self._menu_animating = False
        self._menu_closing = False
        self._menu_anim_timer: Optional[str] = None
        self._menu_target_pos: Tuple[int, int] = (0, 0)
        self._current_menu_w: int = self.MENU_W_DEFAULT
        self._current_menu_h: int = self.menu_h
        self._menu_alpha: float = 1.0
        self._resize_anim_timer: Optional[str] = None
        self._resize_animating: bool = False
        self._title_skeleton_active: bool = False
        self._dock_alpha: float = 0.0
        self._dock_anim_timer: Optional[str] = None
        self._dock_animating: bool = False
        self._startup_timers: List[str] = []
        self._app_closing: bool = False
        self._pinned = False
        self._active_view: str = "chat"  # "chat" | "browser" | "settings" | "reminders" | "clipboard"
        self._editing_rem_id: Optional[str] = None
        self._attached_file: Optional[str] = None
        self._dock_hovered = False
        self._placeholder_active = True
        self._last_agent_reply: str = ""

        self._open_timer: Optional[str] = None
        self._close_timer: Optional[str] = None
        self._browser_hover_timer: Optional[str] = None
        self._pulse_timer: Optional[str] = None
        self._pulse_phase: bool = False
        self._rgb_timer: Optional[str] = None
        self._rgb_hue: float = 0.0
        self._track_timer: Optional[str] = None
        self._last_dock_pos: Optional[Tuple[int, int]] = None

        self._history: List[str] = []
        self._history_idx: int = -1
        self._state: str = "idle"
        self._user_bubbles: List[RoundedBubble] = []
        self._agent_bubbles: List[RoundedBubble] = []
        self._swatch_cards: Dict[str, tk.Frame] = {}
        self._ui_mode_cards: Dict[str, tk.Frame] = {}
        self._popup_size_cards: Dict[str, tk.Frame] = {}
        self._trans_speed_cards: Dict[int, tk.Frame] = {}
        self._hotkey_cards: Dict[str, tk.Frame] = {}
        self._rec_dur_cards: Dict[int, tk.Frame] = {}
        self._replay_fps_cards: Dict[int, tk.Frame] = {}
        self._mode_cards: Dict[str, tk.Frame] = {}
        self._toggles: List[ToggleSwitch] = []
        self._scrollbars: List[SlimScrollbar] = []

        self._set_surface_globals(getattr(self.config, "ui_mode", "dark"))
        self._build_dock()
        self._build_menu()
        self._apply_theme_to_ui()
        if getattr(self.config, "rgb_mode", False):
            self._start_rgb_loop()
        # Position at bottom-right BEFORE showing, then smoothly fade + glide in
        self._animate_dock_appear()
        # Re-anchor once Explorer/DPI settles on Windows startup
        self._startup_timers = [
            self.root.after(420, lambda: self._sync_to_taskbar(force=True)),
            self.root.after(1000, lambda: self._sync_to_taskbar(force=True)),
        ]
        self._start_taskbar_tracker()

    # ------------------------------------------------------------------
    # Dynamic Theme Helpers
    # ------------------------------------------------------------------

    @property
    def _accent(self) -> str:
        return str(self.config.get_palette()["primary"])

    @property
    def _accent_mid(self) -> str:
        return str(self.config.get_palette()["mid"])

    @property
    def _accent_light(self) -> str:
        return str(self.config.get_palette()["light"])

    @property
    def _bubble_user(self) -> str:
        return str(self.config.get_palette()["bubble"])

    @property
    def _btn_fg(self) -> str:
        return str(self.config.get_palette()["btn_fg"])

    # ------------------------------------------------------------------
    # Floating Rounded Pill Dock
    # ------------------------------------------------------------------

    def _build_dock(self) -> None:
        self.dock = self.root
        self.dock.overrideredirect(True)
        self.dock.attributes("-topmost", True)
        self.dock.configure(bg=TRANSPARENT_KEY)
        try:
            self.dock.wm_attributes("-transparentcolor", TRANSPARENT_KEY)
        except tk.TclError:
            pass

        self._dock_canvas = tk.Canvas(
            self.dock,
            width=self.DOCK_W,
            height=self.DOCK_H,
            bg=TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._dock_canvas.pack(fill="both", expand=True)

        self._pill_bg = _draw_rounded_rect(
            self._dock_canvas,
            2, 2, self.DOCK_W - 2, self.DOCK_H - 2,
            r=16,
            fill=BG_DOCK,
            outline=BORDER_SUBTLE,
            width=1.4,
        )

        # Curved mini cursor icon (borderless, matches floating cursor)
        ox, oy, s = 15.0, 9.5, 0.82
        raw_icon = [
            (0.0, 0.0), (0.2, 2.5), (0.8, 12.5), (2.0, 21.5),
            (4.6, 22.2), (7.8, 18.2), (10.8, 16.4), (16.8, 15.6),
            (19.6, 13.8), (18.2, 11.2), (10.5, 5.4), (2.4, 0.4),
        ]
        sheen_icon = [
            (2.2, 2.8), (2.6, 10.2), (3.6, 16.5), (5.4, 15.0),
            (6.8, 11.4), (11.6, 10.6), (7.4, 6.2),
        ]
        icon_shadow = [c for px, py in raw_icon for c in (ox + 1.0 + px * s, oy + 1.4 + py * s)]
        icon_body = [c for px, py in raw_icon for c in (ox + px * s, oy + py * s)]
        icon_sheen = [c for px, py in sheen_icon for c in (ox + px * s, oy + py * s)]

        self._dock_canvas.create_polygon(icon_shadow, fill="#020617", outline="", smooth=True, splinesteps=28)
        self._dock_icon_body = self._dock_canvas.create_polygon(
            icon_body, fill=self._accent, outline="", smooth=True, splinesteps=28
        )
        self._dock_icon_sheen = self._dock_canvas.create_polygon(
            icon_sheen, fill=self._accent_light, outline="", smooth=True, splinesteps=20
        )

        self._dock_text = self._dock_canvas.create_text(
            38, self.DOCK_H // 2,
            text="Vector",
            anchor="w",
            fill=TEXT_MAIN,
            font=FONT_UI_BOLD,
        )

        self._status_ring = self._dock_canvas.create_oval(
            self.DOCK_W - 24, self.DOCK_H // 2 - 6,
            self.DOCK_W - 12, self.DOCK_H // 2 + 6,
            fill="",
            outline=self._accent,
            width=1,
            state="hidden",
        )
        self._status_dot = self._dock_canvas.create_oval(
            self.DOCK_W - 22, self.DOCK_H // 2 - 4,
            self.DOCK_W - 14, self.DOCK_H // 2 + 4,
            fill=self._accent,
            outline="",
        )

        self._dock_canvas.bind("<Enter>", self._on_dock_enter)
        self._dock_canvas.bind("<Leave>", self._on_dock_leave)
        self._dock_canvas.bind("<Button-1>", self._on_dock_click)

        self.dock.update_idletasks()
        win32_utils.make_window_toolwindow(
            int(self.dock.winfo_id()),
            transparent_rgb=(1, 2, 3),
            alpha=0.0,
        )

    def _refresh_dock_visuals(self) -> None:
        if self._dock_hovered or self._menu_open:
            self._dock_canvas.itemconfigure(self._pill_bg, fill=BG_DOCK_HOVER, outline=self._accent)
        else:
            self._dock_canvas.itemconfigure(self._pill_bg, fill=BG_DOCK, outline=BORDER_SUBTLE)

    # ------------------------------------------------------------------
    # Popup Window: Header + Chat View + Scrollable Settings View
    # ------------------------------------------------------------------

    def _build_menu(self) -> None:
        self.menu = tk.Toplevel(self.root)
        self.menu.overrideredirect(True)
        self.menu.attributes("-topmost", True)
        self.menu.configure(bg=BG_PANEL)
        self.menu.withdraw()

        self._container = tk.Frame(self.menu, bg=BG_PANEL)
        self._container.pack(fill="both", expand=True)

        # Clean minimalist top bar
        header = tk.Frame(self._container, bg=BG_HEADER, height=48)
        header.pack(side="top", fill="x")
        header.pack_propagate(False)

        txt_mode = self.config.use_text_labels

        # Pack right-side navigation container FIRST so nav buttons (including Clear Chat)
        # can never be compressed or clipped on Small (392px) at any Windows DPI scaling.
        self._right_h = tk.Frame(header, bg=BG_HEADER)
        self._right_h.pack(side="right", padx=(2, 8), pady=11)

        self._nav_bar = tk.Frame(self._right_h, bg=BG_HEADER)
        self._nav_bar.pack(side="right")

        self._quit_btn = IconButton(
            self._nav_bar, "close", self.on_quit,
            bg_parent=BG_HEADER, fill=BG_HEADER, hover_fill="#2E151B",
            fg=TEXT_MUTED, hover_fg=STATUS_ERR, width=24, height=24, radius=8, icon_size=10.5,
            text_label="Quit", text_width=34, text_mode=txt_mode, text_font=("Segoe UI", 8),
        )
        self._quit_btn.pack(side="right", padx=(2, 0))

        self._settings_btn = IconButton(
            self._nav_bar, "sliders", lambda: self._switch_view("settings"),
            bg_parent=BG_HEADER, fill=BG_HEADER, hover_fill=BG_CARD,
            fg=TEXT_MUTED, hover_fg=TEXT_MAIN, width=24, height=24, radius=8, icon_size=11.5,
            text_label="Prefs", text_width=38, text_mode=txt_mode, text_font=("Segoe UI", 8),
        )
        self._settings_btn.pack(side="right", padx=1)

        self._reminders_btn = IconButton(
            self._nav_bar, "bell", lambda: self._switch_view("reminders"),
            bg_parent=BG_HEADER, fill=BG_HEADER, hover_fill=BG_CARD,
            fg=TEXT_MUTED, hover_fg=TEXT_MAIN, width=24, height=24, radius=8, icon_size=11.5,
            text_label="Remind", text_width=46, text_mode=txt_mode, text_font=("Segoe UI", 8),
        )
        self._reminders_btn.pack(side="right", padx=1)

        self._clipboard_btn = IconButton(
            self._nav_bar, "clipboard", lambda: self._switch_view("clipboard"),
            bg_parent=BG_HEADER, fill=BG_HEADER, hover_fill=BG_CARD,
            fg=TEXT_MUTED, hover_fg=TEXT_MAIN, width=24, height=24, radius=8, icon_size=11.5,
            text_label="Clips", text_width=36, text_mode=txt_mode, text_font=("Segoe UI", 8),
        )
        self._clipboard_btn.pack(side="right", padx=1)

        self._browser_btn = IconButton(
            self._nav_bar, "globe", lambda: self._switch_view("browser"),
            bg_parent=BG_HEADER, fill=BG_HEADER, hover_fill=BG_CARD,
            fg=TEXT_MUTED, hover_fg=TEXT_MAIN, width=24, height=24, radius=8, icon_size=11.5,
            text_label="Web", text_width=32, text_mode=txt_mode, text_font=("Segoe UI", 8),
        )
        self._browser_btn.pack(side="right", padx=1)

        self._chat_btn = IconButton(
            self._nav_bar, "chat", lambda: self._switch_view("chat"),
            bg_parent=BG_HEADER, fill=BG_CARD, hover_fill=BG_CARD_HOVER,
            fg=self._accent, hover_fg=self._accent, width=24, height=24, radius=8, icon_size=11.5,
            text_label="Chat", text_width=34, text_mode=txt_mode, text_font=("Segoe UI Semibold", 8),
        )
        self._chat_btn.pack(side="right", padx=1)

        self._clear_chat_btn = IconButton(
            self._nav_bar, "trash", self.clear_chat,
            bg_parent=BG_HEADER, fill=BG_HEADER, hover_fill="#2E151B",
            fg=TEXT_MUTED, hover_fg=STATUS_ERR, width=24, height=24, radius=8, icon_size=11.0,
            text_label="Clear", text_width=36, text_mode=txt_mode, text_font=("Segoe UI", 8),
        )
        self._clear_chat_btn.pack(side="right", padx=(0, 2))

        self._all_nav_btns = (
            self._clear_chat_btn,
            self._chat_btn,
            self._browser_btn,
            self._clipboard_btn,
            self._reminders_btn,
            self._settings_btn,
            self._quit_btn,
        )

        # Sleek skeleton placeholder replacing all 7 header icons during transitions & resizes
        self._nav_skeleton = tk.Canvas(
            self._right_h,
            width=184,
            height=24,
            bg=BG_HEADER,
            highlightthickness=0,
            bd=0,
        )
        self._nav_skel_ids: List[int] = []
        for idx in range(7):
            x1 = 2 + idx * 26
            self._nav_skel_ids.append(
                _draw_rounded_rect(self._nav_skeleton, x1, 2, x1 + 22, 22, r=7, fill=BG_CARD, outline="")
            )

        left_h = tk.Frame(header, bg=BG_HEADER)
        left_h.pack(side="left", padx=(10, 2), pady=10)

        self._title_lbl = tk.Label(
            left_h,
            text="Vector",
            fg=TEXT_MAIN,
            bg=BG_HEADER,
            font=FONT_TITLE,
        )
        self._title_lbl.pack(side="left")

        # Measure '● Working' at live DPI so the fixed status pill never clips on either side
        try:
            _pill_font = tkfont.Font(root=self.root, family="Segoe UI Semibold", size=8)
            self._status_pill_w = max(72, int(_pill_font.measure("● Working")) + 16)
            self._status_pill_h = max(21, int(_pill_font.metrics("linespace")) + 6)
        except Exception:
            self._status_pill_w = 76
            self._status_pill_h = 22
        self._header_skel_w = 68 + self._status_pill_w

        # Sleek rounded skeleton placeholder covering BOTH the tab title and status pill during transitions
        self._title_skeleton = tk.Canvas(
            left_h,
            width=self._header_skel_w,
            height=self._status_pill_h,
            bg=BG_HEADER,
            highlightthickness=0,
            bd=0,
        )
        _sh = self._status_pill_h
        self._title_skel_bg = _draw_rounded_rect(
            self._title_skeleton, 1, 2, 61, _sh - 2, r=7, fill=BG_CARD, outline=""
        )
        self._title_skel_bar = _draw_rounded_rect(
            self._title_skeleton, 9, _sh // 2 - 3, 40, _sh // 2 + 3, r=3, fill=BG_CARD_HOVER, outline=""
        )
        self._status_skel_bg = _draw_rounded_rect(
            self._title_skeleton, 68, 1, self._header_skel_w - 1, _sh - 1, r=8, fill=BG_CARD, outline=""
        )
        self._status_skel_dot = self._title_skeleton.create_oval(
            77, _sh // 2 - 3, 83, _sh // 2 + 3, fill=BG_CARD_HOVER, outline=""
        )
        self._status_skel_bar = _draw_rounded_rect(
            self._title_skeleton, 88, _sh // 2 - 3, self._header_skel_w - 10, _sh // 2 + 3, r=3, fill=BG_CARD_HOVER, outline=""
        )

        # Fixed-width status pill (DPI-measured) so 'Idle' <-> 'Working' never clips or shifts header buttons
        self._status_pill = tk.Frame(left_h, bg=BG_CARD, width=self._status_pill_w, height=self._status_pill_h)
        self._status_pill.pack(side="left", padx=(5, 0))
        self._status_pill.pack_propagate(False)
        self._status_inner = tk.Frame(self._status_pill, bg=BG_CARD)
        self._status_inner.place(relx=0.5, rely=0.5, anchor="center")
        self._status_dot_lbl = tk.Label(
            self._status_inner,
            text="●",
            fg=self._accent,
            bg=BG_CARD,
            font=("Segoe UI Semibold", 8),
        )
        self._status_dot_lbl.pack(side="left", padx=(0, 3))
        self._status_text_lbl = tk.Label(
            self._status_inner,
            text="Idle",
            fg=TEXT_MAIN,
            bg=BG_CARD,
            font=("Segoe UI Semibold", 8),
        )
        self._status_text_lbl.pack(side="left")
        for _w in (self._status_pill, self._status_inner, self._status_dot_lbl, self._status_text_lbl):
            _w.bind("<Button-1>", self._on_status_pill_click)

        tk.Frame(self._container, bg=BORDER_SUBTLE, height=1).pack(side="top", fill="x")

        # Body stack
        self._body = tk.Frame(self._container, bg=BG_PANEL)
        self._body.pack(side="top", fill="both", expand=True)

        self._transition_canvas = tk.Canvas(self._body, bg=BG_PANEL, highlightthickness=0, bd=0)

        self._chat_view = tk.Frame(self._body, bg=BG_PANEL)
        self._settings_view = tk.Frame(self._body, bg=BG_PANEL)
        self._reminders_view = tk.Frame(self._body, bg=BG_PANEL)
        self._clipboard_view = tk.Frame(self._body, bg=BG_PANEL)

        from browser_app import EmbeddedChromiumView

        self._browser_view = EmbeddedChromiumView(
            self._body,
            bg_panel=BG_PANEL,
            bg_card=BG_CARD,
            border=BORDER_SUBTLE,
            text_main=TEXT_MAIN,
            text_muted=TEXT_MUTED,
            accent=self._accent,
        )

        self._build_chat_view(self._chat_view)
        self._build_settings_view(self._settings_view)
        self._build_reminders_view(self._reminders_view)
        self._build_clipboard_view(self._clipboard_view)

        self._chat_view.pack(fill="both", expand=True)

        self.menu.bind("<Enter>", self._on_menu_enter)
        self.menu.bind("<Leave>", self._on_any_leave)

        self.menu.update_idletasks()
        menu_hwnd = int(self.menu.winfo_id())
        win32_utils.make_window_toolwindow(menu_hwnd)

        # Solid BG_PANEL click-through veil positioned over self._body for true 60fps DWM element fades
        # without ever making self.menu translucent (zero desktop bleed-through / background color shift).
        self._body_veil = tk.Toplevel(self.root)
        self._body_veil.overrideredirect(True)
        self._body_veil.transient(self.menu)
        self._body_veil.attributes("-topmost", True)
        self._body_veil.configure(bg=BG_PANEL)
        self._body_veil.withdraw()
        self._body_veil.update_idletasks()
        self._body_veil_hwnd = int(self._body_veil.winfo_id())
        win32_utils.make_window_click_through(self._body_veil_hwnd, transparent_rgb=None)
        win32_utils.apply_win11_rounded_corners(self._body_veil_hwnd)
        self._body_veil_visible = False

        # Hardware-composited per-pixel-alpha radial accent glow overlay over self._body
        # Owned by self.menu via transient() so Win32 DWM guarantees it NEVER slips behind self.menu
        # when clicking, typing in chat, focusing, or unhovering.
        self._ambient_glow_win = tk.Toplevel(self.root)
        self._ambient_glow_win.overrideredirect(True)
        self._ambient_glow_win.transient(self.menu)
        self._ambient_glow_win.attributes("-topmost", True)
        self._ambient_glow_win.withdraw()
        self._ambient_glow_win.update_idletasks()
        self._ambient_glow_hwnd = int(self._ambient_glow_win.winfo_id())
        self._ambient_glow_visible = False
        self._ambient_glow_state: Optional[Tuple[int, int, int, int, Tuple[int, int, int], float]] = None
        self.menu.bind("<Unmap>", lambda _e: self._hide_ambient_glow(), add="+")

        # Load persisted conversation history or show a clean non-bubble welcome banner
        self._welcome_frame: Optional[tk.Frame] = None
        saved_msgs = self.store.list_chat()
        if saved_msgs:
            for m in saved_msgs[-40:]:
                self._append_bubble_ui(m.text, m.tag, persist=False)
        else:
            self._show_welcome_banner()

    # ------------------------------------------------------------------
    # Chat View (Bottom composer packed FIRST so it is ALWAYS visible!)
    # ------------------------------------------------------------------

    def _build_chat_view(self, parent: tk.Frame) -> None:
        # 1. BOTTOM ROUNDED COMPOSER (packed side="bottom" FIRST so it never gets clipped!)
        composer_wrap = tk.Frame(parent, bg=BG_PANEL)
        composer_wrap.pack(side="bottom", fill="x", padx=14, pady=(4, 14))

        comp_w = self.MENU_W - 28
        comp_h = 56
        self._composer_canvas = tk.Canvas(
            composer_wrap,
            width=comp_w,
            height=comp_h,
            bg=BG_PANEL,
            highlightthickness=0,
            bd=0,
        )
        self._composer_canvas.pack(fill="x")

        self._composer_bg = _draw_rounded_rect(
            self._composer_canvas,
            1, 1, comp_w - 1, comp_h - 1,
            r=20,
            fill=BG_INPUT,
            outline=BORDER_SUBTLE,
            width=1.4,
        )

        self._input_text = tk.Text(
            self._composer_canvas,
            height=2,
            bg=BG_INPUT,
            fg=TEXT_MUTED,
            insertbackground=self._accent,
            insertofftime=0,
            relief="flat",
            font=FONT_INPUT,
            wrap="word",
            bd=0,
            padx=2,
            pady=2,
        )
        self._set_placeholder()

        txt_mode = self.config.use_text_labels

        self._attach_btn = IconButton(
            self._composer_canvas,
            icon="paperclip",
            command=self._pick_document,
            bg_parent=BG_INPUT,
            fill=BG_INPUT,
            hover_fill=BG_CARD_HOVER,
            fg=TEXT_MUTED,
            hover_fg=TEXT_MAIN,
            width=30,
            height=30,
            radius=12,
            icon_size=13.0,
            text_label="File",
            text_width=34,
            text_mode=txt_mode,
            text_font=("Segoe UI", 8),
        )

        self._send_btn = IconButton(
            self._composer_canvas,
            icon="send",
            command=self._handle_submit,
            bg_parent=BG_INPUT,
            fill=self._accent,
            hover_fill=self._accent_mid,
            fg=self._btn_fg,
            hover_fg=self._btn_fg,
            width=34,
            height=34,
            radius=16,
            icon_size=13.5,
            text_label="Send",
            text_width=44,
            text_mode=txt_mode,
            text_font=("Segoe UI Semibold", 8),
        )

        self._attach_win_id = self._composer_canvas.create_window(
            10, comp_h // 2,
            window=self._attach_btn,
            anchor="w",
        )
        self._input_win_id = self._composer_canvas.create_window(
            44, comp_h // 2,
            window=self._input_text,
            anchor="w",
            width=comp_w - 96,
            height=36,
        )
        self._send_win_id = self._composer_canvas.create_window(
            comp_w - 11, comp_h // 2,
            window=self._send_btn,
            anchor="e",
        )

        def _resize_composer(event: tk.Event) -> None:
            w = max(140, event.width)
            h = comp_h
            r = 20
            pts = [
                1 + r, 1, w - 1 - r, 1, w - 1, 1, w - 1, 1 + r,
                w - 1, h - 1 - r, w - 1, h - 1, w - 1 - r, h - 1, 1 + r, h - 1,
                1, h - 1, 1, h - 1 - r, 1, 1 + r, 1, 1,
            ]
            self._composer_canvas.coords(self._composer_bg, *pts)
            self._composer_canvas.itemconfigure(self._input_win_id, width=max(60, w - 96))
            self._composer_canvas.coords(self._send_win_id, w - 11, h // 2)

        self._composer_canvas.bind("<Configure>", _resize_composer)

        # Attached document indicator bar (hidden until a file is attached)
        self._attach_bar = tk.Frame(parent, bg=BG_PANEL)
        self._attach_pill = tk.Frame(self._attach_bar, bg=BG_CARD, padx=10, pady=4)
        self._attach_pill.pack(side="left")
        self._attach_icon_cv = tk.Canvas(self._attach_pill, width=14, height=14, bg=BG_CARD, highlightthickness=0, bd=0)
        self._attach_icon_cv.pack(side="left", padx=(0, 6))
        draw_vector_icon(self._attach_icon_cv, "file", 7, 7, TEXT_SUB, 11.0)
        self._attach_lbl = tk.Label(self._attach_pill, text="", fg=TEXT_MAIN, bg=BG_CARD, font=("Segoe UI", 8))
        self._attach_lbl.pack(side="left")
        clr_att = IconButton(
            self._attach_pill, "close", self._clear_attachment,
            bg_parent=BG_CARD, fill=BG_CARD, hover_fill=BG_CARD_HOVER,
            fg=TEXT_MUTED, hover_fg=STATUS_ERR, width=18, height=18, radius=6, icon_size=8.5,
        )
        clr_att.pack(side="left", padx=(6, 0))

        self._input_text.bind("<FocusIn>", self._on_input_focus_in)
        self._input_text.bind("<FocusOut>", self._on_input_focus_out)
        self._input_text.bind("<Return>", self._on_input_return)
        self._input_text.bind("<Tab>", self._on_input_tab)
        self._input_text.bind("<KeyRelease>", self._on_input_key_release)
        self._input_text.bind("<Up>", self._history_prev)
        self._input_text.bind("<Down>", self._history_next)
        self._input_text.bind("<Escape>", self._on_input_escape)

        # 2. SCROLLABLE CHAT FEED (with slim side scrollbar)
        feed_outer = tk.Frame(parent, bg=BG_PANEL)
        feed_outer.pack(side="top", fill="both", expand=True, padx=(10, 4), pady=(8, 4))

        self._chat_canvas = tk.Canvas(
            feed_outer,
            bg=BG_PANEL,
            highlightthickness=0,
            bd=0,
        )
        self._chat_scroll = SlimScrollbar(feed_outer, self._chat_canvas, bg=BG_PANEL)
        self._chat_scroll.pack(side="right", fill="y", padx=(2, 0))
        self._scrollbars.append(self._chat_scroll)
        self._chat_canvas.pack(side="left", fill="both", expand=True)

        self._messages_frame = tk.Frame(self._chat_canvas, bg=BG_PANEL)
        self._chat_win_id = self._chat_canvas.create_window(
            (0, 0), window=self._messages_frame, anchor="nw"
        )

        self._messages_frame.bind(
            "<Configure>",
            lambda _e: self._chat_canvas.configure(scrollregion=self._chat_canvas.bbox("all")),
        )
        self._chat_canvas.bind(
            "<Configure>",
            lambda e: self._chat_canvas.itemconfigure(self._chat_win_id, width=e.width),
        )
        self._chat_canvas.bind("<MouseWheel>", self._on_chat_mousewheel)
        self._messages_frame.bind("<MouseWheel>", self._on_chat_mousewheel)

        # 3. COMPACT SLASH COMMAND POPUP (shows top 7 key commands with usage skeletons, filters live)
        self._slash_commands: List[Tuple[str, bool, str]] = [
            ("/clear", False, "Clear chat & reset context"),
            ("/browser", True, "[url | query]  (Chromium browser)"),
            ("/speedtest", False, "Run internet speed test"),
            ("/search", True, "<query>  (live web search)"),
            ("/record", True, "[secs]  (record screen)"),
            ("/record playback", True, "[secs|on|off]  (replay clip)"),
            ("/wa", True, "[in 10m|at 5pm] <contact>: <msg>"),
            ("/dc", True, "[in 10m|at 5pm] <#chan server|@user>: <msg>"),
            ("/update", False, "Check & install Vector update"),
            ("/quit", False, "Exit Vector"),
            ("/ask", True, "<message>  (chat with LLM)"),
            ("/ss", False, "Take an instant screenshot"),
            ("/open", True, "<app | url>"),
            ("/close", True, "<app>"),
            ("/web", True, "<query>  (Google in browser)"),
            ("/note", True, "<text>  (save note)"),
            ("/remind", True, "<when> <message>"),
            ("/timer", True, "<secs> [label]"),
            ("/schedule", True, "<when> <contact>: <msg>"),
            ("/clip", False, "Show clipboard history"),
            ("/stats", False, "Check RAM / CPU usage"),
            ("/py", True, "<command>  (offline Python)"),
            ("/plugins", False, "List installed custom plugins"),
            ("/reload", False, "Hot-reload plugins folder"),
            ("/help", False, "List all slash commands"),
        ]
        self._slash_visible = False
        self._slash_filtered: List[Tuple[str, bool, str]] = []
        self._slash_rows: List[Tuple[tk.Frame, tk.Label, tk.Label]] = []
        self._slash_idx = 0

        self._slash_popup = tk.Frame(
            parent,
            bg=BG_CARD,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
            padx=3,
            pady=3,
        )
        self._slash_inner = tk.Frame(self._slash_popup, bg=BG_CARD)
        self._slash_inner.pack(fill="both", expand=True)

    def _hide_slash_popup(self) -> None:
        if self._slash_visible:
            self._slash_visible = False
            self._slash_popup.place_forget()

    def _update_slash_popup(self) -> None:
        if self._placeholder_active:
            self._hide_slash_popup()
            return
        raw = self._input_text.get("1.0", "end-1c")
        if not raw.startswith("/") or "\n" in raw:
            self._hide_slash_popup()
            return
        prefix = raw.lower()
        all_cmds = list(self._slash_commands)
        if self.plugin_manager is not None:
            existing = {c[0] for c in all_cmds}
            for item in self.plugin_manager.get_slash_command_entries():
                if item[0] not in existing:
                    all_cmds.append(item)
        matches = [item for item in all_cmds if item[0].startswith(prefix)][:7]
        if not matches:
            self._hide_slash_popup()
            return

        self._slash_filtered = matches
        self._slash_idx = min(self._slash_idx, len(matches) - 1) if self._slash_visible else 0

        for child in self._slash_inner.winfo_children():
            child.destroy()
        self._slash_rows.clear()

        for i, (cmd, takes_arg, desc) in enumerate(matches):
            row = tk.Frame(self._slash_inner, bg=BG_CARD, padx=8, pady=4, cursor="hand2")
            row.pack(fill="x", padx=1, pady=1)
            c_lbl = tk.Label(row, text=cmd, fg=TEXT_MAIN, bg=BG_CARD, font=("Consolas", 8, "bold"), anchor="w", cursor="hand2")
            c_lbl.pack(side="left", padx=(0, 6))
            d_font = ("Consolas", 8) if takes_arg else ("Segoe UI", 8)
            d_lbl = tk.Label(row, text=desc, fg=TEXT_SUB, bg=BG_CARD, font=d_font, anchor="w", cursor="hand2")
            d_lbl.pack(side="left", fill="x", expand=True)
            for w in (row, c_lbl, d_lbl):
                w.bind("<Button-1>", lambda _e, idx=i: self._select_slash_item(idx, execute=True))
                w.bind("<Enter>", lambda _e, idx=i: self._highlight_slash_row(idx))
            self._slash_rows.append((row, c_lbl, d_lbl))

        self._slash_popup.place(relx=0.0, rely=1.0, x=14, y=-74, relwidth=1.0, width=-28, anchor="sw")
        self._slash_popup.lift()
        self._slash_visible = True
        self._highlight_slash_row(self._slash_idx)

    def _highlight_slash_row(self, idx: int) -> None:
        if not self._slash_rows:
            return
        self._slash_idx = max(0, min(len(self._slash_rows) - 1, idx))
        for i, (row, c_lbl, d_lbl) in enumerate(self._slash_rows):
            bg = BG_CARD_HOVER if i == self._slash_idx else BG_CARD
            row.configure(bg=bg)
            c_lbl.configure(bg=bg, fg=TEXT_MAIN)
            d_lbl.configure(bg=bg, fg=TEXT_MAIN if i == self._slash_idx else TEXT_SUB)

    def _select_slash_item(self, idx: int, execute: bool = False) -> None:
        if not (0 <= idx < len(self._slash_filtered)):
            return
        cmd, takes_arg, _desc = self._slash_filtered[idx]
        self._hide_slash_popup()
        self._clear_placeholder()
        self._input_text.delete("1.0", "end")
        self._input_text.insert("1.0", f"{cmd} " if takes_arg else cmd)
        self._input_text.focus_set()
        if execute and not takes_arg:
            self._handle_submit()

    def _on_chat_mousewheel(self, event: tk.Event) -> None:
        if self._welcome_frame is not None:
            return
        first, last = self._chat_canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return
        self._chat_canvas.yview_scroll(_wheel_scroll_units(event.delta), "units")

    # ------------------------------------------------------------------
    # Scrollable Polished Settings View (with pinned Save bar at bottom)
    # ------------------------------------------------------------------

    def _build_settings_view(self, parent: tk.Frame) -> None:
        # 1. Pinned bottom Save bar
        footer_bar = tk.Frame(parent, bg=BG_PANEL)
        footer_bar.pack(side="bottom", fill="x", padx=16, pady=(6, 14))

        self._save_btn = PillButton(
            footer_bar,
            text="Save & Back to Chat",
            command=self._save_settings,
            bg_parent=BG_PANEL,
            fill=self._accent,
            hover_fill=self._accent_mid,
            fg=self._btn_fg,
            width=self.MENU_W - 32,
            height=36,
            radius=12,
            font=FONT_UI_BOLD,
        )
        self._save_btn.pack(fill="x")

        # 2. Scrollable Settings canvas (with slim side scrollbar)
        scroll_outer = tk.Frame(parent, bg=BG_PANEL)
        scroll_outer.pack(side="top", fill="both", expand=True, padx=(10, 4), pady=(8, 4))

        self._settings_canvas = tk.Canvas(
            scroll_outer,
            bg=BG_PANEL,
            highlightthickness=0,
            bd=0,
        )
        self._settings_scroll = SlimScrollbar(scroll_outer, self._settings_canvas, bg=BG_PANEL)
        self._settings_scroll.pack(side="right", fill="y", padx=(2, 0))
        self._scrollbars.append(self._settings_scroll)
        self._settings_canvas.pack(side="left", fill="both", expand=True)

        self._settings_inner = tk.Frame(self._settings_canvas, bg=BG_PANEL)
        self._settings_win_id = self._settings_canvas.create_window(
            (0, 0), window=self._settings_inner, anchor="nw"
        )

        self._settings_inner.bind(
            "<Configure>",
            lambda _e: self._settings_canvas.configure(scrollregion=self._settings_canvas.bbox("all")),
        )
        self._settings_canvas.bind(
            "<Configure>",
            lambda e: self._settings_canvas.itemconfigure(self._settings_win_id, width=e.width),
        )
        self._bind_settings_scroll(self._settings_canvas)
        self._bind_settings_scroll(self._settings_inner)

        inner = tk.Frame(self._settings_inner, bg=BG_PANEL)
        inner.pack(fill="x", padx=6, pady=4)
        self._bind_settings_scroll(inner)

        # --- Section 0: Light / Dark Mode ---
        self._section_label(inner, "APPEARANCE")

        ui_mode_card = tk.Frame(inner, bg=BG_CARD, padx=10, pady=8)
        ui_mode_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(ui_mode_card)

        self._ui_mode_cards.clear()
        for idx, (m_key, m_label) in enumerate((("dark", "Dark Mode"), ("light", "Light Mode"))):
            card = tk.Frame(
                ui_mode_card,
                bg=BG_PANEL,
                padx=8,
                pady=6,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            card.grid(row=0, column=idx, sticky="ew", padx=4)
            ui_mode_card.columnconfigure(idx, weight=1)
            lbl = tk.Label(card, text=m_label, fg=TEXT_MAIN, bg=BG_PANEL, font=("Segoe UI Semibold", 8), cursor="hand2")
            lbl.pack()
            for w in (card, lbl):
                w.bind("<Button-1>", lambda _e, k=m_key: self._select_ui_mode(k))
                self._bind_settings_scroll(w)
            self._ui_mode_cards[m_key] = card

        # --- Section 0b: Popup Size (Small / Medium / Big) ---
        self._section_label(inner, "POPUP SIZE")

        size_card = tk.Frame(inner, bg=BG_CARD, padx=10, pady=8)
        size_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(size_card)

        self._popup_size_cards.clear()
        for idx, s_key in enumerate(("small", "medium", "big")):
            info = POPUP_SIZE_PRESETS[s_key]
            card = tk.Frame(
                size_card,
                bg=BG_PANEL,
                padx=6,
                pady=6,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            card.grid(row=0, column=idx, sticky="ew", padx=3)
            size_card.columnconfigure(idx, weight=1)
            lbl = tk.Label(
                card,
                text=str(info["label"]),
                fg=TEXT_MAIN,
                bg=BG_PANEL,
                font=("Segoe UI Semibold", 8),
                cursor="hand2",
            )
            lbl.pack()
            sub = tk.Label(
                card,
                text=str(info["subtitle"]),
                fg=TEXT_MUTED,
                bg=BG_PANEL,
                font=("Segoe UI", 7),
                cursor="hand2",
            )
            sub.pack()
            for w in (card, lbl, sub):
                w.bind("<Button-1>", lambda _e, k=s_key: self._select_popup_size(k))
                self._bind_settings_scroll(w)
            self._popup_size_cards[s_key] = card

        # --- Section 0c: Transition Speed (Instant .. Slow + custom ms) ---
        self._section_label(inner, "TRANSITION SPEED")

        trans_card = tk.Frame(inner, bg=BG_CARD, padx=10, pady=8)
        trans_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(trans_card)

        trans_grid = tk.Frame(trans_card, bg=BG_CARD)
        trans_grid.pack(fill="x")
        self._bind_settings_scroll(trans_grid)

        self._trans_speed_cards.clear()
        for idx, (ms_val, ms_label) in enumerate(TRANSITION_PRESETS):
            card = tk.Frame(
                trans_grid,
                bg=BG_PANEL,
                padx=3,
                pady=5,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            card.grid(row=0, column=idx, sticky="ew", padx=2)
            trans_grid.columnconfigure(idx, weight=1)
            lbl = tk.Label(
                card,
                text=ms_label,
                fg=TEXT_MAIN,
                bg=BG_PANEL,
                font=("Segoe UI Semibold", 7),
                cursor="hand2",
            )
            lbl.pack()
            sub = tk.Label(
                card,
                text=f"{ms_val}ms",
                fg=TEXT_MUTED,
                bg=BG_PANEL,
                font=("Consolas", 7),
                cursor="hand2",
            )
            sub.pack()
            for w in (card, lbl, sub):
                w.bind("<Button-1>", lambda _e, v=ms_val: self._select_transition_duration(v))
                self._bind_settings_scroll(w)
            self._trans_speed_cards[ms_val] = card

        trans_custom_row = tk.Frame(trans_card, bg=BG_CARD)
        trans_custom_row.pack(fill="x", pady=(7, 0))
        self._bind_settings_scroll(trans_custom_row)
        lbl_tr = tk.Label(
            trans_custom_row,
            text="Custom (ms, 0-1000):",
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=("Segoe UI", 8),
        )
        lbl_tr.pack(side="left")
        self._bind_settings_scroll(lbl_tr)
        self._var_trans_ms = tk.StringVar(value=str(self._get_transition_ms()))
        ent_tr = tk.Entry(
            trans_custom_row,
            textvariable=self._var_trans_ms,
            width=6,
            bg=BG_PANEL,
            fg=TEXT_MAIN,
            insertbackground=self._accent,
            relief="flat",
            font=("Consolas", 8),
            justify="center",
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
            highlightcolor=self._accent,
        )
        ent_tr.pack(side="left", padx=(6, 6), ipady=2)
        ent_tr.bind("<Return>", lambda _e: self._apply_custom_transition_ms())
        self._apply_trans_btn = PillButton(
            trans_custom_row,
            text="Apply",
            command=self._apply_custom_transition_ms,
            bg_parent=BG_CARD,
            fill=BG_PANEL,
            hover_fill=BG_CARD_HOVER,
            fg=TEXT_MAIN,
            width=48,
            height=22,
            radius=8,
            font=("Segoe UI", 8),
        )
        self._apply_trans_btn.pack(side="left")
        self._bind_settings_scroll(self._apply_trans_btn)

        # --- Section 1: Accent Color (Basic Colors) ---
        self._section_label(inner, "WIDGET & CURSOR COLOR")

        color_card = tk.Frame(inner, bg=BG_CARD, padx=10, pady=10)
        color_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(color_card)

        self._swatch_cards.clear()
        for idx, (key, pal) in enumerate(COLOR_PRESETS.items()):
            r, c = divmod(idx, 4)
            card = tk.Frame(
                color_card,
                bg=BG_PANEL,
                padx=4,
                pady=6,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            card.grid(row=r, column=c, sticky="ew", padx=4, pady=4)
            color_card.columnconfigure(c, weight=1)

            dot = tk.Canvas(card, width=20, height=20, bg=BG_PANEL, highlightthickness=0, bd=0, cursor="hand2")
            dot.pack(pady=(1, 3))
            dot.create_oval(2, 2, 18, 18, fill=str(pal["primary"]), outline="")

            lbl = tk.Label(card, text=str(pal["label"]), fg=TEXT_SUB, bg=BG_PANEL, font=("Segoe UI", 8), cursor="hand2")
            lbl.pack()

            for w in (card, dot, lbl):
                w.bind("<Button-1>", lambda _e, k=key: self._select_color(k))
                self._bind_settings_scroll(w)

            self._swatch_cards[key] = card

        # Collapsible Advanced Custom Color panel (color grid + hex code input + native picker)
        adv_hdr = tk.Frame(color_card, bg=BG_CARD, cursor="hand2")
        adv_hdr.grid(row=2, column=0, columnspan=4, sticky="ew", padx=4, pady=(8, 0))
        self._adv_color_open = False
        self._adv_color_toggle_lbl = tk.Label(
            adv_hdr,
            text="Advanced Colors (Custom Grid & Hex) ▸",
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=("Segoe UI Semibold", 8),
            anchor="w",
            cursor="hand2",
        )
        self._adv_color_toggle_lbl.pack(side="left", fill="x", expand=True)
        for w in (adv_hdr, self._adv_color_toggle_lbl):
            w.bind("<Button-1>", lambda _e: self._toggle_advanced_colors())
            self._bind_settings_scroll(w)

        self._adv_color_frame = tk.Frame(color_card, bg=BG_CARD)
        self._bind_settings_scroll(self._adv_color_frame)

        # Interactive 16x6 HSV + Grayscale color grid
        grid_cols, grid_rows = 16, 6
        cell_w, cell_h = 18, 16
        self._color_grid_colors: List[List[str]] = []
        self._color_grid_canvas = tk.Canvas(
            self._adv_color_frame,
            width=grid_cols * cell_w,
            height=grid_rows * cell_h,
            bg=BG_PANEL,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
            bd=0,
            cursor="crosshair",
        )
        self._color_grid_canvas.pack(pady=(6, 8))
        for r_i in range(grid_rows):
            row_cols: List[str] = []
            for c_i in range(grid_cols):
                if r_i == grid_rows - 1:
                    # Bottom row: smooth grayscale from dark to white
                    v = int(round(30 + (c_i / (grid_cols - 1)) * 225))
                    hx = f"#{v:02X}{v:02X}{v:02X}"
                else:
                    h = c_i / float(grid_cols)
                    # Rows 0..4 go from bright pastel -> vivid -> rich deep tones
                    sat = [0.45, 0.72, 0.92, 0.95, 0.85][r_i]
                    val = [1.00, 0.98, 0.95, 0.78, 0.56][r_i]
                    rr, gg, bb = colorsys.hsv_to_rgb(h, sat, val)
                    hx = f"#{int(rr * 255):02X}{int(gg * 255):02X}{int(bb * 255):02X}"
                row_cols.append(hx)
                x1, y1 = c_i * cell_w, r_i * cell_h
                self._color_grid_canvas.create_rectangle(x1, y1, x1 + cell_w, y1 + cell_h, fill=hx, outline="")
            self._color_grid_colors.append(row_cols)

        def _pick_from_grid(ev: tk.Event) -> None:
            ci = max(0, min(grid_cols - 1, int(ev.x // cell_w)))
            ri = max(0, min(grid_rows - 1, int(ev.y // cell_h)))
            hx = self._color_grid_colors[ri][ci]
            self._var_custom_hex.set(hx)
            self._apply_custom_hex_color(hx)

        self._color_grid_canvas.bind("<Button-1>", _pick_from_grid)
        self._color_grid_canvas.bind("<B1-Motion>", _pick_from_grid)
        self._bind_settings_scroll(self._color_grid_canvas)

        # Hex code input + preview + Apply + Native Picker
        hex_row = tk.Frame(self._adv_color_frame, bg=BG_CARD)
        hex_row.pack(fill="x")
        self._bind_settings_scroll(hex_row)

        self._custom_preview_cv = tk.Canvas(hex_row, width=22, height=22, bg=BG_CARD, highlightthickness=0, bd=0)
        self._custom_preview_cv.pack(side="left", padx=(0, 6))
        self._custom_preview_dot = self._custom_preview_cv.create_oval(2, 2, 20, 20, fill=self._accent, outline=BORDER_SUBTLE)
        self._bind_settings_scroll(self._custom_preview_cv)

        init_hex = self.config.custom_color_hex or self._accent
        self._var_custom_hex = tk.StringVar(value=init_hex)
        hex_entry = tk.Entry(
            hex_row,
            textvariable=self._var_custom_hex,
            bg=BG_PANEL,
            fg=TEXT_MAIN,
            insertbackground=self._accent,
            relief="flat",
            font=("Consolas", 9),
            width=10,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        hex_entry.pack(side="left", ipady=4, padx=(0, 6))
        hex_entry.bind("<Return>", lambda _e: self._apply_custom_hex_color(self._var_custom_hex.get()))
        self._bind_settings_scroll(hex_entry)

        self._apply_hex_btn = PillButton(
            hex_row,
            text="Apply",
            command=lambda: self._apply_custom_hex_color(self._var_custom_hex.get()),
            bg_parent=BG_CARD,
            fill=self._accent,
            hover_fill=self._accent_mid,
            fg=self._btn_fg,
            width=54,
            height=26,
            radius=9,
            font=("Segoe UI Semibold", 8),
        )
        self._apply_hex_btn.pack(side="left", padx=(0, 4))
        self._bind_settings_scroll(self._apply_hex_btn)

        picker_btn = PillButton(
            hex_row,
            text="Picker…",
            command=self._open_native_color_picker,
            bg_parent=BG_CARD,
            fill=BG_PANEL,
            hover_fill=BG_CARD_HOVER,
            fg=TEXT_SUB,
            width=58,
            height=26,
            radius=9,
            font=("Segoe UI", 8),
        )
        picker_btn.pack(side="left")
        self._bind_settings_scroll(picker_btn)

        self._custom_hex_err = tk.Label(self._adv_color_frame, text="", fg=STATUS_ERR, bg=BG_CARD, font=("Segoe UI", 7), anchor="w")
        self._custom_hex_err.pack(fill="x", pady=(4, 0))
        self._bind_settings_scroll(self._custom_hex_err)

        tk.Frame(self._adv_color_frame, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=6)

        self._var_rgb_mode = tk.BooleanVar(value=bool(getattr(self.config, "rgb_mode", False)))
        rgb_row = tk.Frame(self._adv_color_frame, bg=BG_CARD)
        rgb_row.pack(fill="x")
        self._bind_settings_scroll(rgb_row)
        rgb_lbl = tk.Label(rgb_row, text="RGB Rainbow Mode", fg=TEXT_MAIN, bg=BG_CARD, font=("Segoe UI", 8, "bold"), anchor="w")
        rgb_lbl.pack(side="left", fill="x", expand=True)
        rgb_sw = ToggleSwitch(rgb_row, self._var_rgb_mode, accent=self._accent, bg=BG_CARD, command=self._on_rgb_toggle)
        rgb_sw.pack(side="right")
        self._toggles.append(rgb_sw)
        for w in (rgb_lbl, rgb_sw):
            self._bind_settings_scroll(w)

        glow_card = tk.Frame(inner, bg=BG_CARD, padx=12, pady=8)
        glow_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(glow_card)
        self._var_ambient_glow = tk.BooleanVar(value=bool(getattr(self.config, "ambient_glow", True)))
        glow_row = tk.Frame(glow_card, bg=BG_CARD)
        glow_row.pack(fill="x")
        self._bind_settings_scroll(glow_row)
        glow_lbl = tk.Label(glow_row, text="Ambient gradient glow", fg=TEXT_MAIN, bg=BG_CARD, font=("Segoe UI", 8, "bold"), anchor="w")
        glow_lbl.pack(side="left", fill="x", expand=True)
        glow_sw = ToggleSwitch(glow_row, self._var_ambient_glow, accent=self._accent, bg=BG_CARD, command=self._on_ambient_glow_toggle)
        glow_sw.pack(side="right")
        self._toggles.append(glow_sw)
        for w in (glow_lbl, glow_sw):
            self._bind_settings_scroll(w)

        # --- Section 2: Cursor Behavior (Custom Toggle Switches!) ---
        self._section_label(inner, "CURSOR BEHAVIOR")

        beh_card = tk.Frame(inner, bg=BG_CARD, padx=12, pady=8)
        beh_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(beh_card)

        self._var_hide_idle = tk.BooleanVar(value=self.config.hide_on_idle)
        self._var_real_cursor = tk.BooleanVar(value=self.config.move_real_cursor)
        self._var_track_clip = tk.BooleanVar(value=self.config.track_clipboard)
        self._var_text_labels = tk.BooleanVar(value=self.config.use_text_labels)

        self._add_toggle_row(beh_card, "Hide agent cursor when idle", self._var_hide_idle)
        tk.Frame(beh_card, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=6)
        self._add_toggle_row(beh_card, "Move real mouse cursor when working", self._var_real_cursor)
        tk.Frame(beh_card, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=6)
        self._add_toggle_row(beh_card, "Track clipboard history", self._var_track_clip)
        tk.Frame(beh_card, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=6)
        self._add_toggle_row(beh_card, "Use text labels instead of icons", self._var_text_labels)

        # --- Section 2.2: Notification Sound Volume ---
        self._section_label(inner, "NOTIFICATION SOUND")

        vol_card = tk.Frame(inner, bg=BG_CARD, padx=12, pady=10)
        vol_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(vol_card)

        self._vol_slider = VolumeSlider(
            vol_card,
            initial_volume=self.config.notif_volume,
            accent=self._accent,
            bg=BG_CARD,
            on_change=self._on_volume_changed,
            on_preview=self._preview_notif_sound,
        )
        self._vol_slider.pack(fill="x")
        self._bind_settings_scroll(self._vol_slider)

        tk.Frame(vol_card, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=8)

        # Sound preset selector + custom .wav picker
        sound_row = tk.Frame(vol_card, bg=BG_CARD)
        sound_row.pack(fill="x")
        self._bind_settings_scroll(sound_row)
        self._sound_cards: Dict[str, tk.Frame] = {}

        for idx, (s_key, s_label) in enumerate(SOUND_PRESETS.items()):
            card = tk.Frame(
                sound_row,
                bg=BG_PANEL,
                padx=4,
                pady=4,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            card.grid(row=0, column=idx, sticky="ew", padx=2)
            sound_row.columnconfigure(idx, weight=1)
            lbl = tk.Label(card, text=s_label, fg=TEXT_SUB, bg=BG_PANEL, font=("Segoe UI", 8), cursor="hand2")
            lbl.pack()
            for w in (card, lbl):
                w.bind("<Button-1>", lambda _e, k=s_key: self._select_sound(k))
                self._bind_settings_scroll(w)
            self._sound_cards[s_key] = card

        self._custom_sound_lbl = tk.Label(
            vol_card,
            text=self._format_custom_sound_label(),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=("Consolas", 8),
            anchor="w",
        )
        self._custom_sound_lbl.pack(fill="x", pady=(6, 0))
        self._bind_settings_scroll(self._custom_sound_lbl)

        # --- Section 2.5: Global Hotkey ---
        self._section_label(inner, "GLOBAL SUMMON HOTKEY")

        hk_card = tk.Frame(inner, bg=BG_CARD, padx=10, pady=10)
        hk_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(hk_card)

        self._hotkey_cards.clear()
        for idx, (hk_key, (_m, _vk, hk_label)) in enumerate(win32_utils.HOTKEY_PRESETS.items()):
            r, c = divmod(idx, 2)
            card = tk.Frame(
                hk_card,
                bg=BG_PANEL,
                padx=8,
                pady=6,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            card.grid(row=r, column=c, sticky="ew", padx=4, pady=4)
            hk_card.columnconfigure(c, weight=1)

            lbl = tk.Label(card, text=hk_label, fg=TEXT_SUB, bg=BG_PANEL, font=("Consolas", 9), cursor="hand2")
            lbl.pack()

            for w in (card, lbl):
                w.bind("<Button-1>", lambda _e, k=hk_key: self._select_hotkey(k))
                self._bind_settings_scroll(w)
            self._hotkey_cards[hk_key] = card

        # --- Section 2.7: Screen Recording Duration ---
        self._section_label(inner, "SCREEN RECORDING DURATION")

        rec_card = tk.Frame(inner, bg=BG_CARD, padx=10, pady=10)
        rec_card.pack(fill="x", pady=(0, 14))
        self._bind_settings_scroll(rec_card)

        rec_row = tk.Frame(rec_card, bg=BG_CARD)
        rec_row.pack(fill="x", pady=(0, 8))
        self._bind_settings_scroll(rec_row)

        self._var_rec_duration = tk.StringVar(value=str(int(getattr(self.config, "record_duration_sec", 10) or 10)))
        self._rec_dur_cards.clear()
        for idx, secs in enumerate((5, 10, 15, 30, 60)):
            card = tk.Frame(
                rec_row,
                bg=BG_PANEL,
                padx=4,
                pady=5,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            card.grid(row=0, column=idx, sticky="ew", padx=2)
            rec_row.columnconfigure(idx, weight=1)
            lbl = tk.Label(card, text=f"{secs}s", fg=TEXT_SUB, bg=BG_PANEL, font=("Consolas", 8), cursor="hand2")
            lbl.pack()
            for w in (card, lbl):
                w.bind("<Button-1>", lambda _e, s=secs: self._select_record_duration(s))
                self._bind_settings_scroll(w)
            self._rec_dur_cards[secs] = card

        custom_rec_row = tk.Frame(rec_card, bg=BG_CARD)
        custom_rec_row.pack(fill="x")
        self._bind_settings_scroll(custom_rec_row)
        c_lbl = tk.Label(custom_rec_row, text="Custom (seconds):", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8))
        c_lbl.pack(side="left", padx=(0, 8))
        self._bind_settings_scroll(c_lbl)
        rec_entry = tk.Entry(
            custom_rec_row,
            textvariable=self._var_rec_duration,
            bg=BG_PANEL,
            fg=TEXT_MAIN,
            insertbackground=self._accent,
            relief="flat",
            font=("Consolas", 9),
            width=8,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        rec_entry.pack(side="left", ipady=3)
        self._bind_settings_scroll(rec_entry)

        tk.Frame(rec_card, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=8)

        self._var_replay_buffer = tk.BooleanVar(value=bool(getattr(self.config, "replay_buffer_enabled", True)))
        rep_row = tk.Frame(rec_card, bg=BG_CARD)
        rep_row.pack(fill="x")
        self._bind_settings_scroll(rep_row)
        rep_left = tk.Frame(rep_row, bg=BG_CARD)
        rep_left.pack(side="left", fill="x", expand=True)
        self._bind_settings_scroll(rep_left)
        r_title = tk.Label(rep_left, text="Instant Replay Buffer", fg=TEXT_MAIN, bg=BG_CARD, font=("Segoe UI", 9, "bold"), anchor="w")
        r_title.pack(anchor="w")
        r_sub = tk.Label(rep_left, text="Keep last 60s in RAM for /record playback", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 7), anchor="w")
        r_sub.pack(anchor="w")
        rep_sw = ToggleSwitch(rep_row, self._var_replay_buffer, accent=self._accent, bg=BG_CARD, command=self._on_replay_toggle)
        rep_sw.pack(side="right", padx=(8, 0))
        self._toggles.append(rep_sw)
        for w in (r_title, r_sub, rep_sw):
            self._bind_settings_scroll(w)

        fps_lbl = tk.Label(rec_card, text="Replay FPS (higher = smoother, more CPU/RAM):", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8), anchor="w")
        fps_lbl.pack(fill="x", pady=(8, 4))
        self._bind_settings_scroll(fps_lbl)

        fps_row = tk.Frame(rec_card, bg=BG_CARD)
        fps_row.pack(fill="x")
        self._bind_settings_scroll(fps_row)

        self._replay_fps_cards.clear()
        for idx, fps_val in enumerate((6, 12, 15, 20)):
            card = tk.Frame(
                fps_row,
                bg=BG_PANEL,
                padx=4,
                pady=5,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            card.grid(row=0, column=idx, sticky="ew", padx=2)
            fps_row.columnconfigure(idx, weight=1)
            lbl = tk.Label(card, text=f"{fps_val} FPS", fg=TEXT_SUB, bg=BG_PANEL, font=("Consolas", 8), cursor="hand2")
            lbl.pack()
            for w in (card, lbl):
                w.bind("<Button-1>", lambda _e, f=fps_val: self._select_replay_fps(f))
                self._bind_settings_scroll(w)
            self._replay_fps_cards[fps_val] = card

        # --- Section 3: AI Engine & LLM Provider ---
        self._section_label(inner, "AI ENGINE & LLM PROVIDER")

        llm_card = tk.Frame(inner, bg=BG_CARD, padx=12, pady=10)
        llm_card.pack(fill="x", pady=(0, 12))
        self._bind_settings_scroll(llm_card)

        self._var_llm_provider = tk.StringVar(value=self.config.llm_provider or "ollama")
        self._var_llm_url = tk.StringVar(value=self.config.llm_url)
        self._var_llm_model = tk.StringVar(value=self.config.llm_model)
        self._var_llm_api_key = tk.StringVar(value=getattr(self.config, "llm_api_key", "") or "")

        mode_grid = tk.Frame(llm_card, bg=BG_CARD)
        mode_grid.pack(fill="x", pady=(0, 6))
        self._bind_settings_scroll(mode_grid)

        mode_defs = [
            ("python", "Python Only", "Offline commands & built-in replies"),
            ("hybrid", "Hybrid (Best)", "Python runs commands • LLM chats & writes"),
            ("llm", "Full LLM", "LLM plans actions, chats & writes"),
        ]
        self._mode_cards.clear()
        for m_key, m_title, m_desc in mode_defs:
            m_card = tk.Frame(
                mode_grid,
                bg=BG_PANEL,
                padx=10,
                pady=6,
                highlightthickness=2,
                highlightbackground=BG_CARD,
                cursor="hand2",
            )
            m_card.pack(fill="x", pady=3)
            t_lbl = tk.Label(m_card, text=m_title, fg=TEXT_MAIN, bg=BG_PANEL, font=("Segoe UI", 9, "bold"), cursor="hand2")
            t_lbl.pack(anchor="w")
            d_lbl = tk.Label(m_card, text=m_desc, fg=TEXT_MUTED, bg=BG_PANEL, font=("Segoe UI", 8), cursor="hand2")
            d_lbl.pack(anchor="w")
            for w in (m_card, t_lbl, d_lbl):
                w.bind("<Button-1>", lambda _e, k=m_key: self._select_ai_mode(k))
                self._bind_settings_scroll(w)
            self._mode_cards[m_key] = m_card

        hint_lbl = tk.Label(
            llm_card,
            text="Tip: Use /ask <msg> to chat with your LLM, or /py <cmd> for Python only.",
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=("Segoe UI", 7),
            anchor="w",
            justify="left",
            wraplength=275,
        )
        hint_lbl.pack(fill="x", pady=(2, 4))
        self._bind_settings_scroll(hint_lbl)

        tk.Frame(llm_card, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=6)

        prov_lbl = tk.Label(llm_card, text="LLM Provider (click to auto-fill defaults)", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8))
        prov_lbl.pack(anchor="w", pady=(2, 4))
        self._bind_settings_scroll(prov_lbl)

        detect_row = tk.Frame(llm_card, bg=BG_CARD)
        detect_row.pack(fill="x", pady=(0, 6))
        self._bind_settings_scroll(detect_row)

        self._detect_llm_btn = tk.Label(
            detect_row,
            text="Auto-Detect Local LLMs",
            fg=TEXT_MAIN,
            bg=BG_PANEL,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=5,
            highlightthickness=1,
            highlightbackground=self._accent,
            cursor="hand2",
        )
        self._detect_llm_btn.pack(fill="x")
        self._detect_llm_btn.bind("<Button-1>", lambda _e: self._run_local_llm_autodetect())
        self._bind_settings_scroll(self._detect_llm_btn)

        self._detect_llm_status = tk.Label(
            llm_card,
            text="",
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=("Segoe UI", 7),
            anchor="w",
            justify="left",
            wraplength=275,
        )
        self._detect_llm_status.pack(fill="x", pady=(0, 4))
        self._bind_settings_scroll(self._detect_llm_status)

        prov_grid = tk.Frame(llm_card, bg=BG_CARD)
        prov_grid.pack(fill="x", pady=(0, 8))
        self._bind_settings_scroll(prov_grid)

        self._provider_cards: Dict[str, tk.Label] = {}
        short_names = [
            ("ollama", "Ollama"),
            ("lmstudio", "LM Studio"),
            ("openai", "OpenAI"),
            ("gemini", "Gemini"),
            ("anthropic", "Claude"),
            ("groq", "Groq"),
            ("openrouter", "OpenRouter"),
            ("deepseek", "DeepSeek"),
            ("openai_compat", "Custom"),
        ]
        for idx, (p_key, p_short) in enumerate(short_names):
            r_i, c_i = divmod(idx, 3)
            prov_grid.columnconfigure(c_i, weight=1)
            is_sel = (self._var_llm_provider.get() or "ollama").lower() == p_key
            p_btn = tk.Label(
                prov_grid,
                text=p_short,
                fg=TEXT_MAIN,
                bg=BG_PANEL,
                font=("Segoe UI", 8, "bold" if is_sel else "normal"),
                padx=4,
                pady=5,
                highlightthickness=2,
                highlightbackground=self._accent if is_sel else BORDER_SUBTLE,
                cursor="hand2",
            )
            p_btn.grid(row=r_i, column=c_i, sticky="ew", padx=2, pady=2)
            p_btn.bind("<Button-1>", lambda _e, k=p_key: self._select_llm_provider(k))
            self._bind_settings_scroll(p_btn)
            self._provider_cards[p_key] = p_btn

        for lbl_txt, var, is_secret in (
            ("Endpoint URL", self._var_llm_url, False),
            ("Model Name", self._var_llm_model, False),
            ("API Key (optional for local LLMs)", self._var_llm_api_key, True),
        ):
            l_w = tk.Label(llm_card, text=lbl_txt, fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8))
            l_w.pack(anchor="w", pady=(2, 3))
            self._bind_settings_scroll(l_w)

            e_w = tk.Entry(
                llm_card,
                textvariable=var,
                show="•" if is_secret else "",
                bg=BG_PANEL,
                fg=TEXT_MAIN,
                insertbackground=self._accent,
                relief="flat",
                font=("Consolas", 9),
                highlightthickness=1,
                highlightbackground=BORDER_SUBTLE,
            )
            e_w.pack(fill="x", ipady=5, pady=(0, 6))
            self._bind_settings_scroll(e_w)

        # --- Section 3.4: Built-in Tools (Chromium Browser & Speed Test) ---
        self._section_label(inner, "BUILT-IN TOOLS")

        tools_card = tk.Frame(inner, bg=BG_CARD, padx=12, pady=10)
        tools_card.pack(fill="x", pady=(0, 12))
        self._bind_settings_scroll(tools_card)

        tools_row = tk.Frame(tools_card, bg=BG_CARD)
        tools_row.pack(fill="x")
        tools_row.columnconfigure(0, weight=1)
        tools_row.columnconfigure(1, weight=1)
        self._bind_settings_scroll(tools_row)

        self._browser_tool_btn = tk.Label(
            tools_row,
            text="Vector Browser",
            fg=TEXT_MAIN,
            bg=BG_PANEL,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=6,
            highlightthickness=1,
            highlightbackground=self._accent,
            cursor="hand2",
        )
        self._browser_tool_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self._browser_tool_btn.bind("<Button-1>", lambda _e: self._launch_builtin_browser())
        self._bind_settings_scroll(self._browser_tool_btn)

        self._speedtest_tool_btn = tk.Label(
            tools_row,
            text="Run Speed Test",
            fg=TEXT_MAIN,
            bg=BG_PANEL,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=6,
            highlightthickness=1,
            highlightbackground=self._accent,
            cursor="hand2",
        )
        self._speedtest_tool_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._speedtest_tool_btn.bind("<Button-1>", lambda _e: self._run_builtin_speedtest())
        self._bind_settings_scroll(self._speedtest_tool_btn)

        # --- Section 3.45: Custom Plugins ---
        self._section_label(inner, "CUSTOM PLUGINS")

        plugins_card = tk.Frame(inner, bg=BG_CARD, padx=12, pady=10)
        plugins_card.pack(fill="x", pady=(0, 12))
        self._bind_settings_scroll(plugins_card)

        p_btn_row = tk.Frame(plugins_card, bg=BG_CARD)
        p_btn_row.pack(fill="x", pady=(0, 8))
        p_btn_row.columnconfigure(0, weight=1)
        p_btn_row.columnconfigure(1, weight=1)
        self._bind_settings_scroll(p_btn_row)

        self._open_plugins_btn = tk.Label(
            p_btn_row,
            text="Open Plugins Folder",
            fg=TEXT_MAIN,
            bg=BG_PANEL,
            font=("Segoe UI", 8, "bold"),
            padx=6,
            pady=5,
            highlightthickness=1,
            highlightbackground=self._accent,
            cursor="hand2",
        )
        self._open_plugins_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self._open_plugins_btn.bind("<Button-1>", lambda _e: self._open_plugins_folder())
        self._bind_settings_scroll(self._open_plugins_btn)

        self._reload_plugins_btn = tk.Label(
            p_btn_row,
            text="Reload Plugins",
            fg=TEXT_MAIN,
            bg=BG_PANEL,
            font=("Segoe UI", 8, "bold"),
            padx=6,
            pady=5,
            highlightthickness=1,
            highlightbackground=self._accent,
            cursor="hand2",
        )
        self._reload_plugins_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._reload_plugins_btn.bind("<Button-1>", lambda _e: self._reload_plugins_clicked())
        self._bind_settings_scroll(self._reload_plugins_btn)

        self._plugins_list_frame = tk.Frame(plugins_card, bg=BG_CARD)
        self._plugins_list_frame.pack(fill="x")
        self._bind_settings_scroll(self._plugins_list_frame)
        self._plugins_status_lbl = tk.Label(
            plugins_card,
            text="Drop any .py plugin into plugins/ and click Reload Plugins.",
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=("Segoe UI", 7),
            anchor="w",
            justify="left",
            wraplength=275,
        )
        self._plugins_status_lbl.pack(fill="x", pady=(6, 0))
        self._bind_settings_scroll(self._plugins_status_lbl)
        self._populate_plugins_list()

        # --- Section 3.5: Startup & Desktop Shortcut ---
        self._section_label(inner, "STARTUP & DESKTOP SHORTCUT")

        startup_card = tk.Frame(inner, bg=BG_CARD, padx=12, pady=10)
        startup_card.pack(fill="x", pady=(0, 12))
        self._bind_settings_scroll(startup_card)

        try:
            import desktop_shortcut as _ds_mod

            startup_on = _ds_mod.get_startup_enabled()
        except Exception:
            startup_on = bool(getattr(self.config, "start_with_windows", False))

        self._var_start_with_windows = tk.BooleanVar(value=startup_on)
        self._add_toggle_row(startup_card, "Start with Windows", self._var_start_with_windows)

        tk.Frame(startup_card, bg=BORDER_SUBTLE, height=1).pack(fill="x", pady=6)

        self._shortcut_btn = tk.Label(
            startup_card,
            text="Create Desktop Shortcut (Vector)",
            fg=TEXT_MAIN,
            bg=BG_PANEL,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=6,
            highlightthickness=1,
            highlightbackground=self._accent,
            cursor="hand2",
        )
        self._shortcut_btn.pack(fill="x")
        self._shortcut_btn.bind("<Button-1>", lambda _e: self._create_desktop_shortcut_clicked())
        self._bind_settings_scroll(self._shortcut_btn)

        self._shortcut_status_lbl = tk.Label(
            startup_card,
            text="Adds a 'Vector' icon to your Desktop for 1-click launch.",
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=("Segoe UI", 7),
            anchor="w",
            justify="left",
            wraplength=275,
        )
        self._shortcut_status_lbl.pack(fill="x", pady=(6, 0))
        self._bind_settings_scroll(self._shortcut_status_lbl)

        # --- Section 4: One-Click Updates ---
        self._section_label(inner, "UPDATES")

        upd_card = tk.Frame(inner, bg=BG_CARD, padx=12, pady=10)
        upd_card.pack(fill="x", pady=(0, 12))
        self._bind_settings_scroll(upd_card)

        try:
            import updater as _upd_mod

            ver_text = f"Current Version: Vector {_upd_mod.get_display_version()}"
        except Exception:
            ver_text = "Current Version: Vector"

        self._version_lbl = tk.Label(
            upd_card,
            text=ver_text,
            fg=TEXT_MAIN,
            bg=BG_CARD,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self._version_lbl.pack(fill="x", pady=(0, 6))
        self._bind_settings_scroll(self._version_lbl)

        self._update_btn = tk.Label(
            upd_card,
            text="Check & Install Update",
            fg=TEXT_MAIN,
            bg=BG_PANEL,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=6,
            highlightthickness=1,
            highlightbackground=self._accent,
            cursor="hand2",
        )
        self._update_btn.pack(fill="x")
        self._update_btn.bind("<Button-1>", lambda _e: self._run_one_click_update())
        self._bind_settings_scroll(self._update_btn)

        self._update_status_lbl = tk.Label(
            upd_card,
            text="Downloads the latest version from GitHub while keeping your settings & data safe.",
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=("Segoe UI", 7),
            anchor="w",
            justify="left",
            wraplength=275,
        )
        self._update_status_lbl.pack(fill="x", pady=(6, 0))
        self._bind_settings_scroll(self._update_status_lbl)

        # Ensure every descendant widget (including VolumeSlider internals & dividers) passes MouseWheel to Settings canvas
        self._bind_settings_scroll(inner)

    def _section_label(self, parent: tk.Misc, text: str) -> None:
        lbl = tk.Label(parent, text=text, fg=TEXT_MUTED, bg=BG_PANEL, font=FONT_MICRO)
        lbl.pack(anchor="w", pady=(0, 6))
        self._bind_settings_scroll(lbl)

    def _add_toggle_row(self, parent: tk.Frame, text: str, var: tk.BooleanVar) -> None:
        row = tk.Frame(parent, bg=BG_CARD)
        row.pack(fill="x", pady=2)
        self._bind_settings_scroll(row)

        lbl = tk.Label(row, text=text, fg=TEXT_MAIN, bg=BG_CARD, font=FONT_SMALL)
        lbl.pack(side="left")
        self._bind_settings_scroll(lbl)

        sw = ToggleSwitch(row, variable=var, accent=self._accent, bg=BG_CARD)
        sw.pack(side="right")
        self._bind_settings_scroll(sw)
        self._toggles.append(sw)

    def _bind_settings_scroll(self, widget: tk.Misc) -> None:
        widget.bind("<MouseWheel>", self._on_settings_mousewheel)
        for child in widget.winfo_children():
            self._bind_settings_scroll(child)

    def _on_settings_mousewheel(self, event: tk.Event) -> None:
        self._settings_canvas.yview_scroll(_wheel_scroll_units(event.delta), "units")

    # ------------------------------------------------------------------
    # Dedicated Scrollable Reminders Manager View (List, Add, Edit, Remove)
    # ------------------------------------------------------------------

    def _build_reminders_view(self, parent: tk.Frame) -> None:
        # 1. Pinned bottom Quick-Add Reminder bar
        add_bar = tk.Frame(parent, bg=BG_CARD, padx=12, pady=10)
        add_bar.pack(side="bottom", fill="x", padx=12, pady=(4, 12))

        tk.Label(
            add_bar,
            text="NEW REMINDER",
            fg=TEXT_MUTED,
            bg=BG_CARD,
            font=FONT_MICRO,
        ).pack(anchor="w", pady=(0, 4))

        self._new_rem_msg = tk.StringVar()
        self._new_rem_when = tk.StringVar(value="in 10m")

        row_inputs = tk.Frame(add_bar, bg=BG_CARD)
        row_inputs.pack(fill="x")

        msg_entry = tk.Entry(
            row_inputs,
            textvariable=self._new_rem_msg,
            bg=BG_PANEL,
            fg=TEXT_MAIN,
            insertbackground=self._accent,
            relief="flat",
            font=("Consolas", 9),
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        msg_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))

        when_entry = tk.Entry(
            row_inputs,
            textvariable=self._new_rem_when,
            bg=BG_PANEL,
            fg=TEXT_SUB,
            insertbackground=self._accent,
            relief="flat",
            font=("Consolas", 9),
            width=10,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        when_entry.pack(side="left", ipady=5, padx=(0, 6))

        self._add_rem_btn = PillButton(
            row_inputs,
            text="+ Add",
            command=self._add_reminder_from_ui,
            bg_parent=BG_CARD,
            fill=self._accent,
            hover_fill=self._accent_mid,
            fg=self._btn_fg,
            width=58,
            height=28,
            radius=10,
            font=FONT_UI_BOLD,
        )
        self._add_rem_btn.pack(side="left")

        self._rem_error_lbl = tk.Label(add_bar, text="", fg=STATUS_ERR, bg=BG_CARD, font=("Segoe UI", 8))
        self._rem_error_lbl.pack(anchor="w", pady=(4, 0))

        # 2. Scrollable Reminders list (with slim side scrollbar)
        scroll_outer = tk.Frame(parent, bg=BG_PANEL)
        scroll_outer.pack(side="top", fill="both", expand=True, padx=(10, 4), pady=(8, 4))

        self._rem_canvas = tk.Canvas(scroll_outer, bg=BG_PANEL, highlightthickness=0, bd=0)
        self._rem_scroll = SlimScrollbar(scroll_outer, self._rem_canvas, bg=BG_PANEL)
        self._rem_scroll.pack(side="right", fill="y", padx=(2, 0))
        self._scrollbars.append(self._rem_scroll)
        self._rem_canvas.pack(side="left", fill="both", expand=True)

        self._rem_list_frame = tk.Frame(self._rem_canvas, bg=BG_PANEL)
        self._rem_win_id = self._rem_canvas.create_window(
            (0, 0), window=self._rem_list_frame, anchor="nw"
        )

        self._rem_list_frame.bind(
            "<Configure>",
            lambda _e: self._rem_canvas.configure(scrollregion=self._rem_canvas.bbox("all")),
        )
        self._rem_canvas.bind(
            "<Configure>",
            lambda e: self._rem_canvas.itemconfigure(self._rem_win_id, width=e.width),
        )
        self._rem_canvas.bind("<MouseWheel>", self._on_rem_mousewheel)
        self._rem_list_frame.bind("<MouseWheel>", self._on_rem_mousewheel)

        self.refresh_reminders()

    def _on_rem_mousewheel(self, event: tk.Event) -> None:
        self._rem_canvas.yview_scroll(_wheel_scroll_units(event.delta), "units")

    def _add_reminder_from_ui(self) -> None:
        msg = self._new_rem_msg.get().strip()
        when = self._new_rem_when.get().strip()
        if not msg:
            self._rem_error_lbl.configure(text="Enter a reminder message.")
            return
        due_dt = parse_due_time(when)
        if due_dt is None:
            self._rem_error_lbl.configure(text="Time format: 'in 10m', '3:30 pm', or 'YYYY-MM-DD HH:MM'.")
            return
        self._rem_error_lbl.configure(text="")
        self.store.add_reminder(msg, due_dt)
        self._new_rem_msg.set("")
        self.refresh_reminders()

    def refresh_reminders(self) -> None:
        self.root.after(0, self._refresh_reminders_ui)

    def _refresh_reminders_ui(self) -> None:
        for child in self._rem_list_frame.winfo_children():
            child.destroy()

        items = self.store.list_reminders()
        if not items:
            empty = tk.Label(
                self._rem_list_frame,
                text="No reminders yet.\nAdd one below or say 'remind me in 10m to stretch' in chat.",
                fg=TEXT_MUTED,
                bg=BG_PANEL,
                font=FONT_SMALL,
                justify="center",
                pady=36,
            )
            empty.pack(fill="x")
            empty.bind("<MouseWheel>", self._on_rem_mousewheel)
            return

        for rem in items:
            self._render_reminder_card(rem)

    def _render_reminder_card(self, rem: ReminderItem) -> None:
        card = tk.Frame(self._rem_list_frame, bg=BG_CARD, padx=12, pady=10)
        card.pack(fill="x", padx=4, pady=4)
        card.bind("<MouseWheel>", self._on_rem_mousewheel)

        if self._editing_rem_id == rem.id:
            msg_var = tk.StringVar(value=rem.message)
            when_var = tk.StringVar(value=rem.due_at[:16])

            tk.Label(card, text="EDIT REMINDER", fg=self._accent, bg=BG_CARD, font=FONT_MICRO).pack(anchor="w")

            e_msg = tk.Entry(
                card,
                textvariable=msg_var,
                bg=BG_PANEL,
                fg=TEXT_MAIN,
                insertbackground=self._accent,
                relief="flat",
                font=("Consolas", 9),
                highlightthickness=1,
                highlightbackground=BORDER_SUBTLE,
            )
            e_msg.pack(fill="x", ipady=4, pady=(4, 4))

            e_when = tk.Entry(
                card,
                textvariable=when_var,
                bg=BG_PANEL,
                fg=TEXT_SUB,
                insertbackground=self._accent,
                relief="flat",
                font=("Consolas", 9),
                highlightthickness=1,
                highlightbackground=BORDER_SUBTLE,
            )
            e_when.pack(fill="x", ipady=4, pady=(0, 6))

            err_lbl = tk.Label(card, text="", fg=STATUS_ERR, bg=BG_CARD, font=("Segoe UI", 8))
            err_lbl.pack(anchor="w")

            btn_row = tk.Frame(card, bg=BG_CARD)
            btn_row.pack(fill="x", pady=(4, 0))

            def _save_edit() -> None:
                due_dt = parse_due_time(when_var.get())
                if due_dt is None:
                    err_lbl.configure(text="Invalid time (try 'in 15m', '4:00 pm', or 'YYYY-MM-DD HH:MM').")
                    return
                self.store.update_reminder(rem.id, message=msg_var.get(), due_dt=due_dt)
                self._editing_rem_id = None
                self._refresh_reminders_ui()

            def _cancel_edit() -> None:
                self._editing_rem_id = None
                self._refresh_reminders_ui()

            PillButton(
                btn_row, "Save", _save_edit,
                bg_parent=BG_CARD, fill=self._accent, hover_fill=self._accent_mid,
                fg=self._btn_fg, width=60, height=26, radius=10, font=FONT_UI_BOLD,
            ).pack(side="left", padx=(0, 6))

            PillButton(
                btn_row, "Cancel", _cancel_edit,
                bg_parent=BG_CARD, fill=BG_PANEL, hover_fill=BG_CARD_HOVER,
                fg=TEXT_SUB, width=64, height=26, radius=10, font=FONT_SMALL,
            ).pack(side="left")
            return

        # Normal display card
        top = tk.Frame(card, bg=BG_CARD)
        top.pack(fill="x")
        top.bind("<MouseWheel>", self._on_rem_mousewheel)

        msg_lbl = tk.Label(
            top,
            text=rem.message,
            fg=TEXT_MUTED if rem.triggered else TEXT_MAIN,
            bg=BG_CARD,
            font=FONT_UI_BOLD,
            wraplength=290,
            justify="left",
            anchor="w",
        )
        msg_lbl.pack(anchor="w")
        msg_lbl.bind("<MouseWheel>", self._on_rem_mousewheel)

        due_lbl = tk.Label(
            card,
            text=rem.friendly_due(),
            fg=TEXT_MUTED if rem.triggered else self._accent,
            bg=BG_CARD,
            font=("Segoe UI", 8),
        )
        due_lbl.pack(anchor="w", pady=(2, 8))
        due_lbl.bind("<MouseWheel>", self._on_rem_mousewheel)

        actions = tk.Frame(card, bg=BG_CARD)
        actions.pack(fill="x")
        actions.bind("<MouseWheel>", self._on_rem_mousewheel)

        def _start_edit(rid: str = rem.id) -> None:
            self._editing_rem_id = rid
            self._refresh_reminders_ui()

        def _delete(rid: str = rem.id) -> None:
            self.store.delete_reminder(rid)
            if self._editing_rem_id == rid:
                self._editing_rem_id = None
            self._refresh_reminders_ui()

        PillButton(
            actions, "Edit", _start_edit,
            bg_parent=BG_CARD, fill=BG_PANEL, hover_fill=BG_CARD_HOVER,
            fg=TEXT_SUB, width=56, height=24, radius=10, font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 6))

        PillButton(
            actions, "Remove", _delete,
            bg_parent=BG_CARD, fill="#2E151B", hover_fill="#451A23",
            fg="#FCA5A5", width=68, height=24, radius=10, font=("Segoe UI", 8),
        ).pack(side="left")

    # ------------------------------------------------------------------
    # Dedicated Scrollable Clipboard History View
    # ------------------------------------------------------------------

    def _build_clipboard_view(self, parent: tk.Frame) -> None:
        footer_bar = tk.Frame(parent, bg=BG_PANEL)
        footer_bar.pack(side="bottom", fill="x", padx=14, pady=(6, 14))

        PillButton(
            footer_bar,
            text="Clear Clipboard History",
            command=self._clear_clipboard_history,
            bg_parent=BG_PANEL,
            fill="#2E151B",
            hover_fill="#451A23",
            fg="#FCA5A5",
            width=self.MENU_W - 28,
            height=34,
            radius=12,
            font=FONT_UI_BOLD,
        ).pack(fill="x")

        scroll_outer = tk.Frame(parent, bg=BG_PANEL)
        scroll_outer.pack(side="top", fill="both", expand=True, padx=(10, 4), pady=(8, 4))

        self._clip_canvas = tk.Canvas(scroll_outer, bg=BG_PANEL, highlightthickness=0, bd=0)
        self._clip_scroll = SlimScrollbar(scroll_outer, self._clip_canvas, bg=BG_PANEL)
        self._clip_scroll.pack(side="right", fill="y", padx=(2, 0))
        self._scrollbars.append(self._clip_scroll)
        self._clip_canvas.pack(side="left", fill="both", expand=True)

        self._clip_list_frame = tk.Frame(self._clip_canvas, bg=BG_PANEL)
        self._clip_win_id = self._clip_canvas.create_window(
            (0, 0), window=self._clip_list_frame, anchor="nw"
        )

        self._clip_list_frame.bind(
            "<Configure>",
            lambda _e: self._clip_canvas.configure(scrollregion=self._clip_canvas.bbox("all")),
        )
        self._clip_canvas.bind(
            "<Configure>",
            lambda e: self._clip_canvas.itemconfigure(self._clip_win_id, width=e.width),
        )
        self._clip_canvas.bind("<MouseWheel>", self._on_clip_mousewheel)
        self._clip_list_frame.bind("<MouseWheel>", self._on_clip_mousewheel)

        self.refresh_clipboard()

    def _on_clip_mousewheel(self, event: tk.Event) -> None:
        self._clip_canvas.yview_scroll(_wheel_scroll_units(event.delta), "units")

    def _clear_clipboard_history(self) -> None:
        self.store.clear_clips()
        self.refresh_clipboard()

    def refresh_clipboard(self) -> None:
        self.root.after(0, self._refresh_clipboard_ui)

    def _refresh_clipboard_ui(self) -> None:
        for child in self._clip_list_frame.winfo_children():
            child.destroy()

        items = self.store.list_clips()
        if not items:
            empty = tk.Label(
                self._clip_list_frame,
                text="No recent copies recorded yet.\nCopy any text anywhere, or ask 'whats my recent copies' in chat.",
                fg=TEXT_MUTED,
                bg=BG_PANEL,
                font=FONT_SMALL,
                justify="center",
                pady=36,
            )
            empty.pack(fill="x")
            empty.bind("<MouseWheel>", self._on_clip_mousewheel)
            return

        for idx, clip in enumerate(items, 1):
            self._render_clip_card(idx, clip)

    def _render_clip_card(self, idx: int, clip: ClipItem) -> None:
        card = tk.Frame(self._clip_list_frame, bg=BG_CARD, padx=12, pady=9)
        card.pack(fill="x", padx=4, pady=4)
        card.bind("<MouseWheel>", self._on_clip_mousewheel)

        preview = clip.text.replace("\r\n", "\n").strip()
        if len(preview) > 120:
            preview = preview[:117] + "..."

        top_lbl = tk.Label(
            card,
            text=f"#{idx} • {clip.copied_at}",
            fg=self._accent,
            bg=BG_CARD,
            font=FONT_MICRO,
        )
        top_lbl.pack(anchor="w")
        top_lbl.bind("<MouseWheel>", self._on_clip_mousewheel)

        txt_lbl = tk.Label(
            card,
            text=preview,
            fg=TEXT_MAIN,
            bg=BG_CARD,
            font=("Consolas", 8),
            wraplength=295,
            justify="left",
            anchor="w",
        )
        txt_lbl.pack(anchor="w", pady=(3, 7))
        txt_lbl.bind("<MouseWheel>", self._on_clip_mousewheel)

        actions = tk.Frame(card, bg=BG_CARD)
        actions.pack(fill="x")
        actions.bind("<MouseWheel>", self._on_clip_mousewheel)

        def _copy_back(t: str = clip.text) -> None:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(t)
                self.root.update_idletasks()
            except Exception:
                win32_utils.copy_to_clipboard(t)

        def _del_clip(cid: str = clip.id) -> None:
            self.store.delete_clip(cid)
            self._refresh_clipboard_ui()

        PillButton(
            actions, "Copy", _copy_back,
            bg_parent=BG_CARD, fill=BG_PANEL, hover_fill=BG_CARD_HOVER,
            fg=TEXT_MAIN, width=56, height=24, radius=10, font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 6))

        PillButton(
            actions, "Remove", _del_clip,
            bg_parent=BG_CARD, fill="#2E151B", hover_fill="#451A23",
            fg="#FCA5A5", width=68, height=24, radius=10, font=("Segoe UI", 8),
        ).pack(side="left")

    # ------------------------------------------------------------------
    # Document Attachment Helpers
    # ------------------------------------------------------------------

    def _pick_document(self) -> None:
        was_pinned = self._pinned
        self._pinned = True
        path = filedialog.askopenfilename(
            parent=self.menu,
            title="Select a local document for Q&A",
            filetypes=[
                ("Documents", "*.txt *.md *.pdf *.csv *.json *.py *.log *.html *.xml"),
                ("All files", "*.*"),
            ],
        )
        self._pinned = was_pinned or bool(path)
        if path:
            self._attached_file = path
            self._attach_lbl.configure(text=Path(path).name)
            self._attach_bar.pack(side="bottom", fill="x", padx=14, pady=(0, 4), before=self._composer_canvas.master)
            self.menu.focus_force()
            self._input_text.focus_set()

    def _clear_attachment(self) -> None:
        self._attached_file = None
        self._attach_bar.pack_forget()

    # ------------------------------------------------------------------
    # Live Theme Switching & Settings Toggle
    # ------------------------------------------------------------------

    @staticmethod
    def _set_surface_globals(mode: str) -> None:
        global BG_DOCK, BG_DOCK_HOVER, BG_PANEL, BG_HEADER, BG_CARD, BG_CARD_HOVER
        global BG_INPUT, BG_BUBBLE_AGENT, BG_BUBBLE_ERR, BG_BUBBLE_WARN
        global BORDER_SUBTLE, TEXT_MAIN, TEXT_SUB, TEXT_MUTED
        pal = LIGHT_SURFACE if (mode or "dark").lower() == "light" else DARK_SURFACE
        BG_DOCK = pal["BG_DOCK"]
        BG_DOCK_HOVER = pal["BG_DOCK_HOVER"]
        BG_PANEL = pal["BG_PANEL"]
        BG_HEADER = pal["BG_HEADER"]
        BG_CARD = pal["BG_CARD"]
        BG_CARD_HOVER = pal["BG_CARD_HOVER"]
        BG_INPUT = pal["BG_INPUT"]
        BG_BUBBLE_AGENT = pal["BG_BUBBLE_AGENT"]
        BG_BUBBLE_ERR = pal["BG_BUBBLE_ERR"]
        BG_BUBBLE_WARN = pal["BG_BUBBLE_WARN"]
        BORDER_SUBTLE = pal["BORDER_SUBTLE"]
        TEXT_MAIN = pal["TEXT_MAIN"]
        TEXT_SUB = pal["TEXT_SUB"]
        TEXT_MUTED = pal["TEXT_MUTED"]

    def _select_popup_size(self, size_key: str) -> None:
        key = (size_key or "small").strip().lower()
        if key not in POPUP_SIZE_PRESETS:
            key = "small"
        self.config.popup_size = key
        self.config.save()
        def_w, br_w, new_h = self._resolve_popup_dimensions(key)
        self.MENU_W_DEFAULT = def_w
        self.MENU_W_BROWSER = br_w
        target_w = br_w if self._active_view == "browser" else def_w
        self.MENU_W = target_w
        self._apply_theme_to_ui()
        self._animate_popup_size_change(target_w, new_h)

    def _select_transition_duration(self, duration_ms: int) -> None:
        clamped = max(0, min(1000, int(duration_ms)))
        self.config.transition_duration_ms = clamped
        self.config.save()
        if hasattr(self, "_var_trans_ms"):
            self._var_trans_ms.set(str(clamped))
        self._apply_theme_to_ui()

    def _apply_custom_transition_ms(self) -> None:
        raw = self._var_trans_ms.get().strip() if hasattr(self, "_var_trans_ms") else ""
        try:
            val = int(float(raw))
        except Exception:
            val = self._get_transition_ms()
        self._select_transition_duration(val)

    def _select_ui_mode(self, mode_key: str) -> None:
        new_mode = "light" if (mode_key or "dark").lower() == "light" else "dark"
        old_mode = getattr(self.config, "ui_mode", "dark")
        if new_mode == old_mode:
            return
        old_pal = LIGHT_SURFACE if old_mode == "light" else DARK_SURFACE
        new_pal = LIGHT_SURFACE if new_mode == "light" else DARK_SURFACE
        color_map = {old_pal[k].lower(): new_pal[k] for k in old_pal}

        self.config.ui_mode = new_mode
        self.config.save()
        self._set_surface_globals(new_mode)

        def _recolor_widget(w: tk.Misc) -> None:
            for opt in ("bg", "fg", "highlightbackground", "activebackground"):
                try:
                    cur = str(w.cget(opt)).lower()
                    if cur in color_map:
                        w.configure(**{opt: color_map[cur]})
                except Exception:
                    pass
            if isinstance(w, tk.Canvas) and w is not self._color_grid_canvas:
                try:
                    for item_id in w.find_all():
                        for iopt in ("fill", "outline"):
                            try:
                                cur = str(w.itemcget(item_id, iopt)).lower()
                                if cur in color_map:
                                    w.itemconfigure(item_id, **{iopt: color_map[cur]})
                            except Exception:
                                pass
                except Exception:
                    pass
            for child in w.winfo_children():
                _recolor_widget(child)

        _recolor_widget(self.menu)
        self._chat_canvas.configure(bg=BG_PANEL)
        self._messages_frame.configure(bg=BG_PANEL)
        if self._welcome_frame is not None:
            self._welcome_frame.configure(bg=BG_PANEL)
            for ch in self._welcome_frame.winfo_children():
                try:
                    ch.configure(bg=BG_PANEL)
                except Exception:
                    pass
        self._dock_canvas.itemconfigure(self._dock_text, fill=TEXT_MAIN)
        self._composer_canvas.itemconfigure(self._composer_bg, fill=BG_INPUT)
        for sw in self._toggles:
            sw.configure(bg=BG_CARD)
            sw.redraw()
        self._apply_theme_to_ui()

    def _select_color(self, color_key: str) -> None:
        self._stop_rgb_loop()
        if hasattr(self, "_var_rgb_mode"):
            self._var_rgb_mode.set(False)
        self.config.rgb_mode = False
        self.config.apply_theme_color(color_key)
        self.config.save()
        if hasattr(self, "_var_custom_hex"):
            self._var_custom_hex.set(self._accent)
            self._custom_hex_err.configure(text="")
        self._apply_theme_to_ui()
        self.on_config_changed()

    def _on_rgb_toggle(self) -> None:
        enabled = bool(self._var_rgb_mode.get())
        self.config.rgb_mode = enabled
        self.config.save()
        if enabled:
            self._start_rgb_loop()
        else:
            self._stop_rgb_loop()

    def _start_rgb_loop(self) -> None:
        if self._rgb_timer is not None:
            return

        def _tick() -> None:
            if self._app_closing or not getattr(self.config, "rgb_mode", False):
                self._rgb_timer = None
                return
            self._rgb_hue = (self._rgb_hue + 0.012) % 1.0
            rr, gg, bb = colorsys.hsv_to_rgb(self._rgb_hue, 0.85, 0.98)
            hx = f"#{int(rr * 255):02X}{int(gg * 255):02X}{int(bb * 255):02X}"
            self.config.apply_custom_color(hx)
            self._apply_theme_to_ui(from_rgb=True)
            self.on_config_changed()
            try:
                self._rgb_timer = self.root.after(90, _tick)
            except Exception:
                self._rgb_timer = None

        self._rgb_timer = self.root.after(90, _tick)

    def _stop_rgb_loop(self) -> None:
        if self._rgb_timer is not None:
            try:
                self.root.after_cancel(self._rgb_timer)
            except Exception:
                pass
            self._rgb_timer = None

    def _toggle_advanced_colors(self) -> None:
        self._adv_color_open = not self._adv_color_open
        if self._adv_color_open:
            self._adv_color_toggle_lbl.configure(text="Advanced Colors (Custom Grid & Hex) ▾", fg=TEXT_MAIN)
            self._adv_color_frame.grid(row=3, column=0, columnspan=4, sticky="ew", padx=4, pady=(4, 2))
        else:
            self._adv_color_toggle_lbl.configure(text="Advanced Colors (Custom Grid & Hex) ▸", fg=TEXT_MUTED)
            self._adv_color_frame.grid_forget()
        self._settings_inner.update_idletasks()
        self._settings_canvas.configure(scrollregion=self._settings_canvas.bbox("all"))

    def _apply_custom_hex_color(self, raw_hex: str) -> None:
        norm = normalize_hex_color(raw_hex)
        if not norm:
            self._custom_hex_err.configure(text="Invalid color code — use #RRGGBB (e.g. #FF55AA) or #RGB.")
            return
        self._stop_rgb_loop()
        if hasattr(self, "_var_rgb_mode"):
            self._var_rgb_mode.set(False)
        self.config.rgb_mode = False
        self._custom_hex_err.configure(text="")
        self._var_custom_hex.set(norm)
        self.config.apply_custom_color(norm)
        self.config.save()
        self._apply_theme_to_ui()
        self.on_config_changed()

    def _open_native_color_picker(self) -> None:
        was_pinned = self._pinned
        self._pinned = True
        _rgb, chosen = colorchooser.askcolor(color=self._accent, title="Pick Custom Theme Color", parent=self.menu)
        self._pinned = was_pinned
        if chosen:
            self._apply_custom_hex_color(str(chosen))

    def _select_hotkey(self, hk_key: str) -> None:
        self.config.global_hotkey = hk_key
        self.config.save()
        self._apply_theme_to_ui()
        self.on_config_changed()

    def _apply_theme_to_ui(self, from_rgb: bool = False) -> None:
        accent = self._accent
        accent_mid = self._accent_mid
        accent_light = self._accent_light
        btn_fg = self._btn_fg
        bubble_bg = self._bubble_user
        rgb = self.config.get_palette()["rgb"]

        # Dock pill icon & status dot
        self._dock_canvas.itemconfigure(self._dock_icon_body, fill=accent)
        self._dock_canvas.itemconfigure(self._dock_icon_sheen, fill=accent_light)
        if self._state == "idle":
            self._dock_canvas.itemconfigure(self._status_dot, fill=accent)
            self._status_dot_lbl.configure(fg=accent)
            self._status_text_lbl.configure(fg=TEXT_MAIN)
        self._refresh_dock_visuals()

        # Windows 11 DWM rounded corners & subtle border tint
        win32_utils.apply_win11_rounded_corners(int(self.menu.winfo_id()), border_rgb=rgb)  # type: ignore[arg-type]

        # Composer & Send button (keep focused chatbox outline synced during RGB shifts)
        self._input_text.configure(insertbackground=accent)
        try:
            if self.menu.focus_get() == self._input_text:
                self._composer_canvas.itemconfigure(self._composer_bg, outline=accent)
        except Exception:
            pass
        if hasattr(self, "_title_skeleton"):
            try:
                self._title_skeleton.configure(bg=BG_HEADER)
                self._title_skeleton.itemconfigure(self._title_skel_bg, fill=BG_CARD)
                self._title_skeleton.itemconfigure(self._title_skel_bar, fill=BG_CARD_HOVER)
                self._title_skeleton.itemconfigure(self._status_skel_bg, fill=BG_CARD)
                self._title_skeleton.itemconfigure(self._status_skel_dot, fill=BG_CARD_HOVER)
                self._title_skeleton.itemconfigure(self._status_skel_bar, fill=BG_CARD_HOVER)
            except Exception:
                pass
        if hasattr(self, "_nav_skeleton"):
            try:
                self._nav_skeleton.configure(bg=BG_HEADER)
                for sid in self._nav_skel_ids:
                    self._nav_skeleton.itemconfigure(sid, fill=BG_CARD)
            except Exception:
                pass
        if hasattr(self, "_transition_canvas"):
            try:
                self._transition_canvas.configure(bg=BG_PANEL)
            except Exception:
                pass
        if hasattr(self, "_body_veil"):
            try:
                self._body_veil.configure(bg=BG_PANEL)
            except Exception:
                pass
        self._refresh_send_btn()

        # Save button, Add reminder button, toggle switches, scrollbars, and selected color swatch ring
        self._save_btn.set_colors(accent, accent_mid, btn_fg)
        self._add_rem_btn.set_colors(accent, accent_mid, btn_fg)
        if hasattr(self, "_apply_hex_btn"):
            self._apply_hex_btn.set_colors(accent, accent_mid, btn_fg)
            self._custom_preview_cv.itemconfigure(self._custom_preview_dot, fill=accent)
        self._vol_slider.set_accent(accent)
        for sw in self._toggles:
            sw.set_accent(accent)
        for sb in self._scrollbars:
            sb.set_accent(accent)
        for key, card in self._swatch_cards.items():
            card.configure(highlightbackground=accent if key == self.config.theme_color else BG_CARD)
        for key, card in self._ui_mode_cards.items():
            card.configure(highlightbackground=accent if key == getattr(self.config, "ui_mode", "dark") else BG_CARD)
        cur_size = getattr(self.config, "popup_size", "small")
        for key, card in self._popup_size_cards.items():
            card.configure(highlightbackground=accent if key == cur_size else BG_CARD)
        cur_trans = self._get_transition_ms()
        for ms_val, card in self._trans_speed_cards.items():
            card.configure(highlightbackground=accent if ms_val == cur_trans else BG_CARD)
        for key, card in self._hotkey_cards.items():
            card.configure(highlightbackground=accent if key == self.config.global_hotkey else BG_CARD)
        for secs, card in self._rec_dur_cards.items():
            card.configure(highlightbackground=accent if secs == int(self.config.record_duration_sec) else BG_CARD)
        for fps_val, card in self._replay_fps_cards.items():
            card.configure(highlightbackground=accent if fps_val == int(getattr(self.config, "replay_fps", 12)) else BG_CARD)
        for key, card in self._sound_cards.items():
            card.configure(highlightbackground=accent if key == self.config.notif_sound else BG_CARD)
        for key, card in self._mode_cards.items():
            card.configure(highlightbackground=accent if key == self.config.ai_mode else BG_CARD)

        # Apply icon vs. text label mode
        txt_mode = bool(self.config.use_text_labels)
        for btn in (
            self._quit_btn,
            self._settings_btn,
            self._reminders_btn,
            self._clipboard_btn,
            self._browser_btn,
            self._chat_btn,
            self._clear_chat_btn,
            self._attach_btn,
            self._send_btn,
        ):
            btn.set_text_mode(txt_mode)

        if hasattr(self, "_browser_view"):
            self._browser_view.apply_theme(
                bg_panel=BG_PANEL,
                bg_card=BG_CARD,
                border=BORDER_SUBTLE,
                text_main=TEXT_MAIN,
                text_muted=TEXT_MUTED,
                accent=accent,
                accent_light=accent_light,
                btn_fg=btn_fg,
                ambient_glow=bool(getattr(self.config, "ambient_glow", True)),
            )
        self._sync_ambient_glow(force=True)

        # Compact header status pill in text mode so all text tabs fit cleanly
        if txt_mode:
            self._status_pill.pack_forget()
        elif not self._title_skeleton_active and not self._status_pill.winfo_manager():
            self._status_pill.pack(side="left", padx=(6, 0))

        # Adjust composer input position when Attach/Send switch between icon & text width
        cw = max(140, self._composer_canvas.winfo_width())
        if cw > 150:
            left_x = 48 if txt_mode else 44
            right_pad = 108 if txt_mode else 96
            self._composer_canvas.coords(self._input_win_id, left_x, 28)
            self._composer_canvas.itemconfigure(self._input_win_id, width=max(60, cw - right_pad))

        # Live-update chat bubbles & agent labels
        for bubble in self._user_bubbles:
            bubble.set_fill(bubble_bg)
        for bubble in self._agent_bubbles:
            bubble.set_role_color(accent)
            bubble.set_text_mode(txt_mode)

        # Update active tab button highlight in header
        self._update_nav_tabs()

        # Avoid destroying/rebuilding Reminders or Clipboard widget trees 11x/sec during RGB ticks
        # (and never wipe an active inline Reminder edit form!)
        if not from_rgb:
            if self._active_view == "reminders" and self._editing_rem_id is None:
                self._refresh_reminders_ui()
            elif self._active_view == "clipboard":
                self._refresh_clipboard_ui()

    def _update_nav_tabs(self) -> None:
        tabs = {
            "chat": self._chat_btn,
            "browser": self._browser_btn,
            "clipboard": self._clipboard_btn,
            "reminders": self._reminders_btn,
            "settings": self._settings_btn,
        }
        for name, btn in tabs.items():
            if name == self._active_view:
                btn.set_colors(BG_CARD, BG_CARD_HOVER, "#FFFFFF", "#FFFFFF")
                btn.set_active(True, self._accent)
            else:
                btn.set_colors(BG_HEADER, BG_CARD, TEXT_MUTED, TEXT_MAIN)
                btn.set_active(False)

    _VIEW_TITLES = {
        "browser": "Browser",
        "settings": "Settings",
        "reminders": "Reminders",
        "clipboard": "Clipboard",
        "chat": "Vector",
    }

    def _get_status_pill_colors(self) -> Tuple[str, str]:
        if self._state == "working":
            return STATUS_WORK, STATUS_WORK
        if self._state == "error":
            return STATUS_ERR, STATUS_ERR
        return self._accent, TEXT_MAIN

    def _show_body_veil(self, width: int, height: int, alpha: float) -> None:
        """Position and set opacity on the solid BG_PANEL DWM fade veil over self._body."""
        if not hasattr(self, "_body_veil") or self._app_closing:
            return
        self._hide_ambient_glow()
        try:
            mx, my = self._compute_menu_pos(width, height)
            bx = mx + 2
            by = my + 49
            bw = max(10, int(width) - 4)
            bh = max(10, int(height) - 51)
            self._body_veil.configure(bg=BG_PANEL)
            self._body_veil.geometry(f"{bw}x{bh}+{bx}+{by}")
            if not self._body_veil_visible:
                win32_utils.set_window_alpha(self._body_veil_hwnd, alpha)
                self._body_veil.deiconify()
                self._body_veil_visible = True
            else:
                win32_utils.set_window_alpha(self._body_veil_hwnd, alpha)
            win32_utils.keep_window_topmost(self._body_veil_hwnd)
        except Exception:
            pass

    def _hide_body_veil(self) -> None:
        if not hasattr(self, "_body_veil"):
            return
        try:
            if self._body_veil_visible:
                self._body_veil.withdraw()
                self._body_veil_visible = False
        except Exception:
            self._body_veil_visible = False
        if not self._app_closing and not self._menu_closing:
            self._sync_ambient_glow(force=True)

    def _on_ambient_glow_toggle(self) -> None:
        if hasattr(self, "_var_ambient_glow"):
            self.config.ambient_glow = bool(self._var_ambient_glow.get())
            self._apply_theme_to_ui()

    def _hide_ambient_glow(self) -> None:
        if not hasattr(self, "_ambient_glow_win"):
            return
        try:
            self._ambient_glow_win.withdraw()
            root_hwnd = win32_utils.get_root_hwnd(self._ambient_glow_hwnd)
            if root_hwnd:
                win32_utils.user32.ShowWindow(root_hwnd, 0)  # SW_HIDE
        except Exception:
            pass
        self._ambient_glow_visible = False

    def _sync_ambient_glow(
        self,
        force: bool = False,
        pos_override: Optional[Tuple[int, int, int, int]] = None,
        alpha_scale: float = 1.0,
    ) -> None:
        """Render or hide the per-pixel-alpha radial accent glow overlay on non-Browser tabs."""
        if not hasattr(self, "_ambient_glow_win"):
            return
        if (
            self._app_closing
            or self._menu_closing
            or not self._menu_open
            or self._body_veil_visible
            or self._active_view == "browser"
            or not getattr(self.config, "ambient_glow", True)
        ):
            self._hide_ambient_glow()
            return
        try:
            if pos_override is not None:
                mx, my, w, h = pos_override
            else:
                w = int(self._current_menu_w)
                h = int(self._current_menu_h)
                mx, my = self._compute_menu_pos(w, h)
            bx = int(mx) + 2
            by = int(my) + 49
            bw = max(10, int(w) - 4)
            bh = max(10, int(h) - 51)
            hx = (self._accent or "#38BDF8").strip().lstrip("#")
            try:
                rgb = (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)) if len(hx) == 6 else (56, 189, 248)
            except ValueError:
                rgb = (56, 189, 248)
            base_alpha = 0.22 if (getattr(self.config, "ui_mode", "dark") == "light") else 0.26
            max_alpha = round(base_alpha * max(0.0, min(1.0, float(alpha_scale))), 4)
            state = (bx, by, bw, bh, rgb, max_alpha)
            if not force and self._ambient_glow_visible and self._ambient_glow_state == state:
                win32_utils.keep_window_topmost(self._ambient_glow_hwnd)
                return
            if not self._ambient_glow_visible:
                self._ambient_glow_win.deiconify()
                self._ambient_glow_visible = True
            win32_utils.render_radial_glow_window(
                self._ambient_glow_hwnd,
                bx,
                by,
                bw,
                bh,
                rgb,
                max_alpha=max_alpha,
                radius=0.72,
            )
            win32_utils.keep_window_topmost(self._ambient_glow_hwnd)
            self._ambient_glow_state = state
        except Exception:
            pass

    def _fade_header_elements(self, progress: float) -> None:
        """Smoothly fade header title, status pill (bg+dot+text), and all 7 nav icons from BG_HEADER."""
        u = max(0.0, min(1.0, float(progress)))
        dot_fg, txt_fg = self._get_status_pill_colors()
        pill_bg = _lerp_hex(BG_HEADER, BG_CARD, u)
        try:
            self._title_lbl.configure(fg=_lerp_hex(BG_HEADER, TEXT_MAIN, u))
            self._status_pill.configure(bg=pill_bg)
            self._status_inner.configure(bg=pill_bg)
            self._status_dot_lbl.configure(bg=pill_bg, fg=_lerp_hex(pill_bg, dot_fg, u))
            self._status_text_lbl.configure(bg=pill_bg, fg=_lerp_hex(pill_bg, txt_fg, u))
            for btn in self._all_nav_btns:
                btn.set_fade(u, BG_HEADER)
        except Exception:
            pass

    def _show_title_skeleton(self, shimmer: float = 0.0, opacity: float = 1.0) -> None:
        """Replace header title, status pill, and right nav icons with pulsing rounded skeleton boxes."""
        self._title_skeleton_active = True
        try:
            self._title_lbl.pack_forget()
            self._status_pill.pack_forget()
            if self._nav_bar.winfo_manager():
                for btn in self._all_nav_btns:
                    btn._hovered = False
                    btn.itemconfigure(btn._bg_id, fill=btn._fill)
                    btn._redraw_icon()
                self._nav_bar.pack_forget()

            show_status = not bool(getattr(self.config, "use_text_labels", False))
            self._title_skeleton.configure(width=self._header_skel_w if show_status else 62, bg=BG_HEADER)
            op = max(0.0, min(1.0, float(opacity)))
            raw_bg = _lerp_hex(BG_CARD, BG_CARD_HOVER, shimmer * 0.65)
            raw_bar = _lerp_hex(BG_CARD_HOVER, BORDER_SUBTLE, 0.35 + shimmer * 0.45)
            bg_col = _lerp_hex(BG_HEADER, raw_bg, op)
            bar_col = _lerp_hex(BG_HEADER, raw_bar, op)
            self._title_skeleton.itemconfigure(self._title_skel_bg, fill=bg_col)
            self._title_skeleton.itemconfigure(self._title_skel_bar, fill=bar_col)
            st_state = "normal" if show_status else "hidden"
            self._title_skeleton.itemconfigure(self._status_skel_bg, fill=bg_col, state=st_state)
            self._title_skeleton.itemconfigure(self._status_skel_dot, fill=bar_col, state=st_state)
            self._title_skeleton.itemconfigure(self._status_skel_bar, fill=bar_col, state=st_state)
            if not self._title_skeleton.winfo_ismapped():
                self._title_skeleton.pack(side="left")

            self._nav_skeleton.configure(bg=BG_HEADER)
            for sid in self._nav_skel_ids:
                self._nav_skeleton.itemconfigure(sid, fill=bg_col)
            if not self._nav_skeleton.winfo_ismapped():
                self._nav_skeleton.pack(side="right")
        except Exception:
            pass

    def _show_title_text(
        self,
        view_name: str,
        fg_color: Optional[str] = None,
        status_fade: float = 1.0,
        nav_fade: Optional[float] = None,
    ) -> None:
        """Restore the crisp tab title label, status pill, and right nav icons in the header."""
        self._title_skeleton_active = False
        try:
            self._title_skeleton.pack_forget()
            self._nav_skeleton.pack_forget()
            if not self._nav_bar.winfo_manager():
                self._nav_bar.pack(side="right")
            self._title_lbl.configure(
                text=self._VIEW_TITLES.get(view_name, "Vector"),
                fg=fg_color if fg_color is not None else TEXT_MAIN,
            )
            if not self._title_lbl.winfo_ismapped():
                self._title_lbl.pack(side="left")
            if not bool(getattr(self.config, "use_text_labels", False)):
                if not self._status_pill.winfo_manager():
                    self._status_pill.pack(side="left", padx=(5, 0))
                u = max(0.0, min(1.0, float(status_fade)))
                pill_bg = _lerp_hex(BG_HEADER, BG_CARD, u)
                dot_fg, txt_fg = self._get_status_pill_colors()
                self._status_pill.configure(bg=pill_bg)
                self._status_inner.configure(bg=pill_bg)
                self._status_dot_lbl.configure(bg=pill_bg, fg=_lerp_hex(pill_bg, dot_fg, u))
                self._status_text_lbl.configure(bg=pill_bg, fg=_lerp_hex(pill_bg, txt_fg, u))
            self._update_nav_tabs()
            if nav_fade is not None:
                nf = max(0.0, min(1.0, float(nav_fade)))
                for btn in self._all_nav_btns:
                    btn.set_fade(nf, BG_HEADER)
        except Exception:
            pass

    def _draw_body_skeleton(self, view_name: str, width: int, intensity: float) -> None:
        """Draw clean, minimalist rounded skeleton placeholders with zero harsh divider lines."""
        cv = self._transition_canvas
        try:
            cv.configure(bg=BG_PANEL)
            cv.delete("all")
            w = max(240, int(width))
            h = max(280, int(self.menu_h) - 52)
            a = max(0.0, min(1.0, float(intensity)))
            if a <= 0.02:
                return
            card_col = _lerp_hex(BG_PANEL, BG_CARD, a)
            hi_col = _lerp_hex(BG_PANEL, BG_CARD_HOVER, a)

            if view_name == "browser":
                # Rounded address-bar pill + clean rounded page surface skeleton
                _draw_rounded_rect(cv, 14, 12, w - 14, 40, r=10, fill=card_col, outline="")
                _draw_rounded_rect(cv, 14, 54, w - 14, h - 16, r=14, fill=card_col, outline="")
                _draw_rounded_rect(cv, 34, 86, int(w * 0.56), 102, r=7, fill=hi_col, outline="")
                _draw_rounded_rect(cv, 34, 114, w - 34, 128, r=6, fill=hi_col, outline="")
                _draw_rounded_rect(cv, 34, 138, int(w * 0.72), 152, r=6, fill=hi_col, outline="")
            elif view_name == "chat":
                # Soft rounded bubble skeletons + rounded composer pill
                _draw_rounded_rect(cv, 16, 22, int(w * 0.66), 66, r=14, fill=card_col, outline="")
                _draw_rounded_rect(cv, int(w * 0.38), 80, w - 16, 116, r=14, fill=hi_col, outline="")
                _draw_rounded_rect(cv, 16, 130, int(w * 0.74), 184, r=14, fill=card_col, outline="")
                _draw_rounded_rect(cv, 14, h - 68, w - 14, h - 14, r=18, fill=card_col, outline="")
            else:
                # Stacked rounded card skeletons (Settings / Reminders / Clipboard)
                for idx in range(3):
                    y1 = 16 + idx * 96
                    y2 = min(h - 16, y1 + 82)
                    if y2 - y1 < 30:
                        break
                    _draw_rounded_rect(cv, 14, y1, w - 14, y2, r=12, fill=card_col, outline="")
                    _draw_rounded_rect(cv, 28, y1 + 18, int(w * 0.52), y1 + 31, r=6, fill=hi_col, outline="")
                    _draw_rounded_rect(cv, 28, y1 + 42, w - 28, y1 + 54, r=5, fill=hi_col, outline="")
        except Exception:
            pass

    def _unpack_all_views(self) -> None:
        for v in (
            self._chat_view,
            self._browser_view,
            self._settings_view,
            self._reminders_view,
            self._clipboard_view,
            self._transition_canvas,
        ):
            try:
                v.pack_forget()
            except Exception:
                pass

    def _pack_view_content(self, target: str, preserve_scroll: bool = False) -> None:
        self._unpack_all_views()
        if target == "browser":
            self._browser_view.pack(fill="both", expand=True)
            self._browser_view.ensure_started()
        elif target == "settings":
            self._settings_view.pack(fill="both", expand=True)
            if not preserve_scroll:
                self._settings_canvas.yview_moveto(0.0)
        elif target == "reminders":
            self._refresh_reminders_ui()
            self._reminders_view.pack(fill="both", expand=True)
            if not preserve_scroll:
                self._rem_canvas.yview_moveto(0.0)
        elif target == "clipboard":
            self._refresh_clipboard_ui()
            self._clipboard_view.pack(fill="both", expand=True)
            if not preserve_scroll:
                self._clip_canvas.yview_moveto(0.0)
        else:
            self._chat_view.pack(fill="both", expand=True)

    def _cancel_resize_anim(self, restore_title: bool = False) -> None:
        if self._resize_anim_timer is not None:
            try:
                self.root.after_cancel(self._resize_anim_timer)
            except Exception:
                pass
            self._resize_anim_timer = None
        self._resize_animating = False
        self._hide_body_veil()
        if restore_title and self._title_skeleton_active:
            self._show_title_text(self._active_view)

    @staticmethod
    def _resolve_popup_dimensions(size_key: str) -> Tuple[int, int, int]:
        """Return screen-clamped (default_w, browser_w, height) for 'small', 'medium', or 'big'."""
        key = (size_key or "small").strip().lower()
        preset = POPUP_SIZE_PRESETS.get(key, POPUP_SIZE_PRESETS["small"])
        sw, sh = win32_utils.get_screen_size()
        def_w = max(360, min(int(preset["width"]), sw - 28))
        br_w = max(def_w + 48, min(int(preset["browser_width"]), sw - 24))
        h = max(420, min(int(preset["height"]), sh - 96))
        return def_w, br_w, h

    def _get_transition_ms(self) -> int:
        try:
            return max(0, min(1000, int(getattr(self.config, "transition_duration_ms", 280))))
        except Exception:
            return 280

    def _animate_popup_size_change(self, target_w: int, target_h: int) -> None:
        """Silky DWM fade-out of real tab elements -> 60fps empty-panel resize -> silky DWM fade-in."""
        self._cancel_resize_anim(restore_title=True)
        if self._app_closing or not self._menu_open or self._menu_closing or self._menu_animating:
            self._current_menu_w = target_w
            self._current_menu_h = target_h
            self.menu_h = target_h
            mx, my = self._compute_menu_pos(target_w, target_h)
            self._menu_target_pos = (mx, my)
            if not self._menu_animating:
                self.menu.geometry(f"{target_w}x{target_h}+{mx}+{my}")
            return

        start_w = self._current_menu_w
        start_h = self._current_menu_h
        self.menu_h = target_h
        active_view = self._active_view
        dur_ms = self._get_transition_ms()
        if dur_ms <= 0 or (start_w == target_w and start_h == target_h):
            self._current_menu_w = target_w
            self._current_menu_h = target_h
            mx, my = self._compute_menu_pos(target_w, target_h)
            self._menu_target_pos = (mx, my)
            self.menu.geometry(f"{target_w}x{target_h}+{mx}+{my}")
            self.menu.update_idletasks()
            if active_view == "browser" and hasattr(self, "_browser_view"):
                self._browser_view.sync_bounds()
            return

        saved_scroll = 0.0
        try:
            if active_view == "settings":
                saved_scroll = float(self._settings_canvas.yview()[0])
        except Exception:
            saved_scroll = 0.0

        self._resize_animating = True
        self._menu_alpha = 1.0
        try:
            self.menu.attributes("-alpha", 1.0)
        except Exception:
            pass
        # Swap header into pulsing skeleton boxes immediately (preventing icon movement jitter)
        # while the real tab body smoothly fades out under the solid BG_PANEL DWM veil.
        self._show_title_skeleton(0.15, opacity=0.25)
        self._show_body_veil(start_w, start_h, 0.0)

        t0 = time.perf_counter()
        dur_s = max(0.12, dur_ms / 1000.0)
        unpacked = {"done": False}
        revealed = {"done": False}
        last_geom = {"w": start_w, "h": start_h}

        def _tick() -> None:
            if self._app_closing or not self._menu_open or self._menu_closing:
                self._resize_anim_timer = None
                self._resize_animating = False
                self._hide_body_veil()
                return
            p = min(1.0, (time.perf_counter() - t0) / dur_s)

            if p < 0.30:
                # Phase 1: Real tab body fades smoothly out into solid BG_PANEL; header skeletons fade in
                u = _smootherstep(p / 0.30)
                self._show_body_veil(start_w, start_h, u)
                self._show_title_skeleton(0.15 + 0.45 * u, opacity=0.25 + 0.75 * u)
            elif p < 0.70:
                # Phase 2: Unpack body while 100% veiled, drop veil seamlessly, glide empty panel at 60fps
                if not unpacked["done"]:
                    unpacked["done"] = True
                    if hasattr(self, "_browser_view"):
                        self._browser_view.set_visible(False)
                    self._unpack_all_views()
                    self._transition_canvas.delete("all")
                    self._transition_canvas.configure(bg=BG_PANEL)
                    self._transition_canvas.pack(fill="both", expand=True)
                    self._hide_body_veil()
                u = (p - 0.30) / 0.40
                ease = _smootherstep(u)
                cur_w = int(round(start_w + (target_w - start_w) * ease))
                cur_h = int(round(start_h + (target_h - start_h) * ease))
                self._current_menu_w = cur_w
                self._current_menu_h = cur_h
                if cur_w != last_geom["w"] or cur_h != last_geom["h"]:
                    last_geom["w"] = cur_w
                    last_geom["h"] = cur_h
                    cur_mx, cur_my = self._compute_menu_pos(cur_w, cur_h)
                    self.menu.geometry(f"{cur_w}x{cur_h}+{cur_mx}+{cur_my}")
                shimmer = 0.55 + 0.45 * (1.0 - abs(2.0 * u - 1.0))
                # Gently fade skeletons down near end of morph so Phase 3 header reveal is silky
                skel_op = 1.0 if u < 0.75 else max(0.0, 1.0 - _smootherstep((u - 0.75) / 0.25))
                self._show_title_skeleton(shimmer, opacity=skel_op)
            else:
                # Phase 3: Cover new exact-size tab at alpha=1.0, pack real tab ONCE, fade veil 1->0 & header 0->1
                if not revealed["done"]:
                    revealed["done"] = True
                    self._current_menu_w = target_w
                    self._current_menu_h = target_h
                    end_mx, end_my = self._compute_menu_pos(target_w, target_h)
                    self._menu_target_pos = (end_mx, end_my)
                    self.menu.geometry(f"{target_w}x{target_h}+{end_mx}+{end_my}")
                    self._show_body_veil(target_w, target_h, 1.0)
                    self._pack_view_content(active_view, preserve_scroll=True)
                    if active_view == "settings" and saved_scroll > 0.0:
                        try:
                            self.menu.update_idletasks()
                            self._settings_canvas.yview_moveto(saved_scroll)
                        except Exception:
                            pass
                    if active_view == "browser" and hasattr(self, "_browser_view"):
                        self.menu.update_idletasks()
                        self._browser_view.set_visible(True)
                    self._show_title_text(active_view, fg_color=BG_HEADER, status_fade=0.0, nav_fade=0.0)
                u = _smootherstep((p - 0.70) / 0.30)
                self._show_body_veil(target_w, target_h, max(0.0, 1.0 - u))
                self._fade_header_elements(u)

            if p < 1.0:
                self._resize_anim_timer = self.root.after(10, _tick)
            else:
                self._resize_anim_timer = None
                self._resize_animating = False
                self._hide_body_veil()
                self._show_title_text(active_view, fg_color=TEXT_MAIN, status_fade=1.0, nav_fade=1.0)
                self.menu.update_idletasks()
                win32_utils.keep_window_topmost(int(self.menu.winfo_id()))
                if self._active_view == "browser" and self._menu_open and not self._menu_closing:
                    self._browser_view.set_visible(True)
                    self._start_browser_hover_watch()
                elif self._active_view == "chat":
                    self._scroll_chat_to_bottom()

        self._resize_anim_timer = self.root.after(10, _tick)

    def _animate_menu_transition(
        self,
        prev_view: str,
        target_view: str,
        start_w: int,
        target_w: int,
    ) -> None:
        """Silky 60fps solid-background tab transition with true DWM body & header fades.

        Fades out real outgoing elements into solid BG_PANEL, smoothly glides width (if changing)
        with pulsing header skeletons, then smoothly fades in real incoming elements & header.
        """
        self._cancel_resize_anim()
        if self._app_closing or not self._menu_open or self._menu_closing:
            return

        self._menu_alpha = 1.0
        try:
            self.menu.attributes("-alpha", 1.0)
        except Exception:
            pass

        if target_view == "browser":
            self._browser_view.ensure_started()

        base_ms = self._get_transition_ms()
        if base_ms <= 0:
            if hasattr(self, "_browser_view") and target_view != "browser":
                self._browser_view.set_visible(False)
            self._current_menu_w = target_w
            self._current_menu_h = self.menu_h
            end_mx, end_my = self._compute_menu_pos(target_w, self.menu_h)
            self._menu_target_pos = (end_mx, end_my)
            self.menu.geometry(f"{target_w}x{self.menu_h}+{end_mx}+{end_my}")
            self._pack_view_content(target_view)
            self._show_title_text(target_view, fg_color=TEXT_MAIN, status_fade=1.0, nav_fade=1.0)
            self.menu.update_idletasks()
            win32_utils.keep_window_topmost(int(self.menu.winfo_id()))
            if self._active_view == "browser" and self._menu_open and not self._menu_closing:
                self._browser_view.set_visible(True)
                self._start_browser_hover_watch()
            elif self._active_view == "chat":
                self._scroll_chat_to_bottom()
            self._sync_ambient_glow(force=True)
            return

        needs_resize = start_w != target_w
        eff_ms = base_ms if needs_resize else max(120, int(round(base_ms * 0.78)))
        dur_s = eff_ms / 1000.0
        self._resize_animating = True
        self._show_title_skeleton(0.15, opacity=0.25)
        self._show_body_veil(start_w, self.menu_h, 0.0)

        t0 = time.perf_counter()
        unpacked = {"done": False}
        revealed = {"done": False}
        last_geom = {"w": start_w}

        p_out_end = 0.30 if needs_resize else 0.45
        p_morph_end = 0.70 if needs_resize else 0.45

        def _tick() -> None:
            if self._app_closing or not self._menu_open or self._menu_closing:
                self._resize_anim_timer = None
                self._resize_animating = False
                self._hide_body_veil()
                return

            p = min(1.0, (time.perf_counter() - t0) / dur_s)

            if p < p_out_end:
                # Phase 1: Real outgoing tab body dissolves smoothly into solid BG_PANEL
                u = _smootherstep(p / p_out_end)
                self._show_body_veil(start_w, self.menu_h, u)
                self._show_title_skeleton(0.15 + 0.45 * u, opacity=0.25 + 0.75 * u)
            elif needs_resize and p < p_morph_end:
                # Phase 2: Unpack outgoing tab while 100% veiled, glide empty panel smoothly at 60fps
                if not unpacked["done"]:
                    unpacked["done"] = True
                    if hasattr(self, "_browser_view"):
                        self._browser_view.set_visible(False)
                    self._unpack_all_views()
                    self._transition_canvas.delete("all")
                    self._transition_canvas.configure(bg=BG_PANEL)
                    self._transition_canvas.pack(fill="both", expand=True)
                    self._hide_body_veil()
                u = (p - p_out_end) / (p_morph_end - p_out_end)
                ease = _smootherstep(u)
                cur_w = int(round(start_w + (target_w - start_w) * ease))
                self._current_menu_w = cur_w
                if cur_w != last_geom["w"]:
                    last_geom["w"] = cur_w
                    cur_mx, cur_my = self._compute_menu_pos(cur_w, self.menu_h)
                    self.menu.geometry(f"{cur_w}x{self.menu_h}+{cur_mx}+{cur_my}")
                shimmer = 0.55 + 0.45 * (1.0 - abs(2.0 * u - 1.0))
                skel_op = 1.0 if u < 0.75 else max(0.0, 1.0 - _smootherstep((u - 0.75) / 0.25))
                self._show_title_skeleton(shimmer, opacity=skel_op)
            else:
                # Phase 3: Cover exact-size destination at alpha=1.0, pack incoming tab, fade veil 1->0 & header 0->1
                if not revealed["done"]:
                    revealed["done"] = True
                    if hasattr(self, "_browser_view") and target_view != "browser":
                        self._browser_view.set_visible(False)
                    self._current_menu_w = target_w
                    self._current_menu_h = self.menu_h
                    end_mx, end_my = self._compute_menu_pos(target_w, self.menu_h)
                    self._menu_target_pos = (end_mx, end_my)
                    self.menu.geometry(f"{target_w}x{self.menu_h}+{end_mx}+{end_my}")
                    self._show_body_veil(target_w, self.menu_h, 1.0)
                    self._pack_view_content(target_view)
                    if target_view == "browser" and hasattr(self, "_browser_view"):
                        self.menu.update_idletasks()
                        self._browser_view.set_visible(True)
                    self._show_title_text(target_view, fg_color=BG_HEADER, status_fade=0.0, nav_fade=0.0)
                u = _smootherstep((p - p_morph_end) / max(0.01, 1.0 - p_morph_end))
                self._show_body_veil(target_w, self.menu_h, max(0.0, 1.0 - u))
                self._fade_header_elements(u)

            if p < 1.0:
                self._resize_anim_timer = self.root.after(10, _tick)
            else:
                self._resize_anim_timer = None
                self._resize_animating = False
                self._hide_body_veil()
                self._show_title_text(target_view, fg_color=TEXT_MAIN, status_fade=1.0, nav_fade=1.0)
                self.menu.update_idletasks()
                win32_utils.keep_window_topmost(int(self.menu.winfo_id()))
                if self._active_view == "browser" and self._menu_open and not self._menu_closing:
                    self._browser_view.set_visible(True)
                    self._start_browser_hover_watch()
                elif self._active_view == "chat":
                    self._scroll_chat_to_bottom()

        self._resize_anim_timer = self.root.after(10, _tick)

    def _switch_view(self, target: str) -> None:
        if self._app_closing:
            return
        desired_w = self.MENU_W_BROWSER if target == "browser" else self.MENU_W_DEFAULT
        if (
            target == self._active_view
            and self._current_menu_w == desired_w
            and not self._resize_animating
        ):
            if target == "browser" and self._menu_open and not self._menu_closing and not self._menu_animating:
                self._browser_view.ensure_started()
                self._browser_view.set_visible(True)
            return

        prev_view = self._active_view
        self._hide_slash_popup()
        self._stop_browser_hover_watch()
        self._cancel_resize_anim()

        will_animate = bool(
            self._menu_open
            and not self._menu_closing
            and not self._menu_animating
            and self._get_transition_ms() > 0
        )
        if hasattr(self, "_browser_view") and not (will_animate and prev_view == "browser"):
            self._browser_view.set_visible(False)

        self._active_view = target
        self._editing_rem_id = None
        self.MENU_W = desired_w
        self._update_nav_tabs()
        self._menu_target_pos = self._compute_menu_pos(desired_w)

        if self._menu_open and not self._menu_closing and not self._menu_animating:
            self._animate_menu_transition(prev_view, target, self._current_menu_w, desired_w)
        else:
            self._current_menu_w = desired_w
            self._pack_view_content(target)
            self._show_title_text(target)
            if not self._menu_animating:
                mx, my = self._menu_target_pos
                self.menu.geometry(f"{desired_w}x{self.menu_h}+{mx}+{my}")

    def open_browser_tab(self, target: str = "") -> None:
        """Thread-safe: open Vector popup on the embedded Chromium Browser tab and load target."""
        def _ui() -> None:
            if not self._menu_open or self._menu_closing:
                self._switch_view("browser")
                self.open_menu(pin=False)
            else:
                self._switch_view("browser")
            if target:
                self._browser_view.navigate(target)
        try:
            self.root.after(0, _ui)
        except Exception:
            pass

    def _stop_browser_hover_watch(self) -> None:
        if self._browser_hover_timer is not None:
            try:
                self.root.after_cancel(self._browser_hover_timer)
            except Exception:
                pass
            self._browser_hover_timer = None

    def _start_browser_hover_watch(self) -> None:
        """Watch real cursor position while on Browser tab so leaving WebView2 auto-hides cleanly."""
        self._stop_browser_hover_watch()
        if self._app_closing or not self._menu_open or self._menu_closing or self._pinned or self._active_view != "browser":
            return

        def _watch() -> None:
            self._browser_hover_timer = None
            if self._app_closing or not self._menu_open or self._menu_closing or self._pinned or self._active_view != "browser":
                return
            px, py = win32_utils.get_real_cursor_pos()
            inside = self._point_in_window(self.dock, px, py) or self._point_in_window(self.menu, px, py)
            if not inside:
                if self._close_timer is None:
                    self._close_timer = self.root.after(
                        max(160, int(self.config.hover_close_delay_ms)),
                        self._check_pointer_and_close,
                    )
            elif self._close_timer is not None:
                try:
                    self.root.after_cancel(self._close_timer)
                except Exception:
                    pass
                self._close_timer = None
            self._browser_hover_timer = self.root.after(200, _watch)

        self._browser_hover_timer = self.root.after(200, _watch)

    def close_browser(self) -> None:
        """Cleanly dispose embedded Chromium WebView2 resources and pending timers on shutdown."""
        self.cancel_all_timers()
        if hasattr(self, "_browser_view"):
            try:
                self._browser_view.close()
            except Exception:
                pass

    def cancel_all_timers(self) -> None:
        """Cancel all active Tk after() timers owned by the widget."""
        self._cancel_timers()
        self._stop_browser_hover_watch()
        self._cancel_menu_anim()
        self._cancel_resize_anim(restore_title=True)
        for tid in self._startup_timers:
            try:
                self.root.after_cancel(tid)
            except Exception:
                pass
        self._startup_timers.clear()
        for attr in ("_dock_anim_timer", "_track_timer", "_pulse_timer", "_rgb_timer"):
            tid = getattr(self, attr, None)
            if tid is not None:
                try:
                    self.root.after_cancel(tid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _format_custom_sound_label(self) -> str:
        if self.config.notif_sound == "custom" and self.config.notif_sound_path:
            return f"Custom WAV: {Path(self.config.notif_sound_path).name}"
        return "Tip: Click 'Custom' to pick any .wav sound file"

    def _preview_notif_sound(self, vol: int) -> None:
        play_notification_sound(vol, preset=self.config.notif_sound, custom_path=self.config.notif_sound_path)

    def _select_sound(self, sound_key: str) -> None:
        if sound_key == "custom":
            was_pinned = self._pinned
            self._pinned = True
            path = filedialog.askopenfilename(
                parent=self.menu,
                title="Select custom notification sound (.wav)",
                filetypes=[("WAV audio", "*.wav"), ("All files", "*.*")],
            )
            self._pinned = was_pinned
            if not path:
                return
            self.config.notif_sound_path = path
        self.config.notif_sound = sound_key
        self.config.save()
        self._custom_sound_lbl.configure(text=self._format_custom_sound_label())
        self._apply_theme_to_ui()
        self._preview_notif_sound(self._vol_slider.get_volume())

    def _on_volume_changed(self, vol: int) -> None:
        self.config.notif_volume = max(0, min(100, int(vol)))
        self.config.save()

    def _select_record_duration(self, secs: int) -> None:
        self.config.record_duration_sec = max(1, min(600, int(secs)))
        self._var_rec_duration.set(str(self.config.record_duration_sec))
        self.config.save()
        self._apply_theme_to_ui()

    def _on_replay_toggle(self) -> None:
        self.config.replay_buffer_enabled = bool(self._var_replay_buffer.get())
        self.config.save()
        self.on_config_changed()

    def _select_replay_fps(self, fps: int) -> None:
        self.config.replay_fps = max(2, min(24, int(fps)))
        self.config.save()
        self._apply_theme_to_ui()
        self.on_config_changed()

    def _select_ai_mode(self, mode_key: str) -> None:
        self.config.set_ai_mode(mode_key)
        self.config.save()
        self._apply_theme_to_ui()
        self.on_config_changed()

    def _select_llm_provider(self, provider_key: str) -> None:
        key = (provider_key or "ollama").strip().lower()
        self._var_llm_provider.set(key)
        preset = LLM_PROVIDERS.get(key)
        if preset:
            self._var_llm_url.set(str(preset["default_url"]))
            self._var_llm_model.set(str(preset["default_model"]))
        for p_k, btn in getattr(self, "_provider_cards", {}).items():
            is_sel = p_k == key
            try:
                btn.configure(
                    font=("Segoe UI", 8, "bold" if is_sel else "normal"),
                    highlightbackground=self._accent if is_sel else BORDER_SUBTLE,
                )
            except Exception:
                pass

    def _run_local_llm_autodetect(self) -> None:
        """Scan common local LLM tools in a background thread and auto-fill Settings."""
        import threading

        if hasattr(self, "_detect_llm_status"):
            self._detect_llm_status.configure(text="Scanning local LLM servers (Ollama, LM Studio, llama.cpp, Jan, vLLM, GPT4All)...")

        def _worker() -> None:
            found = detect_local_llms(timeout=0.65)

            def _apply() -> None:
                if not found:
                    if hasattr(self, "_detect_llm_status"):
                        self._detect_llm_status.configure(
                            text="No running local LLM server found. Start Ollama, LM Studio, llama.cpp, or Jan and try again."
                        )
                    return

                best = found[0]
                self._select_llm_provider(str(best["provider"]))
                self._var_llm_url.set(str(best["url"]))
                self._var_llm_model.set(str(best["model"]))
                self._var_llm_api_key.set("")

                summary_parts = [f"{item['tool']} ({item['model']})" for item in found[:3]]
                extra = f" +{len(found) - 3} more" if len(found) > 3 else ""
                if hasattr(self, "_detect_llm_status"):
                    self._detect_llm_status.configure(
                        text=f"Detected: {', '.join(summary_parts)}{extra}. Click Save to apply."
                    )

            try:
                self.root.after(0, _apply)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _run_one_click_update(self) -> None:
        """Check GitHub and install the latest Vector update in a background thread."""
        if getattr(self, "_updating", False):
            return
        self._updating = True
        import threading
        import time
        import updater

        def _set_status(msg: str) -> None:
            def _ui() -> None:
                if not self._app_closing and hasattr(self, "_update_status_lbl"):
                    try:
                        self._update_status_lbl.configure(text=msg)
                    except Exception:
                        pass
            try:
                self.root.after(0, _ui)
            except Exception:
                pass

        _set_status("Checking GitHub for updates...")

        def _worker() -> None:
            try:
                res = updater.apply_update(on_progress=_set_status)
                if not res.get("ok"):
                    _set_status(f"Update failed: {res.get('error', 'Unknown error')}")
                    return
                if not res.get("updated"):
                    _set_status(str(res.get("message") or "Vector is already up to date!"))
                    return
                _set_status(f"{res.get('message')} Restarting Vector...")
                if updater.relaunch_vector():
                    time.sleep(0.35)
                    try:
                        self.root.after(0, self.on_quit)
                    except Exception:
                        pass
            finally:
                self._updating = False

        threading.Thread(target=_worker, daemon=True).start()

    def _launch_builtin_browser(self) -> None:
        self._switch_view("browser")

    def _run_builtin_speedtest(self) -> None:
        self._switch_view("chat")
        self.on_submit("/speedtest", None)

    def _open_plugins_folder(self) -> None:
        import os
        from plugin_manager import PLUGINS_DIR

        folder = self.plugin_manager.ensure_dir() if self.plugin_manager is not None else PLUGINS_DIR
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(folder))
        except Exception:
            pass

    def _reload_plugins_clicked(self) -> None:
        if self.plugin_manager is None:
            return
        loaded, errs = self.plugin_manager.reload()
        self._populate_plugins_list()
        if hasattr(self, "_plugins_status_lbl"):
            msg = f"Loaded {loaded} plugin(s)" + (f" ({errs} error)" if errs else " cleanly.")
            self._plugins_status_lbl.configure(text=msg)

    def refresh_plugins_ui(self) -> None:
        try:
            self.root.after(0, self._populate_plugins_list)
        except Exception:
            pass

    def _populate_plugins_list(self) -> None:
        if not hasattr(self, "_plugins_list_frame"):
            return
        for child in self._plugins_list_frame.winfo_children():
            child.destroy()
        if self.plugin_manager is None or not self.plugin_manager.plugins:
            empty = tk.Label(
                self._plugins_list_frame,
                text="No plugins found in plugins/.",
                fg=TEXT_MUTED,
                bg=BG_CARD,
                font=("Segoe UI", 8),
                anchor="w",
            )
            empty.pack(fill="x", pady=2)
            self._bind_settings_scroll(empty)
            return

        for pid, info in self.plugin_manager.plugins.items():
            row = tk.Frame(self._plugins_list_frame, bg=BG_PANEL, padx=8, pady=6)
            row.pack(fill="x", pady=2)
            self._bind_settings_scroll(row)

            left = tk.Frame(row, bg=BG_PANEL)
            left.pack(side="left", fill="x", expand=True)
            self._bind_settings_scroll(left)

            t_lbl = tk.Label(
                left,
                text=f"{info.name} v{info.version}",
                fg=TEXT_MAIN,
                bg=BG_PANEL,
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            )
            t_lbl.pack(fill="x")
            self._bind_settings_scroll(t_lbl)

            if info.error:
                sub_txt = f"Error: {info.error[:52]}"
                sub_fg = STATUS_ERR
            elif not info.enabled:
                sub_txt = "Disabled"
                sub_fg = TEXT_MUTED
            else:
                cmds = ", ".join(info.commands) if info.commands else info.description or "Active"
                sub_txt = cmds[:56]
                sub_fg = TEXT_MUTED

            s_lbl = tk.Label(
                left,
                text=sub_txt,
                fg=sub_fg,
                bg=BG_PANEL,
                font=("Segoe UI", 7),
                anchor="w",
            )
            s_lbl.pack(fill="x")
            self._bind_settings_scroll(s_lbl)

            var = tk.BooleanVar(value=info.enabled)

            def _toggle(p_id=pid, v=var) -> None:
                if self.plugin_manager is not None:
                    self.plugin_manager.set_enabled(p_id, bool(v.get()))
                    self._populate_plugins_list()

            sw = ToggleSwitch(row, var, accent=self._accent, bg=BG_PANEL, command=_toggle)
            sw.pack(side="right", padx=(6, 0))
            self._bind_settings_scroll(sw)

    def _create_desktop_shortcut_clicked(self) -> None:
        """Create a 'Vector' Desktop shortcut with the rounded black cursor icon."""
        import threading
        import desktop_shortcut

        def _set_msg(msg: str) -> None:
            def _ui() -> None:
                if hasattr(self, "_shortcut_status_lbl"):
                    try:
                        self._shortcut_status_lbl.configure(text=msg)
                    except Exception:
                        pass
            try:
                self.root.after(0, _ui)
            except Exception:
                pass

        _set_msg("Creating Desktop shortcut...")

        def _worker() -> None:
            ok, msg = desktop_shortcut.create_desktop_shortcut()
            _set_msg("Desktop shortcut 'Vector' created!" if ok else msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _save_settings(self) -> None:
        self.config.hide_on_idle = bool(self._var_hide_idle.get())
        self.config.move_real_cursor = bool(self._var_real_cursor.get())
        self.config.track_clipboard = bool(self._var_track_clip.get())
        self.config.use_text_labels = bool(self._var_text_labels.get())
        if hasattr(self, "_var_ambient_glow"):
            self.config.ambient_glow = bool(self._var_ambient_glow.get())
        self.config.notif_volume = self._vol_slider.get_volume()
        self.config.replay_buffer_enabled = bool(self._var_replay_buffer.get())
        if hasattr(self, "_var_start_with_windows"):
            want_startup = bool(self._var_start_with_windows.get())
            self.config.start_with_windows = want_startup
            try:
                import desktop_shortcut

                desktop_shortcut.set_startup_enabled(want_startup)
            except Exception:
                pass
        try:
            rec_secs = int(float(self._var_rec_duration.get().strip()))
            self.config.record_duration_sec = max(1, min(600, rec_secs))
        except Exception:
            pass
        self._var_rec_duration.set(str(self.config.record_duration_sec))
        if hasattr(self, "_var_trans_ms"):
            try:
                tr_ms = int(float(self._var_trans_ms.get().strip()))
                self.config.transition_duration_ms = max(0, min(1000, tr_ms))
            except Exception:
                pass
            self._var_trans_ms.set(str(self.config.transition_duration_ms))
        self.config.llm_provider = (self._var_llm_provider.get() or "ollama").strip().lower()
        self.config.llm_url = self._var_llm_url.get().strip()
        self.config.llm_model = self._var_llm_model.get().strip() or "llama3.2"
        self.config.llm_api_key = self._var_llm_api_key.get().strip()
        self.config.save()
        self._apply_theme_to_ui()
        self.on_config_changed()
        self._switch_view("chat")
        self.append_log(
            f"Settings saved (mode: {self.config.ai_mode.title()}, color: {self.config.theme_color.title()}).",
            "muted",
        )

    # ------------------------------------------------------------------
    # Live Auto-Hide Taskbar Tracking
    # ------------------------------------------------------------------

    def _start_taskbar_tracker(self) -> None:
        # Adaptive polling: 35ms while taskbar is sliding (auto-hide), 250ms when stationary (~85% fewer idle wakeups)
        still_ticks = 0

        def _tick() -> None:
            nonlocal still_ticks
            moved = self._sync_to_taskbar(force=False)
            if moved:
                still_ticks = 0
                delay = 35
            else:
                still_ticks = min(still_ticks + 1, 20)
                delay = 35 if still_ticks < 8 else 250
            self._track_timer = self.root.after(delay, _tick)

        self._track_timer = self.root.after(35, _tick)

    def _compute_dock_target_pos(self) -> Tuple[int, int]:
        sw, sh = win32_utils.get_screen_size()
        tb_l, tb_t, _tb_r, _tb_b = win32_utils.get_taskbar_rect()

        margin_x = 12
        margin_y = 8

        if tb_t >= sh // 2:
            anchor_bottom = max(self.DOCK_H + margin_y + 8, min(tb_t, sh))
            dx = sw - self.DOCK_W - margin_x
            dy = anchor_bottom - self.DOCK_H - margin_y
        elif tb_l >= sw // 2:
            dx = min(tb_l, sw) - self.DOCK_W - margin_x
            dy = sh - self.DOCK_H - margin_y
        else:
            dx = sw - self.DOCK_W - margin_x
            dy = sh - self.DOCK_H - margin_y

        dx = max(8, min(sw - self.DOCK_W - 8, int(dx)))
        dy = max(8, min(sh - self.DOCK_H - 8, int(dy)))
        return (dx, dy)

    def _compute_menu_pos(
        self,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ) -> Tuple[int, int]:
        sw, _sh = win32_utils.get_screen_size()
        margin_x = 12
        w = int(width if width is not None else self.MENU_W)
        h = int(height if height is not None else self.menu_h)
        dx, dy = self._last_dock_pos or self._compute_dock_target_pos()
        mx = max(8, min(sw - w - margin_x, dx + self.DOCK_W - w))
        my = max(8, dy - h - 10)
        return (int(mx), int(my))

    def _animate_dock_appear(self) -> None:
        """Smoothly fade and glide the floating Vector dock pill into the bottom-right corner on startup."""
        dx, dy = self._compute_dock_target_pos()
        self._last_dock_pos = (dx, dy)
        self._menu_target_pos = self._compute_menu_pos(self.MENU_W, self.menu_h)

        dur_ms = int(round(self._get_transition_ms() * 0.90))
        if dur_ms <= 0:
            self._dock_animating = False
            self._dock_alpha = 1.0
            self.dock.geometry(f"{self.DOCK_W}x{self.DOCK_H}+{dx}+{dy}")
            self.dock.deiconify()
            self.dock.update_idletasks()
            hwnd = int(self.dock.winfo_id())
            win32_utils.set_window_alpha(hwnd, 1.0, transparent_rgb=(1, 2, 3))
            win32_utils.keep_window_topmost(hwnd)
            return

        start_offset = 16
        self._dock_animating = True
        self._dock_alpha = 0.0

        self.dock.geometry(f"{self.DOCK_W}x{self.DOCK_H}+{dx}+{dy + start_offset}")
        self.dock.deiconify()
        self.dock.update_idletasks()
        hwnd = int(self.dock.winfo_id())
        win32_utils.set_window_alpha(hwnd, 0.0, transparent_rgb=(1, 2, 3))
        win32_utils.keep_window_topmost(hwnd)

        t0 = time.perf_counter()
        dur_s = max(0.08, dur_ms / 1000.0)

        def _tick_appear() -> None:
            if self._app_closing:
                self._dock_anim_timer = None
                return
            p = min(1.0, (time.perf_counter() - t0) / dur_s)
            ease = 1.0 - (1.0 - p) ** 3
            cur_y = int(round(dy + start_offset * (1.0 - ease)))
            self._dock_alpha = min(1.0, ease)
            try:
                self.dock.geometry(f"{self.DOCK_W}x{self.DOCK_H}+{dx}+{cur_y}")
                win32_utils.set_window_alpha(hwnd, self._dock_alpha, transparent_rgb=(1, 2, 3))
            except Exception:
                pass
            if p < 1.0:
                self._dock_anim_timer = self.root.after(10, _tick_appear)
            else:
                self._dock_anim_timer = None
                self._dock_animating = False
                self._dock_alpha = 1.0
                try:
                    win32_utils.set_window_alpha(hwnd, 1.0, transparent_rgb=(1, 2, 3))
                except Exception:
                    pass
                self._sync_to_taskbar(force=True)

        self._dock_anim_timer = self.root.after(10, _tick_appear)

    def animate_close(self, on_done: Callable[[], None]) -> None:
        """Smoothly fade and glide out the widget (and open popup) before shutting down."""
        if self._app_closing:
            return
        self._app_closing = True
        self.cancel_all_timers()

        self._hide_slash_popup()
        self._hide_body_veil()
        self._hide_ambient_glow()
        if hasattr(self, "_browser_view"):
            self._browser_view.set_visible(False)

        self._dock_animating = True
        self._menu_animating = True
        self._menu_closing = True
        menu_was_visible = False
        try:
            menu_was_visible = bool(self._menu_open or self.menu.state() == "normal")
        except Exception:
            menu_was_visible = self._menu_open
        self._menu_open = False
        self._pinned = False

        dur_ms = int(round(self._get_transition_ms() * 0.72))
        if dur_ms <= 0:
            try:
                self.menu.withdraw()
            except Exception:
                pass
            try:
                self.dock.withdraw()
            except Exception:
                pass
            on_done()
            return

        try:
            dx, dy = int(self.dock.winfo_x()), int(self.dock.winfo_y())
        except Exception:
            dx, dy = self._last_dock_pos or self._compute_dock_target_pos()

        start_dock_alpha = max(0.05, float(self._dock_alpha))
        dock_hwnd = int(self.dock.winfo_id())

        mx, my, mw, mh = self._menu_target_pos[0], self._menu_target_pos[1], self._current_menu_w, self._current_menu_h
        start_menu_alpha = max(0.05, float(self._menu_alpha))
        if menu_was_visible:
            try:
                mx = int(self.menu.winfo_x())
                my = int(self.menu.winfo_y())
                mw = max(200, int(self.menu.winfo_width()))
                mh = max(200, int(self.menu.winfo_height()))
            except Exception:
                pass

        t0 = time.perf_counter()
        dur_s = max(0.08, dur_ms / 1000.0)

        def _tick_close() -> None:
            p = min(1.0, (time.perf_counter() - t0) / dur_s)
            ease_alpha = _smootherstep(p)
            ease_slide = p * p
            cur_dock_alpha = max(0.0, start_dock_alpha * (1.0 - ease_alpha))
            cur_dy = int(round(dy + 14 * ease_slide))
            try:
                self.dock.geometry(f"{self.DOCK_W}x{self.DOCK_H}+{dx}+{cur_dy}")
                win32_utils.set_window_alpha(dock_hwnd, cur_dock_alpha, transparent_rgb=(1, 2, 3))
            except Exception:
                pass
            if menu_was_visible:
                cur_menu_alpha = max(0.0, start_menu_alpha * (1.0 - ease_alpha))
                cur_my = int(round(my + 16 * ease_slide))
                try:
                    self.menu.geometry(f"{mw}x{mh}+{mx}+{cur_my}")
                    self.menu.attributes("-alpha", cur_menu_alpha)
                except Exception:
                    pass
            if p < 1.0:
                self._dock_anim_timer = self.root.after(10, _tick_close)
            else:
                self._dock_anim_timer = None
                try:
                    self.menu.withdraw()
                except Exception:
                    pass
                try:
                    self.dock.withdraw()
                except Exception:
                    pass
                on_done()

        self._dock_anim_timer = self.root.after(10, _tick_close)

    def _sync_to_taskbar(self, force: bool = False) -> bool:
        if self._dock_animating or self._app_closing:
            return False

        pos = self._compute_dock_target_pos()

        actual_pos: Optional[Tuple[int, int]] = None
        try:
            actual_pos = (int(self.dock.winfo_x()), int(self.dock.winfo_y()))
        except Exception:
            actual_pos = None

        if not force and pos == self._last_dock_pos and actual_pos == pos:
            return False

        self._last_dock_pos = pos
        self.dock.geometry(f"{self.DOCK_W}x{self.DOCK_H}+{pos[0]}+{pos[1]}")
        win32_utils.keep_window_topmost(int(self.dock.winfo_id()))

        mx, my = self._compute_menu_pos(self.MENU_W)
        self._menu_target_pos = (mx, my)
        if not self._menu_animating and not self._resize_animating:
            self._current_menu_w = self.MENU_W
            self.menu.geometry(f"{self.MENU_W}x{self.menu_h}+{mx}+{my}")
        if self._menu_open:
            win32_utils.keep_window_topmost(int(self.menu.winfo_id()))
            if not self._menu_animating and not self._resize_animating:
                self._sync_ambient_glow()
        return True

    def get_notif_anchor(self) -> Tuple[int, int, int, int]:
        """Return (x, top_y, width, height) so toasts anchor cleanly right above the widget."""
        try:
            dx = int(self.dock.winfo_x())
            dy = int(self.dock.winfo_y())
        except Exception:
            dx, dy = self._last_dock_pos or (0, 0)
        if self._menu_open and not self._menu_closing:
            try:
                mx, my = self._menu_target_pos
                return (dx, my, self.DOCK_W, self.DOCK_H)
            except Exception:
                pass
        return (dx, dy, self.DOCK_W, self.DOCK_H)

    # ------------------------------------------------------------------
    # Chat Input Composer (Placeholder, Enter/Shift+Enter, History)
    # ------------------------------------------------------------------

    def _set_placeholder(self) -> None:
        self._placeholder_active = True
        self._input_text.delete("1.0", "end")
        self._input_text.insert("1.0", PLACEHOLDER)
        self._input_text.configure(fg=TEXT_MUTED)

    def _clear_placeholder(self) -> None:
        if self._placeholder_active:
            self._placeholder_active = False
            self._input_text.delete("1.0", "end")
            self._input_text.configure(fg=TEXT_MAIN)

    def _on_input_focus_in(self, _event: tk.Event) -> None:
        self._clear_placeholder()
        self._composer_canvas.itemconfigure(self._composer_bg, outline=self._accent)
        self._refresh_send_btn()

    def _on_input_focus_out(self, _event: tk.Event) -> None:
        self._composer_canvas.itemconfigure(self._composer_bg, outline=BORDER_SUBTLE)
        if not self._get_command_text():
            self._set_placeholder()
        self._refresh_send_btn()

    def _get_command_text(self) -> str:
        if self._placeholder_active:
            return ""
        return self._input_text.get("1.0", "end").strip()

    def _on_input_return(self, event: tk.Event) -> Optional[str]:
        if event.state & 0x0001:
            return None
        if self._slash_visible and self._slash_filtered:
            self._select_slash_item(self._slash_idx, execute=True)
            return "break"
        self._handle_submit()
        return "break"

    def _on_input_tab(self, _event: tk.Event) -> Optional[str]:
        if self._slash_visible and self._slash_filtered:
            self._select_slash_item(self._slash_idx, execute=False)
            return "break"
        return None

    def _on_input_key_release(self, event: tk.Event) -> None:
        self._refresh_send_btn()
        if event.keysym in ("Up", "Down", "Escape", "Return", "Tab"):
            return
        self._update_slash_popup()

    def _on_input_escape(self, _event: tk.Event) -> Optional[str]:
        if self._slash_visible:
            self._hide_slash_popup()
            return "break"
        self.close_menu(force=True)
        return "break"

    def _history_prev(self, _event: tk.Event) -> Optional[str]:
        if self._slash_visible and self._slash_filtered:
            self._highlight_slash_row(max(0, self._slash_idx - 1))
            return "break"
        if not self._history:
            return None
        if self._input_text.index("insert").split(".")[0] != "1":
            return None
        self._clear_placeholder()
        self._history_idx = max(0, self._history_idx - 1)
        self._input_text.delete("1.0", "end")
        self._input_text.insert("1.0", self._history[self._history_idx])
        return "break"

    def _history_next(self, _event: tk.Event) -> Optional[str]:
        if self._slash_visible and self._slash_filtered:
            self._highlight_slash_row(min(len(self._slash_filtered) - 1, self._slash_idx + 1))
            return "break"
        if not self._history:
            return None
        self._clear_placeholder()
        self._history_idx = min(len(self._history), self._history_idx + 1)
        self._input_text.delete("1.0", "end")
        if self._history_idx < len(self._history):
            self._input_text.insert("1.0", self._history[self._history_idx])
        return "break"

    # ------------------------------------------------------------------
    # Hover / Click Popup Mechanics
    # ------------------------------------------------------------------

    def _cancel_timers(self) -> None:
        for attr in ("_open_timer", "_close_timer"):
            tid = getattr(self, attr)
            if tid is not None:
                try:
                    self.root.after_cancel(tid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _on_dock_enter(self, _event: tk.Event) -> None:
        self._dock_hovered = True
        self._refresh_dock_visuals()
        if self._close_timer is not None:
            try:
                self.root.after_cancel(self._close_timer)
            except Exception:
                pass
            self._close_timer = None
        if not self._menu_open and self._open_timer is None:
            delay = max(250, int(self.config.hover_open_delay_ms))
            self._open_timer = self.root.after(delay, self._open_menu_if_still_hovered)

    def _open_menu_if_still_hovered(self) -> None:
        self._open_timer = None
        if self._menu_open:
            return
        px, py = win32_utils.get_real_cursor_pos()
        if self._dock_hovered and self._point_in_window(self.dock, px, py):
            self.open_menu(pin=False)
        else:
            self._dock_hovered = False
            self._refresh_dock_visuals()

    def _on_dock_leave(self, _event: tk.Event) -> None:
        px, py = win32_utils.get_real_cursor_pos()
        if self._point_in_window(self.dock, px, py):
            return
        self._dock_hovered = False
        self._refresh_dock_visuals()
        self._on_any_leave(_event)

    def _on_menu_enter(self, _event: tk.Event) -> None:
        self._cancel_timers()

    def _on_any_leave(self, _event: tk.Event) -> None:
        if self._pinned:
            return
        self._cancel_timers()
        self._close_timer = self.root.after(
            max(160, int(self.config.hover_close_delay_ms)),
            self._check_pointer_and_close,
        )

    def _check_pointer_and_close(self) -> None:
        self._close_timer = None
        if self._pinned or not self._menu_open:
            return
        px, py = win32_utils.get_real_cursor_pos()
        if self._point_in_window(self.dock, px, py) or self._point_in_window(self.menu, px, py):
            return
        if self.menu.focus_get() == self._input_text and self._get_command_text():
            return
        self.close_menu(force=True)

    @staticmethod
    def _point_in_window(win: tk.Misc, x: int, y: int) -> bool:
        try:
            wx, wy = win.winfo_rootx(), win.winfo_rooty()
            ww, wh = win.winfo_width(), win.winfo_height()
            return wx <= x <= wx + ww and wy <= y <= wy + wh
        except Exception:
            return False

    def _on_dock_click(self, _event: tk.Event) -> None:
        self._cancel_timers()
        if self._menu_open and self._pinned:
            self.close_menu(force=True)
        else:
            self.open_menu(pin=True)

    def _cancel_menu_anim(self) -> None:
        if self._menu_anim_timer is not None:
            try:
                self.root.after_cancel(self._menu_anim_timer)
            except Exception:
                pass
            self._menu_anim_timer = None
        self._menu_animating = False

    def _scroll_chat_to_bottom(self) -> None:
        try:
            self._messages_frame.update_idletasks()
            self._chat_canvas.configure(scrollregion=self._chat_canvas.bbox("all"))
            self._chat_canvas.yview_moveto(1.0)
        except Exception:
            pass

    def open_menu(self, pin: bool = False) -> None:
        if self._app_closing:
            return
        self._sync_to_taskbar(force=True)
        if pin:
            self._pinned = True
        if not self._menu_open or self._menu_closing:
            was_closing = self._menu_closing
            self._cancel_menu_anim()
            self._cancel_resize_anim(restore_title=True)
            self._menu_closing = False
            self._menu_open = True
            self._menu_animating = True
            self._refresh_dock_visuals()

            self._current_menu_w = self.MENU_W
            self._current_menu_h = self.menu_h
            mx, my = self._compute_menu_pos(self.MENU_W, self.menu_h)
            self._menu_target_pos = (mx, my)
            dur_ms = int(round(self._get_transition_ms() * 0.72))
            if dur_ms <= 0:
                self._menu_animating = False
                self._menu_alpha = 1.0
                self.menu.geometry(f"{self.MENU_W}x{self.menu_h}+{mx}+{my}")
                try:
                    self.menu.attributes("-alpha", 1.0)
                except Exception:
                    pass
                self.menu.deiconify()
                self.menu.attributes("-topmost", True)
                win32_utils.keep_window_topmost(int(self.menu.winfo_id()))
                self._scroll_chat_to_bottom()
                if self._active_view == "browser" and hasattr(self, "_browser_view"):
                    self.menu.update_idletasks()
                    self._browser_view.set_visible(True)
                    self._start_browser_hover_watch()
                else:
                    self._sync_ambient_glow(force=True)
            else:
                start_alpha = self._menu_alpha if was_closing else 0.0
                start_y = my + int(round(18 * (1.0 - start_alpha)))
                self._menu_alpha = start_alpha
                try:
                    self.menu.attributes("-alpha", start_alpha)
                except Exception:
                    pass
                self.menu.geometry(f"{self.MENU_W}x{self.menu_h}+{mx}+{start_y}")
                self.menu.deiconify()
                self.menu.attributes("-topmost", True)
                win32_utils.keep_window_topmost(int(self.menu.winfo_id()))
                if self._active_view != "browser":
                    self._sync_ambient_glow(
                        force=True,
                        pos_override=(mx, start_y, self.MENU_W, self.menu_h),
                        alpha_scale=start_alpha,
                    )
                self._scroll_chat_to_bottom()

                t0 = time.perf_counter()
                dur_s = max(0.06, dur_ms / 1000.0)

                def _tick_in() -> None:
                    if self._menu_closing or not self._menu_open or self._app_closing:
                        return
                    p = min(1.0, (time.perf_counter() - t0) / dur_s)
                    ease = 1.0 - (1.0 - p) ** 3
                    cur_w = self._current_menu_w
                    cur_h = self.menu_h
                    cur_mx, cur_my_target = self._compute_menu_pos(cur_w, cur_h)
                    cur_y = int(round(start_y + (cur_my_target - start_y) * ease))
                    self._menu_alpha = min(1.0, start_alpha + (1.0 - start_alpha) * ease)
                    self.menu.geometry(f"{cur_w}x{cur_h}+{cur_mx}+{cur_y}")
                    try:
                        self.menu.attributes("-alpha", self._menu_alpha)
                    except Exception:
                        pass
                    if self._active_view != "browser":
                        self._sync_ambient_glow(
                            force=True,
                            pos_override=(cur_mx, cur_y, cur_w, cur_h),
                            alpha_scale=self._menu_alpha,
                        )
                    if p < 1.0:
                        self._menu_anim_timer = self.root.after(10, _tick_in)
                    else:
                        self._menu_anim_timer = None
                        self._menu_animating = False
                        end_w = self.MENU_W
                        self._current_menu_w = end_w
                        self._current_menu_h = self.menu_h
                        end_mx, end_my = self._compute_menu_pos(end_w, self.menu_h)
                        self._menu_target_pos = (end_mx, end_my)
                        self.menu.geometry(f"{end_w}x{self.menu_h}+{end_mx}+{end_my}")
                        self._menu_alpha = 1.0
                        try:
                            self.menu.attributes("-alpha", 1.0)
                        except Exception:
                            pass
                        win32_utils.keep_window_topmost(int(self.menu.winfo_id()))
                        self._scroll_chat_to_bottom()
                        if self._active_view == "browser" and hasattr(self, "_browser_view"):
                            self.menu.update_idletasks()
                            self._browser_view.set_visible(True)
                            self._start_browser_hover_watch()
                        else:
                            self._sync_ambient_glow(force=True)

                self._menu_anim_timer = self.root.after(10, _tick_in)
        if pin and self._active_view == "chat":
            self.menu.focus_force()
            self._input_text.focus_set()
            if self._ambient_glow_visible:
                win32_utils.keep_window_topmost(self._ambient_glow_hwnd)

    def close_menu(self, force: bool = False) -> None:
        if self._app_closing:
            return
        if not force and self._pinned:
            return
        self._hide_slash_popup()
        self._hide_body_veil()
        self._hide_ambient_glow()
        if hasattr(self, "_browser_view"):
            self._browser_view.set_visible(False)
        self._pinned = False
        if not self._menu_open or self._menu_closing:
            self._hide_ambient_glow()
            return
        self._menu_open = False
        self._menu_closing = True
        self._cancel_menu_anim()
        self._cancel_resize_anim(restore_title=True)
        self._stop_browser_hover_watch()
        self._menu_animating = True
        self._hide_ambient_glow()
        self._refresh_dock_visuals()

        cur_w = self._current_menu_w
        cur_h = self._current_menu_h
        mx, my = self._compute_menu_pos(cur_w, cur_h)
        dur_ms = int(round(self._get_transition_ms() * 0.58))
        if dur_ms <= 0:
            self._menu_animating = False
            self._menu_closing = False
            self._menu_alpha = 1.0
            self.menu.withdraw()
            self._pack_view_content(self._active_view)
            self._show_title_text(self._active_view)
            self._current_menu_w = self.MENU_W
            self._current_menu_h = self.menu_h
            end_mx, end_my = self._compute_menu_pos(self.MENU_W, self.menu_h)
            self._menu_target_pos = (end_mx, end_my)
            self.menu.geometry(f"{self.MENU_W}x{self.menu_h}+{end_mx}+{end_my}")
            try:
                self.menu.attributes("-alpha", 1.0)
            except Exception:
                pass
            return

        start_alpha = max(0.05, float(self._menu_alpha))
        t0 = time.perf_counter()
        dur_s = max(0.06, dur_ms / 1000.0)

        def _tick_out() -> None:
            if self._menu_open or not self._menu_closing or self._app_closing:
                return
            p = min(1.0, (time.perf_counter() - t0) / dur_s)
            ease_slide = p * p
            ease_alpha = _smootherstep(p)
            cur_y = int(round(my + 16 * ease_slide))
            self._menu_alpha = max(0.0, start_alpha * (1.0 - ease_alpha))
            self.menu.geometry(f"{cur_w}x{cur_h}+{mx}+{cur_y}")
            try:
                self.menu.attributes("-alpha", self._menu_alpha)
            except Exception:
                pass
            if p < 1.0:
                self._menu_anim_timer = self.root.after(10, _tick_out)
            else:
                self._menu_anim_timer = None
                self._menu_animating = False
                self._menu_closing = False
                self._menu_alpha = 1.0
                self.menu.withdraw()
                self._pack_view_content(self._active_view)
                self._show_title_text(self._active_view)
                self._current_menu_w = self.MENU_W
                self._current_menu_h = self.menu_h
                end_mx, end_my = self._compute_menu_pos(self.MENU_W, self.menu_h)
                self._menu_target_pos = (end_mx, end_my)
                self.menu.geometry(f"{self.MENU_W}x{self.menu_h}+{end_mx}+{end_my}")
                try:
                    self.menu.attributes("-alpha", 1.0)
                except Exception:
                    pass

        self._menu_anim_timer = self.root.after(10, _tick_out)

    def toggle_menu_from_hotkey(self) -> None:
        """Called from the global hotkey listener to summon or dismiss the chat box."""
        self.root.after(0, self._toggle_menu_from_hotkey_ui)

    def _toggle_menu_from_hotkey_ui(self) -> None:
        self._cancel_timers()
        if self._menu_open and self._pinned:
            self.close_menu(force=True)
        else:
            if self._active_view != "chat":
                self._switch_view("chat")
            self.open_menu(pin=True)

    def _on_status_pill_click(self, _event: Optional[tk.Event] = None) -> None:
        if self._state == "working":
            self.on_cancel()

    def _refresh_send_btn(self) -> None:
        if not hasattr(self, "_send_btn"):
            return
        has_input = bool(self._get_command_text() or self._attached_file)
        if self._state == "working" and not has_input:
            self._send_btn.set_icon("stop")
            self._send_btn.set_text_label("Stop")
            self._send_btn.set_colors("#EF4444", "#DC2626", "#FFFFFF", "#FFFFFF")
        else:
            self._send_btn.set_icon("send")
            self._send_btn.set_text_label("Send")
            self._send_btn.set_colors(self._accent, self._accent_mid, self._btn_fg, self._btn_fg)

    def _handle_submit(self, _event: Optional[tk.Event] = None) -> None:
        cmd = self._get_command_text()
        attached = self._attached_file
        if self._state == "working" and not cmd and not attached:
            self.on_cancel()
            return
        if not cmd and not attached:
            return
        if cmd:
            self._history.append(cmd)
            self._history_idx = len(self._history)
        self._input_text.delete("1.0", "end")
        if attached:
            self._clear_attachment()
        self._refresh_send_btn()
        self.on_submit(cmd, attached)

    def _run_quick(self, cmd: str) -> None:
        self._history.append(cmd)
        self._history_idx = len(self._history)
        self.on_submit(cmd, None)

    def clear_chat(self) -> None:
        self.root.after(0, self._clear_chat_ui)

    def _show_welcome_banner(self) -> None:
        self._dismiss_welcome_banner()
        self._chat_canvas.configure(bg=BG_PANEL)
        self._messages_frame.configure(bg=BG_PANEL)
        self._welcome_frame = tk.Frame(self._messages_frame, bg=BG_PANEL, pady=34)
        self._welcome_frame.pack(fill="x", padx=20)
        tk.Label(
            self._welcome_frame,
            text=random.choice(WELCOME_GREETINGS),
            fg=TEXT_MAIN,
            bg=BG_PANEL,
            font=("Segoe UI Semibold", 11),
            wraplength=290,
            justify="center",
        ).pack()
        tk.Label(
            self._welcome_frame,
            text="Ask me to open/close apps, set reminders, organize files, or chat.",
            fg=TEXT_MUTED,
            bg=BG_PANEL,
            font=("Segoe UI", 8),
            wraplength=290,
            justify="center",
        ).pack(pady=(6, 0))
        self._chat_canvas.update_idletasks()
        self._chat_canvas.yview_moveto(0.0)

    def _dismiss_welcome_banner(self) -> None:
        if self._welcome_frame is not None:
            try:
                self._welcome_frame.destroy()
            except Exception:
                pass
            self._welcome_frame = None

    def _clear_chat_ui(self) -> None:
        self.store.clear_chat()
        if hasattr(self, "on_clear_chat") and callable(self.on_clear_chat):
            self.on_clear_chat()
        for child in self._messages_frame.winfo_children():
            child.destroy()
        self._user_bubbles.clear()
        self._agent_bubbles.clear()
        self._welcome_frame = None
        if self._active_view != "chat":
            self._switch_view("chat")
        self._show_welcome_banner()

    # ------------------------------------------------------------------
    # AI Chat Message Bubbles & Live Status
    # ------------------------------------------------------------------

    def append_log(self, message: str, tag: str = "agent") -> None:
        self.root.after(0, lambda: self._append_bubble_ui(message, tag, persist=True))

    def _append_bubble_ui(self, message: str, tag: str, persist: bool = True) -> None:
        self._dismiss_welcome_banner()
        text = message.strip()
        if tag == "user" and text.startswith("> "):
            text = text[2:].strip()
        if persist and text:
            self.store.add_chat(tag, text)

        row = tk.Frame(self._messages_frame, bg=BG_PANEL)
        row.pack(fill="x", padx=6, pady=4)
        row.bind("<MouseWheel>", self._on_chat_mousewheel)

        def _copy_msg(t: str) -> None:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(t)
                self.root.update_idletasks()
            except Exception:
                win32_utils.copy_to_clipboard(t)

        user_max_w = max(245, self.MENU_W_DEFAULT - 147)
        agent_max_w = max(255, self.MENU_W_DEFAULT - 137)
        muted_wrap = max(310, self.MENU_W_DEFAULT - 82)

        if tag == "user":
            bubble = RoundedBubble(
                row,
                text=text,
                bg_parent=BG_PANEL,
                fill=self._bubble_user,
                fg=TEXT_MAIN,
                on_copy=_copy_msg,
                show_copy_btn=False,
                text_mode=self.config.use_text_labels,
                max_width=user_max_w,
                radius=16,
            )
            bubble.pack(side="right", anchor="e")
            bubble.bind("<MouseWheel>", self._on_chat_mousewheel)
            self._user_bubbles.append(bubble)

        elif tag == "muted":
            lbl = tk.Label(
                row,
                text=text,
                fg=TEXT_MUTED,
                bg=BG_PANEL,
                font=("Segoe UI", 8),
                wraplength=muted_wrap,
                justify="center",
            )
            lbl.pack(anchor="center", pady=2)
            lbl.bind("<MouseWheel>", self._on_chat_mousewheel)

        else:
            bg = BG_BUBBLE_AGENT
            fg = TEXT_MAIN
            role_txt = "Vector"
            role_fg = self._accent
            if tag == "error":
                bg = BG_BUBBLE_ERR
                fg = "#FCA5A5"
                role_txt = "Error"
                role_fg = STATUS_ERR
            elif tag == "warn":
                bg = BG_BUBBLE_WARN
                fg = "#FDE68A"
                role_txt = "Notice"
                role_fg = "#FBBF24"

            bubble = RoundedBubble(
                row,
                text=text,
                bg_parent=BG_PANEL,
                fill=bg,
                fg=fg,
                role_text=role_txt,
                role_fg=role_fg,
                on_copy=_copy_msg,
                show_copy_btn=True,
                text_mode=self.config.use_text_labels,
                max_width=agent_max_w,
                radius=16,
            )
            bubble.pack(side="left", anchor="w")
            bubble.bind("<MouseWheel>", self._on_chat_mousewheel)
            if tag == "agent":
                self._agent_bubbles.append(bubble)
            if text:
                self._last_agent_reply = text

        self._chat_canvas.update_idletasks()
        self._chat_canvas.yview_moveto(1.0)

    def set_state(self, state: str) -> None:
        self.root.after(0, lambda: self._set_state_ui(state))

    def _set_state_ui(self, state: str) -> None:
        prev_state = self._state
        self._state = state
        if self._pulse_timer is not None:
            try:
                self.root.after_cancel(self._pulse_timer)
            except Exception:
                pass
            self._pulse_timer = None

        if state == "working":
            self._last_agent_reply = ""
            self._dock_canvas.itemconfigure(self._status_dot, fill=STATUS_WORK)
            self._dock_canvas.itemconfigure(self._status_ring, outline=STATUS_WORK, state="normal")
            self._status_dot_lbl.configure(fg=STATUS_WORK)
            self._status_text_lbl.configure(text="Working", fg=STATUS_WORK)
            for _w in (self._status_pill, self._status_dot_lbl, self._status_text_lbl):
                _w.configure(cursor="hand2")
            self._refresh_send_btn()
            self._pulse_working()
        elif state == "error":
            self._dock_canvas.itemconfigure(self._status_dot, fill=STATUS_ERR)
            self._dock_canvas.itemconfigure(self._status_ring, state="hidden")
            self._status_dot_lbl.configure(fg=STATUS_ERR)
            self._status_text_lbl.configure(text="Error", fg=STATUS_ERR)
            for _w in (self._status_pill, self._status_dot_lbl, self._status_text_lbl):
                _w.configure(cursor="")
            self._refresh_send_btn()
        else:
            self._dock_canvas.itemconfigure(self._status_dot, fill=self._accent)
            self._dock_canvas.itemconfigure(self._status_ring, state="hidden")
            self._status_dot_lbl.configure(fg=self._accent)
            self._status_text_lbl.configure(text="Idle", fg=TEXT_MAIN)
            for _w in (self._status_pill, self._status_dot_lbl, self._status_text_lbl):
                _w.configure(cursor="")
            self._refresh_send_btn()

        # Notify the user when the popup is closed and the agent finishes responding
        if prev_state == "working" and state in ("idle", "error") and not self._menu_open:
            if self.on_notify is not None and not self._last_agent_reply.startswith("Notification sent:"):
                preview = " ".join(self._last_agent_reply.split())
                if len(preview) > 110:
                    preview = preview[:107] + "..."
                msg = preview or "Done responding to your request."
                self.on_notify("Vector Finished", msg)

    def _pulse_working(self) -> None:
        if self._state != "working":
            return
        self._pulse_phase = not self._pulse_phase
        self._dock_canvas.itemconfigure(
            self._status_ring,
            state="normal" if self._pulse_phase else "hidden",
        )
        self._pulse_timer = self.root.after(420, self._pulse_working)
