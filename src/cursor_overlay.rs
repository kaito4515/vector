//! Native Win32 per-pixel-alpha Ghost Cursor Overlay.
//! Renders Vector's glowing curved pointer arrow via UpdateLayeredWindow (click-through, zero flicker).

use crate::win32::{get_screen_size, to_wide};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use windows::core::PCWSTR;
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, GetDC, ReleaseDC, SelectObject,
    AC_SRC_ALPHA, AC_SRC_OVER, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, BLENDFUNCTION, DIB_RGB_COLORS,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, PeekMessageW,
    RegisterClassW, ShowWindow, TranslateMessage, UpdateLayeredWindow, MSG, PM_REMOVE, SW_HIDE,
    SW_SHOWNOACTIVATE, ULW_ALPHA, WNDCLASSW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_POPUP,
};

const SPRITE_SIZE: i32 = 48;

struct CursorState {
    x: f64,
    y: f64,
    target_x: f64,
    target_y: f64,
    rgb: (u8, u8, u8),
    thinking: bool,
    visible: bool,
    hide_on_idle: bool,
    last_activity: Instant,
}

pub struct GhostCursor {
    state: Arc<Mutex<CursorState>>,
    stop: Arc<AtomicBool>,
}

impl GhostCursor {
    pub fn start(rgb: (u8, u8, u8), hide_on_idle: bool) -> Self {
        let (sw, sh) = get_screen_size();
        let cx = sw as f64 * 0.5;
        let cy = sh as f64 * 0.5;
        let state = Arc::new(Mutex::new(CursorState {
            x: cx,
            y: cy,
            target_x: cx,
            target_y: cy,
            rgb,
            thinking: false,
            visible: !hide_on_idle,
            hide_on_idle,
            last_activity: Instant::now(),
        }));
        let stop = Arc::new(AtomicBool::new(false));
        let st_c = state.clone();
        let stop_c = stop.clone();

        thread::spawn(move || unsafe {
            run_overlay_loop(st_c, stop_c);
        });

        Self { state, stop }
    }

    pub fn set_color(&self, rgb: (u8, u8, u8)) {
        if let Ok(mut g) = self.state.lock() {
            g.rgb = rgb;
        }
    }

    pub fn set_hide_on_idle(&self, hide: bool) {
        if let Ok(mut g) = self.state.lock() {
            g.hide_on_idle = hide;
            if !hide {
                g.visible = true;
            }
        }
    }

    pub fn set_thinking(&self, thinking: bool) {
        if let Ok(mut g) = self.state.lock() {
            g.thinking = thinking;
            if thinking {
                g.visible = true;
                g.last_activity = Instant::now();
            }
        }
    }

    #[allow(dead_code)]
    pub fn glide_to(&self, x: i32, y: i32) {
        if let Ok(mut g) = self.state.lock() {
            g.target_x = x as f64;
            g.target_y = y as f64;
            g.visible = true;
            g.last_activity = Instant::now();
        }
    }

    pub fn stop(&self) {
        self.stop.store(true, Ordering::SeqCst);
    }
}

unsafe extern "system" fn cursor_wnd_proc(
    hwnd: HWND,
    msg: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    DefWindowProcW(hwnd, msg, wparam, lparam)
}

unsafe fn run_overlay_loop(state: Arc<Mutex<CursorState>>, stop: Arc<AtomicBool>) {
    let hinst = GetModuleHandleW(None).unwrap_or_default();
    let cls = to_wide("VectorGhostCursorClass");
    let wc = WNDCLASSW {
        lpfnWndProc: Some(cursor_wnd_proc),
        hInstance: hinst.into(),
        lpszClassName: PCWSTR(cls.as_ptr()),
        ..Default::default()
    };
    RegisterClassW(&wc);

    let Ok(hwnd) = CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TRANSPARENT,
        PCWSTR(cls.as_ptr()),
        PCWSTR(to_wide("Vector Ghost Cursor").as_ptr()),
        WS_POPUP,
        0,
        0,
        SPRITE_SIZE,
        SPRITE_SIZE,
        HWND::default(),
        None,
        hinst,
        None,
    ) else {
        return;
    };

    let mut was_shown = false;
    let mut phase = 0.0_f64;

    while !stop.load(Ordering::SeqCst) {
        let mut msg = MSG::default();
        while PeekMessageW(&mut msg, hwnd, 0, 0, PM_REMOVE).as_bool() {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }

        let (show, px, py, rgb, thinking) = {
            let mut g = state.lock().unwrap_or_else(|e| e.into_inner());
            if g.thinking {
                phase += 0.055;
                let (sw, sh) = get_screen_size();
                let anchor_x = sw as f64 - 220.0;
                let anchor_y = sh as f64 - 140.0;
                g.target_x = anchor_x + phase.cos() * 14.0;
                g.target_y = anchor_y + (phase * 0.85).sin() * 8.0;
                g.last_activity = Instant::now();
            } else if g.hide_on_idle && g.last_activity.elapsed() > Duration::from_millis(1400) {
                g.visible = false;
            }
            g.x += (g.target_x - g.x) * 0.22;
            g.y += (g.target_y - g.y) * 0.22;
            (g.visible, g.x.round() as i32, g.y.round() as i32, g.rgb, g.thinking)
        };

        if !show {
            if was_shown {
                let _ = ShowWindow(hwnd, SW_HIDE);
                was_shown = false;
            }
            thread::sleep(Duration::from_millis(60));
            continue;
        }

        if !was_shown {
            let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            was_shown = true;
        }
        render_cursor_sprite(hwnd, px - 6, py - 6, rgb, thinking, phase);
        thread::sleep(Duration::from_millis(16));
    }

    let _ = DestroyWindow(hwnd);
}

unsafe fn render_cursor_sprite(
    hwnd: HWND,
    x: i32,
    y: i32,
    rgb: (u8, u8, u8),
    thinking: bool,
    phase: f64,
) {
    let w = SPRITE_SIZE as usize;
    let h = SPRITE_SIZE as usize;
    let mut buf = vec![0u8; w * h * 4];
    let (r, g, b) = rgb;

    // Soft radial halo + crisp modern curved pointer arrow polygon
    let halo_r = if thinking {
        16.0 + 3.0 * phase.sin().abs()
    } else {
        14.0
    };
    let cx = 14.0_f64;
    let cy = 14.0_f64;

    // Arrow polygon vertices in sprite space
    let poly: [(f64, f64); 4] = [(6.0, 5.0), (6.0, 29.0), (13.0, 22.0), (24.0, 22.0)];

    for py in 0..h {
        for px in 0..w {
            let fx = px as f64 + 0.5;
            let fy = py as f64 + 0.5;
            let idx = (py * w + px) * 4;

            let inside = point_in_poly(fx, fy, &poly);
            if inside {
                // Crisp bright pointer fill tinted with accent
                let a = 240u8;
                buf[idx] = ((b as u16 * a as u16) / 255) as u8;
                buf[idx + 1] = ((g as u16 * a as u16) / 255) as u8;
                buf[idx + 2] = ((r as u16 * a as u16) / 255) as u8;
                buf[idx + 3] = a;
            } else {
                let d = ((fx - cx).powi(2) + (fy - cy).powi(2)).sqrt();
                if d < halo_r {
                    let t = 1.0 - d / halo_r;
                    let a = (t * t * 95.0) as u8;
                    if a > 0 {
                        buf[idx] = ((b as u16 * a as u16) / 255) as u8;
                        buf[idx + 1] = ((g as u16 * a as u16) / 255) as u8;
                        buf[idx + 2] = ((r as u16 * a as u16) / 255) as u8;
                        buf[idx + 3] = a;
                    }
                }
            }
        }
    }

    let screen_dc = GetDC(HWND::default());
    if screen_dc.is_invalid() {
        return;
    }
    let mem_dc = CreateCompatibleDC(screen_dc);
    if mem_dc.is_invalid() {
        ReleaseDC(HWND::default(), screen_dc);
        return;
    }
    let bmi = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: SPRITE_SIZE,
            biHeight: -SPRITE_SIZE,
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB.0,
            ..Default::default()
        },
        ..Default::default()
    };
    let mut bits_ptr = std::ptr::null_mut();
    if let Ok(hbmp) = CreateDIBSection(mem_dc, &bmi, DIB_RGB_COLORS, &mut bits_ptr, None, 0) {
        if !bits_ptr.is_null() {
            std::ptr::copy_nonoverlapping(buf.as_ptr(), bits_ptr as *mut u8, buf.len());
            let old = SelectObject(mem_dc, hbmp);
            let pt_dst = POINT { x, y };
            let pt_src = POINT { x: 0, y: 0 };
            let sz = SIZE {
                cx: SPRITE_SIZE,
                cy: SPRITE_SIZE,
            };
            let blend = BLENDFUNCTION {
                BlendOp: AC_SRC_OVER as u8,
                BlendFlags: 0,
                SourceConstantAlpha: 255,
                AlphaFormat: AC_SRC_ALPHA as u8,
            };
            let _ = UpdateLayeredWindow(
                hwnd,
                screen_dc,
                Some(&pt_dst),
                Some(&sz),
                mem_dc,
                Some(&pt_src),
                windows::Win32::Foundation::COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            );
            SelectObject(mem_dc, old);
        }
        let _ = DeleteObject(hbmp);
    }
    let _ = DeleteDC(mem_dc);
    ReleaseDC(HWND::default(), screen_dc);
}

fn point_in_poly(px: f64, py: f64, poly: &[(f64, f64)]) -> bool {
    let mut inside = false;
    let mut j = poly.len() - 1;
    for i in 0..poly.len() {
        let (xi, yi) = poly[i];
        let (xj, yj) = poly[j];
        let intersect = ((yi > py) != (yj > py))
            && (px < (xj - xi) * (py - yi) / (yj - yi + 1e-9) + xi);
        if intersect {
            inside = !inside;
        }
        j = i;
    }
    inside
}
