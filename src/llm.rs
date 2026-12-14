use crate::config::AgentConfig;
use reqwest::blocking::Client;
use reqwest::redirect::Policy;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::io::Read;
use std::thread;
use std::time::Duration;
use url::Url;

const MAX_LLM_RESPONSE_BYTES: usize = 4 * 1024 * 1024;
const MAX_PROBE_RESPONSE_BYTES: usize = 1024 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProviderPreset {
    pub id: &'static str,
    pub label: &'static str,
    pub api_type: &'static str,
    pub default_url: &'static str,
    pub default_model: &'static str,
    pub needs_key: bool,
    pub env_var: &'static str,
}

pub const LLM_PROVIDERS: &[ProviderPreset] = &[
    ProviderPreset {
        id: "ollama",
        label: "Ollama (Local)",
        api_type: "ollama",
        default_url: "http://localhost:11434/api/chat",
        default_model: "llama3.2",
        needs_key: false,
        env_var: "",
    },
    ProviderPreset {
        id: "lmstudio",
        label: "LM Studio / Local",
        api_type: "openai_compat",
        default_url: "http://localhost:1234/v1/chat/completions",
        default_model: "local-model",
        needs_key: false,
        env_var: "",
    },
    ProviderPreset {
        id: "openai",
        label: "OpenAI",
        api_type: "openai_compat",
        default_url: "https://api.openai.com/v1/chat/completions",
        default_model: "gpt-4o-mini",
        needs_key: true,
        env_var: "OPENAI_API_KEY",
    },
    ProviderPreset {
        id: "gemini",
        label: "Google Gemini",
        api_type: "gemini",
        default_url: "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        default_model: "gemini-2.5-flash",
        needs_key: true,
        env_var: "GEMINI_API_KEY",
    },
    ProviderPreset {
        id: "anthropic",
        label: "Anthropic Claude",
        api_type: "anthropic",
        default_url: "https://api.anthropic.com/v1/messages",
        default_model: "claude-3-5-haiku-latest",
        needs_key: true,
        env_var: "ANTHROPIC_API_KEY",
    },
    ProviderPreset {
        id: "groq",
        label: "Groq",
        api_type: "openai_compat",
        default_url: "https://api.groq.com/openai/v1/chat/completions",
        default_model: "llama-3.3-70b-versatile",
        needs_key: true,
        env_var: "GROQ_API_KEY",
    },
    ProviderPreset {
        id: "openrouter",
        label: "OpenRouter",
        api_type: "openai_compat",
        default_url: "https://openrouter.ai/api/v1/chat/completions",
        default_model: "openai/gpt-4o-mini",
        needs_key: true,
        env_var: "OPENROUTER_API_KEY",
    },
    ProviderPreset {
        id: "deepseek",
        label: "DeepSeek",
        api_type: "openai_compat",
        default_url: "https://api.deepseek.com/chat/completions",
        default_model: "deepseek-chat",
        needs_key: true,
        env_var: "DEEPSEEK_API_KEY",
    },
    ProviderPreset {
        id: "openai_compat",
        label: "Custom OpenAI API",
        api_type: "openai_compat",
        default_url: "http://localhost:8000/v1/chat/completions",
        default_model: "default",
        needs_key: false,
        env_var: "OPENAI_API_KEY",
    },
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LlmMessage {
    pub role: String,
    pub content: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DetectedLocalLlm {
    pub provider: String,
    pub label: String,
    pub url: String,
    pub model: String,
    pub models: Vec<String>,
}

pub fn get_provider_preset(provider: &str) -> Option<&'static ProviderPreset> {
    let key = provider.trim().to_ascii_lowercase();
    LLM_PROVIDERS.iter().find(|p| p.id == key)
}

pub fn get_provider_label(provider: &str) -> String {
    get_provider_preset(provider)
        .map(|p| p.label.to_string())
        .unwrap_or_else(|| {
            if provider.trim().is_empty() {
                "LLM".into()
            } else {
                provider.trim().to_string()
            }
        })
}

pub fn resolve_api_type(provider: &str, url: &str) -> &'static str {
    let p = provider.trim().to_ascii_lowercase();
    let parsed = Url::parse(url.trim()).ok();
    let host = parsed
        .as_ref()
        .and_then(|u| u.host_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    let path = parsed
        .as_ref()
        .map(|u| u.path().to_ascii_lowercase())
        .unwrap_or_default();
    let port = parsed.as_ref().and_then(|u| u.port());

    let is_gemini = host == "generativelanguage.googleapis.com" && !path.contains("/openai/");
    let is_anthropic = host == "api.anthropic.com";

    if is_gemini {
        return "gemini";
    }
    if is_anthropic {
        return "anthropic";
    }
    if let Some(preset) = get_provider_preset(&p) {
        if preset.api_type == "ollama"
            && (path.contains("/v1/chat/completions") || path.contains("/chat/completions"))
        {
            return "openai_compat";
        }
        return preset.api_type;
    }
    if path.contains("/api/chat") || port == Some(11434) {
        return "ollama";
    }
    "openai_compat"
}

pub fn resolve_api_key(config: &AgentConfig, provider: &str) -> String {
    let k = config.llm_api_key.trim();
    if !k.is_empty() {
        return k.to_string();
    }
    if let Some(preset) = get_provider_preset(provider) {
        if !preset.env_var.is_empty() {
            if let Ok(env_k) = std::env::var(preset.env_var) {
                if !env_k.trim().is_empty() {
                    return env_k.trim().to_string();
                }
            }
        }
    }
    String::new()
}

pub fn sanitize_url_for_log(raw: &str) -> String {
    match Url::parse(raw) {
        Ok(u) => {
            let host = u.host_str().unwrap_or("");
            let port = u.port().map(|p| format!(":{p}")).unwrap_or_default();
            format!("{}://{}{}{}", u.scheme(), host, port, u.path())
        }
        Err(_) => "[REDACTED_URL]".into(),
    }
}

pub fn redact_secret(text: &str, api_key: &str) -> String {
    if api_key.is_empty() {
        return text.to_string();
    }
    let mut out = text.replace(api_key, "[REDACTED]");
    let encoded: String = url::form_urlencoded::byte_serialize(api_key.as_bytes()).collect();
    if !encoded.is_empty() && encoded != api_key {
        out = out.replace(&encoded, "[REDACTED]");
    }
    out
}

fn build_safe_llm_client(timeout_secs: f64) -> Result<Client, String> {
    // Disallow cross-origin redirects or HTTPS downgrades so API keys are never leaked.
    let policy = Policy::custom(|attempt| {
        if attempt.previous().len() >= 3 {
            return attempt.error("Too many redirects on LLM request.");
        }
        let next = attempt.url();
        if !matches!(next.scheme(), "http" | "https") {
            return attempt.error("Blocked redirect to non-HTTP scheme.");
        }
        if let Some(prev) = attempt.previous().last() {
            if prev.scheme() == "https" && next.scheme() != "https" {
                return attempt.error("Blocked HTTPS-to-HTTP downgrade redirect on LLM request.");
            }
            let same_origin = prev.scheme() == next.scheme()
                && prev.host_str() == next.host_str()
                && prev.port_or_known_default() == next.port_or_known_default();
            if !same_origin {
                return attempt.error("Blocked cross-origin redirect on LLM request to protect credentials.");
            }
        }
        attempt.follow()
    });

    Client::builder()
        .timeout(Duration::from_secs_f64(timeout_secs.clamp(2.0, 600.0)))
        .redirect(policy)
        .user_agent("Vector/1.0")
        .build()
        .map_err(|e| format!("Failed to initialize HTTP client: {e}"))
}

fn read_capped_string(mut resp: reqwest::blocking::Response, cap: usize) -> Result<String, String> {
    let mut buf = Vec::with_capacity(4096.min(cap));
    let mut limited = resp.by_ref().take((cap + 1) as u64);
    limited
        .read_to_end(&mut buf)
        .map_err(|e| format!("Failed reading response body: {e}"))?;
    if buf.len() > cap {
        buf.truncate(cap);
    }
    Ok(String::from_utf8_lossy(&buf).to_string())
}

pub fn call_llm_chat(
    config: &AgentConfig,
    messages: &[LlmMessage],
    temperature: f64,
    json_mode: bool,
    timeout_override: Option<f64>,
    max_tokens: u32,
) -> Result<String, String> {
    let provider = if config.llm_provider.trim().is_empty() {
        "ollama".to_string()
    } else {
        config.llm_provider.trim().to_ascii_lowercase()
    };

    let mut url = config.llm_url.trim().to_string();
    if url.is_empty() {
        if let Some(preset) = get_provider_preset(&provider) {
            url = preset.default_url.to_string();
        } else {
            return Err("LLM endpoint URL is not configured.".into());
        }
    }

    let mut model = config.llm_model.trim().to_string();
    if model.is_empty() {
        model = get_provider_preset(&provider)
            .map(|p| p.default_model.to_string())
            .unwrap_or_else(|| "llama3.2".into());
    }

    let api_type = resolve_api_type(&provider, &url);
    let api_key = resolve_api_key(config, &provider);
    let timeout = timeout_override.unwrap_or(config.llm_timeout).max(2.0);

    if api_type == "gemini" {
        let encoded_model: String = url::form_urlencoded::byte_serialize(model.as_bytes()).collect();
        if url.contains("{model}") {
            url = url.replace("{model}", &encoded_model);
        } else if !url.contains(":generateContent") {
            let trimmed = url.trim_end_matches('/');
            if trimmed.ends_with("/models") {
                url = format!("{trimmed}/{encoded_model}:generateContent");
            } else {
                url = format!("{trimmed}/models/{encoded_model}:generateContent");
            }
        }
    }

    let parsed = Url::parse(&url)
        .map_err(|_| "LLM endpoint URL must use http:// or https:// with a valid host.".to_string())?;
    if !matches!(parsed.scheme(), "http" | "https") || parsed.host_str().is_none() {
        return Err("LLM endpoint URL must use http:// or https:// with a valid host.".into());
    }

    let client = build_safe_llm_client(timeout)?;
    let mut req = client.post(&url).header("Content-Type", "application/json");

    let payload: Value = match api_type {
        "ollama" => {
            if !api_key.is_empty() {
                req = req.header("Authorization", format!("Bearer {api_key}"));
            }
            let mut body = json!({
                "model": model,
                "messages": messages,
                "stream": false,
                "options": { "temperature": temperature }
            });
            if json_mode {
                body["format"] = json!("json");
            }
            body
        }
        "gemini" => {
            if api_key.is_empty() {
                return Err("Google Gemini requires an API key. Add it in Settings -> API Key or set GEMINI_API_KEY.".into());
            }
            req = req.header("x-goog-api-key", &api_key);
            let mut system_parts = Vec::new();
            let mut contents = Vec::new();
            for m in messages {
                if m.content.is_empty() {
                    continue;
                }
                if m.role.eq_ignore_ascii_case("system") {
                    system_parts.push(json!({ "text": m.content }));
                } else {
                    let g_role = if m.role.eq_ignore_ascii_case("assistant") {
                        "model"
                    } else {
                        "user"
                    };
                    contents.push(json!({ "role": g_role, "parts": [{ "text": m.content }] }));
                }
            }
            if contents.is_empty() {
                contents.push(json!({ "role": "user", "parts": [{ "text": "Hello" }] }));
            }
            let mut gen_cfg = json!({ "temperature": temperature });
            if json_mode {
                gen_cfg["responseMimeType"] = json!("application/json");
            }
            let mut body = json!({ "contents": contents, "generationConfig": gen_cfg });
            if !system_parts.is_empty() {
                body["systemInstruction"] = json!({ "parts": system_parts });
            }
            body
        }
        "anthropic" => {
            if api_key.is_empty() {
                return Err("Anthropic Claude requires an API key. Add it in Settings -> API Key or set ANTHROPIC_API_KEY.".into());
            }
            req = req
                .header("x-api-key", &api_key)
                .header("anthropic-version", "2023-06-01");
            let mut sys_chunks = Vec::new();
            let mut chat_msgs = Vec::new();
            for m in messages {
                if m.content.is_empty() {
                    continue;
                }
                if m.role.eq_ignore_ascii_case("system") {
                    sys_chunks.push(m.content.as_str());
                } else {
                    let role = if m.role.eq_ignore_ascii_case("assistant") {
                        "assistant"
                    } else {
                        "user"
                    };
                    chat_msgs.push(json!({ "role": role, "content": m.content }));
                }
            }
            if chat_msgs.is_empty() {
                chat_msgs.push(json!({ "role": "user", "content": "Hello" }));
            }
            let mut body = json!({
                "model": model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": chat_msgs,
            });
            if !sys_chunks.is_empty() {
                body["system"] = json!(sys_chunks.join("\n\n"));
            }
            body
        }
        _ => {
            if !api_key.is_empty() {
                req = req.header("Authorization", format!("Bearer {api_key}"));
            }
            let host_l = parsed.host_str().unwrap_or("").to_ascii_lowercase();
            if host_l.contains("openrouter.ai") {
                req = req
                    .header("HTTP-Referer", "https://github.com/kaito4515/vector")
                    .header("X-Title", "Vector");
            }
            let mut body = json!({
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            });
            if json_mode {
                body["response_format"] = json!({ "type": "json_object" });
            }
            body
        }
    };

    let resp = req.json(&payload).send().map_err(|e| {
        let safe_u = sanitize_url_for_log(&url);
        redact_secret(
            &format!("Could not reach {} ({safe_u}): {e}", get_provider_label(&provider)),
            &api_key,
        )
    })?;

    let status = resp.status();
    let body_text = read_capped_string(resp, MAX_LLM_RESPONSE_BYTES)
        .map_err(|e| redact_secret(&e, &api_key))?;

    if !status.is_success() {
        let preview: String = body_text.chars().take(400).collect();
        return Err(redact_secret(
            &format!(
                "{} returned HTTP {}: {}",
                get_provider_label(&provider),
                status.as_u16(),
                preview.trim()
            ),
            &api_key,
        ));
    }

    let data: Value = serde_json::from_str(&body_text)
        .map_err(|_| format!("{} returned invalid JSON.", get_provider_label(&provider)))?;

    extract_text_from_response(api_type, &data)
        .ok_or_else(|| format!("{} returned an empty response.", get_provider_label(&provider)))
}

fn extract_text_from_response(api_type: &str, data: &Value) -> Option<String> {
    match api_type {
        "ollama" => data
            .pointer("/message/content")
            .or_else(|| data.pointer("/response"))
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty()),
        "gemini" => {
            let parts = data.pointer("/candidates/0/content/parts")?.as_array()?;
            let joined: Vec<&str> = parts
                .iter()
                .filter_map(|p| p.get("text").and_then(|t| t.as_str()))
                .collect();
            let out = joined.join("\n").trim().to_string();
            if out.is_empty() { None } else { Some(out) }
        }
        "anthropic" => {
            let parts = data.get("content")?.as_array()?;
            let joined: Vec<&str> = parts
                .iter()
                .filter_map(|p| {
                    if p.get("type").and_then(|t| t.as_str()) == Some("text") {
                        p.get("text").and_then(|t| t.as_str())
                    } else {
                        None
                    }
                })
                .collect();
            let out = joined.join("\n").trim().to_string();
            if out.is_empty() { None } else { Some(out) }
        }
        _ => data
            .pointer("/choices/0/message/content")
            .or_else(|| data.pointer("/choices/0/text"))
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty()),
    }
}

#[allow(dead_code)]
pub fn is_local_endpoint(url: &str) -> bool {
    let Ok(parsed) = Url::parse(url.trim()) else {
        return false;
    };
    matches!(
        parsed.host_str().unwrap_or("").to_ascii_lowercase().as_str(),
        "localhost" | "127.0.0.1" | "::1" | "[::1]"
    )
}

/// Probe localhost ports in parallel to auto-detect Ollama, LM Studio, llama.cpp, vLLM, or LocalAI.
pub fn detect_local_llms(timeout_secs: f64) -> Vec<DetectedLocalLlm> {
    let probes: Vec<(&'static str, &'static str, &'static str, &'static str, bool)> = vec![
        ("ollama", "Ollama (Local)", "http://127.0.0.1:11434/api/tags", "http://localhost:11434/api/chat", true),
        ("lmstudio", "LM Studio (Local)", "http://127.0.0.1:1234/v1/models", "http://localhost:1234/v1/chat/completions", false),
        ("openai_compat", "llama.cpp / LocalAI", "http://127.0.0.1:8080/v1/models", "http://localhost:8080/v1/chat/completions", false),
        ("openai_compat", "vLLM / Local Server", "http://127.0.0.1:8000/v1/models", "http://localhost:8000/v1/chat/completions", false),
    ];

    let handles: Vec<_> = probes
        .into_iter()
        .map(|(provider, label, probe_url, chat_url, is_ollama)| {
            thread::spawn(move || -> Option<DetectedLocalLlm> {
                let client = Client::builder()
                    .timeout(Duration::from_secs_f64(timeout_secs.clamp(0.4, 5.0)))
                    .redirect(Policy::none())
                    .build()
                    .ok()?;
                let resp = client.get(probe_url).send().ok()?;
                if !resp.status().is_success() {
                    return None;
                }
                let body = read_capped_string(resp, MAX_PROBE_RESPONSE_BYTES).ok()?;
                let data: Value = serde_json::from_str(&body).ok()?;
                let mut models = Vec::new();
                if is_ollama {
                    if let Some(arr) = data.get("models").and_then(|v| v.as_array()) {
                        for item in arr {
                            if let Some(name) = item.get("name").and_then(|v| v.as_str()) {
                                models.push(name.to_string());
                            }
                        }
                    }
                } else if let Some(arr) = data.get("data").and_then(|v| v.as_array()) {
                    for item in arr {
                        if let Some(id) = item.get("id").and_then(|v| v.as_str()) {
                            models.push(id.to_string());
                        }
                    }
                }
                let best = models
                    .first()
                    .cloned()
                    .unwrap_or_else(|| if is_ollama { "llama3.2".into() } else { "local-model".into() });
                Some(DetectedLocalLlm {
                    provider: provider.into(),
                    label: label.into(),
                    url: chat_url.into(),
                    model: best,
                    models,
                })
            })
        })
        .collect();

    handles
        .into_iter()
        .filter_map(|h| h.join().ok().flatten())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_all_provider_api_types() {
        assert_eq!(resolve_api_type("ollama", "http://localhost:11434/api/chat"), "ollama");
        assert_eq!(resolve_api_type("ollama", "http://localhost:11434/v1/chat/completions"), "openai_compat");
        assert_eq!(resolve_api_type("gemini", "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"), "gemini");
        assert_eq!(resolve_api_type("anthropic", "https://api.anthropic.com/v1/messages"), "anthropic");
        assert_eq!(resolve_api_type("openai", "https://api.openai.com/v1/chat/completions"), "openai_compat");
        assert_eq!(resolve_api_type("groq", "https://api.groq.com/openai/v1/chat/completions"), "openai_compat");
    }

    #[test]
    fn redacts_raw_and_url_encoded_secrets() {
        let key = "sk-test+secret/123";
        let raw = format!("Error calling https://api.example.com/?key={key}");
        assert!(!redact_secret(&raw, key).contains(key));
        let sanitized = sanitize_url_for_log("https://user:pass@api.example.com/v1/chat?key=secret");
        assert_eq!(sanitized, "https://api.example.com/v1/chat");
    }
}
