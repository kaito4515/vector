use crate::config::AgentConfig;
use crate::llm::{call_llm_chat, LlmMessage};
use base64::Engine;
use regex::Regex;
use reqwest::blocking::Client;
use reqwest::redirect::Policy;
use serde_json::{json, Value};
use std::io::Read;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, ToSocketAddrs};
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::LazyLock;
use std::time::Duration;
use url::Url;

const MAX_PAGE_BYTES: usize = 2 * 1024 * 1024;
const USER_AGENT: &str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

static RE_SCRIPT_STYLE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</(script|style|noscript|svg)>").unwrap()
});
static RE_TAGS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?s)<[^>]+>").unwrap());
static RE_WS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s+").unwrap());
static RE_TITLE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?is)<title[^>]*>(.*?)</title>").unwrap());
static RE_BING_RESULT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?is)<li[^>]*class="[^"]*b_algo[^"]*"[^>]*>(.*?)</li>"#).unwrap()
});
static RE_H2_LINK: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?is)<h2[^>]*>.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?</h2>"#).unwrap()
});
static RE_SNIPPET: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?is)<p[^>]*>(.*?)</p>"#).unwrap()
});
static RE_JSON_LD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?is)<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>"#).unwrap()
});

pub fn is_ip_public(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => is_ipv4_public(v4),
        IpAddr::V6(v6) => is_ipv6_public(v6),
    }
}

fn is_ipv4_public(ip: Ipv4Addr) -> bool {
    let o = ip.octets();
    if ip.is_loopback()
        || ip.is_private()
        || ip.is_link_local()
        || ip.is_broadcast()
        || ip.is_multicast()
        || ip.is_unspecified()
        || ip.is_documentation()
    {
        return false;
    }
    // Block CGNAT 100.64.0.0/10, 0.0.0.0/8, benchmarking 198.18.0.0/15, reserved >= 240
    if o[0] == 0
        || (o[0] == 100 && (o[1] & 0xC0) == 64)
        || (o[0] == 198 && (o[1] == 18 || o[1] == 19))
        || o[0] >= 240
    {
        return false;
    }
    true
}

fn is_ipv6_public(ip: Ipv6Addr) -> bool {
    if ip.is_loopback() || ip.is_unspecified() || ip.is_multicast() {
        return false;
    }
    if let Some(v4) = ip.to_ipv4_mapped() {
        return is_ipv4_public(v4);
    }
    let segs = ip.segments();
    // Unique local fc00::/7, link-local fe80::/10, doc 2001:db8::/32
    if (segs[0] & 0xfe00) == 0xfc00
        || (segs[0] & 0xffc0) == 0xfe80
        || (segs[0] == 0x2001 && segs[1] == 0x0db8)
    {
        return false;
    }
    true
}

/// Strict SSRF guard: validates http(s), no userinfo, no private/loopback/CGNAT/internal hosts, and DNS resolution.
pub fn is_safe_public_url(raw: &str, check_dns: bool) -> bool {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return false;
    }
    let Ok(parsed) = Url::parse(trimmed) else {
        return false;
    };
    if !matches!(parsed.scheme(), "http" | "https") {
        return false;
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return false;
    }
    let Some(host) = parsed.host_str() else {
        return false;
    };
    let hl = host.trim_matches(|c| c == '[' || c == ']').to_ascii_lowercase();
    if hl.is_empty()
        || hl == "localhost"
        || hl.ends_with(".local")
        || hl.ends_with(".internal")
        || hl.ends_with(".localhost")
    {
        return false;
    }
    if let Ok(ip) = hl.parse::<IpAddr>() {
        return is_ip_public(ip);
    }
    // Reject alternate numeric IPv4 encodings (e.g. 0x7f000001, 2130706433, 0177.0.0.1)
    if hl.chars().all(|c| c.is_ascii_hexdigit() || c == 'x' || c == '.')
        && (hl.starts_with("0x") || hl.parse::<u64>().is_ok())
    {
        return false;
    }
    if !hl.contains('.') {
        return false;
    }
    if check_dns {
        let port = parsed.port_or_known_default().unwrap_or(80);
        if let Ok(addrs) = (hl.as_str(), port).to_socket_addrs() {
            let mut saw_any = false;
            for addr in addrs {
                saw_any = true;
                if !is_ip_public(addr.ip()) {
                    return false;
                }
            }
            if !saw_any {
                return false;
            }
        }
    }
    true
}

fn build_safe_web_client(timeout_secs: u64) -> Result<Client, String> {
    let policy = Policy::custom(|attempt| {
        if attempt.previous().len() >= 5 {
            return attempt.error("Too many redirects");
        }
        if !is_safe_public_url(attempt.url().as_str(), true) {
            return attempt.error("Blocked redirect to unsafe/private URL");
        }
        attempt.follow()
    });
    Client::builder()
        .timeout(Duration::from_secs(timeout_secs))
        .redirect(policy)
        .user_agent(USER_AGENT)
        .build()
        .map_err(|e| format!("HTTP client error: {e}"))
}

fn fetch_url_capped(url: &str, timeout_secs: u64) -> Result<String, String> {
    if !is_safe_public_url(url, true) {
        return Err("Blocked unsafe or non-public URL.".into());
    }
    let client = build_safe_web_client(timeout_secs)?;
    let mut resp = client
        .get(url)
        .header("Accept", "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8")
        .header("Accept-Language", "en-US,en;q=0.9")
        .send()
        .map_err(|e| format!("Fetch error: {e}"))?;
    let mut buf = Vec::with_capacity(8192);
    resp.by_ref()
        .take((MAX_PAGE_BYTES + 1) as u64)
        .read_to_end(&mut buf)
        .map_err(|e| format!("Read error: {e}"))?;
    if buf.len() > MAX_PAGE_BYTES {
        buf.truncate(MAX_PAGE_BYTES);
    }
    Ok(String::from_utf8_lossy(&buf).to_string())
}

pub fn decode_html_entities(s: &str) -> String {
    s.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&apos;", "'")
        .replace("&nbsp;", " ")
}

pub fn strip_html_to_text(html: &str) -> String {
    let no_scripts = RE_SCRIPT_STYLE.replace_all(html, " ");
    let no_tags = RE_TAGS.replace_all(&no_scripts, " ");
    let decoded = decode_html_entities(&no_tags);
    RE_WS.replace_all(&decoded, " ").trim().to_string()
}

pub fn decode_bing_ck_a_url(url: &str) -> String {
    let Ok(parsed) = Url::parse(url) else {
        return url.to_string();
    };
    if !parsed.host_str().unwrap_or("").contains("bing.com") || !parsed.path().starts_with("/ck/a") {
        return url.to_string();
    }
    for (k, v) in parsed.query_pairs() {
        if k == "u" {
            let stripped = v.strip_prefix("a1").unwrap_or(&v);
            if let Ok(bytes) = base64::engine::general_purpose::URL_SAFE_NO_PAD.decode(stripped) {
                if let Ok(decoded) = String::from_utf8(bytes) {
                    if decoded.starts_with("http://") || decoded.starts_with("https://") {
                        return decoded;
                    }
                }
            }
        }
    }
    url.to_string()
}

#[derive(Debug, Clone)]
pub struct SearchResult {
    pub title: String,
    pub url: String,
    pub snippet: String,
}

pub fn bing_search(query: &str, max_results: usize) -> Result<Vec<SearchResult>, String> {
    let q: String = url::form_urlencoded::byte_serialize(query.trim().as_bytes()).collect();
    let url = format!("https://www.bing.com/search?q={q}&setlang=en-US");
    let html = fetch_url_capped(&url, 12)?;
    let mut results = Vec::new();
    for cap in RE_BING_RESULT.captures_iter(&html) {
        let block = &cap[1];
        let Some(link_cap) = RE_H2_LINK.captures(block) else {
            continue;
        };
        let raw_href = decode_html_entities(&link_cap[1]);
        let resolved_url = decode_bing_ck_a_url(&raw_href);
        if !is_safe_public_url(&resolved_url, false) {
            continue;
        }
        let title = strip_html_to_text(&link_cap[2]);
        let snippet = RE_SNIPPET
            .captures(block)
            .map(|c| strip_html_to_text(&c[1]))
            .unwrap_or_default();
        if !title.is_empty() {
            results.push(SearchResult {
                title,
                url: resolved_url,
                snippet,
            });
        }
        if results.len() >= max_results {
            break;
        }
    }
    Ok(results)
}

pub fn fetch_market_quote(symbol: &str) -> Result<String, String> {
    let clean: String = symbol
        .trim()
        .to_ascii_uppercase()
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '.' || *c == '^')
        .collect();
    if clean.is_empty() {
        return Err("Invalid ticker symbol.".into());
    }
    let url = format!("https://query1.finance.yahoo.com/v8/finance/chart/{clean}?interval=1d&range=5d");
    let body = fetch_url_capped(&url, 10)?;
    let data: Value = serde_json::from_str(&body).map_err(|_| "Invalid market quote JSON.".to_string())?;
    let meta = data
        .pointer("/chart/result/0/meta")
        .ok_or_else(|| format!("No quote found for {clean}."))?;
    let price = meta.get("regularMarketPrice").and_then(|v| v.as_f64());
    let prev = meta.get("chartPreviousClose").and_then(|v| v.as_f64());
    let currency = meta.get("currency").and_then(|v| v.as_str()).unwrap_or("USD");
    let short_name = meta.get("shortName").and_then(|v| v.as_str()).unwrap_or(&clean);

    if let Some(p) = price {
        let change_str = if let Some(pc) = prev {
            if pc > 0.0 {
                let diff = p - pc;
                let pct = (diff / pc) * 100.0;
                format!(" ({:+.2} / {:+.2}%)", diff, pct)
            } else {
                String::new()
            }
        } else {
            String::new()
        };
        Ok(format!("{short_name} ({clean}): {p:.2} {currency}{change_str}"))
    } else {
        Err(format!("Price unavailable for {clean}."))
    }
}

pub fn is_captcha_wall(text: &str) -> bool {
    let l = text.to_ascii_lowercase();
    l.contains("verify you are human")
        || l.contains("attention required! | cloudflare")
        || l.contains("captcha")
        || l.contains("enable javascript and cookies to continue")
}

pub fn find_headless_browser() -> Option<PathBuf> {
    let candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ];
    for p in candidates {
        let pb = PathBuf::from(p);
        if pb.is_file() {
            return Some(pb);
        }
    }
    None
}

fn fetch_with_headless_browser(url: &str) -> Option<String> {
    if !is_safe_public_url(url, true) {
        return None;
    }
    let bin = find_headless_browser()?;
    let tmp_profile = std::env::temp_dir().join(format!("vec_hl_{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&tmp_profile);
    let output = Command::new(&bin)
        .args([
            "--headless=new",
            "--incognito",
            "--disable-gpu",
            "--no-first-run",
            "--virtual-time-budget=4500",
            &format!("--user-data-dir={}", tmp_profile.display()),
            "--dump-dom",
            url,
        ])
        .output()
        .ok();
    let _ = std::fs::remove_dir_all(&tmp_profile);
    let out = output?;
    if !out.status.success() {
        return None;
    }
    let mut bytes = out.stdout;
    if bytes.len() > MAX_PAGE_BYTES {
        bytes.truncate(MAX_PAGE_BYTES);
    }
    Some(String::from_utf8_lossy(&bytes).to_string())
}

pub fn fetch_page_smart(url: &str) -> Result<String, String> {
    let html = fetch_url_capped(url, 12)?;
    let title = RE_TITLE
        .captures(&html)
        .map(|c| strip_html_to_text(&c[1]))
        .unwrap_or_default();

    let mut structured = Vec::new();
    for cap in RE_JSON_LD.captures_iter(&html).take(2) {
        let j = cap[1].trim();
        if j.len() < 2500 {
            structured.push(j.to_string());
        }
    }

    let mut text = strip_html_to_text(&html);
    if is_captcha_wall(&text) {
        return Err("Page is protected by a CAPTCHA/anti-bot check (not bypassed).".into());
    }
    // SPA shell heuristic: very short body with heavy JS -> fallback to ephemeral headless browser
    if text.len() < 350 && html.contains("<script") {
        if let Some(dom) = fetch_with_headless_browser(url) {
            let rendered = strip_html_to_text(&dom);
            if !is_captcha_wall(&rendered) && rendered.len() > text.len() {
                text = rendered;
            }
        }
    }
    let preview: String = text.chars().take(4500).collect();
    let mut out = String::new();
    if !title.is_empty() {
        out.push_str(&format!("Title: {title}\n"));
    }
    if !structured.is_empty() {
        out.push_str("Structured JSON-LD:\n");
        for s in structured {
            out.push_str(&s);
            out.push('\n');
        }
    }
    out.push_str(&preview);
    Ok(out)
}

/// Agentic LLM-driven ReAct web researcher (web_search, fetch_page, market_quote, answer).
pub fn research_with_llm(
    config: &AgentConfig,
    query: &str,
    cancel: &AtomicBool,
    on_progress: &dyn Fn(&str),
) -> Result<String, String> {
    if cancel.load(Ordering::SeqCst) {
        return Err("Cancelled.".into());
    }
    on_progress("Searching the web...");

    // Fast path for live stock/crypto tickers if user explicitly asks for price/stock
    let ql = query.to_ascii_lowercase();
    if ql.contains("stock") || ql.contains("price") || ql.contains("btc") || ql.contains("bitcoin") {
        if ql.contains("bitcoin") || ql.contains("btc") {
            if let Ok(q) = fetch_market_quote("BTC-USD") {
                return Ok(q);
            }
        }
    }

    let mut scratchpad = String::new();
    let system_prompt = r#"You are Vector's live web research agent. Use tools to find accurate, up-to-date facts and NEVER fabricate information.
Reply ONLY with a single JSON object in one of these formats:
{"tool": "web_search", "query": "search terms"}
{"tool": "fetch_page", "url": "https://..."}
{"tool": "market_quote", "symbol": "AAPL"}
{"tool": "answer", "text": "Clear, concise final answer citing key facts/sources."}
Always verify facts from tool results before calling "answer". Max 4 tool calls."#;

    for step in 0..4 {
        if cancel.load(Ordering::SeqCst) {
            return Err("Cancelled.".into());
        }
        let user_msg = if scratchpad.is_empty() {
            format!("User question: {query}\nChoose your first tool call.")
        } else {
            format!("User question: {query}\n\nTool observations so far:\n{scratchpad}\nChoose the next tool call or return final answer.")
        };

        let messages = vec![
            LlmMessage {
                role: "system".into(),
                content: system_prompt.into(),
            },
            LlmMessage {
                role: "user".into(),
                content: user_msg,
            },
        ];

        let raw = match call_llm_chat(config, &messages, 0.1, true, Some(30.0), 1024) {
            Ok(r) => r,
            Err(_) if step == 0 => {
                // Offline/LLM-unreachable fallback: direct Bing search summary
                let results = bing_search(query, 4)?;
                if results.is_empty() {
                    return Err("No web search results found.".into());
                }
                let lines: Vec<String> = results
                    .iter()
                    .map(|r| format!("• {} — {}\n  {}", r.title, r.snippet, r.url))
                    .collect();
                return Ok(format!("Web results for \"{query}\":\n{}", lines.join("\n")));
            }
            Err(e) => return Err(e),
        };

        let parsed = extract_json_object(&raw).unwrap_or_else(|| json!({ "tool": "answer", "text": raw }));
        let tool = parsed.get("tool").and_then(|v| v.as_str()).unwrap_or("answer");

        match tool {
            "answer" => {
                let text = parsed
                    .get("text")
                    .and_then(|v| v.as_str())
                    .unwrap_or(&raw)
                    .trim()
                    .to_string();
                if !text.is_empty() {
                    return Ok(text);
                }
            }
            "web_search" => {
                let sq = parsed.get("query").and_then(|v| v.as_str()).unwrap_or(query);
                on_progress(&format!("Searching: {sq}"));
                match bing_search(sq, 5) {
                    Ok(results) => {
                        let summary: Vec<String> = results
                            .iter()
                            .enumerate()
                            .map(|(i, r)| format!("{}. {} | {} | {}", i + 1, r.title, r.url, r.snippet))
                            .collect();
                        scratchpad.push_str(&format!(
                            "\n[web_search: {sq}]\n{}\n",
                            if summary.is_empty() { "No results.".into() } else { summary.join("\n") }
                        ));
                    }
                    Err(e) => scratchpad.push_str(&format!("\n[web_search error: {e}]\n")),
                }
            }
            "fetch_page" => {
                let target_url = parsed.get("url").and_then(|v| v.as_str()).unwrap_or("");
                on_progress("Reading web page...");
                match fetch_page_smart(target_url) {
                    Ok(content) => {
                        let cut: String = content.chars().take(2800).collect();
                        scratchpad.push_str(&format!("\n[fetch_page: {target_url}]\n{cut}\n"));
                    }
                    Err(e) => scratchpad.push_str(&format!("\n[fetch_page error: {e}]\n")),
                }
            }
            "market_quote" => {
                let sym = parsed.get("symbol").and_then(|v| v.as_str()).unwrap_or("");
                on_progress(&format!("Fetching quote for {sym}..."));
                match fetch_market_quote(sym) {
                    Ok(q) => scratchpad.push_str(&format!("\n[market_quote: {sym}] {q}\n")),
                    Err(e) => scratchpad.push_str(&format!("\n[market_quote error: {e}]\n")),
                }
            }
            _ => {
                return Ok(raw.trim().to_string());
            }
        }
    }

    // Final synthesis after max tool steps
    let synth_msgs = vec![
        LlmMessage {
            role: "system".into(),
            content: "Synthesize a clear, honest, concise answer strictly from the observations below. If unsure, say so.".into(),
        },
        LlmMessage {
            role: "user".into(),
            content: format!("Question: {query}\n\nObservations:\n{scratchpad}"),
        },
    ];
    call_llm_chat(config, &synth_msgs, 0.2, false, Some(30.0), 1024)
}

pub fn extract_json_object(text: &str) -> Option<Value> {
    if let Ok(v) = serde_json::from_str::<Value>(text.trim()) {
        if v.is_object() {
            return Some(v);
        }
    }
    let start = text.find('{')?;
    let end = text.rfind('}')?;
    if end > start {
        serde_json::from_str::<Value>(&text[start..=end]).ok()
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ssrf_blocks_private_loopback_cgnat_and_alt_ipv4() {
        assert!(!is_safe_public_url("http://127.0.0.1/admin", false));
        assert!(!is_safe_public_url("http://localhost:11434/api/chat", false));
        assert!(!is_safe_public_url("http://169.254.169.254/latest/meta-data", false));
        assert!(!is_safe_public_url("http://100.64.0.1/internal", false));
        assert!(!is_safe_public_url("http://10.0.0.1/", false));
        assert!(!is_safe_public_url("http://192.168.1.1/", false));
        assert!(!is_safe_public_url("http://[::1]/", false));
        assert!(!is_safe_public_url("ftp://example.com/file", false));
        assert!(!is_safe_public_url("https://user:pass@example.com/", false));
        assert!(is_safe_public_url("https://www.wikipedia.org/wiki/Rust", false));
        assert!(is_safe_public_url("https://8.8.8.8/", false));
    }

    #[test]
    fn decodes_bing_redirect_and_detects_captcha() {
        let target = "https://www.rust-lang.org/";
        let b64 = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(target);
        let bing = format!("https://www.bing.com/ck/a?u=a1{b64}");
        assert_eq!(decode_bing_ck_a_url(&bing), target);
        assert!(is_captcha_wall("Please verify you are human to continue"));
        assert!(!is_captcha_wall("Welcome to Rust documentation"));
    }
}
