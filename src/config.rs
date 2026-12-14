use serde::{Deserialize, Serialize};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

pub const APP_VERSION: &str = "1.0.0";

static SAVE_LOCK: Mutex<()> = Mutex::new(());

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PopupSizePreset {
    pub key: &'static str,
    pub label: &'static str,
    pub subtitle: &'static str,
    pub width: i32,
    pub browser_width: i32,
    pub height: i32,
}

pub const POPUP_SIZE_PRESETS: &[PopupSizePreset] = &[
    PopupSizePreset {
        key: "small",
        label: "Small",
        subtitle: "Compact (Default)",
        width: 392,
        browser_width: 480,
        height: 510,
    },
    PopupSizePreset {
        key: "medium",
        label: "Medium",
        subtitle: "Balanced",
        width: 460,
        browser_width: 580,
        height: 585,
    },
    PopupSizePreset {
        key: "big",
        label: "Big",
        subtitle: "Spacious",
        width: 540,
        browser_width: 700,
        height: 670,
    },
];

#[allow(dead_code)]
pub const TRANSITION_PRESETS: &[(i32, &str)] = &[
    (0, "Instant"),
    (160, "Fast"),
    (280, "Normal"),
    (420, "Smooth"),
    (600, "Slow"),
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ColorPalette {
    pub key: String,
    pub label: String,
    pub primary: String,
    pub mid: String,
    pub light: String,
    pub bubble: String,
    pub btn_fg: String,
    pub rgb: (u8, u8, u8),
}

pub fn preset_palettes() -> Vec<ColorPalette> {
    vec![
        ColorPalette {
            key: "blue".into(),
            label: "Blue".into(),
            primary: "#38BDF8".into(),
            mid: "#0EA5E9".into(),
            light: "#BAE6FD".into(),
            bubble: "#0C4A6E".into(),
            btn_fg: "#082F49".into(),
            rgb: (56, 189, 248),
        },
        ColorPalette {
            key: "green".into(),
            label: "Green".into(),
            primary: "#22C55E".into(),
            mid: "#16A34A".into(),
            light: "#BBF7D0".into(),
            bubble: "#14532D".into(),
            btn_fg: "#052E16".into(),
            rgb: (34, 197, 94),
        },
        ColorPalette {
            key: "purple".into(),
            label: "Purple".into(),
            primary: "#A855F7".into(),
            mid: "#9333EA".into(),
            light: "#E9D5FF".into(),
            bubble: "#4C1D95".into(),
            btn_fg: "#FFFFFF".into(),
            rgb: (168, 85, 247),
        },
        ColorPalette {
            key: "red".into(),
            label: "Red".into(),
            primary: "#EF4444".into(),
            mid: "#DC2626".into(),
            light: "#FECACA".into(),
            bubble: "#7F1D1D".into(),
            btn_fg: "#FFFFFF".into(),
            rgb: (239, 68, 68),
        },
        ColorPalette {
            key: "orange".into(),
            label: "Orange".into(),
            primary: "#F97316".into(),
            mid: "#EA580C".into(),
            light: "#FED7AA".into(),
            bubble: "#7C2D12".into(),
            btn_fg: "#FFFFFF".into(),
            rgb: (249, 115, 22),
        },
        ColorPalette {
            key: "yellow".into(),
            label: "Yellow".into(),
            primary: "#EAB308".into(),
            mid: "#CA8A04".into(),
            light: "#FEF08A".into(),
            bubble: "#713F12".into(),
            btn_fg: "#1C1917".into(),
            rgb: (234, 179, 8),
        },
        ColorPalette {
            key: "pink".into(),
            label: "Pink".into(),
            primary: "#EC4899".into(),
            mid: "#DB2777".into(),
            light: "#FBCFE8".into(),
            bubble: "#831843".into(),
            btn_fg: "#FFFFFF".into(),
            rgb: (236, 72, 153),
        },
        ColorPalette {
            key: "white".into(),
            label: "White".into(),
            primary: "#F8FAFC".into(),
            mid: "#CBD5E1".into(),
            light: "#FFFFFF".into(),
            bubble: "#334155".into(),
            btn_fg: "#0F172A".into(),
            rgb: (248, 250, 252),
        },
    ]
}

pub fn normalize_hex_color(raw: &str) -> Option<String> {
    let trimmed = raw.trim().trim_start_matches('#');
    let expanded = if trimmed.len() == 3 && trimmed.chars().all(|c| c.is_ascii_hexdigit()) {
        trimmed
            .chars()
            .flat_map(|c| [c, c])
            .collect::<String>()
    } else if trimmed.len() == 6 && trimmed.chars().all(|c| c.is_ascii_hexdigit()) {
        trimmed.to_string()
    } else {
        return None;
    };
    Some(format!("#{}", expanded.to_ascii_uppercase()))
}

pub fn build_custom_palette(hex_color: &str) -> Option<ColorPalette> {
    let norm = normalize_hex_color(hex_color)?;
    let r = u8::from_str_radix(&norm[1..3], 16).ok()?;
    let g = u8::from_str_radix(&norm[3..5], 16).ok()?;
    let b = u8::from_str_radix(&norm[5..7], 16).ok()?;

    let fmt_hex = |rv: f64, gv: f64, bv: f64| -> String {
        format!(
            "#{:02X}{:02X}{:02X}",
            rv.clamp(0.0, 255.0) as u8,
            gv.clamp(0.0, 255.0) as u8,
            bv.clamp(0.0, 255.0) as u8
        )
    };

    let mid = fmt_hex(r as f64 * 0.82, g as f64 * 0.82, b as f64 * 0.82);
    let light = fmt_hex(
        r as f64 + (255.0 - r as f64) * 0.62,
        g as f64 + (255.0 - g as f64) * 0.62,
        b as f64 + (255.0 - b as f64) * 0.62,
    );
    let bubble = fmt_hex(r as f64 * 0.34, g as f64 * 0.34, b as f64 * 0.34);
    let luminance = (0.299 * r as f64 + 0.587 * g as f64 + 0.114 * b as f64) / 255.0;
    let btn_fg = if luminance > 0.58 {
        "#0F172A".to_string()
    } else {
        "#FFFFFF".to_string()
    };

    Some(ColorPalette {
        key: "custom".into(),
        label: "Custom".into(),
        primary: norm,
        mid,
        light,
        bubble,
        btn_fg,
        rgb: (r, g, b),
    })
}

pub fn get_theme_palette(theme_name: &str, custom_hex: &str) -> ColorPalette {
    let key = theme_name.trim().to_ascii_lowercase();
    if key == "custom" && !custom_hex.trim().is_empty() {
        if let Some(p) = build_custom_palette(custom_hex) {
            return p;
        }
    }
    preset_palettes()
        .into_iter()
        .find(|p| p.key == key)
        .unwrap_or_else(|| preset_palettes().remove(0))
}

pub fn get_popup_size_preset(key: &str) -> &'static PopupSizePreset {
    let k = key.trim().to_ascii_lowercase();
    POPUP_SIZE_PRESETS
        .iter()
        .find(|p| p.key == k)
        .unwrap_or(&POPUP_SIZE_PRESETS[0])
}

/// Resolve Vector's portable data directory.
/// When running via `cargo run` from `target/debug` or `target/release`, walks up to repo root if `Cargo.toml` exists.
/// When running as a standalone `vector.exe`, uses the executable's own directory.
pub fn app_data_dir() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            // Dev layout: <repo>/target/(debug|release)/vector.exe
            if let Some(parent) = dir.parent() {
                if parent.file_name().and_then(|n| n.to_str()) == Some("target") {
                    if let Some(repo_root) = parent.parent() {
                        if repo_root.join("Cargo.toml").exists() {
                            return repo_root.to_path_buf();
                        }
                    }
                }
            }
            return dir.to_path_buf();
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

pub fn config_path() -> PathBuf {
    app_data_dir().join("config.json")
}

fn default_ai_mode() -> String {
    "hybrid".into()
}
fn default_true() -> bool {
    true
}
fn default_llm_provider() -> String {
    "ollama".into()
}
fn default_llm_url() -> String {
    "http://localhost:11434/api/chat".into()
}
fn default_llm_model() -> String {
    "llama3.2".into()
}
fn default_llm_timeout() -> f64 {
    180.0
}
fn default_ui_mode() -> String {
    "dark".into()
}
fn default_theme_color() -> String {
    "blue".into()
}
fn default_cursor_color() -> String {
    "#38BDF8".into()
}
fn default_cursor_accent() -> String {
    "#BAE6FD".into()
}
fn default_idle_hide_delay() -> i32 {
    1200
}
fn default_cursor_speed() -> f64 {
    1400.0
}
fn default_popup_size() -> String {
    "small".into()
}
fn default_transition_ms() -> i32 {
    280
}
fn default_hover_open() -> i32 {
    350
}
fn default_hover_close() -> i32 {
    360
}
fn default_hotkey() -> String {
    "ctrl+shift+a".into()
}
fn default_notif_volume() -> i32 {
    70
}
fn default_notif_sound() -> String {
    "chime".into()
}
fn default_record_duration() -> i32 {
    10
}
fn default_fps() -> i32 {
    12
}
fn default_replay_max_seconds() -> i32 {
    60
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AgentConfig {
    #[serde(default = "default_ai_mode")]
    pub ai_mode: String,
    #[serde(default = "default_true")]
    pub use_local_llm: bool,
    #[serde(default = "default_llm_provider")]
    pub llm_provider: String,
    #[serde(default = "default_llm_url")]
    pub llm_url: String,
    #[serde(default = "default_llm_model")]
    pub llm_model: String,
    #[serde(default)]
    pub llm_api_key: String,
    #[serde(default = "default_llm_timeout")]
    pub llm_timeout: f64,

    #[serde(default = "default_ui_mode")]
    pub ui_mode: String,
    #[serde(default = "default_theme_color")]
    pub theme_color: String,
    #[serde(default)]
    pub custom_color_hex: String,
    #[serde(default)]
    pub rgb_mode: bool,
    #[serde(default = "default_cursor_color")]
    pub cursor_color: String,
    #[serde(default = "default_cursor_accent")]
    pub cursor_accent: String,
    #[serde(default)]
    pub move_real_cursor: bool,
    #[serde(default = "default_true")]
    pub hide_on_idle: bool,
    #[serde(default = "default_idle_hide_delay")]
    pub idle_hide_delay_ms: i32,
    #[serde(default = "default_cursor_speed")]
    pub cursor_speed_px_per_sec: f64,

    #[serde(default = "default_popup_size")]
    pub popup_size: String,
    #[serde(default = "default_transition_ms")]
    pub transition_duration_ms: i32,
    #[serde(default = "default_hover_open")]
    pub hover_open_delay_ms: i32,
    #[serde(default = "default_hover_close")]
    pub hover_close_delay_ms: i32,
    #[serde(default = "default_true")]
    pub safe_mode: bool,
    #[serde(default = "default_hotkey")]
    pub global_hotkey: String,
    #[serde(default = "default_true")]
    pub track_clipboard: bool,
    #[serde(default)]
    pub use_text_labels: bool,
    #[serde(default = "default_notif_volume")]
    pub notif_volume: i32,
    #[serde(default = "default_notif_sound")]
    pub notif_sound: String,
    #[serde(default)]
    pub notif_sound_path: String,
    #[serde(default = "default_record_duration")]
    pub record_duration_sec: i32,
    #[serde(default = "default_fps")]
    pub record_fps: i32,
    #[serde(default = "default_true")]
    pub replay_buffer_enabled: bool,
    #[serde(default = "default_replay_max_seconds")]
    pub replay_max_seconds: i32,
    #[serde(default = "default_fps")]
    pub replay_fps: i32,
    #[serde(default)]
    pub start_with_windows: bool,
    #[serde(default)]
    pub disabled_plugins: Vec<String>,
}

impl Default for AgentConfig {
    fn default() -> Self {
        Self {
            ai_mode: default_ai_mode(),
            use_local_llm: true,
            llm_provider: default_llm_provider(),
            llm_url: default_llm_url(),
            llm_model: default_llm_model(),
            llm_api_key: String::new(),
            llm_timeout: default_llm_timeout(),
            ui_mode: default_ui_mode(),
            theme_color: default_theme_color(),
            custom_color_hex: String::new(),
            rgb_mode: false,
            cursor_color: default_cursor_color(),
            cursor_accent: default_cursor_accent(),
            move_real_cursor: false,
            hide_on_idle: true,
            idle_hide_delay_ms: default_idle_hide_delay(),
            cursor_speed_px_per_sec: default_cursor_speed(),
            popup_size: default_popup_size(),
            transition_duration_ms: default_transition_ms(),
            hover_open_delay_ms: default_hover_open(),
            hover_close_delay_ms: default_hover_close(),
            safe_mode: true,
            global_hotkey: default_hotkey(),
            track_clipboard: true,
            use_text_labels: false,
            notif_volume: default_notif_volume(),
            notif_sound: default_notif_sound(),
            notif_sound_path: String::new(),
            record_duration_sec: default_record_duration(),
            record_fps: default_fps(),
            replay_buffer_enabled: true,
            replay_max_seconds: default_replay_max_seconds(),
            replay_fps: default_fps(),
            start_with_windows: false,
            disabled_plugins: Vec::new(),
        }
    }
}

impl AgentConfig {
    pub fn apply_theme_color(&mut self, color_name: &str) {
        let key = color_name.trim().to_ascii_lowercase();
        if key == "custom" && !self.custom_color_hex.trim().is_empty() {
            if let Some(pal) = build_custom_palette(&self.custom_color_hex) {
                self.theme_color = "custom".into();
                self.cursor_color = pal.primary;
                self.cursor_accent = pal.light;
                return;
            }
        }
        let pal = get_theme_palette(&key, "");
        self.theme_color = pal.key;
        self.cursor_color = pal.primary;
        self.cursor_accent = pal.light;
    }

    #[allow(dead_code)]
    pub fn apply_custom_color(&mut self, hex_code: &str) -> bool {
        if let Some(norm) = normalize_hex_color(hex_code) {
            self.custom_color_hex = norm;
            self.apply_theme_color("custom");
            true
        } else {
            false
        }
    }

    pub fn get_palette(&self) -> ColorPalette {
        get_theme_palette(&self.theme_color, &self.custom_color_hex)
    }

    pub fn set_ai_mode(&mut self, mode: &str) {
        let m = match mode.trim().to_ascii_lowercase().as_str() {
            "python" | "local" | "offline" => "python",
            "hybrid" => "hybrid",
            "llm" => "llm",
            _ => {
                if self.use_local_llm {
                    "hybrid"
                } else {
                    "python"
                }
            }
        };
        self.ai_mode = m.to_string();
        self.use_local_llm = matches!(m, "hybrid" | "llm");
    }

    pub fn sanitize(&mut self) {
        let m = self.ai_mode.clone();
        self.set_ai_mode(&m);
        let tc = self.theme_color.clone();
        self.apply_theme_color(&tc);
        let ps = self.popup_size.trim().to_ascii_lowercase();
        self.popup_size = get_popup_size_preset(&ps).key.to_string();
        self.transition_duration_ms = self.transition_duration_ms.clamp(0, 1000);
        self.notif_volume = self.notif_volume.clamp(0, 100);
        self.replay_fps = self.replay_fps.clamp(1, 30);
        self.replay_max_seconds = self.replay_max_seconds.clamp(5, 300);
        self.record_fps = self.record_fps.clamp(1, 30);
        self.record_duration_sec = self.record_duration_sec.clamp(1, 300);
        if self.ui_mode != "light" {
            self.ui_mode = "dark".into();
        }
        if !self.llm_timeout.is_finite() || self.llm_timeout <= 0.0 {
            self.llm_timeout = 180.0;
        }
    }

    pub fn load_from(path: &Path) -> Self {
        if path.exists() {
            if let Ok(raw) = fs::read_to_string(path) {
                if let Ok(mut cfg) = serde_json::from_str::<AgentConfig>(&raw) {
                    cfg.sanitize();
                    return cfg;
                }
                // Preserve corrupt config.json before resetting
                let ts = SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .map(|d| d.as_secs())
                    .unwrap_or(0);
                let backup = path.with_file_name(format!("config.corrupt.{ts}.json"));
                let _ = fs::rename(path, backup);
            }
        }
        let cfg = AgentConfig::default();
        let _ = cfg.save_to(path);
        cfg
    }

    pub fn load() -> Self {
        Self::load_from(&config_path())
    }

    pub fn save_to(&self, path: &Path) -> std::io::Result<()> {
        let _guard = SAVE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        atomic_write_json(path, self)
    }

    pub fn save(&self) {
        let _ = self.save_to(&config_path());
    }
}

pub fn atomic_write_json<T: Serialize + ?Sized>(path: &Path, data: &T) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let payload = serde_json::to_string_pretty(data)
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e))?;
    let stem = path
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("vector");
    let nonce = uuid::Uuid::new_v4().simple().to_string();
    let tmp_path = path.with_file_name(format!(".{stem}_{}.tmp", &nonce[..8]));

    let write_res = (|| -> std::io::Result<()> {
        let mut f = fs::File::create(&tmp_path)?;
        f.write_all(payload.as_bytes())?;
        f.flush()?;
        f.sync_all()?;
        Ok(())
    })();

    if let Err(err) = write_res {
        let _ = fs::remove_file(&tmp_path);
        return Err(err);
    }

    // Windows atomic replace (rename over existing file requires remove fallback on older filesystems)
    if let Err(_) = fs::rename(&tmp_path, path) {
        let _ = fs::remove_file(path);
        if let Err(err) = fs::rename(&tmp_path, path) {
            let _ = fs::remove_file(&tmp_path);
            return Err(err);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hex_normalization_and_palette() {
        assert_eq!(normalize_hex_color("#0f8"), Some("#00FF88".into()));
        assert_eq!(normalize_hex_color("38bdf8"), Some("#38BDF8".into()));
        assert_eq!(normalize_hex_color("not-a-hex"), None);
        let pal = build_custom_palette("#38BDF8").unwrap();
        assert_eq!(pal.rgb, (56, 189, 248));
        assert_eq!(pal.btn_fg, "#0F172A");
    }

    #[test]
    fn config_roundtrip_and_corrupt_backup() {
        let dir = std::env::temp_dir().join(format!("vec_cfg_{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.json");

        let mut cfg = AgentConfig::default();
        cfg.theme_color = "purple".into();
        cfg.popup_size = "medium".into();
        cfg.transition_duration_ms = 9999; // should clamp
        cfg.sanitize();
        assert_eq!(cfg.transition_duration_ms, 1000);
        cfg.save_to(&path).unwrap();

        let loaded = AgentConfig::load_from(&path);
        assert_eq!(loaded.theme_color, "purple");
        assert_eq!(loaded.popup_size, "medium");

        // Corrupt file should be backed up instead of panicking
        fs::write(&path, "{broken json").unwrap();
        let recovered = AgentConfig::load_from(&path);
        assert_eq!(recovered.theme_color, "blue");
        let backups = fs::read_dir(&dir)
            .unwrap()
            .filter_map(|e| e.ok())
            .filter(|e| e.file_name().to_string_lossy().starts_with("config.corrupt."))
            .count();
        assert_eq!(backups, 1);

        let _ = fs::remove_dir_all(&dir);
    }
}
