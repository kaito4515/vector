use crate::config::{app_data_dir, APP_VERSION};
use reqwest::blocking::Client;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashSet;
use std::fs;
use std::io::{Cursor, Read, Write};
use std::path::{Component, Path};
use std::process::Command;
use std::sync::Mutex;
use std::time::Duration;

pub const REPO_OWNER: &str = "kaito4515";
pub const REPO_NAME: &str = "vector";
pub const BRANCH: &str = "main";
const MAX_DOWNLOAD_BYTES: usize = 40 * 1024 * 1024;
const MAX_TOTAL_UNCOMPRESSED: usize = 80 * 1024 * 1024;
const MAX_FILE_UNCOMPRESSED: usize = 25 * 1024 * 1024;
const MAX_ZIP_FILES: usize = 500;

static UPDATE_LOCK: Mutex<()> = Mutex::new(());

const PROTECTED_FILES: &[&str] = &[
    "config.json",
    "chat_history.json",
    "clipboard_history.json",
    "notes.json",
    "reminders.json",
    ".vector_version",
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UpdateCheckResult {
    pub ok: bool,
    pub update_available: bool,
    pub local_version: String,
    pub remote_version: String,
    pub local_sha: String,
    pub remote_sha: String,
    pub message: String,
    pub release_url: String,
}

pub fn get_local_sha() -> String {
    let app_dir = app_data_dir();
    if let Ok(out) = Command::new("git")
        .args(["-C", &app_dir.to_string_lossy(), "rev-parse", "--short=7", "HEAD"])
        .output()
    {
        if out.status.success() {
            let s = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if !s.is_empty() {
                return s;
            }
        }
    }
    fs::read_to_string(app_dir.join(".vector_version"))
        .map(|s| s.trim().chars().take(7).collect())
        .unwrap_or_default()
}

pub fn get_display_version() -> String {
    let sha = get_local_sha();
    if sha.is_empty() {
        format!("v{APP_VERSION}")
    } else {
        format!("v{APP_VERSION} ({sha})")
    }
}

pub fn check_for_update() -> UpdateCheckResult {
    let local_sha = get_local_sha();
    let client = match Client::builder()
        .timeout(Duration::from_secs(10))
        .user_agent("Vector-Updater/1.0")
        .build()
    {
        Ok(c) => c,
        Err(e) => {
            return UpdateCheckResult {
                ok: false,
                update_available: false,
                local_version: format!("v{APP_VERSION}"),
                remote_version: String::new(),
                local_sha,
                remote_sha: String::new(),
                message: format!("HTTP init error: {e}"),
                release_url: format!("https://github.com/{REPO_OWNER}/{REPO_NAME}/releases"),
            }
        }
    };

    let api_url = format!("https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/commits/{BRANCH}");
    let resp = match client.get(&api_url).send() {
        Ok(r) => r,
        Err(e) => {
            return UpdateCheckResult {
                ok: false,
                update_available: false,
                local_version: format!("v{APP_VERSION}"),
                remote_version: String::new(),
                local_sha,
                remote_sha: String::new(),
                message: format!("Could not check GitHub for updates: {e}"),
                release_url: format!("https://github.com/{REPO_OWNER}/{REPO_NAME}/releases"),
            }
        }
    };

    let Ok(data) = resp.json::<Value>() else {
        return UpdateCheckResult {
            ok: false,
            update_available: false,
            local_version: format!("v{APP_VERSION}"),
            remote_version: String::new(),
            local_sha,
            remote_sha: String::new(),
            message: "Unexpected response from GitHub API.".into(),
            release_url: format!("https://github.com/{REPO_OWNER}/{REPO_NAME}/releases"),
        };
    };

    let full_sha = data.get("sha").and_then(|v| v.as_str()).unwrap_or("");
    let remote_sha: String = full_sha.chars().take(7).collect();
    let commit_msg = data
        .pointer("/commit/message")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .lines()
        .next()
        .unwrap_or("")
        .to_string();

    let update_available = !remote_sha.is_empty() && !local_sha.is_empty() && remote_sha != local_sha;
    let message = if update_available {
        format!("Update available ({remote_sha}): {commit_msg}")
    } else if remote_sha.is_empty() {
        "Could not determine remote version.".into()
    } else {
        format!("Vector v{APP_VERSION} ({local_sha}) is up to date!")
    };

    UpdateCheckResult {
        ok: true,
        update_available,
        local_version: format!("v{APP_VERSION}"),
        remote_version: remote_sha.clone(),
        local_sha,
        remote_sha,
        message,
        release_url: format!("https://github.com/{REPO_OWNER}/{REPO_NAME}/releases/latest"),
    }
}

/// Safely extract a GitHub archive ZIP into `dest_dir`, blocking traversal, `.git/`, symlinks,
/// protected user JSON files, existing custom plugins, and ZIP bombs (actual-byte accounting).
pub fn safe_extract_zip(zip_bytes: &[u8], dest_dir: &Path) -> Result<usize, String> {
    let protected: HashSet<&str> = PROTECTED_FILES.iter().copied().collect();
    let base = dest_dir
        .canonicalize()
        .unwrap_or_else(|_| dest_dir.to_path_buf());
    let reader = Cursor::new(zip_bytes);
    let mut archive = zip::ZipArchive::new(reader).map_err(|e| format!("Invalid ZIP archive: {e}"))?;

    if archive.len() > MAX_ZIP_FILES {
        return Err("Archive exceeds maximum allowed file count.".into());
    }

    let mut total_written = 0usize;
    let mut files_updated = 0usize;

    for i in 0..archive.len() {
        let mut entry = archive.by_index(i).map_err(|e| format!("ZIP entry error: {e}"))?;
        if entry.is_dir() {
            continue;
        }
        // Skip Unix symlinks (mode 0o120000)
        if let Some(mode) = entry.unix_mode() {
            if (mode & 0o170000) == 0o120000 {
                continue;
            }
        }
        let raw_name = entry.name().replace('\\', "/");
        // Strip GitHub top-level wrapper folder ("vector-<sha>/...")
        let rel_str = match raw_name.find('/') {
            Some(pos) => &raw_name[pos + 1..],
            None => &raw_name,
        };
        if rel_str.is_empty() {
            continue;
        }

        // Strict path validation (block .., rooted paths, .git/, case-insensitive protected files)
        let rel_path = Path::new(rel_str);
        let mut clean_parts: Vec<String> = Vec::new();
        let mut unsafe_path = false;
        for comp in rel_path.components() {
            match comp {
                Component::Normal(os) => {
                    let s = os.to_string_lossy().to_string();
                    let sl = s.to_ascii_lowercase();
                    if sl == ".git" || sl == "target" {
                        unsafe_path = true;
                        break;
                    }
                    clean_parts.push(s);
                }
                _ => {
                    unsafe_path = true;
                    break;
                }
            }
        }
        if unsafe_path || clean_parts.is_empty() {
            continue;
        }

        let first_lower = clean_parts[0].to_ascii_lowercase();
        if clean_parts.len() == 1 && protected.contains(first_lower.as_str()) {
            continue;
        }

        let mut target = base.clone();
        for p in &clean_parts {
            target.push(p);
        }
        if !target.starts_with(&base) {
            continue;
        }
        // Never overwrite user's existing custom plugins
        if first_lower == "plugins" && target.exists() {
            continue;
        }

        // Read with actual byte count cap (immune to spoofed ZIP header file_size)
        let mut buf = Vec::new();
        let mut chunk = [0u8; 16384];
        loop {
            let n = entry
                .read(&mut chunk)
                .map_err(|e| format!("ZIP decompression error: {e}"))?;
            if n == 0 {
                break;
            }
            if buf.len() + n > MAX_FILE_UNCOMPRESSED || total_written + n > MAX_TOTAL_UNCOMPRESSED {
                return Err("Archive exceeded safe decompression size limit.".into());
            }
            buf.extend_from_slice(&chunk[..n]);
            total_written += n;
        }

        if let Some(parent) = target.parent() {
            fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let mut out = fs::File::create(&target).map_err(|e| e.to_string())?;
        out.write_all(&buf).map_err(|e| e.to_string())?;
        files_updated += 1;
    }

    Ok(files_updated)
}

pub fn apply_update(on_progress: &dyn Fn(&str)) -> Result<String, String> {
    let _guard = UPDATE_LOCK
        .try_lock()
        .map_err(|_| "An update is already in progress.".to_string())?;
    let app_dir = app_data_dir();
    on_progress("Checking GitHub for the latest version...");
    let check = check_for_update();
    if !check.ok {
        return Err(check.message);
    }

    // If this is a git checkout, pull cleanly
    if app_dir.join(".git").exists() {
        on_progress("Pulling latest changes via Git...");
        let out = Command::new("git")
            .args(["-C", &app_dir.to_string_lossy(), "pull", "--ff-only", "origin", BRANCH])
            .output()
            .map_err(|e| format!("Git pull failed: {e}"))?;
        if out.status.success() {
            return Ok(format!(
                "Updated via Git to {}. Run `cargo build --release` to rebuild the binary.",
                check.remote_sha
            ));
        }
    }

    // Otherwise download pinned commit archive
    let zip_url = if !check.remote_sha.is_empty() {
        format!("https://github.com/{REPO_OWNER}/{REPO_NAME}/archive/{}.zip", check.remote_sha)
    } else {
        format!("https://github.com/{REPO_OWNER}/{REPO_NAME}/archive/refs/heads/{BRANCH}.zip")
    };

    on_progress("Downloading update archive...");
    let client = Client::builder()
        .timeout(Duration::from_secs(30))
        .user_agent("Vector-Updater/1.0")
        .build()
        .map_err(|e| e.to_string())?;
    let mut resp = client.get(&zip_url).send().map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("Download failed with HTTP {}", resp.status().as_u16()));
    }
    let mut bytes = Vec::new();
    resp.by_ref()
        .take((MAX_DOWNLOAD_BYTES + 1) as u64)
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() > MAX_DOWNLOAD_BYTES {
        return Err("Update archive exceeds 40 MB safety cap.".into());
    }

    on_progress("Extracting update safely...");
    let count = safe_extract_zip(&bytes, &app_dir)?;
    if !check.remote_sha.is_empty() {
        let _ = fs::write(app_dir.join(".vector_version"), &check.remote_sha);
    }
    Ok(format!("Updated {count} files to {}.", check.remote_sha))
}

#[cfg(test)]
mod tests {
    use super::*;
    use zip::write::SimpleFileOptions;

    #[test]
    fn safe_extract_blocks_traversal_git_and_protected_files() {
        let dir = std::env::temp_dir().join(format!("vec_upd_{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(dir.join("plugins")).unwrap();
        fs::write(dir.join("config.json"), r#"{"theme_color":"purple"}"#).unwrap();
        fs::write(dir.join("plugins").join("mine.rhai"), "// custom").unwrap();

        let mut cursor = Cursor::new(Vec::new());
        {
            let mut zw = zip::ZipWriter::new(&mut cursor);
            let opts = SimpleFileOptions::default();
            zw.start_file("vector-abc/README.md", opts).unwrap();
            zw.write_all(b"# Updated").unwrap();
            zw.start_file("vector-abc/CONFIG.JSON", opts).unwrap();
            zw.write_all(b"{}").unwrap();
            zw.start_file("vector-abc/.git/config", opts).unwrap();
            zw.write_all(b"evil").unwrap();
            zw.start_file("vector-abc/../../evil.txt", opts).unwrap();
            zw.write_all(b"evil").unwrap();
            zw.start_file("vector-abc/plugins/mine.rhai", opts).unwrap();
            zw.write_all(b"overwrite").unwrap();
            zw.finish().unwrap();
        }

        let updated = safe_extract_zip(&cursor.into_inner(), &dir).unwrap();
        assert_eq!(updated, 1);
        assert_eq!(fs::read_to_string(dir.join("README.md")).unwrap(), "# Updated");
        assert!(fs::read_to_string(dir.join("config.json")).unwrap().contains("purple"));
        assert!(!dir.join(".git").exists());
        assert_eq!(fs::read_to_string(dir.join("plugins").join("mine.rhai")).unwrap(), "// custom");

        let _ = fs::remove_dir_all(&dir);
    }
}
