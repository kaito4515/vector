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


def _smooth_closed_polygon(
    ctrl_pts: list[Tuple[float, float]],
    steps_per_seg: int = 8,
) -> list[Tuple[float, float]]:
    """Evaluate a closed quadratic B-spline matching Tkinter's create_polygon(..., smooth=True)."""
    n = len(ctrl_pts)
    if n < 3:
        return list(ctrl_pts)
    out: list[Tuple[float, float]] = []
    inv_steps = 1.0 / float(steps_per_seg)
    for i in range(n):
        px0, py0 = ctrl_pts[i - 1]
        px1, py1 = ctrl_pts[i]
        px2, py2 = ctrl_pts[(i + 1) % n]
        m0x, m0y = (px0 + px1) * 0.5, (py0 + py1) * 0.5
        m1x, m1y = (px1 + px2) * 0.5, (py1 + py2) * 0.5
        for s in range(steps_per_seg):
            t = s * inv_steps
            u = 1.0 - t
            u2 = u * u
            t2 = t * t
            ut2 = 2.0 * u * t
            out.append((u2 * m0x + ut2 * px1 + t2 * m1x, u2 * m0y + ut2 * py1 + t2 * m1y))
    return out


def _poly_bbox(poly: list[Tuple[float, float]], pad: float = 2.0) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad


def _poly_sdf(
    x: float,
    y: float,
    poly: list[Tuple[float, float]],
    bbox: Tuple[float, float, float, float],
) -> float:
    """Fast signed distance to polygon (negative inside, positive outside) with bbox early-out."""
    if x < bbox[0] or x > bbox[2] or y < bbox[1] or y > bbox[3]:
        return 999.0
    edge_d = _dist_to_poly_edge(x, y, poly)
    return -edge_d if _point_in_poly(x, y, poly) else edge_d


def _render_vector_icon_png(size: int = 256) -> bytes:
    """Render a sleek rounded black square icon with Vector's exact curved widget cursor + inner sheen."""
    half = size * 0.5
    box_half = size * 0.445
    radius = size * 0.215
    rim_w = size * 0.014

    # Exact curved borderless cursor + inner sheen control points from taskbar_widget.py
    raw_icon = [
        (0.0, 0.0), (0.2, 2.5), (0.8, 12.5), (2.0, 21.5),
        (4.6, 22.2), (7.8, 18.2), (10.8, 16.4), (16.8, 15.6),
        (19.6, 13.8), (18.2, 11.2), (10.5, 5.4), (2.4, 0.4),
    ]
    sheen_icon = [
        (2.2, 2.8), (2.6, 10.2), (3.6, 16.5), (5.4, 15.0),
        (6.8, 11.4), (11.6, 10.6), (7.4, 6.2),
    ]

    # Scale & visually center the curved cursor inside the rounded black square
    scale = size * 0.0295
    cx_raw, cy_raw = 9.2, 11.1
    ox = half - cx_raw * scale + size * 0.015
    oy = half - cy_raw * scale + size * 0.01

    shadow_off_x = size * 0.022
    shadow_off_y = size * 0.030

    steps = 8 if size >= 128 else 5
    body_poly = _smooth_closed_polygon([(ox + px * scale, oy + py * scale) for px, py in raw_icon], steps)
    shadow_poly = _smooth_closed_polygon(
        [(ox + shadow_off_x + px * scale, oy + shadow_off_y + py * scale) for px, py in raw_icon], steps
    )
    sheen_poly = _smooth_closed_polygon([(ox + px * scale, oy + py * scale) for px, py in sheen_icon], steps)

    shadow_blur = max(1.5, size * 0.022)
    body_bbox = _poly_bbox(body_poly, pad=2.0)
    shadow_bbox = _poly_bbox(shadow_poly, pad=shadow_blur + 2.0)
    sheen_bbox = _poly_bbox(sheen_poly, pad=2.0)

    # Precompute constants outside pixel loop
    box_inner = box_half - radius
    inv_size = 1.0 / float(size)
    hypot = math.hypot

    rows: list[bytes] = []
    for py in range(size):
        y = py + 0.5
        row = bytearray(size * 4)
        dy_box = abs(y - half) - box_inner
        dy_pos = dy_box if dy_box > 0.0 else 0.0
        grad = 1.0 - (py * inv_size)
        base_r = 11.0 + 5.0 * grad
        base_g = 15.0 + 6.0 * grad
        base_b = 21.0 + 8.0 * grad

        in_shadow_y = shadow_bbox[1] <= y <= shadow_bbox[3]
        in_body_y = body_bbox[1] <= y <= body_bbox[3]
        in_sheen_y = sheen_bbox[1] <= y <= sheen_bbox[3]

        for px in range(size):
            x = px + 0.5
            dx_box = abs(x - half) - box_inner
            if dx_box > 0.0 and dy_pos > 0.0:
                sdf_box = hypot(dx_box, dy_pos) - radius
            else:
                sdf_box = (dx_box if dx_box > dy_box else dy_box) - radius
            if sdf_box > 1.2:
                continue

            alpha_box = 0.5 - sdf_box
            if alpha_box <= 0.0:
                continue
            if alpha_box > 1.0:
                alpha_box = 1.0

            # Sleek dark rounded square matching Vector dock (#0D1117 + subtle #21262D rim)
            if -rim_w <= sdf_box <= 0.5:
                r, g, b = 33.0, 38.0, 45.0
            else:
                r, g, b = base_r, base_g, base_b

            # 1. Soft dark drop shadow (#020617)
            if in_shadow_y and shadow_bbox[0] <= x <= shadow_bbox[2]:
                sdf_sh = _poly_sdf(x, y, shadow_poly, shadow_bbox)
                if sdf_sh < shadow_blur:
                    sh_cov = max(0.0, min(1.0, (shadow_blur - sdf_sh) / (shadow_blur * 1.35))) * 0.72
                    inv_s = 1.0 - sh_cov
                    r = r * inv_s + 2.0 * sh_cov
                    g = g * inv_s + 6.0 * sh_cov
                    b = b * inv_s + 23.0 * sh_cov

            # 2. Vector curved borderless cursor body (#38BDF8)
            if in_body_y and body_bbox[0] <= x <= body_bbox[2]:
                sdf_b = _poly_sdf(x, y, body_poly, body_bbox)
                if sdf_b < 1.0:
                    cov = 0.5 - sdf_b
                    if cov > 0.0:
                        if cov > 1.0:
                            cov = 1.0
                        inv_c = 1.0 - cov
                        r = r * inv_c + 56.0 * cov
                        g = g * inv_c + 189.0 * cov
                        b = b * inv_c + 248.0 * cov

                        # 3. Inner curved highlight sheen (#BAE6FD)
                        if in_sheen_y and sheen_bbox[0] <= x <= sheen_bbox[2]:
                            sdf_sn = _poly_sdf(x, y, sheen_poly, sheen_bbox)
                            if sdf_sn < 1.0:
                                scov = 0.5 - sdf_sn
                                if scov > 0.0:
                                    if scov > 1.0:
                                        scov = 1.0
                                    # Soft blend so sheen matches the widget's crisp glossy highlight
                                    scov *= cov
                                    inv_sc = 1.0 - scov
                                    r = r * inv_sc + 186.0 * scov
                                    g = g * inv_sc + 230.0 * scov
                                    b = b * inv_sc + 253.0 * scov

            idx = px * 4
            row[idx] = int(r + 0.5)
            row[idx + 1] = int(g + 0.5)
            row[idx + 2] = int(b + 0.5)
            row[idx + 3] = int(alpha_box * 255.0 + 0.5)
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


def _system_exe(rel_path: str, fallback: str) -> str:
    import os

    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    cand = Path(sysroot) / rel_path
    return str(cand) if cand.is_file() else fallback


def get_desktop_dir() -> Path:
    """Return the user's real Windows Desktop folder (handles OneDrive redirection)."""
    try:
        shell32 = ctypes.windll.shell32
        shell32.SHGetFolderPathW.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p
        ]
        shell32.SHGetFolderPathW.restype = ctypes.c_long
        buf = ctypes.create_unicode_buffer(32768)
        # CSIDL_DESKTOPDIRECTORY = 0x0010
        res = shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf)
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
        app_dir = Path(app_dir).resolve()
        vbs_path = app_dir / "run_agent.vbs"
        if not vbs_path.is_file():
            return False, f"Launcher script not found: {vbs_path}"

        ico_path = app_dir / ICON_FILENAME
        if not ico_path.is_file():
            generate_vector_icon(ico_path)

        desktop = get_desktop_dir()
        lnk_path = desktop / "Vector.lnk"
        wscript_exe = _system_exe(r"System32\wscript.exe", "wscript.exe")
        powershell_exe = _system_exe(r"System32\WindowsPowerShell\v1.0\powershell.exe", "powershell.exe")
        ico_loc = str(ico_path) if "," in str(ico_path) else f"{ico_path},0"

        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$sc = $ws.CreateShortcut($env:VEC_LNK); "
            "$sc.TargetPath = $env:VEC_WSCRIPT; "
            "$sc.Arguments = '\"' + $env:VEC_VBS + '\"'; "
            "$sc.WorkingDirectory = $env:VEC_DIR; "
            "$sc.IconLocation = $env:VEC_ICO; "
            "$sc.Description = 'Vector — Local Desktop AI Agent'; "
            "$sc.Save()"
        )
        import os

        env = dict(os.environ)
        env["VEC_LNK"] = str(lnk_path)
        env["VEC_WSCRIPT"] = wscript_exe
        env["VEC_VBS"] = str(vbs_path)
        env["VEC_DIR"] = str(app_dir)
        env["VEC_ICO"] = ico_loc

        proc = subprocess.run(
            [powershell_exe, "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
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
                vbs_path = Path(app_dir).resolve() / "run_agent.vbs"
                if not vbs_path.is_file():
                    return False, f"Launcher script not found: {vbs_path}"
                wscript_exe = _system_exe(r"System32\wscript.exe", "wscript.exe")
                cmd = f'"{wscript_exe}" "{vbs_path}"'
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
