use std::ffi::OsStr;
use std::fs::File;
use std::io::BufWriter;
use std::os::windows::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::{
    BOOL, FILETIME, HWND, LPARAM, POINT, RECT, WPARAM,
};
use windows::Win32::Graphics::Dwm::{
    DwmSetWindowAttribute, DWMWA_BORDER_COLOR, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
};
use windows::Win32::Graphics::Gdi::{
    BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC, GetDIBits,
    ReleaseDC, SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, SRCCOPY,
};
use windows::Win32::Storage::FileSystem::GetDiskFreeSpaceExW;
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, IPersistFile,
    CLSCTX_INPROC_SERVER, COINIT_APARTMENTTHREADED,
};
use windows::Win32::System::DataExchange::{
    CloseClipboard, EmptyClipboard, GetClipboardData, IsClipboardFormatAvailable, OpenClipboard,
    RegisterClipboardFormatW, SetClipboardData,
};
use windows::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
};
use windows::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalUnlock, GMEM_MOVEABLE};
use windows::Win32::System::Power::GetSystemPowerStatus;
use windows::Win32::System::Power::SYSTEM_POWER_STATUS;
use windows::Win32::System::Registry::{
    RegCloseKey, RegCreateKeyExW, RegDeleteValueW, RegOpenKeyExW, RegQueryValueExW, RegSetValueExW,
    HKEY, HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_OPTION_NON_VOLATILE, REG_SZ,
};
use windows::Win32::System::SystemInformation::{
    GetTickCount64, GlobalMemoryStatusEx, MEMORYSTATUSEX,
};
use windows::Win32::System::Threading::{
    GetSystemTimes, OpenProcess, TerminateProcess, PROCESS_TERMINATE,
};
use windows::Win32::UI::HiDpi::{
    SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    RegisterHotKey, SendInput, UnregisterHotKey, HOT_KEY_MODIFIERS, INPUT, INPUT_0,
    INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, MOD_ALT,
    MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, MOD_WIN, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP,
    MOUSEEVENTF_WHEEL, MOUSEINPUT, VIRTUAL_KEY, VK_BACK, VK_CONTROL, VK_DELETE, VK_DOWN, VK_END,
    VK_ESCAPE, VK_F1, VK_F10, VK_F11, VK_F12, VK_F2, VK_F3, VK_F4, VK_F5, VK_F6, VK_F7, VK_F8,
    VK_F9, VK_HOME, VK_LEFT, VK_LWIN, VK_MEDIA_NEXT_TRACK, VK_MEDIA_PLAY_PAUSE,
    VK_MEDIA_PREV_TRACK, VK_MENU, VK_NEXT, VK_PRIOR, VK_RETURN, VK_RIGHT, VK_SHIFT, VK_SNAPSHOT,
    VK_SPACE, VK_TAB, VK_UP, VK_VOLUME_DOWN, VK_VOLUME_MUTE, VK_VOLUME_UP,
};
use windows::Win32::UI::Shell::{
    FileOpenDialog, IFileOpenDialog, IShellLinkW, ShellExecuteW, ShellLink, SIGDN_FILESYSPATH,
};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumWindows, FindWindowW, GetCursorPos, GetForegroundWindow, GetMessageW, GetSystemMetrics,
    GetWindowLongW, GetWindowRect, GetWindowTextLengthW, GetWindowTextW, IsWindowVisible,
    PostThreadMessageW, SetCursorPos, SetForegroundWindow, SetLayeredWindowAttributes,
    SetWindowLongW, SetWindowPos, ShowWindow, SystemParametersInfoW, GWL_EXSTYLE, GWL_STYLE,
    HWND_TOPMOST, LWA_ALPHA, MSG, SM_CXSCREEN, SM_CYSCREEN, SPI_GETWORKAREA, SWP_FRAMECHANGED,
    SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE, SW_SHOW,
    SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS, WM_HOTKEY, WM_QUIT, WS_CLIPCHILDREN, WS_CLIPSIBLINGS,
    WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT, WS_POPUP,
};

const CF_UNICODETEXT: u32 = 13;
const RUN_KEY_PATH: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const STARTUP_VALUE_NAME: &str = "VectorAI";

pub fn to_wide(s: &str) -> Vec<u16> {
    OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
}

pub fn enable_dpi_awareness() {
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    }
}

pub fn get_screen_size() -> (i32, i32) {
    unsafe {
        let w = GetSystemMetrics(SM_CXSCREEN).max(800);
        let h = GetSystemMetrics(SM_CYSCREEN).max(600);
        (w, h)
    }
}

pub fn get_work_area() -> (i32, i32, i32, i32) {
    unsafe {
        let mut rc = RECT::default();
        if SystemParametersInfoW(
            SPI_GETWORKAREA,
            0,
            Some((&mut rc as *mut RECT).cast()),
            SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0),
        )
        .is_ok()
            && rc.right > rc.left
            && rc.bottom > rc.top
        {
            return (rc.left, rc.top, rc.right, rc.bottom);
        }
        let (sw, sh) = get_screen_size();
        (0, 0, sw, sh - 48)
    }
}

#[allow(dead_code)]
pub fn get_taskbar_rect() -> (i32, i32, i32, i32) {
    unsafe {
        let class = to_wide("Shell_TrayWnd");
        if let Ok(hwnd) = FindWindowW(PCWSTR(class.as_ptr()), PCWSTR::null()) {
            let mut rc = RECT::default();
            if GetWindowRect(hwnd, &mut rc).is_ok() && rc.right > rc.left && rc.bottom > rc.top {
                return (rc.left, rc.top, rc.right, rc.bottom);
            }
        }
        let (sw, sh) = get_screen_size();
        (0, sh - 48, sw, sh)
    }
}

pub fn get_cursor_pos() -> (i32, i32) {
    unsafe {
        let mut pt = POINT::default();
        if GetCursorPos(&mut pt).is_ok() {
            (pt.x, pt.y)
        } else {
            (0, 0)
        }
    }
}

#[allow(dead_code)]
pub fn set_cursor_pos(x: i32, y: i32) {
    unsafe {
        let _ = SetCursorPos(x, y);
    }
}

pub fn make_window_toolwindow(hwnd_raw: isize) {
    unsafe {
        let hwnd = HWND(hwnd_raw as *mut _);
        // Strip any overlapped frame/caption so exact compact sizes (e.g. 26px dock) are respected by Win32
        let style = GetWindowLongW(hwnd, GWL_STYLE);
        let vis = style & (0x10000000_i32); // preserve WS_VISIBLE if already set
        let popup_style = (WS_POPUP | WS_CLIPCHILDREN | WS_CLIPSIBLINGS).0 as i32 | vis;
        SetWindowLongW(hwnd, GWL_STYLE, popup_style);

        let ex = GetWindowLongW(hwnd, GWL_EXSTYLE);
        let new_ex = (ex | WS_EX_TOOLWINDOW.0 as i32) & !(0x00040000_i32); // clear WS_EX_APPWINDOW
        SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex);
        let _ = SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        );
    }
}

#[allow(dead_code)]
pub fn make_window_click_through(hwnd_raw: isize) {
    unsafe {
        let hwnd = HWND(hwnd_raw as *mut _);
        let style = GetWindowLongW(hwnd, GWL_EXSTYLE);
        let add = (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE).0 as i32;
        SetWindowLongW(hwnd, GWL_EXSTYLE, style | add);
    }
}

pub fn set_window_alpha(hwnd_raw: isize, alpha: f32) {
    unsafe {
        let hwnd = HWND(hwnd_raw as *mut _);
        let style = GetWindowLongW(hwnd, GWL_EXSTYLE);
        if (style & WS_EX_LAYERED.0 as i32) == 0 {
            SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED.0 as i32);
        }
        let b = (alpha.clamp(0.0, 1.0) * 255.0).round() as u8;
        let _ = SetLayeredWindowAttributes(hwnd, windows::Win32::Foundation::COLORREF(0), b, LWA_ALPHA);
    }
}

pub fn keep_window_topmost(hwnd_raw: isize) {
    unsafe {
        let hwnd = HWND(hwnd_raw as *mut _);
        let _ = SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        );
    }
}

#[allow(dead_code)]
pub fn set_window_bounds_topmost(hwnd_raw: isize, x: i32, y: i32, w: i32, h: i32) {
    unsafe {
        let hwnd = HWND(hwnd_raw as *mut _);
        let _ = SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE);
    }
}

pub fn apply_win11_rounded_corners(hwnd_raw: isize, border_rgb: Option<(u8, u8, u8)>) {
    unsafe {
        let hwnd = HWND(hwnd_raw as *mut _);
        let pref: i32 = DWMWCP_ROUND.0;
        let _ = DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE,
            (&pref as *const i32).cast(),
            std::mem::size_of::<i32>() as u32,
        );
        if let Some((r, g, b)) = border_rgb {
            let colorref: u32 = ((b as u32) << 16) | ((g as u32) << 8) | (r as u32);
            let _ = DwmSetWindowAttribute(
                hwnd,
                DWMWA_BORDER_COLOR,
                (&colorref as *const u32).cast(),
                std::mem::size_of::<u32>() as u32,
            );
        }
    }
}

// ---------------------------------------------------------------------------
// Mouse & Keyboard Automation (SendInput)
// ---------------------------------------------------------------------------

pub fn click_mouse(button: &str, clicks: u32) {
    let (down, up) = match button.to_ascii_lowercase().as_str() {
        "right" => (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle" => (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        _ => (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    };
    let count = clicks.clamp(1, 5);
    for i in 0..count {
        let inputs = [
            INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dwFlags: down,
                        ..Default::default()
                    },
                },
            },
            INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dwFlags: up,
                        ..Default::default()
                    },
                },
            },
        ];
        unsafe {
            SendInput(&inputs, std::mem::size_of::<INPUT>() as i32);
        }
        if i + 1 < count {
            thread::sleep(Duration::from_millis(55));
        }
    }
}

pub fn scroll_mouse(amount: i32) {
    let clamped = amount.clamp(-25, 25);
    let delta = (clamped * 120) as u32;
    let input = [INPUT {
        r#type: INPUT_MOUSE,
        Anonymous: INPUT_0 {
            mi: MOUSEINPUT {
                mouseData: delta,
                dwFlags: MOUSEEVENTF_WHEEL,
                ..Default::default()
            },
        },
    }];
    unsafe {
        SendInput(&input, std::mem::size_of::<INPUT>() as i32);
    }
}

pub fn type_text_unicode(text: &str) {
    let mut inputs = Vec::with_capacity(text.len() * 2);
    for unit in text.encode_utf16() {
        if unit == b'\r' as u16 {
            continue;
        }
        if unit == b'\n' as u16 {
            inputs.push(vk_input(VK_RETURN, false));
            inputs.push(vk_input(VK_RETURN, true));
            continue;
        }
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wScan: unit,
                    dwFlags: KEYEVENTF_UNICODE,
                    ..Default::default()
                },
            },
        });
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wScan: unit,
                    dwFlags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                    ..Default::default()
                },
            },
        });
    }
    if !inputs.is_empty() {
        unsafe {
            SendInput(&inputs, std::mem::size_of::<INPUT>() as i32);
        }
    }
}

fn vk_input(vk: VIRTUAL_KEY, key_up: bool) -> INPUT {
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT {
                wVk: vk,
                dwFlags: if key_up {
                    KEYEVENTF_KEYUP
                } else {
                    Default::default()
                },
                ..Default::default()
            },
        },
    }
}

pub fn name_to_vk(name: &str) -> Option<VIRTUAL_KEY> {
    let n = name.trim().to_ascii_lowercase();
    if n.len() == 1 {
        let b = n.as_bytes()[0];
        if b.is_ascii_alphanumeric() {
            return Some(VIRTUAL_KEY(b.to_ascii_uppercase() as u16));
        }
    }
    match n.as_str() {
        "ctrl" | "control" => Some(VK_CONTROL),
        "alt" | "menu" => Some(VK_MENU),
        "shift" => Some(VK_SHIFT),
        "win" | "super" | "meta" | "windows" => Some(VK_LWIN),
        "enter" | "return" => Some(VK_RETURN),
        "esc" | "escape" => Some(VK_ESCAPE),
        "tab" => Some(VK_TAB),
        "space" => Some(VK_SPACE),
        "backspace" | "bksp" => Some(VK_BACK),
        "delete" | "del" => Some(VK_DELETE),
        "up" => Some(VK_UP),
        "down" => Some(VK_DOWN),
        "left" => Some(VK_LEFT),
        "right" => Some(VK_RIGHT),
        "home" => Some(VK_HOME),
        "end" => Some(VK_END),
        "pageup" | "pgup" => Some(VK_PRIOR),
        "pagedown" | "pgdn" => Some(VK_NEXT),
        "printscreen" | "prtsc" => Some(VK_SNAPSHOT),
        "f1" => Some(VK_F1),
        "f2" => Some(VK_F2),
        "f3" => Some(VK_F3),
        "f4" => Some(VK_F4),
        "f5" => Some(VK_F5),
        "f6" => Some(VK_F6),
        "f7" => Some(VK_F7),
        "f8" => Some(VK_F8),
        "f9" => Some(VK_F9),
        "f10" => Some(VK_F10),
        "f11" => Some(VK_F11),
        "f12" => Some(VK_F12),
        _ => None,
    }
}

pub fn press_hotkey(keys: &[String]) -> bool {
    let vks: Vec<VIRTUAL_KEY> = keys.iter().filter_map(|k| name_to_vk(k)).collect();
    if vks.is_empty() {
        return false;
    }
    let mut inputs = Vec::with_capacity(vks.len() * 2);
    for &vk in &vks {
        inputs.push(vk_input(vk, false));
    }
    for &vk in vks.iter().rev() {
        inputs.push(vk_input(vk, true));
    }
    unsafe {
        SendInput(&inputs, std::mem::size_of::<INPUT>() as i32);
    }
    true
}

pub fn press_media_key(action: &str, steps: u32) -> bool {
    let vk = match action.to_ascii_lowercase().as_str() {
        "mute" | "toggle_mute" => VK_VOLUME_MUTE,
        "up" | "volume_up" => VK_VOLUME_UP,
        "down" | "volume_down" => VK_VOLUME_DOWN,
        "play_pause" | "pause" | "play" => VK_MEDIA_PLAY_PAUSE,
        "next" => VK_MEDIA_NEXT_TRACK,
        "prev" | "previous" => VK_MEDIA_PREV_TRACK,
        _ => return false,
    };
    let count = steps.clamp(1, 25);
    for _ in 0..count {
        let inputs = [vk_input(vk, false), vk_input(vk, true)];
        unsafe {
            SendInput(&inputs, std::mem::size_of::<INPUT>() as i32);
        }
        if count > 1 {
            thread::sleep(Duration::from_millis(20));
        }
    }
    true
}

// ---------------------------------------------------------------------------
// Clipboard (with Windows Password-Manager Sensitivity Check)
// ---------------------------------------------------------------------------

pub fn is_clipboard_sensitive() -> bool {
    unsafe {
        let f1 = RegisterClipboardFormatW(PCWSTR(
            to_wide("ExcludeClipboardContentFromMonitorProcessing").as_ptr(),
        ));
        if f1 != 0 && IsClipboardFormatAvailable(f1).is_ok() {
            return true;
        }
        let f2 = RegisterClipboardFormatW(PCWSTR(to_wide("CanIncludeInClipboardHistory").as_ptr()));
        if f2 != 0 && IsClipboardFormatAvailable(f2).is_ok() {
            // Check if DWORD value == 0
            if OpenClipboard(HWND::default()).is_ok() {
                let mut sensitive = false;
                if let Ok(handle) = GetClipboardData(f2) {
                    let ptr = GlobalLock(windows::Win32::Foundation::HGLOBAL(handle.0));
                    if !ptr.is_null() {
                        let val = *(ptr as *const u32);
                        if val == 0 {
                            sensitive = true;
                        }
                        let _ = GlobalUnlock(windows::Win32::Foundation::HGLOBAL(handle.0));
                    }
                }
                let _ = CloseClipboard();
                if sensitive {
                    return true;
                }
            }
        }
        false
    }
}

pub fn get_clipboard_text() -> Option<String> {
    unsafe {
        if IsClipboardFormatAvailable(CF_UNICODETEXT).is_err() {
            return None;
        }
        if OpenClipboard(HWND::default()).is_err() {
            return None;
        }
        let result = (|| {
            let handle = GetClipboardData(CF_UNICODETEXT).ok()?;
            let hglobal = windows::Win32::Foundation::HGLOBAL(handle.0);
            let ptr = GlobalLock(hglobal) as *const u16;
            if ptr.is_null() {
                return None;
            }
            let mut len = 0usize;
            while len < 1_000_000 && *ptr.add(len) != 0 {
                len += 1;
            }
            let slice = std::slice::from_raw_parts(ptr, len);
            let s = String::from_utf16_lossy(slice);
            let _ = GlobalUnlock(hglobal);
            Some(s)
        })();
        let _ = CloseClipboard();
        result
    }
}

pub fn set_clipboard_text(text: &str) -> bool {
    let wide = to_wide(text);
    let byte_len = wide.len() * std::mem::size_of::<u16>();
    unsafe {
        if OpenClipboard(HWND::default()).is_err() {
            return false;
        }
        let ok = (|| {
            if EmptyClipboard().is_err() {
                return false;
            }
            let Ok(hmem) = GlobalAlloc(GMEM_MOVEABLE, byte_len) else {
                return false;
            };
            let ptr = GlobalLock(hmem) as *mut u16;
            if ptr.is_null() {
                return false;
            }
            std::ptr::copy_nonoverlapping(wide.as_ptr(), ptr, wide.len());
            let _ = GlobalUnlock(hmem);
            SetClipboardData(
                CF_UNICODETEXT,
                windows::Win32::Foundation::HANDLE(hmem.0),
            )
            .is_ok()
        })();
        let _ = CloseClipboard();
        ok
    }
}

// ---------------------------------------------------------------------------
// Window & Process Management
// ---------------------------------------------------------------------------

pub fn list_visible_windows() -> Vec<(isize, String)> {
    unsafe extern "system" fn enum_cb(hwnd: HWND, lparam: LPARAM) -> BOOL {
        if IsWindowVisible(hwnd).as_bool() {
            let len = GetWindowTextLengthW(hwnd);
            if len > 0 && len < 512 {
                let mut buf = vec![0u16; (len + 1) as usize];
                let n = GetWindowTextW(hwnd, &mut buf);
                if n > 0 {
                    let title = String::from_utf16_lossy(&buf[..n as usize]);
                    let trimmed = title.trim();
                    if !trimmed.is_empty() && trimmed != "Program Manager" {
                        let list = &mut *(lparam.0 as *mut Vec<(isize, String)>);
                        list.push((hwnd.0 as isize, trimmed.to_string()));
                    }
                }
            }
        }
        BOOL(1)
    }

    let mut out: Vec<(isize, String)> = Vec::new();
    unsafe {
        let _ = EnumWindows(Some(enum_cb), LPARAM((&mut out as *mut Vec<_>) as isize));
    }
    out
}

pub fn focus_window_by_name(query: &str) -> Option<String> {
    let q = query.trim().to_ascii_lowercase();
    if q.is_empty() {
        return None;
    }
    let wins = list_visible_windows();
    let matched = wins
        .into_iter()
        .find(|(_, title)| title.to_ascii_lowercase().contains(&q))?;
    unsafe {
        let hwnd = HWND(matched.0 as *mut _);
        let _ = ShowWindow(hwnd, SW_RESTORE);
        let _ = SetForegroundWindow(hwnd);
    }
    Some(matched.1)
}

pub fn snap_active_window(mode: &str) -> bool {
    unsafe {
        let hwnd = GetForegroundWindow();
        if hwnd.0.is_null() {
            return false;
        }
        let (wl, wt, wr, wb) = get_work_area();
        let w = wr - wl;
        let h = wb - wt;
        match mode.to_ascii_lowercase().as_str() {
            "left" => {
                let _ = ShowWindow(hwnd, SW_RESTORE);
                SetWindowPos(hwnd, HWND::default(), wl, wt, w / 2, h, Default::default()).is_ok()
            }
            "right" => {
                let _ = ShowWindow(hwnd, SW_RESTORE);
                SetWindowPos(hwnd, HWND::default(), wl + w / 2, wt, w / 2, h, Default::default())
                    .is_ok()
            }
            "maximize" | "max" => {
                let _ = ShowWindow(hwnd, SW_MAXIMIZE);
                true
            }
            "minimize" | "min" => {
                let _ = ShowWindow(hwnd, SW_MINIMIZE);
                true
            }
            _ => false,
        }
    }
}

pub fn close_application(app_name: &str) -> Result<usize, String> {
    let raw = app_name.trim().to_ascii_lowercase();
    let stem = raw.strip_suffix(".exe").unwrap_or(&raw).trim();
    if stem.len() < 2 || matches!(stem, "exe" | "system" | "svchost" | "explorer" | "csrss" | "lsass" | "winlogon" | "vector") {
        return Err(format!("Refused to terminate protected or ambiguous process name '{app_name}'."));
    }

    let mut killed = 0usize;
    unsafe {
        let Ok(snap) = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) else {
            return Err("Could not enumerate running processes.".into());
        };
        let mut entry = PROCESSENTRY32W {
            dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32,
            ..Default::default()
        };
        if Process32FirstW(snap, &mut entry).is_ok() {
            loop {
                let nul = entry
                    .szExeFile
                    .iter()
                    .position(|&c| c == 0)
                    .unwrap_or(entry.szExeFile.len());
                let exe_name = String::from_utf16_lossy(&entry.szExeFile[..nul]).to_ascii_lowercase();
                let exe_stem = exe_name.strip_suffix(".exe").unwrap_or(&exe_name);
                if exe_stem == stem || exe_name == raw {
                    if let Ok(proc_h) = OpenProcess(PROCESS_TERMINATE, false, entry.th32ProcessID) {
                        if TerminateProcess(proc_h, 0).is_ok() {
                            killed += 1;
                        }
                        let _ = windows::Win32::Foundation::CloseHandle(proc_h);
                    }
                }
                if Process32NextW(snap, &mut entry).is_err() {
                    break;
                }
            }
        }
        let _ = windows::Win32::Foundation::CloseHandle(snap);
    }
    Ok(killed)
}

pub fn launch_application(target: &str) -> Result<(), String> {
    let t = target.trim();
    if t.is_empty() || t.starts_with(r"\\") || t.contains("..") {
        return Err("Blocked unsafe application path.".into());
    }
    let lower = t.to_ascii_lowercase();
    // Allowlist safe URI schemes only
    if lower.contains("://") || lower.ends_with(':') {
        let allowed_uri = lower.starts_with("http://")
            || lower.starts_with("https://")
            || lower.starts_with("ms-settings:")
            || lower.starts_with("calculator:");
        if !allowed_uri {
            return Err(format!("Blocked unsupported URI scheme in '{t}'."));
        }
    }
    let blocked_exts = [".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".hta", ".scr", ".msi", ".reg"];
    if blocked_exts.iter().any(|ext| lower.ends_with(ext)) {
        return Err(format!("Blocked script/installer launch for '{t}'."));
    }

    let op = to_wide("open");
    let file = to_wide(t);
    let res = unsafe {
        ShellExecuteW(
            HWND::default(),
            PCWSTR(op.as_ptr()),
            PCWSTR(file.as_ptr()),
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOW,
        )
    };
    if (res.0 as isize) > 32 {
        Ok(())
    } else {
        Err(format!("Could not launch '{t}'."))
    }
}

pub fn lock_workstation() {
    let _ = Command::new("rundll32.exe")
        .args(["user32.dll,LockWorkStation"])
        .spawn();
}

// ---------------------------------------------------------------------------
// System Stats & Screenshots
// ---------------------------------------------------------------------------

fn filetime_to_u64(ft: FILETIME) -> u64 {
    ((ft.dwHighDateTime as u64) << 32) | (ft.dwLowDateTime as u64)
}

pub fn get_system_stats() -> String {
    // 1. CPU sampling over 150ms
    let cpu_pct = unsafe {
        let (mut i1, mut k1, mut u1) = (FILETIME::default(), FILETIME::default(), FILETIME::default());
        let (mut i2, mut k2, mut u2) = (FILETIME::default(), FILETIME::default(), FILETIME::default());
        if GetSystemTimes(Some(&mut i1), Some(&mut k1), Some(&mut u1)).is_ok() {
            thread::sleep(Duration::from_millis(150));
            if GetSystemTimes(Some(&mut i2), Some(&mut k2), Some(&mut u2)).is_ok() {
                let idle = filetime_to_u64(i2).saturating_sub(filetime_to_u64(i1));
                let total = filetime_to_u64(k2).saturating_sub(filetime_to_u64(k1))
                    + filetime_to_u64(u2).saturating_sub(filetime_to_u64(u1));
                if total > 0 {
                    ((total.saturating_sub(idle)) as f64 / total as f64 * 100.0).clamp(0.0, 100.0)
                } else {
                    0.0
                }
            } else {
                0.0
            }
        } else {
            0.0
        }
    };

    // 2. RAM
    let ram_str = unsafe {
        let mut mem = MEMORYSTATUSEX {
            dwLength: std::mem::size_of::<MEMORYSTATUSEX>() as u32,
            ..Default::default()
        };
        if GlobalMemoryStatusEx(&mut mem).is_ok() {
            let total_gb = mem.ullTotalPhys as f64 / (1024.0 * 1024.0 * 1024.0);
            let used_gb =
                (mem.ullTotalPhys - mem.ullAvailPhys) as f64 / (1024.0 * 1024.0 * 1024.0);
            format!("{used_gb:.1} / {total_gb:.1} GB ({}%)", mem.dwMemoryLoad)
        } else {
            "N/A".into()
        }
    };

    // 3. Disk C:
    let disk_str = unsafe {
        let root = to_wide("C:\\");
        let (mut free, mut total, mut total_free) = (0u64, 0u64, 0u64);
        if GetDiskFreeSpaceExW(
            PCWSTR(root.as_ptr()),
            Some(&mut free),
            Some(&mut total),
            Some(&mut total_free),
        )
        .is_ok()
            && total > 0
        {
            let free_gb = free as f64 / (1024.0 * 1024.0 * 1024.0);
            let total_gb = total as f64 / (1024.0 * 1024.0 * 1024.0);
            format!("{free_gb:.1} GB free / {total_gb:.1} GB")
        } else {
            "N/A".into()
        }
    };

    // 4. Battery
    let bat_str = unsafe {
        let mut ps = SYSTEM_POWER_STATUS::default();
        if GetSystemPowerStatus(&mut ps).is_ok() && ps.BatteryLifePercent <= 100 {
            let ac = if ps.ACLineStatus == 1 { "Plugged in" } else { "Battery" };
            format!("{}% ({ac})", ps.BatteryLifePercent)
        } else {
            "Desktop / AC".into()
        }
    };

    // 5. Uptime
    let up_secs = unsafe { GetTickCount64() / 1000 };
    let up_h = up_secs / 3600;
    let up_m = (up_secs % 3600) / 60;

    format!(
        "System Status:\n• CPU: {cpu_pct:.1}%\n• RAM: {ram_str}\n• Disk (C:): {disk_str}\n• Power: {bat_str}\n• Uptime: {up_h}h {up_m}m"
    )
}

/// Capture full primary screen as top-down BGRA32 pixels (width, height, bgra).
pub fn capture_screen_bgra() -> Result<(u32, u32, Vec<u8>), String> {
    let (w, h) = get_screen_size();
    let (wu, hu) = (w as u32, h as u32);
    unsafe {
        let screen_dc = GetDC(HWND::default());
        if screen_dc.is_invalid() {
            return Err("GetDC failed".into());
        }
        let mem_dc = CreateCompatibleDC(screen_dc);
        if mem_dc.is_invalid() {
            ReleaseDC(HWND::default(), screen_dc);
            return Err("CreateCompatibleDC failed".into());
        }
        let hbmp = CreateCompatibleBitmap(screen_dc, w, h);
        if hbmp.is_invalid() {
            let _ = DeleteDC(mem_dc);
            ReleaseDC(HWND::default(), screen_dc);
            return Err("CreateCompatibleBitmap failed".into());
        }
        let old = SelectObject(mem_dc, hbmp);
        let blt_ok = BitBlt(mem_dc, 0, 0, w, h, screen_dc, 0, 0, SRCCOPY).is_ok();

        let mut bmi = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: w,
                biHeight: -h, // top-down
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut buf = vec![0u8; (wu as usize) * (hu as usize) * 4];
        let lines = if blt_ok {
            GetDIBits(
                mem_dc,
                hbmp,
                0,
                hu,
                Some(buf.as_mut_ptr().cast()),
                &mut bmi,
                DIB_RGB_COLORS,
            )
        } else {
            0
        };

        SelectObject(mem_dc, old);
        let _ = DeleteObject(hbmp);
        let _ = DeleteDC(mem_dc);
        ReleaseDC(HWND::default(), screen_dc);

        if lines <= 0 {
            return Err("Screen capture failed".into());
        }
        Ok((wu, hu, buf))
    }
}

pub fn capture_screenshot_png(path: &Path) -> Result<PathBuf, String> {
    let (w, h, bgra) = capture_screen_bgra()?;
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let mut rgba = Vec::with_capacity(bgra.len());
    for chunk in bgra.chunks_exact(4) {
        rgba.push(chunk[2]); // R
        rgba.push(chunk[1]); // G
        rgba.push(chunk[0]); // B
        rgba.push(255);      // A
    }
    let file = File::create(path).map_err(|e| format!("Failed creating screenshot file: {e}"))?;
    let mut encoder = png::Encoder::new(BufWriter::new(file), w, h);
    encoder.set_color(png::ColorType::Rgba);
    encoder.set_depth(png::BitDepth::Eight);
    let mut writer = encoder
        .write_header()
        .map_err(|e| format!("PNG header error: {e}"))?;
    writer
        .write_image_data(&rgba)
        .map_err(|e| format!("PNG write error: {e}"))?;
    Ok(path.to_path_buf())
}

// ---------------------------------------------------------------------------
// Start with Windows (HKCU Run) & Desktop Shortcut (.lnk via COM IShellLinkW)
// ---------------------------------------------------------------------------

#[allow(dead_code)]
pub fn is_startup_enabled() -> bool {
    unsafe {
        let mut hkey = HKEY::default();
        let sub = to_wide(RUN_KEY_PATH);
        if RegOpenKeyExW(HKEY_CURRENT_USER, PCWSTR(sub.as_ptr()), 0, KEY_READ, &mut hkey).is_err() {
            return false;
        }
        let val_name = to_wide(STARTUP_VALUE_NAME);
        let exists = RegQueryValueExW(
            hkey,
            PCWSTR(val_name.as_ptr()),
            None,
            None,
            None,
            None,
        )
        .is_ok();
        let _ = RegCloseKey(hkey);
        exists
    }
}

pub fn set_startup_enabled(enable: bool) -> Result<(), String> {
    unsafe {
        let mut hkey = HKEY::default();
        let sub = to_wide(RUN_KEY_PATH);
        RegCreateKeyExW(
            HKEY_CURRENT_USER,
            PCWSTR(sub.as_ptr()),
            0,
            PCWSTR::null(),
            REG_OPTION_NON_VOLATILE,
            KEY_SET_VALUE,
            None,
            &mut hkey,
            None,
        )
        .ok()
        .map_err(|e| format!("Registry open error: {e}"))?;

        let val_name = to_wide(STARTUP_VALUE_NAME);
        let res = if enable {
            let exe = std::env::current_exe().map_err(|e| e.to_string())?;
            let cmd = format!("\"{}\"", exe.display());
            let wide = to_wide(&cmd);
            let bytes = std::slice::from_raw_parts(
                wide.as_ptr() as *const u8,
                wide.len() * std::mem::size_of::<u16>(),
            );
            RegSetValueExW(hkey, PCWSTR(val_name.as_ptr()), 0, REG_SZ, Some(bytes))
                .ok()
                .map_err(|e| format!("Registry write error: {e}"))
        } else {
            let _ = RegDeleteValueW(hkey, PCWSTR(val_name.as_ptr()));
            Ok(())
        };
        let _ = RegCloseKey(hkey);
        res
    }
}

pub fn create_desktop_shortcut() -> Result<PathBuf, String> {
    let desktop = dirs_desktop().ok_or("Could not locate Desktop folder.")?;
    let lnk_path = desktop.join("Vector.lnk");
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let work_dir = crate::config::app_data_dir();
    let ico = work_dir.join("vector.ico");

    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let res = (|| -> Result<(), String> {
            let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)
                .map_err(|e| format!("IShellLinkW init error: {e}"))?;
            link.SetPath(PCWSTR(to_wide(&exe.to_string_lossy()).as_ptr()))
                .map_err(|e| e.to_string())?;
            link.SetWorkingDirectory(PCWSTR(to_wide(&work_dir.to_string_lossy()).as_ptr()))
                .map_err(|e| e.to_string())?;
            link.SetDescription(PCWSTR(to_wide("Vector — Local Desktop AI Assistant").as_ptr()))
                .map_err(|e| e.to_string())?;
            if ico.exists() {
                let _ = link.SetIconLocation(PCWSTR(to_wide(&ico.to_string_lossy()).as_ptr()), 0);
            }
            let persist: IPersistFile = windows::core::Interface::cast(&link)
                .map_err(|e| format!("IPersistFile cast error: {e}"))?;
            persist
                .Save(PCWSTR(to_wide(&lnk_path.to_string_lossy()).as_ptr()), true)
                .map_err(|e| format!("Failed saving shortcut: {e}"))?;
            Ok(())
        })();
        CoUninitialize();
        res?;
    }
    Ok(lnk_path)
}

pub fn pick_file_dialog() -> Option<PathBuf> {
    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let picked = (|| -> Option<PathBuf> {
            let dialog: IFileOpenDialog =
                CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER).ok()?;
            dialog.Show(HWND::default()).ok()?;
            let item = dialog.GetResult().ok()?;
            let pwstr: PWSTR = item.GetDisplayName(SIGDN_FILESYSPATH).ok()?;
            let path = pwstr.to_string().ok().map(PathBuf::from);
            CoTaskMemFree(Some(pwstr.0.cast()));
            path
        })();
        CoUninitialize();
        picked
    }
}

pub fn dirs_home() -> Option<PathBuf> {
    std::env::var_os("USERPROFILE").map(PathBuf::from)
}

pub fn dirs_desktop() -> Option<PathBuf> {
    dirs_home().map(|h| h.join("Desktop"))
}

// ---------------------------------------------------------------------------
// Global Hotkey Listener Thread
// ---------------------------------------------------------------------------

pub struct GlobalHotkeyHandle {
    thread_id: u32,
    stop: Arc<AtomicBool>,
}

impl GlobalHotkeyHandle {
    pub fn stop(&self) {
        self.stop.store(true, Ordering::SeqCst);
        if self.thread_id != 0 {
            unsafe {
                let _ = PostThreadMessageW(self.thread_id, WM_QUIT, WPARAM(0), LPARAM(0));
            }
        }
    }
}

pub fn parse_global_hotkey(combo: &str) -> Option<(HOT_KEY_MODIFIERS, u32)> {
    let c = combo.trim().to_ascii_lowercase();
    if c.is_empty() || c == "off" || c == "none" {
        return None;
    }
    let mut mods = MOD_NOREPEAT;
    let mut vk: Option<u32> = None;
    for part in c.split('+').map(|s| s.trim()) {
        match part {
            "ctrl" | "control" => mods |= MOD_CONTROL,
            "alt" => mods |= MOD_ALT,
            "shift" => mods |= MOD_SHIFT,
            "win" | "super" => mods |= MOD_WIN,
            other => {
                if let Some(v) = name_to_vk(other) {
                    vk = Some(v.0 as u32);
                }
            }
        }
    }
    vk.map(|k| (mods, k))
}

pub fn start_global_hotkey<F>(combo: &str, on_trigger: F) -> Option<GlobalHotkeyHandle>
where
    F: Fn() + Send + 'static,
{
    let (mods, vk) = parse_global_hotkey(combo)?;
    let stop = Arc::new(AtomicBool::new(false));
    let stop_c = stop.clone();
    let (tx, rx) = std::sync::mpsc::channel::<u32>();

    thread::spawn(move || {
        let tid = unsafe { windows::Win32::System::Threading::GetCurrentThreadId() };
        let _ = tx.send(tid);
        unsafe {
            if RegisterHotKey(HWND::default(), 1, mods, vk).is_err() {
                return;
            }
            let mut msg = MSG::default();
            while !stop_c.load(Ordering::SeqCst) {
                let r = GetMessageW(&mut msg, HWND::default(), 0, 0).0;
                if r <= 0 {
                    break;
                }
                if msg.message == WM_HOTKEY && msg.wParam.0 == 1 {
                    on_trigger();
                }
            }
            let _ = UnregisterHotKey(HWND::default(), 1);
        }
    });

    let thread_id = rx.recv_timeout(Duration::from_secs(1)).unwrap_or(0);
    Some(GlobalHotkeyHandle { thread_id, stop })
}
