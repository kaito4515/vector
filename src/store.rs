use crate::config::{app_data_dir, atomic_write_json};
use chrono::{Duration, Local, NaiveDateTime, Timelike};
use regex::Regex;
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClipItem {
    pub id: String,
    pub text: String,
    pub copied_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChatMessage {
    pub tag: String,
    pub text: String,
    pub timestamp: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NoteItem {
    pub id: String,
    pub content: String,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReminderItem {
    pub id: String,
    pub message: String,
    pub due_at: String, // YYYY-MM-DD HH:MM:SS
    #[serde(default)]
    pub triggered: bool,
    #[serde(default)]
    pub created_at: String,
}

impl ReminderItem {
    pub fn due_datetime(&self) -> Option<NaiveDateTime> {
        NaiveDateTime::parse_from_str(&self.due_at, "%Y-%m-%d %H:%M:%S").ok()
    }

    pub fn friendly_due(&self) -> String {
        let Some(dt) = self.due_datetime() else {
            return self.due_at.clone();
        };
        let now = Local::now().naive_local();
        if self.triggered {
            return format!("Done • {}", dt.format("%b %d, %I:%M %p"));
        }
        let delta = (dt - now).num_seconds();
        if delta <= 0 {
            return "Due now".into();
        }
        if dt.date() == now.date() {
            if delta < 60 {
                return format!("In {}s ({})", delta.max(1), dt.format("%I:%M:%S %p"));
            }
            if delta < 3600 {
                let mins = delta / 60;
                let secs = delta % 60;
                if secs > 0 && mins < 10 {
                    return format!("In {}m {}s ({})", mins, secs, dt.format("%I:%M:%S %p"));
                }
                return format!("In {}m ({})", mins, dt.format("%I:%M %p"));
            }
            return format!("Today, {}", dt.format("%I:%M %p"));
        }
        if dt.date() == now.date() + Duration::days(1) {
            return format!("Tomorrow, {}", dt.format("%I:%M %p"));
        }
        dt.format("%b %d, %I:%M %p").to_string()
    }
}

static RE_REL_TIME: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\b").unwrap()
});
static RE_COLON_TIME: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\d+:\d+").unwrap());
static RE_CLOCK_TIME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:(?:at|for)\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$").unwrap());

/// Parse flexible human time expressions like 'in 10m', '30s', '3:30 pm', '14:00', or '2026-11-28 15:00'.
pub fn parse_due_time(time_expr: &str) -> Option<NaiveDateTime> {
    let raw = time_expr.trim().to_ascii_lowercase();
    if raw.is_empty() {
        return None;
    }
    let now = Local::now().naive_local();

    // 1. Relative durations: "in 10m", "1h 30m", "45s"
    if !RE_COLON_TIME.is_match(&raw) {
        let mut total_secs = 0.0_f64;
        let mut matched = false;
        for cap in RE_REL_TIME.captures_iter(&raw) {
            matched = true;
            let val: f64 = cap[1].parse().ok()?;
            let unit = &cap[2];
            if unit.starts_with('s') {
                total_secs += val;
            } else if unit.starts_with('m') {
                total_secs += val * 60.0;
            } else if unit.starts_with('h') {
                total_secs += val * 3600.0;
            } else if unit.starts_with('d') {
                total_secs += val * 86400.0;
            }
        }
        if matched && total_secs > 0.0 {
            let max_secs = 10.0 * 365.0 * 86400.0;
            if !total_secs.is_finite() || total_secs > max_secs {
                return None;
            }
            return Some(now + Duration::seconds(total_secs.round() as i64));
        }
    }

    // 2. Full ISO-ish date + time
    for fmt in ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"] {
        if let Ok(dt) = NaiveDateTime::parse_from_str(&raw, fmt) {
            return Some(dt);
        }
    }

    // 3. Clock time: "3:30 pm", "3pm", "14:30", "at 9:15am"
    if let Some(cap) = RE_CLOCK_TIME.captures(&raw) {
        let mut hour: u32 = cap[1].parse().ok()?;
        let minute: u32 = cap.get(2).and_then(|m| m.as_str().parse().ok()).unwrap_or(0);
        let ampm = cap.get(3).map(|m| m.as_str());
        if minute > 59 {
            return None;
        }
        if let Some(ap) = ampm {
            if !(1..=12).contains(&hour) {
                return None;
            }
            if ap == "pm" && hour != 12 {
                hour += 12;
            } else if ap == "am" && hour == 12 {
                hour = 0;
            }
        } else if hour > 23 {
            return None;
        }
        let mut target = now
            .with_hour(hour)?
            .with_minute(minute)?
            .with_second(0)?
            .with_nanosecond(0)?;
        if target <= now {
            target += Duration::days(1);
        }
        return Some(target);
    }

    None
}

fn safe_load_items<T: DeserializeOwned>(path: &Path) -> Vec<T> {
    let Ok(raw) = fs::read_to_string(path) else {
        return Vec::new();
    };
    let Ok(serde_json::Value::Array(arr)) = serde_json::from_str(&raw) else {
        return Vec::new();
    };
    arr.into_iter()
        .filter_map(|v| serde_json::from_value::<T>(v).ok())
        .collect()
}

struct StoreInner {
    notes: Vec<NoteItem>,
    reminders: Vec<ReminderItem>,
    clips: Vec<ClipItem>,
    chat: Vec<ChatMessage>,
}

pub struct LocalStore {
    data_dir: PathBuf,
    inner: Mutex<StoreInner>,
}

impl LocalStore {
    pub fn open_default() -> Self {
        Self::open_in(app_data_dir())
    }

    pub fn open_in(data_dir: PathBuf) -> Self {
        let notes = safe_load_items(&data_dir.join("notes.json"));
        let reminders = safe_load_items(&data_dir.join("reminders.json"));
        let clips = safe_load_items(&data_dir.join("clipboard_history.json"));
        let chat = safe_load_items(&data_dir.join("chat_history.json"));
        Self {
            data_dir,
            inner: Mutex::new(StoreInner {
                notes,
                reminders,
                clips,
                chat,
            }),
        }
    }

    fn short_id() -> String {
        uuid::Uuid::new_v4().simple().to_string()[..8].to_string()
    }

    // --- Notes ---

    pub fn add_note(&self, content: &str) -> NoteItem {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let item = NoteItem {
            id: Self::short_id(),
            content: content.trim().to_string(),
            created_at: Local::now().format("%Y-%m-%d %H:%M").to_string(),
        };
        g.notes.push(item.clone());
        let _ = atomic_write_json(&self.data_dir.join("notes.json"), &g.notes);
        item
    }

    pub fn list_notes(&self) -> Vec<NoteItem> {
        self.inner
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .notes
            .clone()
    }

    #[allow(dead_code)]
    pub fn delete_note(&self, index_1based: usize) -> Option<NoteItem> {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        if index_1based >= 1 && index_1based <= g.notes.len() {
            let removed = g.notes.remove(index_1based - 1);
            let _ = atomic_write_json(&self.data_dir.join("notes.json"), &g.notes);
            Some(removed)
        } else {
            None
        }
    }

    // --- Reminders ---

    pub fn add_reminder(&self, message: &str, due_dt: NaiveDateTime) -> ReminderItem {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let item = ReminderItem {
            id: Self::short_id(),
            message: message.trim().to_string(),
            due_at: due_dt.format("%Y-%m-%d %H:%M:%S").to_string(),
            triggered: false,
            created_at: Local::now().format("%Y-%m-%d %H:%M").to_string(),
        };
        g.reminders.push(item.clone());
        g.reminders
            .sort_by(|a, b| a.triggered.cmp(&b.triggered).then(a.due_at.cmp(&b.due_at)));
        let _ = atomic_write_json(&self.data_dir.join("reminders.json"), &g.reminders);
        item
    }

    pub fn list_reminders(&self) -> Vec<ReminderItem> {
        let g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let mut items = g.reminders.clone();
        items.sort_by(|a, b| a.triggered.cmp(&b.triggered).then(a.due_at.cmp(&b.due_at)));
        items
    }

    #[allow(dead_code)]
    pub fn update_reminder(
        &self,
        rem_id: &str,
        message: Option<&str>,
        due_dt: Option<NaiveDateTime>,
    ) -> Option<ReminderItem> {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let now = Local::now().naive_local();
        let mut updated = None;
        for r in &mut g.reminders {
            if r.id == rem_id {
                if let Some(m) = message {
                    if !m.trim().is_empty() {
                        r.message = m.trim().to_string();
                    }
                }
                if let Some(dt) = due_dt {
                    r.due_at = dt.format("%Y-%m-%d %H:%M:%S").to_string();
                    r.triggered = dt <= now;
                }
                updated = Some(r.clone());
                break;
            }
        }
        if updated.is_some() {
            g.reminders
                .sort_by(|a, b| a.triggered.cmp(&b.triggered).then(a.due_at.cmp(&b.due_at)));
            let _ = atomic_write_json(&self.data_dir.join("reminders.json"), &g.reminders);
        }
        updated
    }

    pub fn delete_reminder(&self, rem_id: &str) -> bool {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let before = g.reminders.len();
        g.reminders.retain(|r| r.id != rem_id);
        if g.reminders.len() != before {
            let _ = atomic_write_json(&self.data_dir.join("reminders.json"), &g.reminders);
            true
        } else {
            false
        }
    }

    pub fn pop_due_reminders(&self) -> Vec<ReminderItem> {
        let now = Local::now().naive_local();
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let mut due = Vec::new();
        for r in &mut g.reminders {
            if !r.triggered {
                if let Some(dt) = r.due_datetime() {
                    if dt <= now {
                        r.triggered = true;
                        due.push(r.clone());
                    }
                }
            }
        }
        if !due.is_empty() {
            let _ = atomic_write_json(&self.data_dir.join("reminders.json"), &g.reminders);
        }
        due
    }

    // --- Clipboard ---

    pub fn add_clip(&self, text: &str, max_items: usize) -> Option<ClipItem> {
        let cleaned = text.trim();
        if cleaned.is_empty() || cleaned.len() > 8000 {
            return None;
        }
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        if g.clips.first().map(|c| c.text.as_str()) == Some(cleaned) {
            return None;
        }
        g.clips.retain(|c| c.text != cleaned);
        let item = ClipItem {
            id: Self::short_id(),
            text: cleaned.to_string(),
            copied_at: Local::now().format("%I:%M %p").to_string(),
        };
        g.clips.insert(0, item.clone());
        g.clips.truncate(max_items);
        let _ = atomic_write_json(&self.data_dir.join("clipboard_history.json"), &g.clips);
        Some(item)
    }

    pub fn list_clips(&self) -> Vec<ClipItem> {
        self.inner
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clips
            .clone()
    }

    pub fn delete_clip(&self, clip_id: &str) -> bool {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let before = g.clips.len();
        g.clips.retain(|c| c.id != clip_id);
        if g.clips.len() != before {
            let _ = atomic_write_json(&self.data_dir.join("clipboard_history.json"), &g.clips);
            true
        } else {
            false
        }
    }

    pub fn clear_clips(&self) {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        g.clips.clear();
        let _ = atomic_write_json(&self.data_dir.join("clipboard_history.json"), &g.clips);
    }

    // --- Chat History ---

    pub fn add_chat(&self, tag: &str, text: &str, max_messages: usize) -> ChatMessage {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let msg = ChatMessage {
            tag: tag.to_string(),
            text: text.to_string(),
            timestamp: Local::now().format("%Y-%m-%d %H:%M").to_string(),
        };
        g.chat.push(msg.clone());
        if g.chat.len() > max_messages {
            let drop_n = g.chat.len() - max_messages;
            g.chat.drain(0..drop_n);
        }
        let _ = atomic_write_json(&self.data_dir.join("chat_history.json"), &g.chat);
        msg
    }

    pub fn list_chat(&self) -> Vec<ChatMessage> {
        self.inner
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .chat
            .clone()
    }

    pub fn clear_chat(&self) {
        let mut g = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        g.chat.clear();
        let _ = atomic_write_json(&self.data_dir.join("chat_history.json"), &g.chat);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_due_time_handles_relative_clock_and_overflow() {
        assert!(parse_due_time("in 10m").is_some());
        assert!(parse_due_time("1h 30m").is_some());
        assert!(parse_due_time("3:30 pm").is_some());
        assert!(parse_due_time("2027-01-15 14:30").is_some());
        assert!(parse_due_time("999999999 days").is_none());
        assert!(parse_due_time("25:99").is_none());
    }

    #[test]
    fn store_crud_roundtrip() {
        let dir = std::env::temp_dir().join(format!("vec_store_{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&dir).unwrap();
        let store = LocalStore::open_in(dir.clone());

        store.add_note("Buy milk");
        assert_eq!(store.list_notes().len(), 1);
        assert!(store.delete_note(1).is_some());
        assert!(store.list_notes().is_empty());

        let clip = store.add_clip("hello world", 25).unwrap();
        assert!(store.add_clip("hello world", 25).is_none()); // dedup
        assert!(store.delete_clip(&clip.id));

        let due = Local::now().naive_local() - Duration::seconds(5);
        store.add_reminder("Stand up", due);
        let popped = store.pop_due_reminders();
        assert_eq!(popped.len(), 1);
        assert_eq!(popped[0].message, "Stand up");

        let _ = fs::remove_dir_all(&dir);
    }
}
