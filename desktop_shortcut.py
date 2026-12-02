"""Windows startup registration, Desktop shortcut creation, and pure-Python Vector icon generator."""

from __future__ import annotations

import ctypes
import math
from pathlib import Path
import struct
import subprocess
from typing import Tuple
import winreg
import zlib

APP_DIR = Path(__file__).resolve().parent
ICON_FILENAME = "vector.ico"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "Vector"


def _build_png(width: int, height: int, rgba_rows: list[bytes]) -> bytes:
    """Encode RGBA scanlines into a valid PNG byte stream using only Python stdlib."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + row for row in rgba_rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=9))
        + _chunk(b"IEND", b"")
    )


def _point_in_poly(x: float, y: float, poly: list[Tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _dist_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _dist_to_poly_edge(px: float, py: float, poly: list[Tuple[float, float]]) -> float:
    best = 1e9
    n = len(poly)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        d = _dist_to_segment(px, py, ax, ay, bx, by)
        if d < best:
            best = d
    return best


def _render_vector_icon_png(size: int = 256) -> bytes:
    """Render a sleek rounded black square icon with the Vector cursor centered inside."""
    half = size * 0.5
    box_half = size * 0.445
    radius = size * 0.215

    # Sleek modern Vector cursor pointer normalized to [0, 1] and centered nicely
    cursor_norm = [
        (0.32, 0.20),  # Tip
        (0.32, 0.76),  # Left bottom
        (0.455, 0.635),  # Inner left notch
        (0.555, 0.825),  # Tail bottom-left
        (0.645, 0.78),  # Tail bottom-right
        (0.545, 0.59),  # Inner right notch
        (0.715, 0.59),  # Right wing
    ]
    poly = [(x * size, y * size) for x, y in cursor_norm]
    stroke_w = size * 0.022
    rim_w = size * 0.014

    rows: list[bytes] = []
    for py in range(size):
        y = py + 0.5
        row = bytearray(size * 4)
        dy_box = abs(y - half) - (box_half - radius)
        for px in range(size):
            x = px + 0.5
            dx_box = abs(x - half) - (box_half - radius)
            # Signed distance to rounded square (<= 0 is inside)
            sdf_box = math.hypot(max(dx_box, 0.0), max(dy_box, 0.0)) + min(max(dx_box, dy_box), 0.0) - radius
            if sdf_box > 1.2:
                continue  # Fully transparent outside rounded square

            # Smooth anti-aliased alpha for rounded square edge
            alpha_box = max(0.0, min(1.0, 0.5 - sdf_box))

            # Base rich black background with subtle vertical depth + sleek border rim
            grad = py / float(size)
            bg_r = 10.0 + 6.0 * (1.0 - grad)
            bg_g = 12.0 + 7.0 * (1.0 - grad)
            bg_b = 16.0 + 10.0 * (1.0 - grad)

            # Subtle inner rim highlight on rounded square
            if -rim_w <= sdf_box <= 0.5:
                bg_r, bg_g, bg_b = 34.0, 44.0, 58.0

            # Cursor SDF (negative inside, positive outside)
            edge_d = _dist_to_poly_edge(x, y, poly)
            inside_cursor = _point_in_poly(x, y, poly)
            sdf_cur = -edge_d if inside_cursor else edge_d

            r, g, b = bg_r, bg_g, bg_b

            # Subtle Vector cyan glow/outline around cursor
            if sdf_cur < stroke_w + 1.0:
                outline_cov = max(0.0, min(1.0, (stroke_w + 0.5 - sdf_cur)))
                # Cyan-blue accent outline (#38BDF8)
                r = r * (1.0 - outline_cov) + 56.0 * outline_cov
                g = g * (1.0 - outline_cov) + 189.0 * outline_cov
                b = b * (1.0 - outline_cov) + 248.0 * outline_cov

            # Crisp white interior fill (#F8FAFC)
            if sdf_cur < 1.0:
                fill_cov = max(0.0, min(1.0, 0.5 - sdf_cur))
                r = r * (1.0 - fill_cov) + 248.0 * fill_cov
                g = g * (1.0 - fill_cov) + 250.0 * fill_cov
                b = b * (1.0 - fill_cov) + 252.0 * fill_cov

            idx = px * 4
            row[idx] = max(0, min(255, int(round(r))))
            row[idx + 1] = max(0, min(255, int(round(g))))
            row[idx + 2] = max(0, min(255, int(round(b))))
            row[idx + 3] = max(0, min(255, int(round(alpha_box * 255.0))))
        rows.append(bytes(row))

    return _build_png(size, size, rows)


def generate_vector_icon(ico_path: Path | None = None) -> Path:
    """Generate a crisp multi-resolution Windows .ico (rounded black square + Vector cursor)."""
    target = ico_path or (APP_DIR / ICON_FILENAME)
    png_256 = _render_vector_icon_png(256)
    png_48 = _render_vector_icon_png(48)

    images = [(256, png_256), (48, png_48)]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = bytearray()
    payload = bytearray()

    for dim, data in images:
        w_byte = 0 if dim >= 256 else dim
        h_byte = 0 if dim >= 256 else dim
        entries.extend(struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(data), offset))
        payload.extend(data)
        offset += len(data)

    target.write_bytes(header + bytes(entries) + bytes(payload))
    return target


def get_desktop_dir() -> Path:
    """Return the user's real Windows Desktop folder (handles OneDrive redirection)."""
    try:
        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x0010
        res = ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf)
        if res == 0 and buf.value:
            p = Path(buf.value)
            if p.is_dir():
                return p
    except Exception:
        pass
    return Path.home() / "Desktop"


def create_desktop_shortcut(app_dir: Path = APP_DIR) -> Tuple[bool, str]:
    """Create a 'Vector.lnk' shortcut on the user's Desktop with the Vector icon."""
    try:
        ico_path = app_dir / ICON_FILENAME
        if not ico_path.is_file():
            generate_vector_icon(ico_path)

        vbs_path = app_dir / "run_agent.vbs"
        desktop = get_desktop_dir()
        lnk_path = desktop / "Vector.lnk"

        def _ps_esc(s: str) -> str:
            return s.replace("'", "''")

        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$sc = $ws.CreateShortcut('{_ps_esc(str(lnk_path))}'); "
            "$sc.TargetPath = 'wscript.exe'; "
            f"$sc.Arguments = '\"{_ps_esc(str(vbs_path))}\"'; "
            f"$sc.WorkingDirectory = '{_ps_esc(str(app_dir))}'; "
            f"$sc.IconLocation = '{_ps_esc(str(ico_path))},0'; "
            "$sc.Description = 'Vector — Local Desktop AI Agent'; "
            "$sc.Save()"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and lnk_path.is_file():
            return True, f"Desktop shortcut created: {lnk_path}"
        err = (proc.stderr or proc.stdout or "Unknown error").strip()
        return False, f"Could not create shortcut: {err}"
    except Exception as exc:
        return False, f"Could not create shortcut: {exc}"


def get_startup_enabled() -> bool:
    """Return True if Vector is registered to start automatically with Windows."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_startup_enabled(enabled: bool, app_dir: Path = APP_DIR) -> Tuple[bool, str]:
    """Enable or disable automatic launch of Vector on Windows sign-in (HKCU Run)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                vbs_path = app_dir / "run_agent.vbs"
                cmd = f'wscript.exe "{vbs_path}"'
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                return True, "Vector will now start automatically with Windows."
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
                return True, "Removed Vector from Windows startup."
    except Exception as exc:
        return False, f"Could not update Windows startup: {exc}"
