use std::env;
use std::fs;
use std::path::{Path, PathBuf};

fn find_webview2_loader_dll(arch: &str) -> Option<PathBuf> {
    // 1. Check Cargo's build directory first (already populated by webview2-com-sys)
    if let Ok(out_dir) = env::var("OUT_DIR") {
        // OUT_DIR is target/<profile>/build/vector-<hash>/out -> go up to target/<profile>/build
        let build_root = PathBuf::from(&out_dir)
            .parent()
            .and_then(|p| p.parent())
            .map(Path::to_path_buf);
        if let Some(root) = build_root {
            if let Ok(entries) = fs::read_dir(&root) {
                for entry in entries.flatten() {
                    let name = entry.file_name().to_string_lossy().to_string();
                    if name.starts_with("webview2-com-sys") {
                        let cand = entry.path().join("out").join(arch).join("WebView2Loader.dll");
                        if cand.is_file() {
                            return Some(cand);
                        }
                    }
                }
            }
        }
    }

    // 2. Fallback: search Cargo registry cache
    let cargo_home = env::var_os("CARGO_HOME")
        .map(PathBuf::from)
        .or_else(|| env::var_os("USERPROFILE").map(|u| PathBuf::from(u).join(".cargo")))?;
    let src_dir = cargo_home.join("registry").join("src");
    if let Ok(registries) = fs::read_dir(&src_dir) {
        for reg in registries.flatten() {
            if let Ok(crates) = fs::read_dir(reg.path()) {
                for cr in crates.flatten() {
                    let name = cr.file_name().to_string_lossy().to_string();
                    if name.starts_with("webview2-com-sys-") {
                        let cand = cr.path().join(arch).join("WebView2Loader.dll");
                        if cand.is_file() {
                            return Some(cand);
                        }
                    }
                }
            }
        }
    }
    None
}

fn main() {
    println!("cargo:rerun-if-changed=vector.ico");
    println!("cargo:rerun-if-changed=ui/dock.html");
    println!("cargo:rerun-if-changed=ui/popup.html");
    println!("cargo:rerun-if-changed=ui/start_page.html");
    println!("cargo:rerun-if-changed=src/wv2_shim.rs");

    let target_os = env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let target_env = env::var("CARGO_CFG_TARGET_ENV").unwrap_or_default();
    if target_os == "windows" && target_env != "msvc" {
        let arch = match env::var("CARGO_CFG_TARGET_ARCH").unwrap_or_default().as_str() {
            "x86_64" => "x64",
            "x86" => "x86",
            "aarch64" => "arm64",
            _ => "x64",
        };
        let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR not set"));
        let dll_src = find_webview2_loader_dll(arch)
            .expect("Could not locate WebView2Loader.dll from webview2-com-sys crate");
        let dll_dst = out_dir.join("WebView2Loader.dll");
        fs::copy(&dll_src, &dll_dst).expect("Failed copying WebView2Loader.dll into OUT_DIR");

        // Create an empty static archive `libWebView2Loader.dll.a` in OUT_DIR so the GNU/LLD
        // linker satisfies `webview2-com-sys`'s `-lWebView2Loader.dll` without adding an external
        // DLL import entry; our `src/wv2_shim.rs` supplies the 5 loader symbols directly!
        let stub_a = out_dir.join("libWebView2Loader.dll.a");
        fs::write(&stub_a, b"!<arch>\n").expect("Failed writing stub archive");
        println!("cargo:rustc-link-search=native={}", out_dir.display());
    }
}
