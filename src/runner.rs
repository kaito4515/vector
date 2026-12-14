use crate::brain::{safe_eval_math, ActionStep, AgentBrain};
use crate::config::{app_data_dir, AgentConfig};
use crate::media::{record_screen_mp4, ReplayBuffer};
use crate::plugins::PluginManager;
use crate::speedtest::{format_speedtest_report, run_speedtest};
use crate::store::{parse_due_time, LocalStore};
use crate::updater::apply_update;
use crate::web_scraper::research_with_llm;
use crate::win32;
use chrono::Local;
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

const BLOCKED_CREATE_EXTS: &[&str] = &[
    "exe", "bat", "cmd", "ps1", "vbs", "vbe", "js", "jse", "wsf", "wsh", "msi", "msp", "com",
    "scr", "pif", "reg", "hta", "dll", "sys", "lnk", "url", "cpl", "inf", "jar", "py", "pyw",
    "sh", "rhai",
];

const WINDOWS_RESERVED_NAMES: &[&str] = &[
    "con", "prn", "aux", "nul", "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8",
    "com9", "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
];

/// NTFS-hardened safe file creation inside user Desktop (blocks ADS `::$DATA`, trailing dots/spaces,
/// traversal, symlinks, reserved Windows device names, and executable/script extensions).
pub fn create_safe_text_file(base_dir: &Path, filename: &str, content: &str) -> Result<PathBuf, String> {
    let raw = filename.trim();
    if raw.is_empty()
        || raw.contains('/')
        || raw.contains('\\')
        || raw.contains(':')
        || raw.contains("..")
        || raw.chars().any(|c| c.is_control() || matches!(c, '<' | '>' | '"' | '|' | '?' | '*'))
    {
        return Err("Invalid filename (path separators, alternate data streams, and wildcards are blocked).".into());
    }
    let clean = raw.trim_end_matches(|c| c == '.' || c == ' ');
    if clean.is_empty() {
        return Err("Invalid filename.".into());
    }
    let stem = clean
        .split('.')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    if WINDOWS_RESERVED_NAMES.contains(&stem.as_str()) {
        return Err(format!("'{clean}' is a reserved Windows device name."));
    }

    // Check every dot-separated suffix so `evil.exe.` or `evil.bat. ` cannot sneak past
    for part in clean.split('.').skip(1) {
        if BLOCKED_CREATE_EXTS.contains(&part.to_ascii_lowercase().as_str()) {
            return Err(format!("Blocked creating executable/script file extension '.{part}'."));
        }
    }

    fs::create_dir_all(base_dir).map_err(|e| e.to_string())?;
    let canon_base = base_dir
        .canonicalize()
        .unwrap_or_else(|_| base_dir.to_path_buf());
    let final_name = if clean.contains('.') {
        clean.to_string()
    } else {
        format!("{clean}.txt")
    };
    let target = canon_base.join(&final_name);
    if target.exists() {
        if let Ok(meta) = fs::symlink_metadata(&target) {
            if meta.file_type().is_symlink() {
                return Err("Refused to write through a symlink.".into());
            }
        }
    }
    if !target.starts_with(&canon_base) {
        return Err("Blocked path traversal.".into());
    }
    fs::write(&target, content).map_err(|e| format!("Failed writing file: {e}"))?;
    Ok(target)
}

/// Resolve a safe user folder name ("desktop", "downloads", "documents") — blocks home root & system dirs!
pub fn resolve_safe_user_folder(name: &str) -> Result<PathBuf, String> {
    let home = win32::dirs_home().ok_or("Could not resolve USERPROFILE.")?;
    let key = name.trim().to_ascii_lowercase();
    let sub = match key.as_str() {
        "" | "desktop" => "Desktop",
        "downloads" | "download" => "Downloads",
        "documents" | "docs" | "document" => "Documents",
        "pictures" | "pics" => "Pictures",
        "videos" => "Videos",
        _ => return Err(format!("Restricted to safe user folders (Desktop, Downloads, Documents, Pictures, Videos); refused '{name}'.")),
    };
    let path = home.join(sub);
    if !path.is_dir() {
        return Err(format!("Folder '{}' does not exist.", path.display()));
    }
    Ok(path)
}

pub fn read_safe_document(path: &Path) -> Result<String, String> {
    let meta = fs::symlink_metadata(path).map_err(|e| format!("Cannot read file: {e}"))?;
    if meta.file_type().is_symlink() || !meta.is_file() {
        return Err("Refused to read non-regular file or symlink.".into());
    }
    if meta.len() > 2 * 1024 * 1024 {
        return Err("Document exceeds 2 MB safety limit.".into());
    }
    let bytes = fs::read(path).map_err(|e| format!("Read error: {e}"))?;
    Ok(String::from_utf8_lossy(&bytes).to_string())
}

pub struct RunnerCallbacks {
    pub on_log: Arc<dyn Fn(&str, &str) + Send + Sync>,
    pub on_status: Arc<dyn Fn(&str) + Send + Sync>,
    pub on_notify: Arc<dyn Fn(&str, &str) + Send + Sync>,
    pub on_open_browser: Arc<dyn Fn(&str) + Send + Sync>,
    pub on_clear_chat: Arc<dyn Fn() + Send + Sync>,
    pub on_refresh_data: Arc<dyn Fn() + Send + Sync>,
    pub on_cursor_thinking: Arc<dyn Fn(bool) + Send + Sync>,
    pub on_exit: Arc<dyn Fn() + Send + Sync>,
}

pub fn execute_steps(
    steps: Vec<ActionStep>,
    config: &AgentConfig,
    store: &Arc<LocalStore>,
    plugins: &Arc<PluginManager>,
    brain: &Arc<AgentBrain>,
    replay: &Arc<Mutex<Option<ReplayBuffer>>>,
    cancel: Arc<AtomicBool>,
    cb: &RunnerCallbacks,
) {
    for step in steps {
        if cancel.load(Ordering::SeqCst) {
            (cb.on_log)("Stopped.", "sys");
            return;
        }
        let p = &step.params;
        match step.action.as_str() {
            "reply" => {
                let text = p.get("text").and_then(|v| v.as_str()).unwrap_or("");
                if !text.is_empty() {
                    brain.remember_turn("assistant", text);
                    (cb.on_log)(text, "agent");
                }
            }
            "open_app" => {
                let target = p.get("target").and_then(|v| v.as_str()).unwrap_or("");
                let label = p.get("label").and_then(|v| v.as_str()).unwrap_or(target);
                match win32::launch_application(target) {
                    Ok(()) => (cb.on_log)(&format!("Opened {label}."), "agent"),
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "open_url" => {
                let url = p.get("url").and_then(|v| v.as_str()).unwrap_or("");
                match win32::launch_application(url) {
                    Ok(()) => (cb.on_log)(&format!("Opened {url}"), "agent"),
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "open_browser" => {
                let target = p.get("target").and_then(|v| v.as_str()).unwrap_or("");
                (cb.on_open_browser)(target);
                if target.is_empty() {
                    (cb.on_log)("Opened Vector Browser tab.", "agent");
                } else {
                    (cb.on_log)(&format!("Opened '{target}' in Vector Browser."), "agent");
                }
            }
            "close_app" => {
                let app = p.get("app").and_then(|v| v.as_str()).unwrap_or("");
                match win32::close_application(app) {
                    Ok(0) => (cb.on_log)(&format!("No running process matched '{app}'."), "warn"),
                    Ok(n) => (cb.on_log)(&format!("Closed {n} instance(s) of {app}."), "agent"),
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "web_research" => {
                let query = p.get("query").and_then(|v| v.as_str()).unwrap_or("");
                (cb.on_cursor_thinking)(true);
                let res = research_with_llm(config, query, &cancel, &|msg| (cb.on_status)(msg));
                (cb.on_cursor_thinking)(false);
                match res {
                    Ok(ans) => {
                        brain.remember_turn("assistant", &ans);
                        (cb.on_log)(&ans, "agent");
                    }
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "speedtest" => {
                let res = run_speedtest(cancel.clone(), &|msg| (cb.on_status)(msg));
                match res {
                    Ok(report) => (cb.on_log)(&format_speedtest_report(&report), "agent"),
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "screenshot" => {
                let ts = Local::now().format("%Y%m%d_%H%M%S");
                let dir = win32::dirs_home()
                    .map(|h| h.join("Pictures").join("Vector Captures"))
                    .unwrap_or_else(|| app_data_dir().join("captures"));
                let out = dir.join(format!("vector_screenshot_{ts}.png"));
                match win32::capture_screenshot_png(&out) {
                    Ok(path) => {
                        let msg = format!("Screenshot saved to {}", path.display());
                        (cb.on_log)(&msg, "agent");
                        (cb.on_notify)("Screenshot Saved", &path.display().to_string());
                    }
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "record_screen" => {
                let secs = p.get("seconds").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
                let dur = if secs == 0 { config.record_duration_sec.max(1) as u32 } else { secs };
                let fps = config.record_fps.max(1) as u32;
                let ts = Local::now().format("%Y%m%d_%H%M%S");
                let dir = win32::dirs_home()
                    .map(|h| h.join("Videos").join("Vector Captures"))
                    .unwrap_or_else(|| app_data_dir().join("captures"));
                let out = dir.join(format!("vector_recording_{ts}.mp4"));
                match record_screen_mp4(&out, dur, fps, &cancel, &|m| (cb.on_status)(m)) {
                    Ok(path) => {
                        let msg = format!("Recording saved ({dur}s H.264+AAC MP4): {}", path.display());
                        (cb.on_log)(&msg, "agent");
                        (cb.on_notify)("Recording Saved", &path.display().to_string());
                    }
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "save_replay" => {
                let secs = p.get("seconds").and_then(|v| v.as_u64()).unwrap_or(15) as u32;
                let ts = Local::now().format("%Y%m%d_%H%M%S");
                let dir = win32::dirs_home()
                    .map(|h| h.join("Videos").join("Vector Captures"))
                    .unwrap_or_else(|| app_data_dir().join("captures"));
                let out = dir.join(format!("vector_replay_{ts}.mp4"));
                let res = {
                    let g = replay.lock().unwrap_or_else(|e| e.into_inner());
                    match g.as_ref() {
                        Some(buf) => buf.save_last_seconds(secs, &out),
                        None => Err("Replay Buffer is disabled. Enable it in Settings -> Recording & Replay.".into()),
                    }
                };
                match res {
                    Ok(path) => {
                        let msg = format!("Replay clip saved (last {secs}s): {}", path.display());
                        (cb.on_log)(&msg, "agent");
                        (cb.on_notify)("Replay Saved", &path.display().to_string());
                    }
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "add_note" => {
                let content = p.get("content").and_then(|v| v.as_str()).unwrap_or("");
                let item = store.add_note(content);
                (cb.on_log)(&format!("Saved note #{}: {}", item.id, item.content), "agent");
                (cb.on_refresh_data)();
            }
            "list_notes" => {
                let notes = store.list_notes();
                if notes.is_empty() {
                    (cb.on_log)("You have no saved notes yet. Use `/note <text>` to add one.", "agent");
                } else {
                    let lines: Vec<String> = notes
                        .iter()
                        .enumerate()
                        .map(|(i, n)| format!("{}. {} ({})", i + 1, n.content, n.created_at))
                        .collect();
                    (cb.on_log)(&format!("Saved Notes:\n{}", lines.join("\n")), "agent");
                }
            }
            "add_reminder" => {
                let time_expr = p.get("time").and_then(|v| v.as_str()).unwrap_or("");
                let msg = p.get("message").and_then(|v| v.as_str()).unwrap_or("Reminder");
                match parse_due_time(time_expr) {
                    Some(dt) => {
                        let item = store.add_reminder(msg, dt);
                        (cb.on_log)(
                            &format!("Reminder set: \"{}\" ({})", item.message, item.friendly_due()),
                            "agent",
                        );
                        (cb.on_refresh_data)();
                    }
                    None => (cb.on_log)(
                        &format!("Could not parse time '{time_expr}'. Try e.g. `/remind 10m Stretch` or `/remind 3:30pm Call Mom`."),
                        "warn",
                    ),
                }
            }
            "list_reminders" => {
                let rems = store.list_reminders();
                if rems.is_empty() {
                    (cb.on_log)("No reminders set. Use `/remind 10m <message>` or the Reminders tab.", "agent");
                } else {
                    let lines: Vec<String> = rems
                        .iter()
                        .map(|r| format!("• {} — {}", r.message, r.friendly_due()))
                        .collect();
                    (cb.on_log)(&format!("Reminders:\n{}", lines.join("\n")), "agent");
                }
            }
            "timer" => {
                let dur_str = p.get("duration").and_then(|v| v.as_str()).unwrap_or("1m");
                let label = p.get("label").and_then(|v| v.as_str()).unwrap_or("Timer").to_string();
                match parse_due_time(dur_str) {
                    Some(dt) => {
                        let secs = (dt - Local::now().naive_local()).num_seconds().clamp(1, 86_400) as u64;
                        (cb.on_log)(&format!("Timer '{label}' started for {secs}s."), "agent");
                        let on_notify = cb.on_notify.clone();
                        let on_log = cb.on_log.clone();
                        thread::spawn(move || {
                            thread::sleep(Duration::from_secs(secs));
                            (on_notify)("Timer Finished", &label);
                            (on_log)(&format!("Timer done: {label}!"), "sys");
                        });
                    }
                    None => (cb.on_log)(&format!("Invalid timer duration '{dur_str}'. Try e.g. `5m` or `30s`."), "warn"),
                }
            }
            "copy_text" => {
                let text = p.get("text").and_then(|v| v.as_str()).unwrap_or("");
                if win32::set_clipboard_text(text) {
                    let _ = store.add_clip(text, 25);
                    (cb.on_log)("Copied to clipboard.", "agent");
                    (cb.on_refresh_data)();
                } else {
                    (cb.on_log)("Could not access Windows clipboard.", "err");
                }
            }
            "calculate" => {
                let expr = p.get("expr").and_then(|v| v.as_str()).unwrap_or("");
                match safe_eval_math(expr) {
                    Ok(v) => {
                        let formatted = if (v - v.round()).abs() < 1e-9 && v.abs() < 1e15 {
                            format!("{}", v.round() as i64)
                        } else {
                            format!("{v:.6}").trim_end_matches('0').trim_end_matches('.').to_string()
                        };
                        (cb.on_log)(&format!("{expr} = {formatted}"), "agent");
                    }
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "system_stats" => {
                (cb.on_log)(&win32::get_system_stats(), "agent");
            }
            "volume" => {
                let dir = p.get("direction").and_then(|v| v.as_str()).unwrap_or("mute");
                let steps = p.get("steps").and_then(|v| v.as_u64()).unwrap_or(5) as u32;
                win32::press_media_key(dir, steps);
                (cb.on_log)(&format!("Adjusted volume ({dir})."), "agent");
            }
            "media" => {
                let cmd = p.get("command").and_then(|v| v.as_str()).unwrap_or("play_pause");
                win32::press_media_key(cmd, 1);
                (cb.on_log)(&format!("Sent media command ({cmd})."), "agent");
            }
            "snap_window" => {
                let mode = p.get("mode").and_then(|v| v.as_str()).unwrap_or("left");
                if win32::snap_active_window(mode) {
                    (cb.on_log)(&format!("Snapped active window ({mode})."), "agent");
                } else {
                    (cb.on_log)("No active window to snap.", "warn");
                }
            }
            "focus_window" => {
                let q = p.get("query").and_then(|v| v.as_str()).unwrap_or("");
                match win32::focus_window_by_name(q) {
                    Some(title) => (cb.on_log)(&format!("Focused window: {title}"), "agent"),
                    None => (cb.on_log)(&format!("No open window matched '{q}'."), "warn"),
                }
            }
            "list_windows" => {
                let wins = win32::list_visible_windows();
                let lines: Vec<String> = wins.into_iter().take(20).map(|(_, t)| format!("• {t}")).collect();
                (cb.on_log)(&format!("Open Windows:\n{}", lines.join("\n")), "agent");
            }
            "create_file" => {
                let name = p.get("filename").and_then(|v| v.as_str()).unwrap_or("");
                let content = p.get("content").and_then(|v| v.as_str()).unwrap_or("");
                let desktop = win32::dirs_desktop().unwrap_or_else(app_data_dir);
                match create_safe_text_file(&desktop, name, content) {
                    Ok(path) => (cb.on_log)(&format!("Created file: {}", path.display()), "agent"),
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "list_files" => {
                let folder = p.get("folder").and_then(|v| v.as_str()).unwrap_or("desktop");
                match resolve_safe_user_folder(folder) {
                    Ok(dir) => {
                        let mut names: Vec<String> = fs::read_dir(&dir)
                            .into_iter()
                            .flatten()
                            .filter_map(|e| e.ok())
                            .take(30)
                            .map(|e| e.file_name().to_string_lossy().to_string())
                            .collect();
                        names.sort();
                        if names.is_empty() {
                            (cb.on_log)(&format!("{} is empty.", dir.display()), "agent");
                        } else {
                            (cb.on_log)(
                                &format!("Files in {}:\n• {}", dir.display(), names.join("\n• ")),
                                "agent",
                            );
                        }
                    }
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "organize_folder" => {
                let folder = p.get("folder").and_then(|v| v.as_str()).unwrap_or("downloads");
                match resolve_safe_user_folder(folder) {
                    Ok(dir) => {
                        let moved = organize_directory(&dir);
                        (cb.on_log)(&format!("Organized {moved} file(s) in {}.", dir.display()), "agent");
                    }
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "lock_pc" => {
                (cb.on_log)("Locking Windows workstation...", "sys");
                win32::lock_workstation();
            }
            "list_plugins" => {
                let list = plugins.list_plugins();
                if list.is_empty() {
                    (cb.on_log)(
                        &format!("No plugins in {}. Drop any `.rhai` file there and run `/reload`.", plugins.plugins_dir().display()),
                        "agent",
                    );
                } else {
                    let lines: Vec<String> = list
                        .iter()
                        .map(|pl| {
                            let st = if !pl.enabled {
                                "Disabled"
                            } else if !pl.error.is_empty() {
                                "Error"
                            } else {
                                "Active"
                            };
                            format!("• {} v{} [{}] — {}", pl.name, pl.version, st, pl.commands.join(", "))
                        })
                        .collect();
                    (cb.on_log)(&format!("Plugins:\n{}", lines.join("\n")), "agent");
                }
            }
            "reload_plugins" => {
                let (ok_n, err_n) = plugins.reload(&config.disabled_plugins);
                (cb.on_log)(
                    &format!("Reloaded plugins: {ok_n} active, {err_n} error(s)."),
                    "agent",
                );
                (cb.on_refresh_data)();
            }
            "run_plugin" => {
                let cmd = p.get("command").and_then(|v| v.as_str()).unwrap_or("");
                let arg = p.get("arg").and_then(|v| v.as_str()).unwrap_or("");
                match plugins.execute_command(cmd, arg, config) {
                    Ok(out) => {
                        if !out.trim().is_empty() {
                            (cb.on_log)(out.trim(), "agent");
                        }
                    }
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "update_vector" => {
                match apply_update(&|m| (cb.on_status)(m)) {
                    Ok(msg) => (cb.on_log)(&msg, "agent"),
                    Err(e) => (cb.on_log)(&e, "err"),
                }
            }
            "clear_chat" => {
                store.clear_chat();
                brain.clear_turns();
                (cb.on_clear_chat)();
            }
            "stop_tasks" => {
                cancel.store(true, Ordering::SeqCst);
                (cb.on_log)("Stopped active tasks.", "sys");
            }
            "exit_app" => {
                (cb.on_exit)();
            }
            "click" => {
                let btn = p.get("button").and_then(|v| v.as_str()).unwrap_or("left");
                let clicks = p.get("clicks").and_then(|v| v.as_u64()).unwrap_or(1) as u32;
                win32::click_mouse(btn, clicks);
            }
            "scroll" => {
                let amt = p.get("amount").and_then(|v| v.as_i64()).unwrap_or(-3) as i32;
                win32::scroll_mouse(amt);
            }
            "type_text" => {
                let txt = p.get("text").and_then(|v| v.as_str()).unwrap_or("");
                win32::type_text_unicode(txt);
            }
            "hotkey" => {
                if let Some(arr) = p.get("keys").and_then(|v| v.as_array()) {
                    let keys: Vec<String> = arr
                        .iter()
                        .filter_map(|v| v.as_str().map(String::from))
                        .collect();
                    win32::press_hotkey(&keys);
                }
            }
            _ => {}
        }
    }
}

fn organize_directory(dir: &Path) -> usize {
    let cats: HashMap<&str, &str> = HashMap::from([
        ("png", "Images"), ("jpg", "Images"), ("jpeg", "Images"), ("gif", "Images"), ("webp", "Images"), ("svg", "Images"),
        ("mp4", "Videos"), ("mkv", "Videos"), ("mov", "Videos"), ("avi", "Videos"), ("webm", "Videos"),
        ("mp3", "Audio"), ("wav", "Audio"), ("flac", "Audio"), ("ogg", "Audio"), ("m4a", "Audio"),
        ("pdf", "Documents"), ("doc", "Documents"), ("docx", "Documents"), ("txt", "Documents"), ("md", "Documents"), ("csv", "Documents"), ("xlsx", "Documents"), ("pptx", "Documents"),
        ("zip", "Archives"), ("rar", "Archives"), ("7z", "Archives"), ("tar", "Archives"), ("gz", "Archives"),
    ]);
    let mut moved = 0usize;
    let Ok(entries) = fs::read_dir(dir) else {
        return 0;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if let Ok(meta) = fs::symlink_metadata(&path) {
            if meta.file_type().is_symlink() || !meta.is_file() {
                continue;
            }
        }
        let Some(ext) = path.extension().and_then(|e| e.to_str()).map(|s| s.to_ascii_lowercase()) else {
            continue;
        };
        let Some(&folder_name) = cats.get(ext.as_str()) else {
            continue;
        };
        let dest_dir = dir.join(folder_name);
        if fs::create_dir_all(&dest_dir).is_ok() {
            if let Some(fname) = path.file_name() {
                let dest = dest_dir.join(fname);
                if !dest.exists() && fs::rename(&path, &dest).is_ok() {
                    moved += 1;
                }
            }
        }
    }
    moved
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn create_safe_text_file_blocks_ntfs_bypasses() {
        let dir = std::env::temp_dir().join(format!("vec_cf_{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&dir).unwrap();

        assert!(create_safe_text_file(&dir, "notes.txt", "hello").is_ok());
        assert!(create_safe_text_file(&dir, "evil.exe", "x").is_err());
        assert!(create_safe_text_file(&dir, "evil.bat.", "x").is_err());
        assert!(create_safe_text_file(&dir, "evil.ps1 ", "x").is_err());
        assert!(create_safe_text_file(&dir, "notes.txt::$DATA", "x").is_err());
        assert!(create_safe_text_file(&dir, "CON.txt", "x").is_err());
        assert!(create_safe_text_file(&dir, "..\\escape.txt", "x").is_err());

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn resolve_safe_user_folder_blocks_system_paths() {
        assert!(resolve_safe_user_folder("C:\\Windows").is_err());
        assert!(resolve_safe_user_folder("..").is_err());
    }
}
