"""Zero-dependency Windows (Win32) helpers via ctypes."""

from __future__ import annotations

import base64
from collections import deque
import ctypes
from ctypes import wintypes
import html
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple
import urllib.parse
import urllib.request
import winreg
import zlib

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
shcore = getattr(ctypes.windll, "shcore", None)
dwmapi = getattr(ctypes.windll, "dwmapi", None)
psapi = getattr(ctypes.windll, "psapi", None)

# Explicit 64-bit-safe Win32 prototypes at import time (prevents 64-bit HWND/HDC/HBITMAP/pointer truncation!)
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD

user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = ctypes.c_void_p
user32.ReleaseDC.argtypes = [wintypes.HWND, ctypes.c_void_p]
user32.ReleaseDC.restype = ctypes.c_int
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
user32.SetWindowLongW.restype = wintypes.LONG
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.PeekMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.PeekMessageW.restype = wintypes.BOOL
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL

gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdi32.SetStretchBltMode.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
gdi32.DeleteDC.restype = wintypes.BOOL

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

if dwmapi is not None:
    try:
        dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    except Exception:
        pass

# Window styles
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
GA_ROOT = 2
LWA_COLORKEY = 0x00000001
LWA_ALPHA = 0x00000002

SPI_GETWORKAREA = 0x0030

# DWM attributes (Windows 11 rounded corners & border)
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_BORDER_COLOR = 34

# SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


# Common virtual-key codes
VK_MAP = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "windows": 0x5B,
    "super": 0x5B,
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "play_pause": 0xB3,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "/": 0xBF,
    "slash": 0xBF,
    "-": 0xBD,
    "minus": 0xBD,
    "=": 0xBB,
    "plus": 0xBB,
    ".": 0xBE,
    ",": 0xBC,
    ";": 0xBA,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
}

# Cached Start Menu / Desktop shortcut index
_SHORTCUT_CACHE: Optional[Dict[str, Path]] = None


def enable_dpi_awareness() -> None:
    """Make coordinates match physical screen pixels on HiDPI displays."""
    try:
        if shcore is not None:
            shcore.SetProcessDpiAwareness(2)
            return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def get_work_area() -> Tuple[int, int, int, int]:
    """Return (left, top, right, bottom) of the primary monitor excluding taskbar."""
    rect = RECT()
    ok = user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
    if ok:
        return rect.left, rect.top, rect.right, rect.bottom
    w, h = get_screen_size()
    return 0, 0, w, h - 48


def get_screen_size() -> Tuple[int, int]:
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def get_taskbar_rect() -> Tuple[int, int, int, int]:
    """Return live (left, top, right, bottom) of the Windows taskbar (tracks auto-hide!)."""
    sw, sh = get_screen_size()
    hwnd = user32.FindWindowW("Shell_TrayWnd", None)
    if hwnd:
        rect = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            l, t, r, b = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
            # Ignore degenerate/uninitialized rects (e.g. Explorer still starting at Windows boot)
            if (r - l) > 10 and (b - t) > 10:
                return l, t, r, b
    _, _, wr, wb = get_work_area()
    return 0, wb, sw, sh


def get_real_cursor_pos() -> Tuple[int, int]:
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def set_real_cursor_pos(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))


def get_root_hwnd(hwnd: int) -> int:
    """Resolve Tkinter's child winfo_id() to the actual Win32 top-level window HWND."""
    if not hwnd:
        return 0
    try:
        root = int(user32.GetAncestor(hwnd, GA_ROOT))
        return root if root else hwnd
    except Exception:
        return hwnd


def make_window_click_through(hwnd: int, transparent_rgb: Optional[Tuple[int, int, int]] = (1, 2, 3)) -> None:
    """Make a top-level window click-through, transparent-keyed, non-activating, and hidden from Alt+Tab."""
    root = get_root_hwnd(hwnd)
    if not root:
        return
    try:
        style = user32.GetWindowLongW(root, GWL_EXSTYLE)
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.SetWindowLongW(root, GWL_EXSTYLE, style)
        if transparent_rgb is not None:
            r, g, b = transparent_rgb
            colorref = ctypes.c_uint32((b << 16) | (g << 8) | r)
            user32.SetLayeredWindowAttributes(root, colorref, 0, LWA_COLORKEY)
    except Exception:
        pass


def make_window_toolwindow(
    hwnd: int,
    transparent_rgb: Optional[Tuple[int, int, int]] = None,
    alpha: Optional[float] = None,
) -> None:
    """Hide a floating widget from Alt+Tab / taskbar while keeping it interactive."""
    root = get_root_hwnd(hwnd)
    if not root:
        return
    try:
        style = user32.GetWindowLongW(root, GWL_EXSTYLE)
        style |= WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        if transparent_rgb is not None or alpha is not None:
            style |= WS_EX_LAYERED
        user32.SetWindowLongW(root, GWL_EXSTYLE, style)
        if transparent_rgb is not None or alpha is not None:
            colorref = 0
            flags = 0
            if transparent_rgb is not None:
                r, g, b = transparent_rgb
                colorref = ctypes.c_uint32((b << 16) | (g << 8) | r)
                flags |= LWA_COLORKEY
            b_alpha = 255
            if alpha is not None:
                b_alpha = max(0, min(255, int(round(float(alpha) * 255.0))))
                flags |= LWA_ALPHA
            user32.SetLayeredWindowAttributes(root, colorref, b_alpha, flags)
    except Exception:
        pass


def set_window_alpha(
    hwnd: int,
    alpha: float,
    transparent_rgb: Optional[Tuple[int, int, int]] = None,
) -> None:
    """Set layered window opacity (0.0..1.0) while preserving transparent color key if provided."""
    root = get_root_hwnd(hwnd)
    if not root:
        return
    try:
        style = user32.GetWindowLongW(root, GWL_EXSTYLE)
        if not (style & WS_EX_LAYERED):
            user32.SetWindowLongW(root, GWL_EXSTYLE, style | WS_EX_LAYERED)
        b_alpha = max(0, min(255, int(round(float(alpha) * 255.0))))
        if transparent_rgb is not None:
            r, g, b = transparent_rgb
            colorref = ctypes.c_uint32((b << 16) | (g << 8) | r)
            user32.SetLayeredWindowAttributes(root, colorref, b_alpha, LWA_COLORKEY | LWA_ALPHA)
        else:
            user32.SetLayeredWindowAttributes(root, 0, b_alpha, LWA_ALPHA)
    except Exception:
        pass


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


def render_radial_glow_window(
    hwnd: int,
    x: int,
    y: int,
    width: int,
    height: int,
    rgb: Tuple[int, int, int],
    max_alpha: float = 0.16,
    center_x: float = 0.50,
    center_y: float = 0.15,
    radius: float = 0.65,
) -> bool:
    """Render a hardware-composited per-pixel-alpha radial accent glow via UpdateLayeredWindow."""
    root = get_root_hwnd(hwnd)
    if not root or width <= 4 or height <= 4:
        return False
    try:
        import math

        gdi32 = ctypes.windll.gdi32
        style = user32.GetWindowLongW(root, GWL_EXSTYLE)
        want = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        if (style & want) != want:
            user32.SetWindowLongW(root, GWL_EXSTYLE, style | want)

        # Compute a compact 64x48 premultiplied BGRA radial gradient (<1ms) and HALFTONE-stretch via GDI
        gw, gh = 64, 48
        r, g, b = max(0, min(255, int(rgb[0]))), max(0, min(255, int(rgb[1]))), max(0, min(255, int(rgb[2])))
        ma = max(0.0, min(1.0, float(max_alpha)))
        cx_px = center_x * width
        cy_px = center_y * height
        far_x = max(cx_px, width - cx_px)
        far_y = max(cy_px, height - cy_px)
        max_r = max(1.0, math.hypot(far_x, far_y) * float(radius))

        buf = bytearray(gw * gh * 4)
        idx = 0
        for py in range(gh):
            dy = ((py + 0.5) / gh) * height - cy_px
            dy2 = dy * dy
            for px in range(gw):
                dx = ((px + 0.5) / gw) * width - cx_px
                t = math.sqrt(dx * dx + dy2) / max_r
                if t >= 1.0:
                    idx += 4
                    continue
                # Fuller radial falloff matching CSS radial-gradient luminance
                a = ma * ((1.0 - t) ** 0.85)
                ab = int(a * 255.0 + 0.5)
                if ab > 0:
                    buf[idx] = (b * ab) // 255
                    buf[idx + 1] = (g * ab) // 255
                    buf[idx + 2] = (r * ab) // 255
                    buf[idx + 3] = ab
                idx += 4

        src_bmi = _BITMAPINFO()
        src_bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        src_bmi.bmiHeader.biWidth = gw
        src_bmi.bmiHeader.biHeight = -gh  # top-down
        src_bmi.bmiHeader.biPlanes = 1
        src_bmi.bmiHeader.biBitCount = 32
        src_bmi.bmiHeader.biCompression = 0  # BI_RGB

        dst_bmi = _BITMAPINFO()
        dst_bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        dst_bmi.bmiHeader.biWidth = width
        dst_bmi.bmiHeader.biHeight = -height  # top-down
        dst_bmi.bmiHeader.biPlanes = 1
        dst_bmi.bmiHeader.biBitCount = 32
        dst_bmi.bmiHeader.biCompression = 0  # BI_RGB

        screen_dc = user32.GetDC(0)
        if not screen_dc:
            return False
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        if not mem_dc:
            user32.ReleaseDC(0, screen_dc)
            return False

        bits_ptr = ctypes.c_void_p()
        gdi32.CreateDIBSection.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_BITMAPINFO),
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        hbmp = gdi32.CreateDIBSection(mem_dc, ctypes.byref(dst_bmi), 0, ctypes.byref(bits_ptr), None, 0)
        if not hbmp:
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(0, screen_dc)
            return False

        old_bmp = gdi32.SelectObject(mem_dc, hbmp)
        try:
            gdi32.SetStretchBltMode(mem_dc, 4)  # HALFTONE
            src_arr = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
            gdi32.StretchDIBits.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_void_p,
                ctypes.POINTER(_BITMAPINFO),
                wintypes.UINT,
                wintypes.DWORD,
            ]
            gdi32.StretchDIBits.restype = ctypes.c_int
            gdi32.StretchDIBits(
                mem_dc,
                0, 0, width, height,
                0, 0, gw, gh,
                src_arr,
                ctypes.byref(src_bmi),
                0,
                0x00CC0020,  # SRCCOPY
            )

            pt_dst = POINT(int(x), int(y))
            pt_src = POINT(0, 0)
            sz = _SIZE(int(width), int(height))
            blend = _BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, 255, AC_SRC_ALPHA

            user32.UpdateLayeredWindow.argtypes = [
                wintypes.HWND,
                ctypes.c_void_p,
                ctypes.POINTER(POINT),
                ctypes.POINTER(_SIZE),
                ctypes.c_void_p,
                ctypes.POINTER(POINT),
                wintypes.DWORD,
                ctypes.POINTER(_BLENDFUNCTION),
                wintypes.DWORD,
            ]
            user32.UpdateLayeredWindow.restype = wintypes.BOOL
            ok = bool(
                user32.UpdateLayeredWindow(
                    root,
                    screen_dc,
                    ctypes.byref(pt_dst),
                    ctypes.byref(sz),
                    mem_dc,
                    ctypes.byref(pt_src),
                    0,
                    ctypes.byref(blend),
                    2,  # ULW_ALPHA
                )
            )
            return ok
        finally:
            try:
                if old_bmp:
                    gdi32.SelectObject(mem_dc, old_bmp)
            except Exception:
                pass
            try:
                gdi32.DeleteObject(hbmp)
            except Exception:
                pass
            try:
                gdi32.DeleteDC(mem_dc)
            except Exception:
                pass
            try:
                user32.ReleaseDC(0, screen_dc)
            except Exception:
                pass
    except Exception:
        return False


def keep_window_topmost(hwnd: int) -> None:
    """Re-assert topmost Z-order without stealing focus (stays above auto-hiding taskbar)."""
    root = get_root_hwnd(hwnd)
    if not root:
        return
    try:
        user32.SetWindowPos(root, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    except Exception:
        pass


def apply_win11_rounded_corners(hwnd: int, border_rgb: Optional[Tuple[int, int, int]] = None) -> None:
    """Apply native Windows 11 rounded corners and optional border tint via DWM."""
    root = get_root_hwnd(hwnd)
    if not root or dwmapi is None:
        return
    try:
        pref = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            root,
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
        if border_rgb is not None:
            r, g, b = border_rgb
            colorref = ctypes.c_uint32((b << 16) | (g << 8) | r)
            dwmapi.DwmSetWindowAttribute(
                root,
                DWMWA_BORDER_COLOR,
                ctypes.byref(colorref),
                ctypes.sizeof(colorref),
            )
    except Exception:
        pass


def _send_inputs(*inputs: INPUT) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def click_at(x: int, y: int, button: str = "left", clicks: int = 1, restore_cursor: bool = False) -> None:
    """Perform a real OS mouse click at (x, y)."""
    orig_x, orig_y = get_real_cursor_pos()
    set_real_cursor_pos(x, y)
    time.sleep(0.025)

    down_flag = MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_LEFTDOWN
    up_flag = MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_LEFTUP

    for _ in range(max(1, clicks)):
        _send_inputs(
            INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=down_flag)),
            INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=up_flag)),
        )
        if clicks > 1:
            time.sleep(0.06)

    if restore_cursor:
        time.sleep(0.02)
        set_real_cursor_pos(orig_x, orig_y)


def scroll_at(x: int, y: int, amount: int = -360, restore_cursor: bool = False) -> None:
    """Scroll mouse wheel at (x, y). Negative = scroll down, positive = scroll up."""
    orig_x, orig_y = get_real_cursor_pos()
    set_real_cursor_pos(x, y)
    time.sleep(0.02)
    delta = ctypes.c_uint32(amount).value
    _send_inputs(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(mouseData=delta, dwFlags=MOUSEEVENTF_WHEEL)))
    if restore_cursor:
        time.sleep(0.02)
        set_real_cursor_pos(orig_x, orig_y)


def type_text(text: str, char_delay: float = 0.012) -> None:
    """Type Unicode text (including non-BMP emoji via UTF-16 surrogate pairs) using SendInput."""
    for ch in text:
        if ch == "\n":
            press_key("enter")
            time.sleep(char_delay)
            continue
        encoded = ch.encode("utf-16-le")
        inputs_batch: List[INPUT] = []
        for i in range(0, len(encoded), 2):
            code_unit = int.from_bytes(encoded[i : i + 2], "little")
            inputs_batch.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE)))
            inputs_batch.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    ki=KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP),
                )
            )
        if inputs_batch:
            _send_inputs(*inputs_batch)
        if char_delay > 0:
            time.sleep(char_delay)


def _vk_for_name(name: str) -> int:
    key = name.strip().lower()
    if key in VK_MAP:
        return VK_MAP[key]
    if len(key) == 1:
        ch = key.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
    raise ValueError(f"Unknown key: {name}")


def press_key(key_name: str) -> None:
    vk = _vk_for_name(key_name)
    _send_inputs(
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, dwFlags=0)),
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, dwFlags=KEYEVENTF_KEYUP)),
    )


def press_hotkey(*keys: str) -> None:
    """Press a key combination like ('ctrl', 's') or ('win', 'd')."""
    vks = [_vk_for_name(k) for k in keys]
    downs = [INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, dwFlags=0)) for vk in vks]
    ups = [
        INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, dwFlags=KEYEVENTF_KEYUP))
        for vk in reversed(vks)
    ]
    _send_inputs(*downs)
    time.sleep(0.03)
    _send_inputs(*ups)


def copy_to_clipboard(text: str) -> None:
    """Copy UTF-16 text (including non-BMP surrogate pairs) safely to the Windows clipboard."""
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    buf = ctypes.create_unicode_buffer(text)
    byte_count = ctypes.sizeof(buf)

    if not user32.OpenClipboard(0):
        return
    try:
        user32.EmptyClipboard()
        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, byte_count)
        if not h_mem:
            return
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            kernel32.GlobalFree(h_mem)
            return
        try:
            ctypes.memmove(ptr, buf, byte_count)
        except Exception:
            kernel32.GlobalUnlock(h_mem)
            kernel32.GlobalFree(h_mem)
            return
        kernel32.GlobalUnlock(h_mem)
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
    finally:
        user32.CloseClipboard()


_CLIP_EXCLUDE_FMT: Optional[int] = None
_CLIP_HISTORY_FMT: Optional[int] = None


def is_clipboard_excluded_from_history() -> bool:
    """Respect Windows password-manager privacy markers (Bitwarden, 1Password, KeePass, etc.)."""
    global _CLIP_EXCLUDE_FMT, _CLIP_HISTORY_FMT
    try:
        if _CLIP_EXCLUDE_FMT is None:
            _CLIP_EXCLUDE_FMT = int(user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing"))
        if _CLIP_HISTORY_FMT is None:
            _CLIP_HISTORY_FMT = int(user32.RegisterClipboardFormatW("CanIncludeInClipboardHistory"))
        if _CLIP_EXCLUDE_FMT and user32.IsClipboardFormatAvailable(_CLIP_EXCLUDE_FMT):
            return True
        if _CLIP_HISTORY_FMT and user32.IsClipboardFormatAvailable(_CLIP_HISTORY_FMT):
            if user32.OpenClipboard(0):
                try:
                    h = user32.GetClipboardData(_CLIP_HISTORY_FMT)
                    if h:
                        ptr = kernel32.GlobalLock(h)
                        if ptr:
                            try:
                                val = ctypes.c_uint32.from_address(ptr).value
                                if val == 0:
                                    return True
                            finally:
                                kernel32.GlobalUnlock(h)
                finally:
                    user32.CloseClipboard()
    except Exception:
        pass
    return False


def get_clipboard_sequence_number() -> int:
    """Return Windows clipboard change counter (increments on every Ctrl+C without locking clipboard)."""
    try:
        return int(user32.GetClipboardSequenceNumber())
    except Exception:
        return 0


def get_clipboard_text() -> Optional[str]:
    """Read UTF-16 text from the Windows clipboard (64-bit safe, retries briefly if busy)."""
    CF_UNICODETEXT = 13
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    opened = False
    for _ in range(4):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.015)
    if not opened:
        return None
    try:
        h_data = user32.GetClipboardData(CF_UNICODETEXT)
        if not h_data:
            return None
        ptr = kernel32.GlobalLock(h_data)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(h_data)
    except Exception:
        return None
    finally:
        user32.CloseClipboard()


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


kernel32.GetCurrentProcess.argtypes = []
kernel32.GetCurrentProcess.restype = ctypes.c_void_p
kernel32.GetProcessTimes.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME),
]
kernel32.GetProcessTimes.restype = wintypes.BOOL
if psapi is not None:
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL


def get_own_resource_usage() -> Dict[str, float]:
    """Return this agent process's live RAM (MB) and total CPU time (seconds)."""
    ram_mb = 0.0
    cpu_sec = 0.0
    try:
        h_proc = kernel32.GetCurrentProcess()
        if psapi is not None:
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            if psapi.GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):
                ram_mb = round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)
        creation = wintypes.FILETIME()
        exit_t = wintypes.FILETIME()
        kernel_t = wintypes.FILETIME()
        user_t = wintypes.FILETIME()
        if kernel32.GetProcessTimes(
            h_proc,
            ctypes.byref(creation),
            ctypes.byref(exit_t),
            ctypes.byref(kernel_t),
            ctypes.byref(user_t),
        ):
            k_100ns = (kernel_t.dwHighDateTime << 32) | kernel_t.dwLowDateTime
            u_100ns = (user_t.dwHighDateTime << 32) | user_t.dwLowDateTime
            cpu_sec = round((k_100ns + u_100ns) / 1e7, 2)
    except Exception:
        pass
    return {"ram_mb": ram_mb, "cpu_sec": cpu_sec, "gpu_pct": 0.0}


# ---------------------------------------------------------------------------
# Global Hotkey Listener (Win32 RegisterHotKey on dedicated message thread)
# ---------------------------------------------------------------------------

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

HOTKEY_PRESETS: Dict[str, Tuple[int, int, str]] = {
    "ctrl+shift+a": (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, ord("A"), "Ctrl+Shift+A"),
    "alt+space": (MOD_ALT | MOD_NOREPEAT, 0x20, "Alt+Space"),
    "ctrl+alt+a": (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("A"), "Ctrl+Alt+A"),
    "off": (0, 0, "Disabled"),
}


class GlobalHotkeyListener:
    """Zero-CPU Windows global hotkey listener using RegisterHotKey."""

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self._on_trigger = on_trigger
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._hotkey_name: str = "off"

    def start(self, hotkey_name: str) -> None:
        self.stop()
        key = (hotkey_name or "off").lower()
        if key not in HOTKEY_PRESETS or key == "off":
            self._hotkey_name = "off"
            return
        self._hotkey_name = key
        mods, vk, _ = HOTKEY_PRESETS[key]
        ready = threading.Event()

        def _loop() -> None:
            self._thread_id = kernel32.GetCurrentThreadId()
            msg = wintypes.MSG()
            # Ensure message queue exists
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            ok = user32.RegisterHotKey(None, 1, mods, vk)
            ready.set()
            if not ok:
                return
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY and msg.wParam == 1:
                        try:
                            self._on_trigger()
                        except Exception:
                            pass
            finally:
                user32.UnregisterHotKey(None, 1)

        self._thread = threading.Thread(target=_loop, daemon=True, name="GlobalHotkeyThread")
        self._thread.start()
        ready.wait(timeout=1.0)

    def stop(self) -> None:
        tid = self._thread_id
        if tid:
            try:
                user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None
        self._thread_id = None


# ---------------------------------------------------------------------------
# Quick File Organizer
# ---------------------------------------------------------------------------

FILE_CATEGORIES: Dict[str, set[str]] = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".heic"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".xls", ".xlsx", ".csv", ".ppt", ".pptx"},
    "Videos": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi", ".msix", ".bat", ".cmd"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".xml", ".yaml", ".yml", ".c", ".cpp", ".java"},
}


def _category_for_ext(ext: str) -> str:
    ext_low = ext.lower()
    for cat, exts in FILE_CATEGORIES.items():
        if ext_low in exts:
            return cat
    return "Other"


def organize_folder(folder_path: Path, dry_run: bool = False) -> Tuple[int, Dict[str, int]]:
    """Sort top-level files in folder_path into category subfolders.

    Never overwrites existing files (appends _1, _2 on collision). Skips shortcuts (.lnk/.url).
    Returns (total_count, {category: count}).
    """
    counts: Dict[str, int] = {}
    total = 0
    if not folder_path.exists() or not folder_path.is_dir():
        raise FileNotFoundError(f"Folder not found: {folder_path}")

    for item in list(folder_path.iterdir()):
        if not item.is_file():
            continue
        if item.suffix.lower() in {".lnk", ".url", ".ini"} or item.name.startswith("."):
            continue
        cat = _category_for_ext(item.suffix)
        counts[cat] = counts.get(cat, 0) + 1
        total += 1
        if not dry_run:
            dest_dir = folder_path / cat
            dest_dir.mkdir(exist_ok=True)
            dest = dest_dir / item.name
            if dest.exists():
                stem, suf = item.stem, item.suffix
                idx = 1
                while (dest_dir / f"{stem}_{idx}{suf}").exists():
                    idx += 1
                dest = dest_dir / f"{stem}_{idx}{suf}"
            shutil.move(str(item), str(dest))
    return total, counts


# ---------------------------------------------------------------------------
# Local Document Text Extractor (zero-dependency .txt/.md/.csv/.json/.py/.pdf)
# ---------------------------------------------------------------------------

def _extract_pdf_text_basic(pdf_bytes: bytes) -> str:
    """Lightweight pure-Python text extractor for uncompressed & FlateDecode PDF streams."""
    chunks: List[str] = []
    # Decompress FlateDecode streams with a strict 2 MB per-stream cap (prevents PDF zip-bombs)
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
        stream_data = m.group(1)
        decoded = stream_data
        try:
            decoded = zlib.decompressobj().decompress(stream_data, 2_000_000)
        except Exception:
            pass
        # Extract literal strings inside (...) before Tj / TJ operators
        for s_match in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", decoded):
            raw = s_match.group(1).replace(rb"\n", b"\n").replace(rb"\r", b" ").replace(rb"\(", b"(").replace(rb"\)", b")")
            chunks.append(raw.decode("latin-1", errors="ignore"))
        for arr_match in re.finditer(rb"\[(.*?)\]\s*TJ", decoded, re.DOTALL):
            parts = re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", arr_match.group(1))
            if parts:
                joined = b"".join(parts).replace(rb"\(", b"(").replace(rb"\)", b")")
                chunks.append(joined.decode("latin-1", errors="ignore"))
    text = "\n".join(c.strip() for c in chunks if c.strip())
    return re.sub(r"\s{3,}", " ", text).strip()


MAX_DOC_READ_BYTES = 20 * 1024 * 1024  # 20 MB cap against OOM


def extract_document_text(file_path: Path, max_chars: int = 24000) -> str:
    """Extract readable text from a local document (.txt, .md, .csv, .json, .py, .pdf, etc.)."""
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError(f"File not found: {file_path}")
    if file_path.stat().st_size > MAX_DOC_READ_BYTES:
        raise ValueError(f"File '{file_path.name}' exceeds the 20 MB document read limit.")

    ext = file_path.suffix.lower()
    if ext == ".pdf":
        # Prefer pypdf if the user happens to have it, otherwise use built-in extractor
        try:
            import pypdf  # type: ignore
            reader = pypdf.PdfReader(str(file_path))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
            return text[:max_chars].strip()
        except Exception:
            raw = file_path.read_bytes()
            text = _extract_pdf_text_basic(raw)
            return text[:max_chars].strip()

    raw_bytes = file_path.read_bytes()
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            return raw_bytes.decode(enc)[:max_chars].strip()
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="ignore")[:max_chars].strip()


class _GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", wintypes.UINT),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", wintypes.BOOL),
        ("SuppressExternalCodecs", wintypes.BOOL),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# GDI+ Image Encoder CLSIDs & Quality Parameter GUID
_CLSID_JPEG = _GUID(0x557CF401, 0x1A04, 0x11D3, (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))
_CLSID_PNG = _GUID(0x557CF406, 0x1A04, 0x11D3, (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))
_GUID_ENCODER_QUALITY = _GUID(0x1D5BE4B5, 0xFA4A, 0x452D, (ctypes.c_ubyte * 8)(0x9C, 0xDD, 0x5D, 0xB3, 0x51, 0x05, 0xE7, 0xEB))


class _EncoderParameter(ctypes.Structure):
    _fields_ = [
        ("Guid", _GUID),
        ("NumberOfValues", wintypes.ULONG),
        ("Type", wintypes.ULONG),
        ("Value", ctypes.c_void_p),
    ]


class _EncoderParameters(ctypes.Structure):
    _fields_ = [
        ("Count", wintypes.UINT),
        ("Parameter", _EncoderParameter * 1),
    ]


def _init_gdi_capture():
    """Return 64-bit-safe (gdi32, gdiplus, ole32) handles for native Win32 in-memory screen capture."""
    gdi32 = ctypes.windll.gdi32
    gdiplus = ctypes.windll.gdiplus
    ole32 = ctypes.windll.ole32

    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = ctypes.c_void_p
    user32.ReleaseDC.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.ReleaseDC.restype = ctypes.c_int

    gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
    gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.SelectObject.restype = ctypes.c_void_p
    gdi32.BitBlt.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdi32.SetStretchBltMode.restype = ctypes.c_int
    gdi32.StretchBlt.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.DWORD,
    ]
    gdi32.StretchBlt.restype = wintypes.BOOL
    gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
    gdi32.DeleteDC.restype = wintypes.BOOL

    ole32.CreateStreamOnHGlobal.argtypes = [ctypes.c_void_p, wintypes.BOOL, ctypes.POINTER(ctypes.c_void_p)]
    ole32.CreateStreamOnHGlobal.restype = ctypes.c_long
    ole32.GetHGlobalFromStream.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    ole32.GetHGlobalFromStream.restype = ctypes.c_long
    kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_ulonglong), ctypes.c_void_p, ctypes.c_void_p]
    gdiplus.GdiplusStartup.restype = ctypes.c_int
    gdiplus.GdiplusShutdown.argtypes = [ctypes.c_ulonglong]
    gdiplus.GdiplusShutdown.restype = None
    gdiplus.GdipCreateBitmapFromHBITMAP.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateBitmapFromHBITMAP.restype = ctypes.c_int
    gdiplus.GdipSaveImageToStream.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.c_void_p]
    gdiplus.GdipSaveImageToStream.restype = ctypes.c_int
    gdiplus.GdipDisposeImage.argtypes = [ctypes.c_void_p]
    gdiplus.GdipDisposeImage.restype = ctypes.c_int
    return gdi32, gdiplus, ole32


_COM_RELEASE_FN = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)


def _com_release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        fn = _COM_RELEASE_FN(ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[2])
        fn(ptr)


_JPEG_ENC_PARAMS_CACHE: Dict[int, Tuple[wintypes.ULONG, _EncoderParameters]] = {}


def _get_jpeg_encoder_params(jpeg_quality: int) -> _EncoderParameters:
    q = max(20, min(95, int(jpeg_quality)))
    cached = _JPEG_ENC_PARAMS_CACHE.get(q)
    if cached is not None:
        return cached[1]
    q_val = wintypes.ULONG(q)
    ep = _EncoderParameters()
    ep.Count = 1
    ep.Parameter[0] = _EncoderParameter(
        _GUID_ENCODER_QUALITY,
        1,
        4,  # EncoderParameterValueTypeLong
        ctypes.cast(ctypes.pointer(q_val), ctypes.c_void_p),
    )
    _JPEG_ENC_PARAMS_CACHE[q] = (q_val, ep)
    return ep


def _encode_hbitmap_in_memory(
    gdiplus,
    ole32,
    hbmp,
    clsid: _GUID,
    jpeg_quality: Optional[int] = None,
) -> Tuple[Optional[bytes], str]:
    """Encode an UNSELECTED HBITMAP to JPEG/PNG bytes purely in RAM via GDI+ IStream."""
    gp_bmp = ctypes.c_void_p(0)
    st1 = gdiplus.GdipCreateBitmapFromHBITMAP(hbmp, None, ctypes.byref(gp_bmp))
    if st1 != 0 or not gp_bmp.value:
        return None, f"GdipCreateBitmapFromHBITMAP status={st1}"
    stream = ctypes.c_void_p(0)
    try:
        hr = ole32.CreateStreamOnHGlobal(None, True, ctypes.byref(stream))
        if hr != 0 or not stream.value:
            return None, f"CreateStreamOnHGlobal hr={hr}"
        ep_ptr = ctypes.byref(_get_jpeg_encoder_params(jpeg_quality)) if jpeg_quality is not None else None
        st2 = gdiplus.GdipSaveImageToStream(gp_bmp, stream, ctypes.byref(clsid), ep_ptr)
        if st2 != 0:
            return None, f"GdipSaveImageToStream status={st2}"
        hglobal = ctypes.c_void_p(0)
        hr2 = ole32.GetHGlobalFromStream(stream, ctypes.byref(hglobal))
        if hr2 != 0 or not hglobal.value:
            return None, f"GetHGlobalFromStream hr={hr2}"
        sz = int(kernel32.GlobalSize(hglobal))
        if sz <= 0:
            return None, "GlobalSize returned 0"
        ptr = kernel32.GlobalLock(hglobal)
        if not ptr:
            return None, "GlobalLock failed"
        try:
            return ctypes.string_at(ptr, sz), ""
        finally:
            kernel32.GlobalUnlock(hglobal)
    finally:
        _com_release(stream)
        gdiplus.GdipDisposeImage(gp_bmp)


def take_screenshot(output_path: Path) -> Path:
    """Capture the primary screen to a PNG file using native Win32 GDI + GDI+ (100% in-memory, zero PowerShell)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    gdi32, gdiplus, ole32 = _init_gdi_capture()
    w, h = get_screen_size()

    token = ctypes.c_ulonglong(0)
    si = _GdiplusStartupInput(1, None, False, False)
    if gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None) != 0:
        raise RuntimeError("Failed to initialize Windows GDI+.")

    hdc = user32.GetDC(0)
    memdc = gdi32.CreateCompatibleDC(hdc)
    hbmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(memdc, hbmp)
    try:
        if not gdi32.BitBlt(memdc, 0, 0, w, h, hdc, 0, 0, 0x00CC0020):
            raise RuntimeError("BitBlt screen capture failed.")
        gdi32.SelectObject(memdc, old)
        old = None
        png_bytes, err = _encode_hbitmap_in_memory(gdiplus, ole32, hbmp, _CLSID_PNG)
        if not png_bytes:
            raise RuntimeError(f"Failed to encode screenshot PNG ({err}).")
        output_path.write_bytes(png_bytes)
    finally:
        if old is not None:
            gdi32.SelectObject(memdc, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(memdc)
        user32.ReleaseDC(0, hdc)
        gdiplus.GdiplusShutdown(token)
    return output_path


def _write_mjpeg_avi(output_path: Path, frames: List[bytes], width: int, height: int, fps: int) -> Path:
    """Write a standard RIFF AVI 1.0 video file using Motion-JPEG (MJPG) frames (zero external dependencies)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fps = max(1, int(fps))
    total_frames = len(frames)
    us_per_frame = int(round(1_000_000 / fps))
    max_frame_size = max((len(f) for f in frames), default=0)
    max_bytes_per_sec = max_frame_size * fps

    # Build movi chunks & idx1 entries
    movi_parts = [b"movi"]
    idx_parts: List[bytes] = []
    offset = 4  # offset relative to 'movi'
    for frame in frames:
        flen = len(frame)
        movi_parts.append(b"00dc" + struct.pack("<I", flen) + frame)
        if flen % 2 == 1:
            movi_parts.append(b"\x00")
        idx_parts.append(struct.pack("<4sIII", b"00dc", 0x10, offset, flen))
        offset += 8 + flen + (flen % 2)
    movi_payload = b"".join(movi_parts)
    idx1_payload = b"".join(idx_parts)

    # avih (56 bytes)
    avih_data = struct.pack(
        "<IIIIIIIIIIIIII",
        us_per_frame,
        max_bytes_per_sec,
        0,
        0x10,  # AVIF_HASINDEX
        total_frames,
        0,
        1,  # 1 video stream
        max_frame_size,
        width,
        height,
        0, 0, 0, 0,
    )
    avih_chunk = b"avih" + struct.pack("<I", len(avih_data)) + avih_data

    # strh (56 bytes)
    strh_data = struct.pack(
        "<4s4sIHHIIIIIIIIhhhh",
        b"vids",
        b"MJPG",
        0,
        0,
        0,
        0,
        1,
        fps,
        0,
        total_frames,
        max_frame_size,
        0,
        0,
        0, 0, width, height,
    )
    strh_chunk = b"strh" + struct.pack("<I", len(strh_data)) + strh_data

    # strf (BITMAPINFOHEADER, 40 bytes)
    strf_data = struct.pack(
        "<IiiHH4sIiiII",
        40,
        width,
        height,
        1,
        24,
        b"MJPG",
        width * height * 3,
        0,
        0,
        0,
        0,
    )
    strf_chunk = b"strf" + struct.pack("<I", len(strf_data)) + strf_data

    strl_payload = b"strl" + strh_chunk + strf_chunk
    strl_list = b"LIST" + struct.pack("<I", len(strl_payload)) + strl_payload

    hdrl_payload = b"hdrl" + avih_chunk + strl_list
    hdrl_list = b"LIST" + struct.pack("<I", len(hdrl_payload)) + hdrl_payload

    movi_list = b"LIST" + struct.pack("<I", len(movi_payload)) + movi_payload
    idx1_chunk = b"idx1" + struct.pack("<I", len(idx1_payload)) + idx1_payload

    riff_body = b"AVI " + hdrl_list + movi_list + idx1_chunk
    output_path.write_bytes(b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body)
    return output_path


def _read_exact(stream, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def record_screen(
    output_path: Path,
    duration_sec: float = 10.0,
    fps: int = 12,
    cancel_event: Optional[threading.Event] = None,
    include_audio: bool = True,
) -> Tuple[Path, int]:
    """Record the primary screen + system audio immediately for duration_sec seconds.

    Uses native Win32 GDI/GDI+ capture + WASAPI system audio loopback, encoded to a
    universally playable H.264 + AAC .mp4 via Windows Media Foundation (zero dependencies).
    Returns (saved_path, frame_count).
    """
    duration = max(1.0, min(600.0, float(duration_sec)))
    fps = max(4, min(30, int(fps)))
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Start native WASAPI system audio loopback capture in parallel
    audio_cap = None
    if include_audio:
        try:
            import audio_capture

            audio_cap = audio_capture.SystemAudioLoopback(max_seconds=duration + 5.0)
            if not audio_cap.start(wait_ready_sec=0.5):
                audio_cap.stop(clear_buffer=True)
                audio_cap = None
        except Exception:
            audio_cap = None

    gdi32, gdiplus, ole32 = _init_gdi_capture()
    width, height = get_screen_size()

    token = ctypes.c_ulonglong(0)
    si = _GdiplusStartupInput(1, None, False, False)
    st_start = gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None)
    if st_start != 0:
        if audio_cap is not None:
            audio_cap.stop(clear_buffer=True)
        raise RuntimeError(f"Failed to initialize Windows GDI+ for screen recording (status={st_start}).")

    frames: List[bytes] = []
    last_err = ""
    hdc = user32.GetDC(0)
    memdc = gdi32.CreateCompatibleDC(hdc)
    hbmp = gdi32.CreateCompatibleBitmap(hdc, width, height)

    frame_interval = 1.0 / float(fps)
    start_t = time.perf_counter()
    end_t = start_t + duration
    try:
        idx = 0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                break
            now = time.perf_counter()
            if now >= end_t and frames:
                break
            old = gdi32.SelectObject(memdc, hbmp)
            blt_ok = bool(gdi32.BitBlt(memdc, 0, 0, width, height, hdc, 0, 0, 0x00CC0020))
            gdi32.SelectObject(memdc, old)  # Must deselect HBITMAP before GdipCreateBitmapFromHBITMAP
            if blt_ok:
                jpg_bytes, err = _encode_hbitmap_in_memory(gdiplus, ole32, hbmp, _CLSID_JPEG)
                if jpg_bytes:
                    frames.append(jpg_bytes)
                elif err:
                    last_err = err
            else:
                last_err = "BitBlt returned False"
            idx += 1
            next_t = start_t + idx * frame_interval
            sleep_s = next_t - time.perf_counter()
            if sleep_s > 0.002:
                while sleep_s > 0:
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    chunk = min(0.05, sleep_s)
                    time.sleep(chunk)
                    sleep_s -= chunk
    finally:
        end_actual = time.perf_counter()
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(memdc)
        user32.ReleaseDC(0, hdc)
        gdiplus.GdiplusShutdown(token)

    audio_pcm: Optional[bytes] = None
    audio_sr = 48000
    audio_ch = 2
    if audio_cap is not None:
        try:
            audio_cap.stop(clear_buffer=False)
            audio_pcm, audio_sr, audio_ch = audio_cap.extract_pcm(start_t, end_actual)
        except Exception:
            audio_pcm = None
        finally:
            audio_cap.stop(clear_buffer=True)

    if not frames:
        detail = f" ({last_err})" if last_err else ""
        raise RuntimeError(f"Screen capture failed — no frames recorded{detail}.")
    elapsed = max(0.5, end_actual - start_t)
    actual_fps = max(1, min(fps, int(round(len(frames) / elapsed))))

    # Encode natively to H.264 + AAC .mp4 via Windows Media Foundation (zero external dependencies)
    try:
        import mp4_encoder

        try:
            mp4_path = mp4_encoder.encode_jpegs_to_mp4(
                output_path,
                frames,
                width,
                height,
                actual_fps,
                audio_pcm=audio_pcm,
                audio_sample_rate=audio_sr,
                audio_channels=audio_ch,
            )
            return mp4_path, len(frames)
        except Exception:
            if audio_pcm:
                # Retry video-only MP4 if AAC encoding fails for any reason
                mp4_path = mp4_encoder.encode_jpegs_to_mp4(output_path, frames, width, height, actual_fps)
                return mp4_path, len(frames)
            raise
    except Exception:
        # Fallback to MJPEG .avi only if Media Foundation is unavailable (e.g. Windows N without Media Pack)
        avi_path = output_path.with_suffix(".avi")
        _write_mjpeg_avi(avi_path, frames, width, height, actual_fps)
        return avi_path, len(frames)


class ReplayBuffer:
    """Ultra-lightweight rolling RAM ring-buffer for instant playback clipping (ShadowPlay-style).

    Captures downscaled (max 960px wide) JPEG Q55 frames plus WASAPI system audio loopback
    into bounded RAM ring buffers. Zero disk writes while running.
    """

    def __init__(
        self,
        max_seconds: int = 60,
        fps: int = 12,
        max_width: int = 960,
        quality: int = 55,
        include_audio: bool = True,
    ) -> None:
        self.max_seconds = max(10, min(180, int(max_seconds)))
        self.fps = max(2, min(24, int(fps)))
        self.max_width = max(480, int(max_width))
        self.quality = max(30, min(85, int(quality)))
        self.include_audio = bool(include_audio)
        self._lock = threading.Lock()
        self._frames: deque[Tuple[float, bytes]] = deque(maxlen=self.max_seconds * self.fps + 12)
        self._width = 0
        self._height = 0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._audio = None

    def reconfigure(self, fps: Optional[int] = None, max_seconds: Optional[int] = None) -> None:
        """Update FPS / max_seconds live and resize the ring buffer cleanly."""
        was_running = self.is_running
        new_fps = max(2, min(24, int(fps))) if fps is not None else self.fps
        new_max = max(10, min(180, int(max_seconds))) if max_seconds is not None else self.max_seconds
        if new_fps == self.fps and new_max == self.max_seconds:
            return
        if was_running:
            self.stop()
        self.fps = new_fps
        self.max_seconds = new_max
        with self._lock:
            self._frames = deque(maxlen=self.max_seconds * self.fps + 12)
        if was_running:
            self.start()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="VectorReplayBuffer", daemon=True)
        self._thread.start()
        if self.include_audio:
            try:
                import audio_capture

                self._audio = audio_capture.SystemAudioLoopback(max_seconds=self.max_seconds)
                if not self._audio.start(wait_ready_sec=0.4):
                    self._audio.stop(clear_buffer=True)
                    self._audio = None
            except Exception:
                self._audio = None

    def stop(self) -> None:
        self._stop_event.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=1.5)
        self._thread = None
        if self._audio is not None:
            try:
                self._audio.stop(clear_buffer=True)
            except Exception:
                pass
            self._audio = None
        with self._lock:
            self._frames.clear()

    def stats(self) -> Dict[str, object]:
        with self._lock:
            n = len(self._frames)
            total_bytes = sum(len(b) for _, b in self._frames)
            span = (self._frames[-1][0] - self._frames[0][0]) if n >= 2 else 0.0
        audio_running = False
        if self._audio is not None:
            try:
                total_bytes += self._audio.ram_bytes()
                audio_running = self._audio.is_running
            except Exception:
                pass
        return {
            "running": self.is_running,
            "audio": audio_running,
            "frames": n,
            "buffered_sec": round(span, 1),
            "ram_mb": round(total_bytes / (1024 * 1024), 2),
        }

    def save_last(self, seconds: float, output_path: Path) -> Tuple[Path, int, float]:
        """Dump the last `seconds` (video + system audio) from the ring buffer into a playable H.264+AAC .mp4."""
        req_secs = max(1.0, min(float(self.max_seconds), float(seconds)))
        now = time.perf_counter()
        cutoff = now - req_secs
        with self._lock:
            selected = [(ts, b) for ts, b in self._frames if ts >= cutoff]
            if not selected and self._frames:
                selected = list(self._frames)
            w, h = self._width, self._height

        if not selected or w <= 0 or h <= 0:
            raise RuntimeError("Playback buffer is empty. Make sure Instant Replay is enabled in Settings and wait a moment.")

        frame_bytes = [b for _, b in selected]
        span = max(0.5, selected[-1][0] - selected[0][0]) if len(selected) >= 2 else (len(selected) / float(self.fps))
        actual_fps = max(1, min(self.fps + 2, int(round(len(frame_bytes) / span))))

        audio_pcm: Optional[bytes] = None
        audio_sr = 48000
        audio_ch = 2
        if self._audio is not None:
            try:
                audio_end = selected[-1][0] + (1.0 / float(actual_fps))
                audio_pcm, audio_sr, audio_ch = self._audio.extract_pcm(selected[0][0], audio_end)
            except Exception:
                audio_pcm = None

        # Encode natively to H.264 + AAC .mp4 via Windows Media Foundation (zero external dependencies)
        try:
            import mp4_encoder

            try:
                mp4_path = mp4_encoder.encode_jpegs_to_mp4(
                    output_path,
                    frame_bytes,
                    w,
                    h,
                    actual_fps,
                    audio_pcm=audio_pcm,
                    audio_sample_rate=audio_sr,
                    audio_channels=audio_ch,
                )
                return mp4_path, len(frame_bytes), span
            except Exception:
                if audio_pcm:
                    mp4_path = mp4_encoder.encode_jpegs_to_mp4(output_path, frame_bytes, w, h, actual_fps)
                    return mp4_path, len(frame_bytes), span
                raise
        except Exception:
            avi_path = output_path.with_suffix(".avi")
            _write_mjpeg_avi(avi_path, frame_bytes, w, h, actual_fps)
            return avi_path, len(frame_bytes), span

    def _loop(self) -> None:
        gdi32, gdiplus, ole32 = _init_gdi_capture()
        token = ctypes.c_ulonglong(0)
        si = _GdiplusStartupInput(1, None, False, False)
        if gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None) != 0:
            return

        sw, sh = get_screen_size()
        if sw > self.max_width:
            dw = self.max_width
            dh = max(2, int(round(sh * (self.max_width / float(sw)))) & ~1)
        else:
            dw, dh = sw, sh
        with self._lock:
            self._width, self._height = dw, dh

        hdc = user32.GetDC(0)
        memdc = gdi32.CreateCompatibleDC(hdc)
        gdi32.SetStretchBltMode(memdc, 3)  # COLORONCOLOR (fast, low CPU)
        hbmp = gdi32.CreateCompatibleBitmap(hdc, dw, dh)
        interval = 1.0 / float(self.fps)

        try:
            while not self._stop_event.is_set():
                t0 = time.perf_counter()
                old = gdi32.SelectObject(memdc, hbmp)
                if dw == sw and dh == sh:
                    ok = bool(gdi32.BitBlt(memdc, 0, 0, dw, dh, hdc, 0, 0, 0x00CC0020))
                else:
                    ok = bool(gdi32.StretchBlt(memdc, 0, 0, dw, dh, hdc, 0, 0, sw, sh, 0x00CC0020))
                gdi32.SelectObject(memdc, old)
                if ok:
                    jpg, _ = _encode_hbitmap_in_memory(gdiplus, ole32, hbmp, _CLSID_JPEG, jpeg_quality=self.quality)
                    if jpg:
                        now = time.perf_counter()
                        with self._lock:
                            self._frames.append((now, jpg))
                            # Trim frames strictly older than max_seconds + 2s
                            cutoff = now - (self.max_seconds + 2.0)
                            while self._frames and self._frames[0][0] < cutoff:
                                self._frames.popleft()
                sleep_s = interval - (time.perf_counter() - t0)
                if sleep_s > 0.005:
                    self._stop_event.wait(sleep_s)
        finally:
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(memdc)
            user32.ReleaseDC(0, hdc)
            gdiplus.GdiplusShutdown(token)


# ---------------------------------------------------------------------------
# Smart Windows Program Resolver & Launcher
# ---------------------------------------------------------------------------

def _lookup_app_paths_registry(exe_name: str) -> Optional[str]:
    """Check HKCU/HKLM App Paths registry keys for an executable name."""
    candidates = [exe_name] if exe_name.lower().endswith(".exe") else [f"{exe_name}.exe", exe_name]
    subkey_base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for cand in candidates:
            try:
                with winreg.OpenKey(hive, f"{subkey_base}\\{cand}") as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    if val:
                        cleaned = val.strip().strip('"')
                        if Path(cleaned).exists():
                            return cleaned
            except OSError:
                continue
    return None


def _build_shortcut_index(force_refresh: bool = False) -> Dict[str, Path]:
    """Index Start Menu & Desktop shortcuts for fast program lookup."""
    global _SHORTCUT_CACHE
    if _SHORTCUT_CACHE is not None and not force_refresh:
        return _SHORTCUT_CACHE

    index: Dict[str, Path] = {}
    roots: List[Path] = []
    for env_var, rel in (
        ("PROGRAMDATA", r"Microsoft\Windows\Start Menu\Programs"),
        ("APPDATA", r"Microsoft\Windows\Start Menu\Programs"),
    ):
        base = os.environ.get(env_var)
        if base:
            roots.append(Path(base) / rel)
    roots.append(Path.home() / "Desktop")
    pub = os.environ.get("PUBLIC")
    if pub:
        roots.append(Path(pub) / "Desktop")

    exts = {".lnk", ".url", ".appref-ms"}
    for root in roots:
        try:
            if not root.exists():
                continue
            for item in root.rglob("*"):
                try:
                    if item.is_file() and item.suffix.lower() in exts:
                        stem = item.stem.strip().lower()
                        if "uninstall" in stem:
                            continue
                        index.setdefault(stem, item)
                except OSError:
                    continue
        except OSError:
            continue

    _SHORTCUT_CACHE = index
    return index


def _find_shortcut(query: str) -> Optional[Path]:
    q = query.strip().lower()
    if not q:
        return None
    index = _build_shortcut_index()
    if q in index:
        return index[q]
    # Prefix match first, then substring match (shortest name wins for relevance)
    prefix_hits = [p for name, p in index.items() if name.startswith(q)]
    if prefix_hits:
        return min(prefix_hits, key=lambda p: len(p.stem))
    sub_hits = [p for name, p in index.items() if q in name]
    if sub_hits:
        return min(sub_hits, key=lambda p: len(p.stem))
    return None


def _find_common_install_exe(query: str) -> Optional[Path]:
    """Check well-known program install locations (Steam, Discord, Spotify, etc.)."""
    q = query.strip().lower()
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    pf64 = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
    roaming_app = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")))

    known: Dict[str, List[Path]] = {
        "steam": [pf86 / "Steam" / "steam.exe", pf64 / "Steam" / "steam.exe", Path(r"D:\Steam\steam.exe")],
        "discord": [local_app / "Discord" / "Update.exe"],
        "spotify": [roaming_app / "Spotify" / "Spotify.exe", local_app / "Microsoft" / "WindowsApps" / "Spotify.exe"],
        "chrome": [
            pf64 / "Google" / "Chrome" / "Application" / "chrome.exe",
            pf86 / "Google" / "Chrome" / "Application" / "chrome.exe",
            local_app / "Google" / "Chrome" / "Application" / "chrome.exe",
        ],
        "firefox": [
            pf64 / "Mozilla Firefox" / "firefox.exe",
            pf86 / "Mozilla Firefox" / "firefox.exe",
        ],
        "obs": [pf64 / "obs-studio" / "bin" / "64bit" / "obs64.exe"],
        "vscode": [local_app / "Programs" / "Microsoft VS Code" / "Code.exe"],
        "vs code": [local_app / "Programs" / "Microsoft VS Code" / "Code.exe"],
        "epic": [pf86 / "Epic Games" / "Launcher" / "Portal" / "Binaries" / "Win32" / "EpicGamesLauncher.exe"],
        "epic games": [pf86 / "Epic Games" / "Launcher" / "Portal" / "Binaries" / "Win32" / "EpicGamesLauncher.exe"],
    }
    # Special case: Roblox stores RobloxPlayerBeta.exe inside versioned folders
    if q in ("roblox", "roblox player"):
        for base in (local_app / "Roblox" / "Versions", pf86 / "Roblox" / "Versions", pf64 / "Roblox" / "Versions"):
            try:
                if base.exists():
                    exes = sorted(
                        base.glob("version-*/RobloxPlayerBeta.exe"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                    if exes:
                        return exes[0]
            except OSError:
                continue

    for path in known.get(q, []):
        try:
            if path.exists():
                return path
        except OSError:
            continue

    # Generic check: Program Files/<Query>/<Query>.exe (reject path separators/traversal)
    if not any(ch in query for ch in ("/", "\\", ":", "..")):
        for root in (pf64, pf86, local_app / "Programs"):
            try:
                if not root.exists():
                    continue
                direct = (root / query / f"{query}.exe").resolve()
                if direct.is_relative_to(root.resolve()) and direct.is_file():
                    return direct
            except OSError:
                continue
    return None


def _system_powershell() -> str:
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    ps_exe = Path(sysroot) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(ps_exe) if ps_exe.is_file() else "powershell.exe"


def _launch_uwp_app(query: str) -> Optional[str]:
    """Try launching a Windows Store / Start App via Get-StartApps."""
    safe_q = re.sub(r"[^a-zA-Z0-9 ._-]", "", query or "").strip()
    if not safe_q:
        return None
    ps = (
        "$q = $env:VEC_APP_QUERY; "
        "$a = Get-StartApps | Where-Object { $_.Name -like ('*' + $q + '*') } | "
        "Sort-Object { $_.Name.Length } | Select-Object -First 1; "
        "if ($a) { Start-Process ('shell:AppsFolder\\' + $a.AppID); Write-Output $a.Name }"
    )
    try:
        env = dict(os.environ)
        env["VEC_APP_QUERY"] = safe_q
        res = subprocess.run(
            [_system_powershell(), "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=6,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        name = res.stdout.strip()
        if res.returncode == 0 and name:
            return name
    except Exception:
        pass
    return None


_SAFE_APP_URI_SCHEMES = {
    "http", "https", "ms-settings", "steam", "spotify", "discord",
    "whatsapp", "mailto", "calculator", "ms-windows-store", "obsidian",
    "vscode", "slack", "notion", "zoommtg", "msteams",
}


def launch_application(query: str, alias_target: Optional[str] = None) -> Tuple[bool, str]:
    """Find and launch any Windows program (PATH, common installs, App Paths, Start Menu, UWP).

    Falls through cleanly if any launch method fails (e.g., UAC cancelled WinError 1223).
    """
    raw = query.strip()
    if not raw:
        return False, "No program name provided."

    last_err: Optional[str] = None

    def _try_popen(cmd: List[str], label: str) -> Optional[Tuple[bool, str]]:
        nonlocal last_err
        try:
            subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True, f"Launched {label}."
        except OSError as exc:
            last_err = str(exc)
            return None

    def _try_startfile(path_str: str, label: str) -> Optional[Tuple[bool, str]]:
        nonlocal last_err
        try:
            os.startfile(path_str)
            return True, f"Launched {label}."
        except OSError as exc:
            last_err = str(exc)
            return None

    # 1. Explicit protocol URI (allowlisted safe schemes only — blocks file://, ms-msdt:, search-ms:, javascript:)
    target = alias_target or raw
    if target.endswith(":") or "://" in target:
        scheme = target.split(":", 1)[0].strip().lower()
        if scheme not in _SAFE_APP_URI_SCHEMES:
            return False, f"Blocked unsafe URI scheme '{scheme}:'."
        res = _try_startfile(target, raw.title())
        if res:
            return res

    # 2. Direct path on disk (reject UNC paths and non-.exe/.lnk scripts)
    if not target.startswith("\\\\") and not target.startswith("//"):
        try:
            p = Path(target)
            if p.exists() and p.is_file():
                if p.suffix.lower() not in (".exe", ".lnk"):
                    return False, f"Blocked launching non-executable file '{p.name}'."
                res = _try_popen([str(p)], p.stem) or _try_startfile(str(p), p.stem)
                if res:
                    return res
        except OSError:
            pass

    # 3. Direct known install executable first (avoids UAC-prompting updater shortcuts like Roblox)
    common_exe = _find_common_install_exe(raw)
    if common_exe:
        if common_exe.name.lower() == "update.exe" and "discord" in str(common_exe).lower():
            res = _try_popen([str(common_exe), "--processStart", "Discord.exe"], "Discord")
            if res:
                return res
        else:
            label = "Roblox" if "roblox" in common_exe.name.lower() else common_exe.stem
            res = _try_popen([str(common_exe)], label) or _try_startfile(str(common_exe), label)
            if res:
                return res

    # 4. Executable on PATH
    found_path = shutil.which(target) or shutil.which(f"{target}.exe")
    if found_path:
        res = _try_popen([found_path], Path(found_path).stem)
        if res:
            return res

    # 5. Windows Registry App Paths (Chrome, Steam, Office, etc.)
    reg_exe = _lookup_app_paths_registry(target) or _lookup_app_paths_registry(raw)
    if reg_exe:
        res = _try_popen([reg_exe], Path(reg_exe).stem) or _try_startfile(reg_exe, Path(reg_exe).stem)
        if res:
            return res

    # 6. Start Menu / Desktop shortcuts (.lnk, .url, .appref-ms)
    shortcut = _find_shortcut(raw)
    if shortcut:
        res = _try_startfile(str(shortcut), shortcut.stem)
        if res:
            return res
        # Fallback via explorer.exe if os.startfile hit UAC / WinError 1223
        res = _try_popen(["explorer.exe", str(shortcut)], shortcut.stem)
        if res:
            return res

    # 7. UWP / Microsoft Store Start Apps (works for Store edition of Roblox, Spotify, etc.)
    uwp_name = _launch_uwp_app(raw)
    if uwp_name:
        return True, f"Launched {uwp_name}."

    if last_err:
        return False, f"Could not launch '{raw}': {last_err}"
    return False, f"Could not find installed program '{raw}'."


CLOSE_APP_PROCESS_MAP: Dict[str, List[str]] = {
    "roblox": ["RobloxPlayerBeta.exe", "RobloxPlayerLauncher.exe", "Windows10Universal.exe"],
    "roblox player": ["RobloxPlayerBeta.exe", "RobloxPlayerLauncher.exe"],
    "steam": ["steam.exe", "steamwebhelper.exe"],
    "discord": ["Discord.exe"],
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "browser": ["msedge.exe", "chrome.exe", "firefox.exe"],
    "web browser": ["msedge.exe", "chrome.exe", "firefox.exe"],
    "firefox": ["firefox.exe"],
    "mozilla": ["firefox.exe"],
    "notepad": ["notepad.exe"],
    "notes": ["notepad.exe"],
    "text editor": ["notepad.exe"],
    "calculator": ["CalculatorApp.exe", "calc.exe"],
    "calc": ["CalculatorApp.exe", "calc.exe"],
    "paint": ["mspaint.exe"],
    "mspaint": ["mspaint.exe"],
    "drawing": ["mspaint.exe"],
    "spotify": ["Spotify.exe"],
    "music": ["Spotify.exe"],
    "music player": ["Spotify.exe"],
    "vscode": ["Code.exe"],
    "vs code": ["Code.exe"],
    "visual studio code": ["Code.exe"],
    "obs": ["obs64.exe", "obs32.exe"],
    "task manager": ["Taskmgr.exe"],
    "taskmgr": ["Taskmgr.exe"],
    "process manager": ["Taskmgr.exe"],
    "activity monitor": ["Taskmgr.exe"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "terminal": ["WindowsTerminal.exe", "powershell.exe"],
    "powershell": ["powershell.exe"],
    "console": ["WindowsTerminal.exe", "powershell.exe"],
    "shell": ["WindowsTerminal.exe", "powershell.exe"],
    "epic": ["EpicGamesLauncher.exe"],
    "epic games": ["EpicGamesLauncher.exe"],
    "epic launcher": ["EpicGamesLauncher.exe"],
    "snipping tool": ["SnippingTool.exe", "ScreenSketch.exe"],
    "snip": ["SnippingTool.exe", "ScreenSketch.exe"],
    "settings": ["SystemSettings.exe"],
    "windows settings": ["SystemSettings.exe"],
    "system settings": ["SystemSettings.exe"],
    "control panel": ["control.exe"],
}


PROTECTED_PROCESSES = {
    "explorer.exe",
    "dwm.exe",
    "csrss.exe",
    "wininit.exe",
    "winlogon.exe",
    "lsass.exe",
    "services.exe",
    "smss.exe",
    "svchost.exe",
    "sihost.exe",
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "searchhost.exe",
    "ctfmon.exe",
    "system",
    "registry",
}

EXPLORER_ALIASES = {
    "explorer",
    "files",
    "file explorer",
    "file manager",
    "windows explorer",
    "my computer",
    "this pc",
    "folders",
}


def _close_explorer_windows() -> Tuple[bool, str]:
    """Safely close open File Explorer folder windows without killing the Windows desktop shell."""
    ps = (
        "$shell = New-Object -ComObject Shell.Application; "
        "$wins = @($shell.Windows()); "
        "foreach ($w in $wins) { try { $w.Quit() } catch {} }; "
        "Write-Output $wins.Count"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        count = int((res.stdout or "0").strip() or "0")
        if count > 0:
            return True, f"Closed {count} File Explorer window(s)."
        return False, "No File Explorer windows are open."
    except Exception as exc:
        return False, f"Could not close File Explorer windows: {exc}"


def close_application(query: str, alias_target: Optional[str] = None) -> Tuple[bool, str]:
    """Close a running Windows application safely (never kills the Windows desktop shell)."""
    raw = query.strip()
    if not raw:
        return False, "No program name provided."

    low = raw.lower()

    # Never kill explorer.exe (which is the desktop & taskbar); close its folder windows instead
    if low in EXPLORER_ALIASES or (alias_target and alias_target.lower() == "explorer.exe"):
        return _close_explorer_windows()

    candidates: List[str] = list(CLOSE_APP_PROCESS_MAP.get(low, []))

    if alias_target and alias_target.lower().endswith(".exe"):
        exe_name = Path(alias_target).name
        if exe_name.lower() not in PROTECTED_PROCESSES and exe_name not in candidates:
            candidates.append(exe_name)

    if not candidates:
        base = raw if low.endswith(".exe") else f"{raw}.exe"
        candidates.append(base)

    # Filter out any protected OS processes
    candidates = [c for c in candidates if c.lower() not in PROTECTED_PROCESSES]
    if not candidates:
        return False, f"Refused to terminate protected Windows system process '{raw}'."

    # Query running processes via tasklist CSV and match exact or partial process names
    running: List[str] = []
    try:
        res = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                line = line.strip()
                if line.startswith('"'):
                    proc_name = line.split('"', 2)[1]
                    if proc_name and proc_name.lower() not in PROTECTED_PROCESSES:
                        running.append(proc_name)
    except Exception:
        pass

    matched: List[str] = []
    running_lower = {r.lower(): r for r in running}
    for cand in candidates:
        if cand.lower() in running_lower and running_lower[cand.lower()] not in matched:
            matched.append(running_lower[cand.lower()])

    if not matched and running:
        stem = low.removesuffix(".exe").strip()
        if len(stem) >= 3 and stem not in ("exe", "host", "app", "sys", "win", "python", "pythonw"):
            fuzzy_hits: List[str] = []
            for r_low, r_orig in running_lower.items():
                r_stem = r_low.removesuffix(".exe")
                if (r_stem == stem or r_stem.startswith(stem)) and r_orig not in fuzzy_hits:
                    fuzzy_hits.append(r_orig)
            # Refuse overly broad fuzzy matches (>3 distinct processes) to avoid mass-termination
            if 1 <= len(fuzzy_hits) <= 3:
                matched.extend(fuzzy_hits)

    if not matched:
        return False, f"'{raw}' does not appear to be running."

    closed_any = False
    access_denied = False
    for proc_name in matched:
        if proc_name.lower() in PROTECTED_PROCESSES:
            continue
        # Try graceful close first (no /T so we never cascade into unrelated parent/child processes)
        r1 = subprocess.run(
            ["taskkill", "/IM", proc_name],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r1.returncode == 0:
            closed_any = True
            continue
        r2 = subprocess.run(
            ["taskkill", "/IM", proc_name, "/F"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r2.returncode == 0:
            closed_any = True
        elif "access is denied" in (r2.stderr or "").lower():
            access_denied = True

    if closed_any:
        return True, f"Closed {raw.title()} ({', '.join(matched)})."
    if access_denied:
        return False, f"Cannot close '{raw}' because it is running with Administrator privileges."
    return False, f"Could not close '{raw}'."


# ---------------------------------------------------------------------------
# Supervised Live Web Research (Wikipedia + DuckDuckGo Instant Answer API)
# ---------------------------------------------------------------------------

GENERIC_CONCEPT_ENRICHMENTS: Dict[str, str] = {
    "car": "Car automobile",
    "cars": "Car automobile",
    "automobile": "Automobile vehicle",
    "automobiles": "Automobile vehicle",
    "plane": "Airplane aircraft",
    "planes": "Airplane aircraft",
    "airplane": "Airplane aircraft",
    "train": "Train transport",
    "trains": "Train transport",
    "computer": "Computer technology",
    "computers": "Computer technology",
    "phone": "Smartphone mobile phone",
    "phones": "Smartphone mobile phone",
    "cellphone": "Smartphone mobile phone",
    "dog": "Dog domestic pet",
    "dogs": "Dog domestic pet",
    "cat": "Cat domestic pet",
    "cats": "Cat domestic pet",
    "space": "Outer space cosmos",
    "sun": "Sun solar star",
    "moon": "Moon astronomical body",
    "earth": "Earth planet",
    "mars": "Mars planet",
}


def enrich_research_query(query: str) -> str:
    """Enhance bare/generic one-word nouns to avoid ambiguous or disambiguation pages."""
    q = (query or "").strip()
    if not q:
        return ""
    q_low = q.lower()
    if q_low in GENERIC_CONCEPT_ENRICHMENTS:
        return GENERIC_CONCEPT_ENRICHMENTS[q_low]
    return q


def research_web_topic(
    query: str,
    on_progress: Optional[Callable[[str], None]] = None,
    timeout: float = 7.0,
) -> Dict[str, object]:
    """Fetch concise factual summaries and source URLs from the web for supervised writing.

    Handles generic concept enrichment and skips Wikipedia disambiguation pages to ensure
    high-quality encyclopedic content.
    """
    raw_q = query.strip()
    if not raw_q:
        return {"query": "", "facts": [], "sources": []}

    enriched_q = enrich_research_query(raw_q)
    facts: List[str] = []
    sources: List[str] = []

    headers = {"User-Agent": "LocalCursorAgent/1.0 (Desktop Assistant)"}

    # 1. Search Wikipedia opensearch + summary API
    # Try enriched query first, fallback to raw query if needed
    queries_to_try = [enriched_q]
    if raw_q != enriched_q:
        queries_to_try.append(raw_q)

    for current_q in queries_to_try:
        if facts:
            break
        if on_progress:
            on_progress(f"Searching Wikipedia for '{current_q}'...")
        try:
            search_url = (
                "https://en.wikipedia.org/w/api.php?action=opensearch&limit=5&namespace=0&format=json&search="
                + urllib.parse.quote_plus(current_q)
            )
            req = urllib.request.Request(search_url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            titles = data[1] if len(data) > 1 and isinstance(data[1], list) else []
            urls = data[3] if len(data) > 3 and isinstance(data[3], list) else []

            for idx, title in enumerate(titles):
                if len(facts) >= 2:
                    break
                if on_progress:
                    on_progress(f"Reading Wikipedia article: {title}")
                sum_url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"))
                s_req = urllib.request.Request(sum_url, headers=headers)
                with urllib.request.urlopen(s_req, timeout=timeout) as s_resp:
                    s_data = json.loads(s_resp.read().decode("utf-8"))

                # Skip disambiguation pages
                if str(s_data.get("type", "")).lower() == "disambiguation":
                    continue
                extract = str(s_data.get("extract", "")).strip()
                if extract and len(extract) >= 40:
                    facts.append(extract)
                    if idx < len(urls):
                        sources.append(str(urls[idx]))
        except Exception:
            pass

    # 2. Fallback / supplement via DuckDuckGo Instant Answer API
    if len(facts) == 0:
        ddg_query = raw_q
        if on_progress:
            on_progress(f"Searching DuckDuckGo for '{ddg_query}'...")
        try:
            ddg_url = (
                "https://api.duckduckgo.com/?format=json&no_html=1&skip_disambig=1&q="
                + urllib.parse.quote_plus(ddg_query)
            )
            req = urllib.request.Request(ddg_url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                d_data = json.loads(resp.read().decode("utf-8"))
            abstract = str(d_data.get("AbstractText", "")).strip()
            abs_url = str(d_data.get("AbstractURL", "")).strip()
            if abstract:
                facts.append(abstract)
                if abs_url:
                    sources.append(abs_url)
            for rel in d_data.get("RelatedTopics", [])[:3]:
                if isinstance(rel, dict) and rel.get("Text"):
                    txt = str(rel["Text"]).strip()
                    if txt and len(txt) >= 30:
                        facts.append(txt)
                        if rel.get("FirstURL"):
                            sources.append(str(rel["FirstURL"]))
                if len(facts) >= 2:
                    break
        except Exception:
            pass

    return {"query": raw_q, "facts": facts, "sources": sources}


_COMMON_TICKERS: Dict[str, str] = {
    "apple": "AAPL",
    "nvidia": "NVDA",
    "tesla": "TSLA",
    "microsoft": "MSFT",
    "amazon": "AMZN",
    "google": "GOOGL",
    "alphabet": "GOOGL",
    "meta": "META",
    "facebook": "META",
    "netflix": "NFLX",
    "amd": "AMD",
    "intel": "INTC",
    "palantir": "PLTR",
    "gamestop": "GME",
    "bitcoin": "BTC-USD",
    "btc": "BTC-USD",
    "ethereum": "ETH-USD",
    "eth": "ETH-USD",
    "solana": "SOL-USD",
    "dogecoin": "DOGE-USD",
    "s&p 500": "^GSPC",
    "sp500": "^GSPC",
    "dow jones": "^DJI",
    "nasdaq": "^IXIC",
    "gold": "GC=F",
}

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "en-US,en;q=0.9",
}


def _is_global_public_ip(ip: ipaddress._BaseAddress) -> bool:
    """Return True only if ip (and its IPv4-mapped form, if any) is globally routable."""
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        return _is_global_public_ip(mapped)
    return bool(
        ip.is_global
        and not (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
    )


def _is_safe_public_url(url: str, resolve_dns: bool = False) -> bool:
    """Ensure URL is a public http/https URL (blocks localhost, private/CGNAT IPs, alternate IPv4 notations)."""
    try:
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        if parsed.username or parsed.password:
            return False
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host or host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal", ".localhost")):
            return False
        try:
            ip = ipaddress.ip_address(host)
            if not _is_global_public_ip(ip):
                return False
            return True
        except ValueError:
            if "." not in host or host.startswith(".") or ".." in host:
                return False
            # Reject alternative numeric/octal/hex IPv4 notations (e.g. 127.1, 0177.0.0.1, 0x7f.0.0.1)
            labels = host.split(".")
            if all(re.fullmatch(r"(?:0x[0-9a-f]+|\d+)", lbl) for lbl in labels):
                return False
            if resolve_dns:
                import socket

                infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
                if not infos:
                    return False
                for info in infos:
                    addr = info[4][0]
                    if not _is_global_public_ip(ipaddress.ip_address(addr)):
                        return False
        return True
    except Exception:
        return False


class _SafePublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP redirect hop BEFORE issuing the request (prevents SSRF redirect bypasses)."""

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved_next = urllib.parse.urljoin(req.full_url, newurl)
        if not _is_safe_public_url(resolved_next, resolve_dns=True):
            raise urllib.error.URLError("Blocked redirect to unsafe or non-public URL.")
        return super().redirect_request(req, fp, code, msg, headers, resolved_next)


_SAFE_PUBLIC_OPENER = urllib.request.build_opener(
    urllib.request.HTTPHandler(),
    urllib.request.HTTPSHandler(),
    _SafePublicRedirectHandler(),
)


def _extract_structured_ld_json(raw_html: str) -> List[str]:
    """Pull product prices, ratings, or facts from <script type='application/ld+json'> before script stripping."""
    notes: List[str] = []
    for m in re.finditer(r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', raw_html):
        try:
            payload = json.loads(m.group(1).strip())
        except Exception:
            continue
        items = payload if isinstance(payload, list) else [payload]
        for obj in items:
            if not isinstance(obj, dict):
                continue
            name = str(obj.get("name", "")).strip()
            offers = obj.get("offers")
            if name and isinstance(offers, dict):
                price = offers.get("price") or offers.get("lowPrice")
                curr = offers.get("priceCurrency", "")
                if price is not None:
                    notes.append(f"{name} — {price} {curr}".strip())
            elif name and obj.get("description"):
                notes.append(f"{name}: {str(obj['description'])[:180]}")
            if isinstance(obj.get("itemListElement"), list):
                for el in obj["itemListElement"][:6]:
                    if isinstance(el, dict):
                        sub = el.get("item") if isinstance(el.get("item"), dict) else el
                        if isinstance(sub, dict) and sub.get("name"):
                            sub_offers = sub.get("offers") if isinstance(sub.get("offers"), dict) else {}
                            p = sub_offers.get("price") or sub_offers.get("lowPrice")
                            c = sub_offers.get("priceCurrency", "")
                            line = f"{sub['name']}" + (f" ({p} {c})" if p is not None else "")
                            notes.append(line)
        if len(notes) >= 8:
            break
    return notes[:8]


def _html_to_clean_text(raw_html: str, max_chars: int = 3800) -> str:
    """Convert raw HTML into readable plain text, stripping scripts/styles/nav chrome."""
    if not raw_html:
        return ""
    structured = _extract_structured_ld_json(raw_html)
    cleaned = re.sub(r"(?is)<(script|style|noscript|svg|canvas|iframe|header|footer|nav)\b[^>]*>.*?</\1>", " ", raw_html)
    # Strip any truncated/unclosed <script>/<style> blocks at EOF
    cleaned = re.sub(r"(?is)<(script|style)\b[^>]*>.*$", " ", cleaned)
    cleaned = re.sub(r"(?is)<!--.*?-->", " ", cleaned)
    # Preserve line breaks at block tags so prices/tables remain readable
    cleaned = re.sub(r"(?i)</?(?:p|div|li|tr|h[1-6]|br|section|article|td|th)\b[^>]*>", "\n", cleaned)
    cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    lines: List[str] = list(structured)
    for ln in cleaned.splitlines():
        compact = re.sub(r"[ \t\r\f\v]+", " ", ln).strip()
        if len(compact) < 3:
            continue
        if compact.startswith(("window.__", "document.", "function(", "(function", "{var ", "var __", "__webpack")):
            continue
        lines.append(compact)
    joined = "\n".join(lines)
    if len(joined) > max_chars:
        joined = joined[:max_chars].rsplit(" ", 1)[0] + "..."
    return joined


def _fetch_raw_html(url: str, timeout: float = 7.0) -> Optional[Tuple[str, str]]:
    """Fetch raw HTML/text and Content-Type safely for public http/https URLs."""
    if not _is_safe_public_url(url, resolve_dns=True):
        return None
    try:
        req = urllib.request.Request(url.strip(), headers=_BROWSER_HEADERS)
        with _SAFE_PUBLIC_OPENER.open(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type", "")).lower()
            if ctype and not any(k in ctype for k in ("text/", "json", "xml", "xhtml")):
                return None
            raw_bytes = resp.read(240_000)
            charset = "utf-8"
            m_cs = re.search(r'charset=["\']?([a-zA-Z0-9._-]+)', ctype)
            if m_cs:
                charset = m_cs.group(1)
            try:
                return raw_bytes.decode(charset, errors="replace"), ctype
            except LookupError:
                return raw_bytes.decode("utf-8", errors="replace"), ctype
    except Exception:
        return None


def fetch_webpage_text(url: str, timeout: float = 7.0, max_chars: int = 3800) -> Optional[str]:
    """Fetch a public web page live and extract clean readable text."""
    res = _fetch_raw_html(url, timeout=timeout)
    if not res:
        return None
    raw_text, ctype = res
    if "json" in ctype:
        return raw_text[:max_chars]
    return _html_to_clean_text(raw_text, max_chars=max_chars)


def _discover_relevant_subpages(base_url: str, raw_html: str, query: str) -> List[str]:
    """Find same-domain subpage URLs relevant to the user's query (e.g. chess.com -> /leaderboard)."""
    if not raw_html or not query:
        return []
    base_host = urllib.parse.urlparse(base_url).netloc.lower().removeprefix("www.")
    q_words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) >= 2]
    synonym_map = {
        "elo": ["leaderboard", "ratings", "rankings", "players", "top", "stats"],
        "highest": ["leaderboard", "top", "rankings", "ratings", "best"],
        "rating": ["leaderboard", "ratings", "rankings", "elo"],
        "ranking": ["leaderboard", "rankings", "ratings", "top"],
        "rank": ["leaderboard", "rankings", "ratings", "top"],
        "price": ["pricing", "price", "shop", "store", "deals", "products"],
        "cheap": ["deals", "promo", "search", "products", "shop"],
        "monitor": ["search", "products", "catalog", "monitor"],
        "news": ["news", "blog", "articles", "latest"],
    }
    keywords = set(q_words)
    for w in q_words:
        keywords.update(synonym_map.get(w, ()))

    path_low = ""
    scored: Dict[str, int] = {}
    for m in re.finditer(r'(?is)<a[^>]+href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', raw_html):
        href = html.unescape(m.group(1)).strip()
        anchor = html.unescape(re.sub(r"<[^>]+>", " ", m.group(2))).strip().lower()
        if not href or href.startswith(("javascript:", "mailto:", "tel:")):
            continue
        full_u = urllib.parse.urljoin(base_url, href)
        parsed = urllib.parse.urlparse(full_u)
        if parsed.scheme not in ("http", "https"):
            continue
        h = parsed.netloc.lower().removeprefix("www.")
        if h != base_host:
            continue
        clean_u = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" + (f"?{parsed.query}" if parsed.query else "")
        if clean_u.rstrip("/") == base_url.rstrip("/"):
            continue
        path_low = parsed.path.lower()
        score = 0
        for kw in keywords:
            pat = rf"(?<![a-z0-9]){re.escape(kw)}(?:s)?(?![a-z0-9])"
            if re.search(pat, path_low):
                score += 4
            elif re.search(pat, anchor):
                score += 2
        if score > 0:
            scored[clean_u] = max(scored.get(clean_u, 0), score)

    ranked = sorted(scored.items(), key=lambda kv: kv[1], reverse=True)
    found = [u for u, _ in ranked[:2]]

    # Well-known fallback subpaths when querying rankings/leaderboard/pricing directly on a domain
    if not found:
        parsed_base = urllib.parse.urlparse(base_url)
        root_origin = f"{parsed_base.scheme}://{parsed_base.netloc}"
        if keywords & {"elo", "leaderboard", "ratings", "rankings", "highest", "top"}:
            found.extend([f"{root_origin}/leaderboard", f"{root_origin}/ratings"])
        elif keywords & {"pricing", "price", "plans"}:
            found.append(f"{root_origin}/pricing")

    return found[:2]


def _fetch_live_market_quotes(query: str, timeout: float = 5.0) -> Tuple[List[str], List[str]]:
    """Fetch real-time stock / crypto / index prices via Yahoo Finance Search + Chart endpoints."""
    q_low = query.lower()
    is_finance = bool(
        re.search(
            r"\b(?:stock|stocks|share|shares|ticker|market\s*cap|nasdaq|nyse|dow|s&p|crypto|coin|bitcoin|btc|eth|ethereum|solana|price|worth)\b",
            q_low,
        )
    )
    if not is_finance:
        return [], []

    symbols: List[str] = []
    for name, sym in _COMMON_TICKERS.items():
        if re.search(rf"\b{re.escape(name)}\b", q_low) and sym not in symbols:
            symbols.append(sym)
    # Prefix match for minor typos on 4+ char company names (e.g. "nvidi" -> "nvidia" -> NVDA)
    if not symbols:
        q_tokens = [w for w in re.findall(r"[a-z]+", q_low) if len(w) >= 4]
        for tok in q_tokens:
            for name, sym in _COMMON_TICKERS.items():
                if len(name) >= 4 and (name.startswith(tok) or tok.startswith(name)) and sym not in symbols:
                    symbols.append(sym)
                    break
    # Detect explicit uppercase tickers in the original query (e.g. NVDA, AAPL, MSFT)
    for tok in re.findall(r"\b[A-Z]{2,5}(?:-USD)?\b", query):
        if tok not in ("USD", "API", "LLM", "AI", "THE", "FOR", "AND") and tok not in symbols:
            symbols.append(tok)

    # Dynamic ticker resolution via Yahoo Finance Search API (handles any company name & minor typos like "nvidi")
    if not symbols:
        clean_term = re.sub(
            r"\b(?:scrape|me|what|is|the|current|live|stock|stocks|share|shares|price|quote|ticker|worth|value|of|for|how|much)\b",
            " ",
            q_low,
        )
        clean_term = re.sub(r"\s+", " ", clean_term).strip()
        if clean_term and len(clean_term) >= 2:
            try:
                s_url = (
                    "https://query2.finance.yahoo.com/v1/finance/search?quotesCount=3&newsCount=0&q="
                    + urllib.parse.quote_plus(clean_term)
                )
                s_req = urllib.request.Request(s_url, headers=_BROWSER_HEADERS)
                with urllib.request.urlopen(s_req, timeout=timeout) as resp:
                    s_data = json.loads(resp.read().decode("utf-8"))
                for q_item in s_data.get("quotes", [])[:3]:
                    sym = str(q_item.get("symbol", "")).strip()
                    qtype = str(q_item.get("quoteType", "")).upper()
                    if sym and qtype in ("EQUITY", "ETF", "CRYPTOCURRENCY", "INDEX", "FUTURE") and sym not in symbols:
                        symbols.append(sym)
                        break
            except Exception:
                pass

    snippets: List[str] = []
    sources: List[str] = []
    for sym in symbols[:2]:
        try:
            api_url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?interval=1d&range=1d"
            req = urllib.request.Request(api_url, headers=_BROWSER_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            res_list = data.get("chart", {}).get("result") or []
            if not res_list:
                continue
            meta = res_list[0].get("meta", {})
            price = meta.get("regularMarketPrice")
            prev = meta.get("chartPreviousClose") or meta.get("previousClose")
            currency = meta.get("currency", "USD")
            exch = meta.get("exchangeName", "")
            short_name = meta.get("shortName") or meta.get("symbol") or sym
            if price is not None:
                chg_txt = ""
                if isinstance(prev, (int, float)) and prev:
                    diff = float(price) - float(prev)
                    pct = (diff / float(prev)) * 100.0
                    sign = "+" if diff >= 0 else ""
                    chg_txt = f" ({sign}{diff:.2f}, {sign}{pct:.2f}% vs prev close {prev:.2f})"
                high = meta.get("regularMarketDayHigh")
                low_p = meta.get("regularMarketDayLow")
                range_txt = f", Day range: {low_p:.2f}–{high:.2f}" if high and low_p else ""
                snippets.append(
                    f"[Live Market Quote] {short_name} ({sym}, {exch}): {price:.2f} {currency}{chg_txt}{range_txt}"
                )
                sources.append(f"https://finance.yahoo.com/quote/{urllib.parse.quote(sym)}")
        except Exception:
            continue
    return snippets, sources


def _decode_bing_url(raw_href: str) -> str:
    """Decode Bing tracking click links (u=a1<base64>) back to clean target URLs."""
    href = html.unescape(raw_href).strip()
    if "bing.com/ck/a" in href and "u=" in href:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            u_val = (qs.get("u") or [""])[0]
            if u_val.startswith("a1"):
                b64 = u_val[2:]
                b64 += "=" * (-len(b64) % 4)
                decoded = base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8", errors="ignore")
                if decoded.startswith(("http://", "https://")):
                    return decoded
        except Exception:
            pass
    return href


def _search_bing_rss_live(query: str, timeout: float = 6.0, max_results: int = 5) -> List[Dict[str, str]]:
    """Fast live search parsing Bing HTML search results (accurate ranking, decodes target URLs)."""
    results: List[Dict[str, str]] = []
    try:
        url = "https://www.bing.com/search?setlang=en&q=" + urllib.parse.quote_plus(query)
        req = urllib.request.Request(url, headers=_BROWSER_HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(280_000).decode("utf-8", errors="replace")

        blocks = re.split(r'(?=<li[^>]+class=["\'][^"\']*\bb_algo\b)', body, flags=re.I)
        for blk in blocks[1:]:
            link_m = re.search(r'<h2[^>]*>\s*<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', blk, re.S | re.I)
            if not link_m:
                continue
            href = _decode_bing_url(link_m.group(1))
            title = html.unescape(re.sub(r"<[^>]+>", "", link_m.group(2))).strip()
            snip_m = re.search(r'<div[^>]+class=["\'][^"\']*\bb_caption\b[^"\']*["\'][^>]*>.*?<p[^>]*>(.*?)</p>', blk, re.S | re.I)
            if not snip_m:
                snip_m = re.search(r'<p[^>]*>(.*?)</p>', blk, re.S | re.I)
            snippet = html.unescape(re.sub(r"<[^>]+>", "", snip_m.group(1))).strip() if snip_m else ""
            if _is_safe_public_url(href) and (title or snippet):
                results.append({"title": title, "url": href, "snippet": snippet})
            if len(results) >= max_results:
                break
    except Exception:
        pass
    return results


def _search_ddg_html_live(query: str, timeout: float = 3.0, max_results: int = 5) -> List[Dict[str, str]]:
    """Backup live search via DuckDuckGo HTML (short timeout in case ISP blocks DDG)."""
    results: List[Dict[str, str]] = []
    try:
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query)
        req = urllib.request.Request(url, headers=_BROWSER_HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(250_000).decode("utf-8", errors="replace")

        blocks = re.split(r'(?=<div[^>]+class="[^"]*result__body)', body)
        for blk in blocks[1:]:
            link_m = re.search(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S | re.I)
            if not link_m:
                continue
            raw_href = html.unescape(link_m.group(1))
            title = html.unescape(re.sub(r"<[^>]+>", "", link_m.group(2))).strip()
            if "uddg=" in raw_href:
                parsed = urllib.parse.urlparse(raw_href)
                qs = urllib.parse.parse_qs(parsed.query)
                if qs.get("uddg"):
                    raw_href = qs["uddg"][0]
            elif raw_href.startswith("//"):
                raw_href = "https:" + raw_href

            snip_m = re.search(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div|span)>', blk, re.S | re.I)
            snippet = html.unescape(re.sub(r"<[^>]+>", "", snip_m.group(1))).strip() if snip_m else ""
            if _is_safe_public_url(raw_href) and (title or snippet):
                results.append({"title": title, "url": raw_href, "snippet": snippet})
            if len(results) >= max_results:
                break
    except Exception:
        pass
    return results


def scrape_live_web_data(
    query: str,
    target_url: Optional[str] = None,
    on_progress: Optional[Callable[[str], None]] = None,
    timeout: float = 7.0,
) -> Dict[str, object]:
    """Scrape live websites, market quotes, and search results right now for Ollama analysis."""
    raw_q = (query or "").strip()
    snippets: List[str] = []
    pages: List[Dict[str, str]] = []
    sources: List[str] = []
    seen_page_urls: set[str] = set()

    def _add_source(u: str) -> None:
        if u and u not in sources:
            sources.append(u)

    def _try_scrape_page(u: str, title: str = "", max_chars: int = 2400) -> bool:
        if not u or u in seen_page_urls or len(pages) >= 2:
            return False
        seen_page_urls.add(u)
        host = urllib.parse.urlparse(u).netloc
        if on_progress:
            on_progress(f"Scraping {host[:26]}...")
        txt = fetch_webpage_text(u, timeout=min(6.0, timeout), max_chars=max_chars)
        if txt and len(txt) >= 80:
            pages.append({"url": u, "title": title or host, "text": txt})
            _add_source(u)
            return True
        return False

    # 1. Live stock / crypto quote lookup whenever query involves finance/prices
    combined_q = f"{target_url or ''} {raw_q}".strip()
    q_snips, q_srcs = _fetch_live_market_quotes(combined_q, timeout=min(5.0, timeout))
    if q_snips:
        if on_progress:
            on_progress("Fetched live market quote...")
        snippets.extend(q_snips)
        for s in q_srcs:
            _add_source(s)

    # 2. If user specified a website (e.g. "scrape chess.com for highest elo" or "tokopedia.com"):
    #    a) Fetch target_url directly and discover query-matching subpages (e.g. chess.com/leaderboard!)
    #    b) Also try direct site search URLs for marketplaces/forums + clean Bing RSS query (NO `site:` operator!)
    search_query = raw_q
    if target_url:
        u = target_url.strip()
        if not u.startswith(("http://", "https://")):
            u = "https://" + u
        host = urllib.parse.urlparse(u).netloc.lower().removeprefix("www.")
        search_query = f"{host} {raw_q}".strip()

        # Check known direct site-search endpoints first when user gave a query
        direct_search_map = {
            "tokopedia.com": "https://www.tokopedia.com/search?q={q}",
            "amazon.com": "https://www.amazon.com/s?k={q}",
            "ebay.com": "https://www.ebay.com/sch/i.html?_nkw={q}",
            "reddit.com": "https://www.reddit.com/search/?q={q}",
            "en.wikipedia.org": "https://en.wikipedia.org/w/index.php?search={q}",
            "wikipedia.org": "https://en.wikipedia.org/w/index.php?search={q}",
        }
        if raw_q and host in direct_search_map:
            ds_url = direct_search_map[host].format(q=urllib.parse.quote_plus(raw_q))
            _try_scrape_page(ds_url, f"{host} search", max_chars=2400)

        # Fetch target URL raw HTML to discover relevant deep links (e.g. /leaderboard, /pricing)
        if on_progress:
            on_progress(f"Inspecting {host}...")
        raw_res = _fetch_raw_html(u, timeout=min(6.0, timeout))
        if raw_res:
            raw_html, ctype = raw_res
            sub_urls = _discover_relevant_subpages(u, raw_html, raw_q)
            for sub_u in sub_urls:
                if len(pages) >= 2:
                    break
                _try_scrape_page(sub_u, f"{host} subpage", max_chars=2600)
            if len(pages) < 2 and u not in seen_page_urls:
                txt = raw_html[:2200] if "json" in ctype else _html_to_clean_text(raw_html, max_chars=2200)
                if txt and len(txt) >= 80:
                    seen_page_urls.add(u)
                    pages.append({"url": u, "title": host, "text": txt})
                    _add_source(u)

    # 3. Live search via Bing RSS (fast, unblocked) with DuckDuckGo backup
    hits: List[Dict[str, str]] = []
    if search_query:
        if on_progress:
            on_progress(f"Searching live web for '{(raw_q or target_url or '')[:26]}'...")
        hits = _search_bing_rss_live(search_query, timeout=min(6.0, timeout), max_results=5)
        if not hits:
            hits = _search_ddg_html_live(search_query, timeout=2.5, max_results=4)

        for hit in hits:
            if hit["snippet"]:
                snippets.append(f"[{hit['title']}] {hit['snippet']}")
                _add_source(hit["url"])

        for hit in hits:
            if len(pages) >= 2:
                break
            _try_scrape_page(hit["url"], hit["title"], max_chars=2400)

    # 4. Background Wikipedia fallback only if live search + quotes both came up empty
    if raw_q and not pages and not snippets and not target_url:
        wiki_res = research_web_topic(raw_q, on_progress=on_progress, timeout=min(4.5, timeout))
        for f in wiki_res.get("facts", []):  # type: ignore[union-attr]
            snippets.append(str(f))
        for s in wiki_res.get("sources", []):  # type: ignore[union-attr]
            _add_source(str(s))

    return {
        "query": raw_q or (target_url or ""),
        "snippets": snippets,
        "pages": pages,
        "sources": sources,
    }


def focus_window_by_title(title_query: str) -> Optional[str]:
    """Find a visible top-level window whose title matches title_query (case-insensitive) and focus it."""
    q = (title_query or "").strip().lower()
    if not q:
        return None

    matched: List[Tuple[int, str]] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: wintypes.HWND, _lparam: wintypes.LPARAM) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title and q in title.lower():
            matched.append((int(hwnd), title))
            return False
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    if not matched:
        return None

    hwnd, title = matched[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.18)
    return title
