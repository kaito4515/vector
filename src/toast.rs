//! Native Windows WAV chime synthesizer + Win32 floating toast notifications.

use crate::win32::{apply_win11_rounded_corners, get_work_area, set_window_alpha, to_wide};
use std::f64::consts::PI;
use std::fs;
use std::path::Path;
use std::sync::Mutex;
use std::thread;
use std::time::Duration;

use windows::core::PCWSTR;
use windows::Win32::Foundation::{COLORREF, HWND, LPARAM, LRESULT, RECT, WPARAM};
use windows::Win32::Graphics::Gdi::{
    BeginPaint, CreateFontW, CreateSolidBrush, DeleteObject, DrawTextW, EndPaint, FillRect,
    SelectObject, SetBkMode, SetTextColor, DT_LEFT, DT_WORDBREAK, PAINTSTRUCT, TRANSPARENT,
};
use windows::Win32::Media::Audio::{PlaySoundW, SND_ASYNC, SND_MEMORY};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, PeekMessageW,
    RegisterClassW, ShowWindow, TranslateMessage, MSG, PM_REMOVE, SW_SHOWNOACTIVATE, WNDCLASSW,
    WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_POPUP,
};

static ACTIVE_WAV: Mutex<Vec<u8>> = Mutex::new(Vec::new());

fn synth_wav(notes: &[(f64, f64)], volume_pct: i32) -> Vec<u8> {
    let vol = (volume_pct.clamp(0, 100) as f64) / 100.0;
    if vol <= 0.0 {
        return Vec::new();
    }
    let sr = 22050u32;
    let mut pcm = Vec::<i16>::new();
    for &(freq, dur_s) in notes {
        let samples = (sr as f64 * dur_s) as usize;
        for i in 0..samples {
            let t = i as f64 / sr as f64;
            let env = (1.0 - (i as f64 / samples as f64)).powf(1.6);
            let wave = (2.0 * PI * freq * t).sin() + 0.25 * (4.0 * PI * freq * t).sin();
            let s = (wave * 0.42 * vol * env * 32767.0).clamp(-32767.0, 32767.0) as i16;
            pcm.push(s);
        }
    }
    encode_pcm16_wav(&pcm, sr)
}

fn encode_pcm16_wav(samples: &[i16], sr: u32) -> Vec<u8> {
    let data_bytes = (samples.len() * 2) as u32;
    let mut wav = Vec::with_capacity(44 + data_bytes as usize);
    wav.extend_from_slice(b"RIFF");
    wav.extend_from_slice(&(36 + data_bytes).to_le_bytes());
    wav.extend_from_slice(b"WAVEfmt ");
    wav.extend_from_slice(&16u32.to_le_bytes());
    wav.extend_from_slice(&1u16.to_le_bytes()); // PCM
    wav.extend_from_slice(&1u16.to_le_bytes()); // mono
    wav.extend_from_slice(&sr.to_le_bytes());
    wav.extend_from_slice(&(sr * 2).to_le_bytes());
    wav.extend_from_slice(&2u16.to_le_bytes());
    wav.extend_from_slice(&16u16.to_le_bytes());
    wav.extend_from_slice(b"data");
    wav.extend_from_slice(&data_bytes.to_le_bytes());
    for &s in samples {
        wav.extend_from_slice(&s.to_le_bytes());
    }
    wav
}

pub fn play_notification_sound(volume_pct: i32, preset: &str, custom_path: &str) {
    if volume_pct <= 0 {
        return;
    }
    let wav = if preset.eq_ignore_ascii_case("custom") && !custom_path.trim().is_empty() {
        let p = Path::new(custom_path.trim());
        fs::read(p)
            .ok()
            .filter(|b| b.len() > 44 && b.len() <= 5 * 1024 * 1024 && &b[0..4] == b"RIFF")
            .unwrap_or_else(|| synth_wav(&[(587.33, 0.11), (880.0, 0.22)], volume_pct))
    } else {
        match preset.trim().to_ascii_lowercase().as_str() {
            "bell" => synth_wav(&[(1046.5, 0.32)], volume_pct),
            "marimba" => synth_wav(&[(523.25, 0.09), (659.25, 0.09), (783.99, 0.16)], volume_pct),
            "pop" => synth_wav(&[(440.0, 0.05), (660.0, 0.07)], volume_pct),
            _ => synth_wav(&[(587.33, 0.11), (880.0, 0.22)], volume_pct), // chime
        }
    };
    if wav.is_empty() {
        return;
    }
    let mut g = ACTIVE_WAV.lock().unwrap_or_else(|e| e.into_inner());
    *g = wav;
    let ptr = g.as_ptr() as *const u16;
    unsafe {
        let _ = PlaySoundW(PCWSTR(ptr), None, SND_MEMORY | SND_ASYNC);
    }
}

struct ToastPaintData {
    title: Vec<u16>,
    body: Vec<u16>,
    accent_bgr: u32,
    dark: bool,
}

unsafe extern "system" fn toast_wnd_proc(
    hwnd: HWND,
    msg: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    const WM_PAINT: u32 = 0x000F;
    if msg == WM_PAINT {
        let ptr = windows::Win32::UI::WindowsAndMessaging::GetWindowLongPtrW(
            hwnd,
            windows::Win32::UI::WindowsAndMessaging::GWLP_USERDATA,
        ) as *const ToastPaintData;
        let mut ps = PAINTSTRUCT::default();
        let hdc = BeginPaint(hwnd, &mut ps);
        if !ptr.is_null() {
            let data = &*ptr;
            let bg = if data.dark { 0x0017110D } else { 0x00FCF8F5 };
            let fg_main = if data.dark { 0x00FCF6F0 } else { 0x001E170F };
            let fg_sub = if data.dark { 0x00B0A090 } else { 0x006E5B47 };
            let br_bg = CreateSolidBrush(COLORREF(bg));
            FillRect(hdc, &ps.rcPaint, br_bg);
            let _ = DeleteObject(br_bg);

            // Accent strip on left edge
            let strip_rc = RECT { left: 0, top: 0, right: 4, bottom: ps.rcPaint.bottom };
            let br_ac = CreateSolidBrush(COLORREF(data.accent_bgr));
            FillRect(hdc, &strip_rc, br_ac);
            let _ = DeleteObject(br_ac);

            SetBkMode(hdc, TRANSPARENT);
            let font_bold = CreateFontW(
                -14, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 5, 0,
                PCWSTR(to_wide("Segoe UI").as_ptr()),
            );
            let font_reg = CreateFontW(
                -13, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 5, 0,
                PCWSTR(to_wide("Segoe UI").as_ptr()),
            );

            let old = SelectObject(hdc, font_bold);
            SetTextColor(hdc, COLORREF(fg_main));
            let mut title_rc = RECT { left: 16, top: 12, right: 320, bottom: 34 };
            let mut t_copy = data.title.clone();
            DrawTextW(hdc, &mut t_copy, &mut title_rc, DT_LEFT | DT_WORDBREAK);

            SelectObject(hdc, font_reg);
            SetTextColor(hdc, COLORREF(fg_sub));
            let mut body_rc = RECT { left: 16, top: 34, right: 320, bottom: 78 };
            let mut b_copy = data.body.clone();
            DrawTextW(hdc, &mut b_copy, &mut body_rc, DT_LEFT | DT_WORDBREAK);

            SelectObject(hdc, old);
            let _ = DeleteObject(font_bold);
            let _ = DeleteObject(font_reg);
        }
        let _ = EndPaint(hwnd, &ps);
        return LRESULT(0);
    }
    DefWindowProcW(hwnd, msg, wparam, lparam)
}

/// Show a non-blocking native Win32 floating toast above the bottom-right work area + play sound.
pub fn show_toast(
    title: &str,
    message: &str,
    accent_rgb: (u8, u8, u8),
    dark: bool,
    volume_pct: i32,
    sound_preset: &str,
    custom_sound_path: &str,
) {
    play_notification_sound(volume_pct, sound_preset, custom_sound_path);

    let title_s = title.to_string();
    let msg_s = message.to_string();
    thread::spawn(move || unsafe {
        let hinst = GetModuleHandleW(None).unwrap_or_default();
        let class_name = to_wide("VectorToastClass");
        let wc = WNDCLASSW {
            lpfnWndProc: Some(toast_wnd_proc),
            hInstance: hinst.into(),
            lpszClassName: PCWSTR(class_name.as_ptr()),
            ..Default::default()
        };
        RegisterClassW(&wc);

        let (_, _, wr, wb) = get_work_area();
        let w = 336;
        let h = 84;
        let x = wr - w - 16;
        let y = wb - h - 16;

        let Ok(hwnd) = CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED,
            PCWSTR(class_name.as_ptr()),
            PCWSTR(to_wide("Vector Notification").as_ptr()),
            WS_POPUP,
            x,
            y,
            w,
            h,
            HWND::default(),
            None,
            hinst,
            None,
        ) else {
            return;
        };

        let (r, g, b) = accent_rgb;
        let data = Box::new(ToastPaintData {
            title: to_wide(&title_s),
            body: to_wide(&msg_s),
            accent_bgr: ((b as u32) << 16) | ((g as u32) << 8) | (r as u32),
            dark,
        });
        let raw_ptr = Box::into_raw(data);
        windows::Win32::UI::WindowsAndMessaging::SetWindowLongPtrW(
            hwnd,
            windows::Win32::UI::WindowsAndMessaging::GWLP_USERDATA,
            raw_ptr as isize,
        );

        apply_win11_rounded_corners(hwnd.0 as isize, Some(accent_rgb));
        set_window_alpha(hwnd.0 as isize, 0.0);
        let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);

        let pump = || {
            let mut msg = MSG::default();
            while PeekMessageW(&mut msg, hwnd, 0, 0, PM_REMOVE).as_bool() {
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        };

        // Smooth fade-in
        for step in 1..=12 {
            set_window_alpha(hwnd.0 as isize, step as f32 / 12.0 * 0.96);
            pump();
            thread::sleep(Duration::from_millis(14));
        }
        // Hold 3.6s
        for _ in 0..90 {
            pump();
            thread::sleep(Duration::from_millis(40));
        }
        // Smooth fade-out
        for step in (0..=10).rev() {
            set_window_alpha(hwnd.0 as isize, step as f32 / 10.0 * 0.96);
            pump();
            thread::sleep(Duration::from_millis(16));
        }

        let _ = DestroyWindow(hwnd);
        let _ = Box::from_raw(raw_ptr);
    });
}
