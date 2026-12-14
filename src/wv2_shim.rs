//! Self-contained WebView2Loader shim for non-MSVC Windows builds (`gnullvm` / `gnu`).
//!
//! `webview2-com-sys` links `WebView2LoaderStatic.lib` on MSVC, but defaults to dynamic
//! `WebView2Loader.dll` on GNU toolchains. This shim embeds the official Microsoft
//! `WebView2Loader.dll` bytes inside `vector.exe`, extracts it once to
//! `%LOCALAPPDATA%\Vector\WebView2Loader.dll`, and dynamically forwards the 5 WebView2
//! loader entry points via `LoadLibraryW` + `GetProcAddress`—so `vector.exe` is a true
//! single-file executable that never fails with "WebView2Loader.dll was not found".

#![cfg(all(windows, not(target_env = "msvc")))]

use std::ffi::c_void;
use std::fs;
use std::path::PathBuf;
use std::sync::OnceLock;

use windows::core::{PCSTR, PCWSTR};
use windows::Win32::Foundation::HMODULE;
use windows::Win32::System::LibraryLoader::{GetProcAddress, LoadLibraryW};

const EMBEDDED_LOADER_DLL: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/WebView2Loader.dll"));
const E_FAIL: i32 = 0x80004005_u32 as i32;

static LOADED_HMOD: OnceLock<usize> = OnceLock::new();

fn extract_loader_path() -> Option<PathBuf> {
    let mut dirs = Vec::new();
    if let Some(la) = std::env::var_os("LOCALAPPDATA") {
        dirs.push(PathBuf::from(la).join("Vector").join("runtime"));
    }
    dirs.push(std::env::temp_dir().join("vector_runtime"));
    if let Ok(exe) = std::env::current_exe() {
        if let Some(p) = exe.parent() {
            dirs.push(p.to_path_buf());
        }
    }

    for dir in dirs {
        if fs::create_dir_all(&dir).is_err() {
            continue;
        }
        let dll_path = dir.join("WebView2Loader.dll");
        let needs_write = match fs::metadata(&dll_path) {
            Ok(m) => m.len() != EMBEDDED_LOADER_DLL.len() as u64,
            Err(_) => true,
        };
        if needs_write {
            let tmp = dir.join(format!("WebView2Loader_{}.tmp", std::process::id()));
            if fs::write(&tmp, EMBEDDED_LOADER_DLL).is_ok() {
                if fs::rename(&tmp, &dll_path).is_err() {
                    let _ = fs::copy(&tmp, &dll_path);
                    let _ = fs::remove_file(&tmp);
                }
            } else {
                let _ = fs::write(&dll_path, EMBEDDED_LOADER_DLL);
            }
        }
        if let Ok(m) = fs::metadata(&dll_path) {
            if m.len() == EMBEDDED_LOADER_DLL.len() as u64 {
                return Some(dll_path);
            }
        }
    }
    None
}

fn get_loader_hmodule() -> Option<HMODULE> {
    let raw = *LOADED_HMOD.get_or_init(|| {
        let Some(path) = extract_loader_path() else {
            return 0;
        };
        let wide = crate::win32::to_wide(&path.to_string_lossy());
        unsafe {
            LoadLibraryW(PCWSTR(wide.as_ptr()))
                .map(|h| h.0 as usize)
                .unwrap_or(0)
        }
    });
    if raw == 0 {
        None
    } else {
        Some(HMODULE(raw as *mut c_void))
    }
}

unsafe fn get_proc(name_nul: &[u8]) -> Option<*const c_void> {
    let hmod = get_loader_hmodule()?;
    GetProcAddress(hmod, PCSTR(name_nul.as_ptr())).map(|f| f as *const c_void)
}

#[no_mangle]
pub unsafe extern "system" fn CompareBrowserVersions(
    version1: *const u16,
    version2: *const u16,
    result: *mut i32,
) -> i32 {
    type FnTy = unsafe extern "system" fn(*const u16, *const u16, *mut i32) -> i32;
    let Some(p) = get_proc(b"CompareBrowserVersions\0") else {
        return E_FAIL;
    };
    let func: FnTy = std::mem::transmute(p);
    func(version1, version2, result)
}

#[no_mangle]
pub unsafe extern "system" fn CreateCoreWebView2Environment(
    environment_created_handler: *mut c_void,
) -> i32 {
    type FnTy = unsafe extern "system" fn(*mut c_void) -> i32;
    let Some(p) = get_proc(b"CreateCoreWebView2Environment\0") else {
        return E_FAIL;
    };
    let func: FnTy = std::mem::transmute(p);
    func(environment_created_handler)
}

#[no_mangle]
pub unsafe extern "system" fn CreateCoreWebView2EnvironmentWithOptions(
    browser_executable_folder: *const u16,
    user_data_folder: *const u16,
    environment_options: *mut c_void,
    environment_created_handler: *mut c_void,
) -> i32 {
    type FnTy = unsafe extern "system" fn(*const u16, *const u16, *mut c_void, *mut c_void) -> i32;
    let Some(p) = get_proc(b"CreateCoreWebView2EnvironmentWithOptions\0") else {
        return E_FAIL;
    };
    let func: FnTy = std::mem::transmute(p);
    func(
        browser_executable_folder,
        user_data_folder,
        environment_options,
        environment_created_handler,
    )
}

#[no_mangle]
pub unsafe extern "system" fn GetAvailableCoreWebView2BrowserVersionString(
    browser_executable_folder: *const u16,
    version_info: *mut *mut u16,
) -> i32 {
    type FnTy = unsafe extern "system" fn(*const u16, *mut *mut u16) -> i32;
    let Some(p) = get_proc(b"GetAvailableCoreWebView2BrowserVersionString\0") else {
        return E_FAIL;
    };
    let func: FnTy = std::mem::transmute(p);
    func(browser_executable_folder, version_info)
}

#[no_mangle]
pub unsafe extern "system" fn GetAvailableCoreWebView2BrowserVersionStringWithOptions(
    browser_executable_folder: *const u16,
    environment_options: *mut c_void,
    version_info: *mut *mut u16,
) -> i32 {
    type FnTy = unsafe extern "system" fn(*const u16, *mut c_void, *mut *mut u16) -> i32;
    let Some(p) = get_proc(b"GetAvailableCoreWebView2BrowserVersionStringWithOptions\0") else {
        return E_FAIL;
    };
    let func: FnTy = std::mem::transmute(p);
    func(browser_executable_folder, environment_options, version_info)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn embedded_webview2_loader_works_without_external_dll() {
        let v1 = crate::win32::to_wide("120.0.0.0");
        let v2 = crate::win32::to_wide("110.0.0.0");
        let mut cmp = 0i32;
        let hr = unsafe { CompareBrowserVersions(v1.as_ptr(), v2.as_ptr(), &mut cmp) };
        assert_eq!(hr, 0, "CompareBrowserVersions failed with HRESULT 0x{:08X}", hr as u32);
        assert!(cmp > 0);
    }
}
