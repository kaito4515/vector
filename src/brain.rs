use crate::config::AgentConfig;
use crate::llm::{call_llm_chat, get_provider_label, LlmMessage};
use crate::plugins::PluginManager;
use crate::web_scraper::{extract_json_object, is_safe_public_url};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{HashMap, VecDeque};
use std::sync::{LazyLock, Mutex};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ActionStep {
    pub action: String,
    pub params: Value,
    pub description: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SlashCommandDef {
    pub command: &'static str,
    pub takes_arg: bool,
    pub usage: &'static str,
}

pub const SLASH_COMMANDS: &[SlashCommandDef] = &[
    SlashCommandDef { command: "/help", takes_arg: false, usage: "Show available commands" },
    SlashCommandDef { command: "/open", takes_arg: true, usage: "<app or website>  (launch app or URL)" },
    SlashCommandDef { command: "/close", takes_arg: true, usage: "<app>  (close running application)" },
    SlashCommandDef { command: "/browser", takes_arg: true, usage: "[url or query]  (open built-in Chromium tab)" },
    SlashCommandDef { command: "/search", takes_arg: true, usage: "<query>  (live web research)" },
    SlashCommandDef { command: "/speedtest", takes_arg: false, usage: "Run internet speed test (Ping/Down/Up)" },
    SlashCommandDef { command: "/screenshot", takes_arg: false, usage: "Save a lossless PNG screenshot" },
    SlashCommandDef { command: "/record", takes_arg: true, usage: "[seconds]  (record H.264+AAC MP4)" },
    SlashCommandDef { command: "/replay", takes_arg: true, usage: "[seconds]  (save last N seconds from replay buffer)" },
    SlashCommandDef { command: "/note", takes_arg: true, usage: "<text>  (save a quick local note)" },
    SlashCommandDef { command: "/notes", takes_arg: false, usage: "List saved notes" },
    SlashCommandDef { command: "/remind", takes_arg: true, usage: "<time> <message>  (e.g. /remind 10m Stretch)" },
    SlashCommandDef { command: "/reminders", takes_arg: false, usage: "List active reminders" },
    SlashCommandDef { command: "/timer", takes_arg: true, usage: "<duration> [label]  (e.g. /timer 5m Tea)" },
    SlashCommandDef { command: "/clip", takes_arg: true, usage: "<text>  (copy text to clipboard)" },
    SlashCommandDef { command: "/calc", takes_arg: true, usage: "<expression>  (e.g. /calc (12+8)*3)" },
    SlashCommandDef { command: "/stats", takes_arg: false, usage: "Show CPU, RAM, Disk, Battery & Uptime" },
    SlashCommandDef { command: "/vol", takes_arg: true, usage: "<up|down|mute>  (adjust system volume)" },
    SlashCommandDef { command: "/mute", takes_arg: false, usage: "Toggle system audio mute" },
    SlashCommandDef { command: "/media", takes_arg: true, usage: "<play|pause|next|prev>  (media controls)" },
    SlashCommandDef { command: "/snap", takes_arg: true, usage: "<left|right|max|min>  (snap active window)" },
    SlashCommandDef { command: "/focus", takes_arg: true, usage: "<window title>  (switch to window)" },
    SlashCommandDef { command: "/windows", takes_arg: false, usage: "List open visible windows" },
    SlashCommandDef { command: "/create", takes_arg: true, usage: "<filename> [content]  (create safe text file)" },
    SlashCommandDef { command: "/files", takes_arg: true, usage: "[desktop|downloads|documents]  (list files)" },
    SlashCommandDef { command: "/organize", takes_arg: true, usage: "<downloads|desktop>  (sort files by type)" },
    SlashCommandDef { command: "/lock", takes_arg: false, usage: "Lock Windows workstation" },
    SlashCommandDef { command: "/plugins", takes_arg: false, usage: "List loaded custom Rhai plugins" },
    SlashCommandDef { command: "/reload", takes_arg: false, usage: "Hot-reload plugins from plugins/" },
    SlashCommandDef { command: "/update", takes_arg: false, usage: "Check & apply Vector updates from GitHub" },
    SlashCommandDef { command: "/clear", takes_arg: false, usage: "Clear chat history & memory" },
    SlashCommandDef { command: "/stop", takes_arg: false, usage: "Stop active AI task / speedtest / recording" },
    SlashCommandDef { command: "/exit", takes_arg: false, usage: "Quit Vector cleanly" },
];

const ALLOWED_LLM_ACTIONS: &[&str] = &[
    "open_app",
    "open_url",
    "open_browser",
    "web_research",
    "click",
    "scroll",
    "type_text",
    "hotkey",
    "volume",
    "media",
    "snap_window",
    "focus_window",
    "list_windows",
    "screenshot",
    "record_screen",
    "save_replay",
    "add_note",
    "list_notes",
    "add_reminder",
    "list_reminders",
    "timer",
    "system_stats",
    "copy_text",
    "calculate",
    "create_file",
    "list_files",
    "speedtest",
    "reply",
];

static APP_ALIASES: LazyLock<HashMap<&'static str, (&'static str, &'static str)>> = LazyLock::new(|| {
    HashMap::from([
        ("explorer", ("explorer.exe", "File Explorer")),
        ("files", ("explorer.exe", "File Explorer")),
        ("file explorer", ("explorer.exe", "File Explorer")),
        ("notepad", ("notepad.exe", "Notepad")),
        ("text editor", ("notepad.exe", "Notepad")),
        ("calculator", ("calc.exe", "Calculator")),
        ("calc", ("calc.exe", "Calculator")),
        ("paint", ("mspaint.exe", "Paint")),
        ("mspaint", ("mspaint.exe", "Paint")),
        ("cmd", ("cmd.exe", "Command Prompt")),
        ("command prompt", ("cmd.exe", "Command Prompt")),
        ("terminal", ("powershell.exe", "PowerShell")),
        ("powershell", ("powershell.exe", "PowerShell")),
        ("task manager", ("taskmgr.exe", "Task Manager")),
        ("taskmgr", ("taskmgr.exe", "Task Manager")),
        ("settings", ("ms-settings:", "Windows Settings")),
        ("windows settings", ("ms-settings:", "Windows Settings")),
        ("control panel", ("control.exe", "Control Panel")),
        ("snipping tool", ("snippingtool.exe", "Snipping Tool")),
        ("chrome", ("chrome", "Chrome")),
        ("google chrome", ("chrome", "Chrome")),
        ("edge", ("msedge", "Microsoft Edge")),
        ("firefox", ("firefox", "Firefox")),
        ("vscode", ("code", "VS Code")),
        ("vs code", ("code", "VS Code")),
        ("spotify", ("spotify", "Spotify")),
        ("music", ("spotify", "Spotify")),
        ("discord", ("discord", "Discord")),
        ("steam", ("steam", "Steam")),
    ])
});

static TRUSTED_WEBSITES: LazyLock<HashMap<&'static str, &'static str>> = LazyLock::new(|| {
    HashMap::from([
        ("youtube", "https://www.youtube.com"),
        ("yt", "https://www.youtube.com"),
        ("google", "https://www.google.com"),
        ("gmail", "https://mail.google.com"),
        ("drive", "https://drive.google.com"),
        ("google drive", "https://drive.google.com"),
        ("docs", "https://docs.google.com"),
        ("google docs", "https://docs.google.com"),
        ("github", "https://github.com"),
        ("reddit", "https://www.reddit.com"),
        ("twitter", "https://x.com"),
        ("x", "https://x.com"),
        ("twitch", "https://www.twitch.tv"),
        ("netflix", "https://www.netflix.com"),
        ("wikipedia", "https://www.wikipedia.org"),
        ("wiki", "https://www.wikipedia.org"),
        ("chatgpt", "https://chatgpt.com"),
        ("claude", "https://claude.ai"),
        ("amazon", "https://www.amazon.com"),
        ("instagram", "https://www.instagram.com"),
        ("tiktok", "https://www.tiktok.com"),
        ("linkedin", "https://www.linkedin.com"),
        ("stackoverflow", "https://stackoverflow.com"),
        ("bing", "https://www.bing.com"),
        ("duckduckgo", "https://duckduckgo.com"),
    ])
});

static RE_MATH_EXPR: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^[0-9\s\.\+\-\*/\^\(\)%]+$").unwrap());
static RE_ISO_DATE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^\d{4}-\d{2}-\d{2}$").unwrap());
static RE_PREFIX: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)^(?:hey\s+|yo\s+|hi\s+|ok\s+|okay\s+|please\s+|pls\s+|plz\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+)?(?:vector[\s,!:]+)?(?:please\s+|pls\s+|plz\s+|can\s+you\s+|could\s+you\s+)?").unwrap()
});
static RE_RECORD_SEC: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)(\d+)\s*(?:s|sec|secs|second|seconds)?").unwrap());

pub fn normalize_browser_target(raw: &str) -> String {
    let t = raw.trim();
    if t.is_empty() {
        return String::new();
    }
    let lower = t.to_ascii_lowercase();
    if let Some(&url) = TRUSTED_WEBSITES.get(lower.as_str()) {
        return url.to_string();
    }
    if lower.starts_with("http://") || lower.starts_with("https://") {
        if is_safe_public_url(t, false) {
            return t.to_string();
        }
        return String::new();
    }
    if !t.contains(' ') && t.contains('.') && !t.contains(':') {
        let candidate = format!("https://{t}");
        if is_safe_public_url(&candidate, false) {
            return candidate;
        }
    }
    let q: String = url::form_urlencoded::byte_serialize(t.as_bytes()).collect();
    format!("https://www.google.com/search?q={q}")
}

/// Safe recursive-descent math evaluator (+, -, *, /, ^, parentheses). No eval, exponent clamped to prevent DoS.
pub fn safe_eval_math(expr: &str) -> Result<f64, String> {
    let clean = expr.replace(' ', "");
    if clean.is_empty() || clean.len() > 160 || RE_ISO_DATE.is_match(&clean) {
        return Err("Not a valid math expression.".into());
    }
    if !RE_MATH_EXPR.is_match(&clean) {
        return Err("Unsupported characters in math expression.".into());
    }
    let bytes = clean.as_bytes();
    let mut pos = 0usize;
    let val = parse_add_sub(bytes, &mut pos, 0)?;
    if pos != bytes.len() || !val.is_finite() {
        return Err("Invalid or non-finite math result.".into());
    }
    Ok(val)
}

fn parse_add_sub(b: &[u8], pos: &mut usize, depth: usize) -> Result<f64, String> {
    if depth > 32 {
        return Err("Expression too deeply nested.".into());
    }
    let mut lhs = parse_mul_div(b, pos, depth + 1)?;
    while *pos < b.len() {
        match b[*pos] {
            b'+' => {
                *pos += 1;
                lhs += parse_mul_div(b, pos, depth + 1)?;
            }
            b'-' => {
                *pos += 1;
                lhs -= parse_mul_div(b, pos, depth + 1)?;
            }
            _ => break,
        }
    }
    Ok(lhs)
}

fn parse_mul_div(b: &[u8], pos: &mut usize, depth: usize) -> Result<f64, String> {
    let mut lhs = parse_pow(b, pos, depth + 1)?;
    while *pos < b.len() {
        match b[*pos] {
            b'*' => {
                *pos += 1;
                lhs *= parse_pow(b, pos, depth + 1)?;
            }
            b'/' => {
                *pos += 1;
                let rhs = parse_pow(b, pos, depth + 1)?;
                if rhs == 0.0 {
                    return Err("Division by zero.".into());
                }
                lhs /= rhs;
            }
            b'%' => {
                *pos += 1;
                let rhs = parse_pow(b, pos, depth + 1)?;
                if rhs == 0.0 {
                    return Err("Modulo by zero.".into());
                }
                lhs %= rhs;
            }
            _ => break,
        }
    }
    Ok(lhs)
}

fn parse_pow(b: &[u8], pos: &mut usize, depth: usize) -> Result<f64, String> {
    let base = parse_unary(b, pos, depth + 1)?;
    if *pos < b.len() && b[*pos] == b'^' {
        *pos += 1;
        let exp = parse_pow(b, pos, depth + 1)?;
        if exp.abs() > 1000.0 {
            return Err("Exponent too large (max 1000).".into());
        }
        let r = base.powf(exp);
        if !r.is_finite() {
            return Err("Result overflowed.".into());
        }
        return Ok(r);
    }
    Ok(base)
}

fn parse_unary(b: &[u8], pos: &mut usize, depth: usize) -> Result<f64, String> {
    if *pos < b.len() && b[*pos] == b'-' {
        *pos += 1;
        return Ok(-parse_unary(b, pos, depth + 1)?);
    }
    if *pos < b.len() && b[*pos] == b'+' {
        *pos += 1;
        return parse_unary(b, pos, depth + 1);
    }
    parse_primary(b, pos, depth + 1)
}

fn parse_primary(b: &[u8], pos: &mut usize, depth: usize) -> Result<f64, String> {
    if *pos >= b.len() {
        return Err("Unexpected end of expression.".into());
    }
    if b[*pos] == b'(' {
        *pos += 1;
        let val = parse_add_sub(b, pos, depth + 1)?;
        if *pos >= b.len() || b[*pos] != b')' {
            return Err("Mismatched parentheses.".into());
        }
        *pos += 1;
        return Ok(val);
    }
    let start = *pos;
    while *pos < b.len() && (b[*pos].is_ascii_digit() || b[*pos] == b'.') {
        *pos += 1;
    }
    if *pos == start {
        return Err("Expected number.".into());
    }
    let s = std::str::from_utf8(&b[start..*pos]).map_err(|_| "Invalid UTF-8")?;
    s.parse::<f64>().map_err(|_| "Invalid number".into())
}

pub struct AgentBrain {
    history: Mutex<VecDeque<LlmMessage>>,
}

impl AgentBrain {
    pub fn new() -> Self {
        Self {
            history: Mutex::new(VecDeque::with_capacity(20)),
        }
    }

    pub fn remember_turn(&self, role: &str, text: &str) {
        let trimmed = text.trim();
        if trimmed.is_empty() {
            return;
        }
        let mut h = self.history.lock().unwrap_or_else(|e| e.into_inner());
        h.push_back(LlmMessage {
            role: role.to_string(),
            content: trimmed.chars().take(1800).collect(),
        });
        while h.len() > 16 {
            h.pop_front();
        }
    }

    pub fn clear_turns(&self) {
        self.history.lock().unwrap_or_else(|e| e.into_inner()).clear();
    }

    /// Deterministic instant planner (zero LLM calls). Used for both Offline mode and concurrent fast commands while AI thinks!
    pub fn plan_instant_only(
        &self,
        user_input: &str,
        plugins: &PluginManager,
    ) -> Option<(Vec<ActionStep>, &'static str)> {
        let trimmed = user_input.trim();
        if trimmed.is_empty() {
            return None;
        }

        // 1. Slash commands (always deterministic)
        if trimmed.starts_with('/') {
            return Some((self.parse_slash_command(trimmed, plugins), "local"));
        }

        // 2. Deterministic natural-language rules
        let steps = self.parse_rule_based(trimmed);
        if !steps.is_empty() {
            return Some((steps, "local"));
        }

        None
    }

    /// Full planner supporting "python" (Local-Only), "hybrid" (Default), and "llm" (Full LLM) modes.
    pub fn plan(
        &self,
        user_input: &str,
        config: &AgentConfig,
        plugins: &PluginManager,
    ) -> (Vec<ActionStep>, String) {
        let trimmed = user_input.trim();
        if trimmed.is_empty() {
            return (Vec::new(), "local".into());
        }

        let mode = config.ai_mode.as_str();

        // Slash commands always run deterministically in every mode
        if trimmed.starts_with('/') {
            return (self.parse_slash_command(trimmed, plugins), "local".into());
        }

        // In Local-Only ("python") or Hybrid mode, deterministic desktop commands take priority
        if mode != "llm" {
            let rule_steps = self.parse_rule_based(trimmed);
            if !rule_steps.is_empty() {
                return (rule_steps, "local".into());
            }
        }

        if mode == "python" {
            let reply = Self::offline_conversational_reply(trimmed);
            return (
                vec![ActionStep {
                    action: "reply".into(),
                    params: json!({ "text": reply }),
                    description: "Offline reply".into(),
                }],
                "local".into(),
            );
        }

        // Full LLM mode: ask LLM to plan safe actions OR chat reply
        if mode == "llm" {
            if let Some(steps) = self.try_llm_action_plan(trimmed, config) {
                return (steps, get_provider_label(&config.llm_provider));
            }
        }

        // Conversational LLM chat (with honest "I don't know" -> automatic live web research fallback!)
        match self.try_llm_chat(trimmed, config) {
            Ok(reply) => {
                if Self::is_uncertain_reply(&reply) {
                    return (
                        vec![ActionStep {
                            action: "web_research".into(),
                            params: json!({ "query": trimmed }),
                            description: format!("Researching '{trimmed}' online"),
                        }],
                        "web".into(),
                    );
                }
                (
                    vec![ActionStep {
                        action: "reply".into(),
                        params: json!({ "text": reply }),
                        description: "AI response".into(),
                    }],
                    get_provider_label(&config.llm_provider),
                )
            }
            Err(err) => {
                let fallback = format!(
                    "Could not reach {} ({err}).\nTip: Start Ollama / your configured provider in Settings, or switch AI Mode to Local Only for instant offline desktop commands.",
                    get_provider_label(&config.llm_provider)
                );
                (
                    vec![ActionStep {
                        action: "reply".into(),
                        params: json!({ "text": fallback }),
                        description: "LLM unreachable".into(),
                    }],
                    "local".into(),
                )
            }
        }
    }

    fn parse_slash_command(&self, raw: &str, plugins: &PluginManager) -> Vec<ActionStep> {
        let mut parts = raw.splitn(2, char::is_whitespace);
        let cmd = parts.next().unwrap_or("").to_ascii_lowercase();
        let arg = parts.next().unwrap_or("").trim();

        // Check custom Rhai plugins first if not a built-in command
        if !SLASH_COMMANDS.iter().any(|c| c.command == cmd) && plugins.has_command(&cmd) {
            return vec![ActionStep {
                action: "run_plugin".into(),
                params: json!({ "command": cmd, "arg": arg }),
                description: format!("Run plugin {cmd}"),
            }];
        }

        match cmd.as_str() {
            "/help" => {
                let mut lines = vec!["Vector Commands:".to_string()];
                for c in SLASH_COMMANDS {
                    lines.push(format!("• {} — {}", c.command, c.usage));
                }
                let pcmds = plugins.list_commands();
                if !pcmds.is_empty() {
                    lines.push("\nPlugin Commands:".into());
                    for p in pcmds {
                        lines.push(format!("• {} — {}", p.command, p.usage));
                    }
                }
                vec![reply_step(lines.join("\n"))]
            }
            "/open" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /open <app or website>".into())];
                }
                self.make_open_step(arg)
            }
            "/close" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /close <app name>".into())];
                }
                vec![ActionStep {
                    action: "close_app".into(),
                    params: json!({ "app": arg }),
                    description: format!("Close {arg}"),
                }]
            }
            "/browser" | "/web" => vec![ActionStep {
                action: "open_browser".into(),
                params: json!({ "target": arg }),
                description: if arg.is_empty() {
                    "Open Vector Browser".into()
                } else {
                    format!("Open '{arg}' in Vector Browser")
                },
            }],
            "/search" | "/google" | "/research" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /search <query>".into())];
                }
                vec![ActionStep {
                    action: "web_research".into(),
                    params: json!({ "query": arg }),
                    description: format!("Research '{arg}'"),
                }]
            }
            "/speedtest" | "/speed" => vec![ActionStep {
                action: "speedtest".into(),
                params: json!({}),
                description: "Run internet speed test".into(),
            }],
            "/screenshot" | "/ss" => vec![ActionStep {
                action: "screenshot".into(),
                params: json!({}),
                description: "Capture screenshot".into(),
            }],
            "/record" | "/rec" => {
                let secs = RE_RECORD_SEC
                    .captures(arg)
                    .and_then(|c| c[1].parse::<u32>().ok())
                    .unwrap_or(0);
                vec![ActionStep {
                    action: "record_screen".into(),
                    params: json!({ "seconds": secs }),
                    description: "Record screen MP4".into(),
                }]
            }
            "/replay" => {
                let secs = RE_RECORD_SEC
                    .captures(arg)
                    .and_then(|c| c[1].parse::<u32>().ok())
                    .unwrap_or(15);
                vec![ActionStep {
                    action: "save_replay".into(),
                    params: json!({ "seconds": secs }),
                    description: format!("Save last {secs}s replay"),
                }]
            }
            "/note" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /note <text>".into())];
                }
                vec![ActionStep {
                    action: "add_note".into(),
                    params: json!({ "content": arg }),
                    description: "Save note".into(),
                }]
            }
            "/notes" => vec![ActionStep {
                action: "list_notes".into(),
                params: json!({}),
                description: "List notes".into(),
            }],
            "/remind" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /remind <time> <message> (e.g. /remind 10m Stretch)".into())];
                }
                let mut sp = arg.splitn(2, char::is_whitespace);
                let time_expr = sp.next().unwrap_or("");
                let msg = sp.next().unwrap_or("Reminder").trim();
                vec![ActionStep {
                    action: "add_reminder".into(),
                    params: json!({ "time": time_expr, "message": if msg.is_empty() { "Reminder" } else { msg } }),
                    description: "Add reminder".into(),
                }]
            }
            "/reminders" => vec![ActionStep {
                action: "list_reminders".into(),
                params: json!({}),
                description: "List reminders".into(),
            }],
            "/timer" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /timer <duration> [label] (e.g. /timer 5m Tea)".into())];
                }
                let mut sp = arg.splitn(2, char::is_whitespace);
                let dur = sp.next().unwrap_or("");
                let label = sp.next().unwrap_or("Timer").trim();
                vec![ActionStep {
                    action: "timer".into(),
                    params: json!({ "duration": dur, "label": if label.is_empty() { "Timer" } else { label } }),
                    description: format!("Start timer ({dur})"),
                }]
            }
            "/clip" | "/copy" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /clip <text>".into())];
                }
                vec![ActionStep {
                    action: "copy_text".into(),
                    params: json!({ "text": arg }),
                    description: "Copy to clipboard".into(),
                }]
            }
            "/calc" | "/math" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /calc <expression>".into())];
                }
                vec![ActionStep {
                    action: "calculate".into(),
                    params: json!({ "expr": arg }),
                    description: format!("Calculate {arg}"),
                }]
            }
            "/stats" | "/sys" => vec![ActionStep {
                action: "system_stats".into(),
                params: json!({}),
                description: "Read system stats".into(),
            }],
            "/vol" | "/volume" => {
                let dir = if arg.is_empty() { "mute" } else { arg };
                vec![ActionStep {
                    action: "volume".into(),
                    params: json!({ "direction": dir, "steps": 5 }),
                    description: format!("Volume {dir}"),
                }]
            }
            "/mute" => vec![ActionStep {
                action: "volume".into(),
                params: json!({ "direction": "mute", "steps": 1 }),
                description: "Toggle mute".into(),
            }],
            "/media" => {
                let act = if arg.is_empty() { "play_pause" } else { arg };
                vec![ActionStep {
                    action: "media".into(),
                    params: json!({ "command": act }),
                    description: format!("Media {act}"),
                }]
            }
            "/snap" => {
                let mode = if arg.is_empty() { "left" } else { arg };
                vec![ActionStep {
                    action: "snap_window".into(),
                    params: json!({ "mode": mode }),
                    description: format!("Snap window {mode}"),
                }]
            }
            "/focus" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /focus <window title>".into())];
                }
                vec![ActionStep {
                    action: "focus_window".into(),
                    params: json!({ "query": arg }),
                    description: format!("Focus {arg}"),
                }]
            }
            "/windows" => vec![ActionStep {
                action: "list_windows".into(),
                params: json!({}),
                description: "List visible windows".into(),
            }],
            "/create" => {
                if arg.is_empty() {
                    return vec![reply_step("Usage: /create <filename> [content]".into())];
                }
                let mut sp = arg.splitn(2, char::is_whitespace);
                let name = sp.next().unwrap_or("");
                let content = sp.next().unwrap_or("");
                vec![ActionStep {
                    action: "create_file".into(),
                    params: json!({ "filename": name, "content": content }),
                    description: format!("Create {name}"),
                }]
            }
            "/files" | "/ls" => vec![ActionStep {
                action: "list_files".into(),
                params: json!({ "folder": if arg.is_empty() { "desktop" } else { arg } }),
                description: "List files".into(),
            }],
            "/organize" => vec![ActionStep {
                action: "organize_folder".into(),
                params: json!({ "folder": if arg.is_empty() { "downloads" } else { arg } }),
                description: "Organize folder".into(),
            }],
            "/lock" => vec![ActionStep {
                action: "lock_pc".into(),
                params: json!({}),
                description: "Lock workstation".into(),
            }],
            "/plugins" => vec![ActionStep {
                action: "list_plugins".into(),
                params: json!({}),
                description: "List plugins".into(),
            }],
            "/reload" => vec![ActionStep {
                action: "reload_plugins".into(),
                params: json!({}),
                description: "Reload plugins".into(),
            }],
            "/update" => vec![ActionStep {
                action: "update_vector".into(),
                params: json!({}),
                description: "Check & apply Vector updates".into(),
            }],
            "/clear" => vec![ActionStep {
                action: "clear_chat".into(),
                params: json!({}),
                description: "Clear chat history".into(),
            }],
            "/stop" => vec![ActionStep {
                action: "stop_tasks".into(),
                params: json!({}),
                description: "Stop active tasks".into(),
            }],
            "/exit" | "/quit" => vec![ActionStep {
                action: "exit_app".into(),
                params: json!({}),
                description: "Quit Vector".into(),
            }],
            _ => vec![reply_step(format!(
                "Unknown command '{cmd}'. Type /help to see all commands."
            ))],
        }
    }

    fn make_open_step(&self, raw_target: &str) -> Vec<ActionStep> {
        let target = raw_target.trim();
        let lower = target.to_ascii_lowercase();
        if let Some(&(exe, label)) = APP_ALIASES.get(lower.as_str()) {
            return vec![ActionStep {
                action: "open_app".into(),
                params: json!({ "target": exe, "label": label }),
                description: format!("Open {label}"),
            }];
        }
        if let Some(&url) = TRUSTED_WEBSITES.get(lower.as_str()) {
            return vec![ActionStep {
                action: "open_url".into(),
                params: json!({ "url": url }),
                description: format!("Open {target}"),
            }];
        }
        if lower.starts_with("http://") || lower.starts_with("https://") || (!target.contains(' ') && target.contains('.')) {
            let url = normalize_browser_target(target);
            if !url.is_empty() {
                return vec![ActionStep {
                    action: "open_url".into(),
                    params: json!({ "url": url }),
                    description: format!("Open {url}"),
                }];
            }
        }
        vec![ActionStep {
            action: "open_app".into(),
            params: json!({ "target": target, "label": target }),
            description: format!("Open {target}"),
        }]
    }

    fn parse_rule_based(&self, raw: &str) -> Vec<ActionStep> {
        let cleaned = RE_PREFIX.replace(raw.trim(), "").trim().to_string();
        let lower = cleaned.to_ascii_lowercase();
        if lower.is_empty() {
            return Vec::new();
        }

        // Pure math expression (excluding bare dates like 2026-12-14)
        if !RE_ISO_DATE.is_match(&lower)
            && RE_MATH_EXPR.is_match(&lower)
            && lower.chars().any(|c| matches!(c, '+' | '-' | '*' | '/' | '^' | '%'))
        {
            return vec![ActionStep {
                action: "calculate".into(),
                params: json!({ "expr": cleaned }),
                description: format!("Calculate {cleaned}"),
            }];
        }

        // Screenshot ("take a screenshot", "ss", "capture screen")
        if matches!(lower.as_str(), "ss" | "screenshot" | "take screenshot" | "take a screenshot" | "capture screen" | "print screen") {
            return vec![ActionStep {
                action: "screenshot".into(),
                params: json!({}),
                description: "Capture screenshot".into(),
            }];
        }

        // Screen recording ("record screen", "rec 15s")
        if lower.starts_with("record screen") || lower.starts_with("rec screen") || lower == "record" || lower == "rec" {
            let secs = RE_RECORD_SEC
                .captures(&lower)
                .and_then(|c| c[1].parse::<u32>().ok())
                .unwrap_or(0);
            return vec![ActionStep {
                action: "record_screen".into(),
                params: json!({ "seconds": secs }),
                description: "Record screen MP4".into(),
            }];
        }

        // Instant replay ("save replay", "clip last 20s", "replay 15s")
        if lower.starts_with("save replay") || lower.starts_with("replay") || lower.starts_with("clip last") {
            let secs = RE_RECORD_SEC
                .captures(&lower)
                .and_then(|c| c[1].parse::<u32>().ok())
                .unwrap_or(15);
            return vec![ActionStep {
                action: "save_replay".into(),
                params: json!({ "seconds": secs }),
                description: format!("Save last {secs}s replay"),
            }];
        }

        // Speed test
        if lower.contains("speed test") || lower.contains("speedtest") || lower == "test internet" || lower == "check internet speed" {
            return vec![ActionStep {
                action: "speedtest".into(),
                params: json!({}),
                description: "Run internet speed test".into(),
            }];
        }

        // System stats
        if matches!(
            lower.as_str(),
            "stats" | "system stats" | "pc stats" | "system status" | "cpu usage" | "ram usage" | "battery"
        ) {
            return vec![ActionStep {
                action: "system_stats".into(),
                params: json!({}),
                description: "Read system stats".into(),
            }];
        }

        // Volume & media controls
        if lower == "mute" || lower == "unmute" || lower == "toggle mute" {
            return vec![ActionStep {
                action: "volume".into(),
                params: json!({ "direction": "mute", "steps": 1 }),
                description: "Toggle mute".into(),
            }];
        }
        if lower == "volume up" || lower == "turn up volume" || lower == "louder" {
            return vec![ActionStep {
                action: "volume".into(),
                params: json!({ "direction": "up", "steps": 5 }),
                description: "Volume up".into(),
            }];
        }
        if lower == "volume down" || lower == "turn down volume" || lower == "quieter" {
            return vec![ActionStep {
                action: "volume".into(),
                params: json!({ "direction": "down", "steps": 5 }),
                description: "Volume down".into(),
            }];
        }
        if matches!(lower.as_str(), "pause" | "play" | "play/pause" | "pause music" | "play music") {
            return vec![ActionStep {
                action: "media".into(),
                params: json!({ "command": "play_pause" }),
                description: "Play/Pause media".into(),
            }];
        }
        if matches!(lower.as_str(), "next track" | "next song" | "skip song") {
            return vec![ActionStep {
                action: "media".into(),
                params: json!({ "command": "next" }),
                description: "Next track".into(),
            }];
        }
        if matches!(lower.as_str(), "previous track" | "previous song" | "prev song") {
            return vec![ActionStep {
                action: "media".into(),
                params: json!({ "command": "prev" }),
                description: "Previous track".into(),
            }];
        }

        // Open / launch app or site
        for prefix in ["open ", "launch ", "start "] {
            if let Some(rest) = lower.strip_prefix(prefix) {
                let target = cleaned[prefix.len()..].trim();
                if !target.is_empty() && !rest.starts_with("browser tab") {
                    if rest == "browser" || rest == "vector browser" {
                        return vec![ActionStep {
                            action: "open_browser".into(),
                            params: json!({ "target": "" }),
                            description: "Open Vector Browser".into(),
                        }];
                    }
                    return self.make_open_step(target);
                }
            }
        }

        // Close app
        for prefix in ["close ", "kill ", "quit "] {
            if let Some(_) = lower.strip_prefix(prefix) {
                let target = cleaned[prefix.len()..].trim();
                if !target.is_empty() && target != "vector" {
                    return vec![ActionStep {
                        action: "close_app".into(),
                        params: json!({ "app": target }),
                        description: format!("Close {target}"),
                    }];
                }
            }
        }

        // Web search ("search for ...", "google ...", "look up ...")
        for prefix in ["search for ", "search ", "google ", "look up "] {
            if lower.starts_with(prefix) {
                let q = cleaned[prefix.len()..].trim();
                if !q.is_empty() {
                    return vec![ActionStep {
                        action: "web_research".into(),
                        params: json!({ "query": q }),
                        description: format!("Research '{q}'"),
                    }];
                }
            }
        }

        // Reminders ("remind me in 10m to stretch", "remind me at 3pm call mom")
        if lower.starts_with("remind me ") {
            let body = cleaned["remind me ".len()..].trim();
            if let Some((t, m)) = split_reminder_phrase(body) {
                return vec![ActionStep {
                    action: "add_reminder".into(),
                    params: json!({ "time": t, "message": m }),
                    description: "Add reminder".into(),
                }];
            }
        }

        // Timer ("set a timer for 5m", "timer 10m")
        if let Some(rest) = lower
            .strip_prefix("set a timer for ")
            .or_else(|| lower.strip_prefix("set timer for "))
            .or_else(|| lower.strip_prefix("timer "))
        {
            let rest = rest.trim();
            if !rest.is_empty() {
                return vec![ActionStep {
                    action: "timer".into(),
                    params: json!({ "duration": rest, "label": "Timer" }),
                    description: format!("Start timer ({rest})"),
                }];
            }
        }

        // Notes ("take a note ...", "note: ...")
        for prefix in ["take a note ", "add note ", "note: ", "note "] {
            if lower.starts_with(prefix) {
                let content = cleaned[prefix.len()..].trim();
                if !content.is_empty() {
                    return vec![ActionStep {
                        action: "add_note".into(),
                        params: json!({ "content": content }),
                        description: "Save note".into(),
                    }];
                }
            }
        }

        // Window snapping
        if lower == "snap left" || lower == "snap window left" {
            return vec![ActionStep { action: "snap_window".into(), params: json!({ "mode": "left" }), description: "Snap left".into() }];
        }
        if lower == "snap right" || lower == "snap window right" {
            return vec![ActionStep { action: "snap_window".into(), params: json!({ "mode": "right" }), description: "Snap right".into() }];
        }
        if lower == "maximize window" || lower == "maximize" {
            return vec![ActionStep { action: "snap_window".into(), params: json!({ "mode": "max" }), description: "Maximize window".into() }];
        }
        if lower == "minimize window" || lower == "minimize" {
            return vec![ActionStep { action: "snap_window".into(), params: json!({ "mode": "min" }), description: "Minimize window".into() }];
        }

        // Lock PC
        if lower == "lock pc" || lower == "lock screen" || lower == "lock computer" {
            return vec![ActionStep { action: "lock_pc".into(), params: json!({}), description: "Lock PC".into() }];
        }

        // Time / Date
        if matches!(lower.as_str(), "what time is it" | "time" | "whats the time" | "what's the time") {
            let now = chrono::Local::now().format("%I:%M %p (%A, %B %d, %Y)").to_string();
            return vec![reply_step(format!("It's currently {now}."))];
        }

        Vec::new()
    }

    fn try_llm_chat(&self, prompt: &str, config: &AgentConfig) -> Result<String, String> {
        let sys = "You are Vector, a helpful, concise Windows desktop AI assistant. \
You understand casual slang and informal phrasing naturally, but reply in clear, natural English—don't force or overuse slang. \
Be accurate and honest: if you don't know a live/current fact (news, prices, scores, weather), say 'I don't know' so Vector can look it up online.";
        let mut msgs = vec![LlmMessage {
            role: "system".into(),
            content: sys.into(),
        }];
        {
            let h = self.history.lock().unwrap_or_else(|e| e.into_inner());
            for m in h.iter() {
                msgs.push(m.clone());
            }
        }
        msgs.push(LlmMessage {
            role: "user".into(),
            content: prompt.to_string(),
        });
        call_llm_chat(config, &msgs, 0.35, false, None, 2048)
    }

    fn try_llm_action_plan(&self, prompt: &str, config: &AgentConfig) -> Option<Vec<ActionStep>> {
        let sys = r#"You are Vector, a Windows desktop AI planner. Convert the user's request into a JSON object:
{"steps": [{"action": "<action>", "params": {...}, "description": "..."}]}
Allowed actions: open_app, open_url, open_browser, web_research, volume, media, snap_window, focus_window, list_windows, screenshot, record_screen, save_replay, add_note, list_notes, add_reminder, list_reminders, timer, system_stats, copy_text, calculate, create_file, list_files, speedtest, reply.
For normal chat/questions, use [{"action": "reply", "params": {"text": "..."}, "description": "Reply"}].
Never invent system/shell commands. Respond with JSON only."#;

        let msgs = vec![
            LlmMessage { role: "system".into(), content: sys.into() },
            LlmMessage { role: "user".into(), content: prompt.to_string() },
        ];
        let raw = call_llm_chat(config, &msgs, 0.15, true, Some(40.0), 1024).ok()?;
        let obj = extract_json_object(&raw)?;
        let arr = obj.get("steps")?.as_array()?;
        let mut safe_steps = Vec::new();
        for item in arr {
            let action = item.get("action").and_then(|v| v.as_str())?;
            if !ALLOWED_LLM_ACTIONS.contains(&action) {
                continue;
            }
            let params = item.get("params").cloned().unwrap_or_else(|| json!({}));
            // Block dangerous hotkey combos from untrusted LLM output (e.g. win+r)
            if action == "hotkey" {
                let keys_str = params.to_string().to_ascii_lowercase();
                if keys_str.contains("win") && keys_str.contains('r') {
                    continue;
                }
            }
            // Block shell/script launches from LLM output
            if action == "open_app" {
                let target = params
                    .get("target")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_ascii_lowercase();
                if target.contains("cmd") || target.contains("powershell") || target.contains("wscript") {
                    continue;
                }
            }
            let desc = item
                .get("description")
                .and_then(|v| v.as_str())
                .unwrap_or(action)
                .to_string();
            safe_steps.push(ActionStep {
                action: action.to_string(),
                params,
                description: desc,
            });
        }
        if safe_steps.is_empty() {
            None
        } else {
            Some(safe_steps)
        }
    }

    pub fn answer_document_question(
        &self,
        config: &AgentConfig,
        doc_name: &str,
        doc_text: &str,
        question: &str,
    ) -> String {
        let snippet: String = doc_text.chars().take(12_000).collect();
        if config.ai_mode != "python" {
            let msgs = vec![
                LlmMessage {
                    role: "system".into(),
                    content: "Answer the user's question strictly based on the attached document. Be concise and accurate.".into(),
                },
                LlmMessage {
                    role: "user".into(),
                    content: format!("Document: {doc_name}\n\n---\n{snippet}\n---\n\nQuestion: {question}"),
                },
            ];
            if let Ok(ans) = call_llm_chat(config, &msgs, 0.2, false, None, 1500) {
                return ans;
            }
        }
        // Offline keyword-overlap sentence extractor fallback
        let q_words: Vec<String> = question
            .to_ascii_lowercase()
            .split(|c: char| !c.is_alphanumeric())
            .filter(|w| w.len() >= 3)
            .map(String::from)
            .collect();
        let mut scored: Vec<(usize, &str)> = doc_text
            .lines()
            .map(|l| l.trim())
            .filter(|l| !l.is_empty())
            .map(|line| {
                let ll = line.to_ascii_lowercase();
                let score = q_words.iter().filter(|w| ll.contains(w.as_str())).count();
                (score, line)
            })
            .filter(|(s, _)| *s > 0)
            .collect();
        scored.sort_by(|a, b| b.0.cmp(&a.0));
        if scored.is_empty() {
            format!("Read '{doc_name}' ({} chars). Switch to Hybrid/LLM mode for full semantic Q&A.", doc_text.len())
        } else {
            let top: Vec<&str> = scored.into_iter().take(5).map(|(_, l)| l).collect();
            format!("Relevant excerpts from {doc_name}:\n• {}", top.join("\n• "))
        }
    }

    fn is_uncertain_reply(reply: &str) -> bool {
        let l = reply.to_ascii_lowercase();
        l.contains("i don't know")
            || l.contains("i do not know")
            || l.contains("don't have access to real-time")
            || l.contains("do not have access to real-time")
            || l.contains("cannot browse the internet")
            || l.contains("knowledge cutoff")
    }

    fn offline_conversational_reply(text: &str) -> String {
        let l = text.trim().to_ascii_lowercase();
        if matches!(l.as_str(), "hi" | "hello" | "hey" | "yo" | "wsg" | "sup" | "hey vector" | "hi vector") {
            return "Hey! Vector is ready in Local-Only mode. Type a desktop command or `/help` to see everything I can do.".into();
        }
        if l.contains("who are you") || l.contains("what are you") {
            return "I'm Vector, your local Windows desktop AI assistant—rewritten in native Rust & WebView2.".into();
        }
        if l.contains("thank") || l == "ty" || l == "thx" {
            return "You're welcome! Let me know if you need anything else.".into();
        }
        "I'm in Local-Only (offline) mode, so I handle desktop commands like `/open`, `/screenshot`, `/record`, `/speedtest`, `/remind`, `/calc`, and `/search`. Switch to Hybrid or Full LLM mode in Settings for full AI chat.".into()
    }
}

fn reply_step(text: String) -> ActionStep {
    ActionStep {
        action: "reply".into(),
        params: json!({ "text": text }),
        description: "Reply".into(),
    }
}

fn split_reminder_phrase(body: &str) -> Option<(String, String)> {
    // e.g. "in 10m to stretch" or "at 3:30pm call mom" or "5m stand up"
    let re = Regex::new(r"(?i)^(?:in\s+)?(\d+\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)|(?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s+(?:to\s+)?(.+)$").ok()?;
    let cap = re.captures(body)?;
    Some((cap[1].trim().to_string(), cap[2].trim().to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn safe_math_works_and_blocks_dos_and_dates() {
        assert!((safe_eval_math("(12 + 8) * 3 / 2").unwrap() - 30.0).abs() < 1e-9);
        assert!((safe_eval_math("2^10").unwrap() - 1024.0).abs() < 1e-9);
        assert!(safe_eval_math("9^99999").is_err());
        assert!(safe_eval_math("2026-12-14").is_err());
        assert!(safe_eval_math("1/0").is_err());
    }

    #[test]
    fn planner_routes_instant_commands_and_normalizes_browser_targets() {
        let brain = AgentBrain::new();
        let dir = std::env::temp_dir().join(format!("vec_br_{}", uuid::Uuid::new_v4().simple()));
        let pm = PluginManager::new_in(dir);

        let (steps, _) = brain.plan_instant_only("/speedtest", &pm).unwrap();
        assert_eq!(steps[0].action, "speedtest");

        let (steps2, _) = brain.plan_instant_only("hey vector take a screenshot", &pm).unwrap();
        assert_eq!(steps2[0].action, "screenshot");

        let (steps3, _) = brain.plan_instant_only("open notepad", &pm).unwrap();
        assert_eq!(steps3[0].action, "open_app");

        assert_eq!(normalize_browser_target("youtube"), "https://www.youtube.com");
        assert_eq!(normalize_browser_target("rust-lang.org"), "https://rust-lang.org");
        assert!(normalize_browser_target("rust async book").starts_with("https://www.google.com/search?q="));
    }
}
