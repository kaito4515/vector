use reqwest::blocking::Client;
use serde::{Deserialize, Serialize};
use std::io::Read;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

const USER_AGENT: &str = "Vector-SpeedTest/1.0";
const PING_URLS: &[(&str, &str)] = &[
    ("Cloudflare", "https://speed.cloudflare.com/__down?bytes=0"),
    ("Cloudflare", "https://1.1.1.1/cdn-cgi/trace"),
    ("Google", "https://www.google.com/generate_204"),
];
const DOWNLOAD_ENDPOINTS: &[(&str, &str, usize)] = &[
    ("Cloudflare", "https://speed.cloudflare.com/__down?bytes=4000000", 4),
    ("Hetzner", "https://ash-speed.hetzner.com/10MB.bin", 1),
    ("OVH", "https://proof.ovh.net/files/10Mb.dat", 1),
];
const UPLOAD_URL: &str = "https://speed.cloudflare.com/__up";
const UPLOAD_BYTES: usize = 2_000_000;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SpeedTestResult {
    pub cancelled: bool,
    pub server: String,
    pub ping_ms: f64,
    pub jitter_ms: f64,
    pub download_mbps: f64,
    pub download_mb: f64,
    pub upload_mbps: Option<f64>,
}

fn measure_ping(cancel: &AtomicBool) -> Result<(f64, f64, String), String> {
    let client = Client::builder()
        .timeout(Duration::from_secs(4))
        .user_agent(USER_AGENT)
        .build()
        .map_err(|e| e.to_string())?;

    for &(host, url) in PING_URLS {
        if cancel.load(Ordering::SeqCst) {
            return Ok((0.0, 0.0, String::new()));
        }
        // Warm-up
        if client.get(url).send().is_err() {
            continue;
        }
        let mut latencies = Vec::with_capacity(5);
        for _ in 0..5 {
            if cancel.load(Ordering::SeqCst) {
                return Ok((0.0, 0.0, String::new()));
            }
            let t0 = Instant::now();
            if let Ok(mut resp) = client.get(url).send() {
                let mut sink = [0u8; 64];
                let _ = resp.read(&mut sink);
                latencies.push(t0.elapsed().as_secs_f64() * 1000.0);
            }
            thread::sleep(Duration::from_millis(50));
        }
        if !latencies.is_empty() {
            let mut sorted = latencies.clone();
            sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            let median = sorted[sorted.len() / 2];
            let jitter = if latencies.len() >= 2 {
                let diffs: f64 = latencies.windows(2).map(|w| (w[1] - w[0]).abs()).sum();
                diffs / (latencies.len() - 1) as f64
            } else {
                0.0
            };
            return Ok(((median * 10.0).round() / 10.0, (jitter * 10.0).round() / 10.0, host.into()));
        }
    }
    Err("Could not reach speed test servers — check your internet connection.".into())
}

fn download_stream(url: &str, cancel: &AtomicBool) -> usize {
    let Ok(client) = Client::builder()
        .timeout(Duration::from_secs(12))
        .user_agent(USER_AGENT)
        .build()
    else {
        return 0;
    };
    let Ok(mut resp) = client.get(url).send() else {
        return 0;
    };
    let mut total = 0usize;
    let mut buf = [0u8; 65536];
    let t0 = Instant::now();
    loop {
        if cancel.load(Ordering::SeqCst) || t0.elapsed() > Duration::from_secs(8) {
            break;
        }
        match resp.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => total += n,
            Err(_) => break,
        }
    }
    total
}

fn measure_download(cancel: &Arc<AtomicBool>) -> Result<(f64, String, f64), String> {
    for &(name, url, streams) in DOWNLOAD_ENDPOINTS {
        if cancel.load(Ordering::SeqCst) {
            return Ok((0.0, name.into(), 0.0));
        }
        let t0 = Instant::now();
        let total_bytes: usize = if streams <= 1 {
            download_stream(url, cancel)
        } else {
            let handles: Vec<_> = (0..streams)
                .map(|_| {
                    let c = cancel.clone();
                    thread::spawn(move || download_stream(url, &c))
                })
                .collect();
            handles.into_iter().filter_map(|h| h.join().ok()).sum()
        };
        if cancel.load(Ordering::SeqCst) {
            return Ok((0.0, name.into(), 0.0));
        }
        let elapsed = t0.elapsed().as_secs_f64().max(0.05);
        if total_bytes >= 100_000 {
            let mbps = (total_bytes as f64 * 8.0) / (elapsed * 1_000_000.0);
            let mb = total_bytes as f64 / (1024.0 * 1024.0);
            return Ok(((mbps * 100.0).round() / 100.0, name.into(), (mb * 100.0).round() / 100.0));
        }
    }
    Err("Download test failed (servers unreachable).".into())
}

fn measure_upload(cancel: &AtomicBool) -> Option<f64> {
    if cancel.load(Ordering::SeqCst) {
        return None;
    }
    let client = Client::builder()
        .timeout(Duration::from_secs(12))
        .user_agent(USER_AGENT)
        .build()
        .ok()?;
    let payload = vec![0u8; UPLOAD_BYTES];
    let t0 = Instant::now();
    let resp = client
        .post(UPLOAD_URL)
        .header("Content-Type", "application/octet-stream")
        .body(payload)
        .send()
        .ok()?;
    let _ = resp.bytes();
    let elapsed = t0.elapsed().as_secs_f64().max(0.05);
    let mbps = (UPLOAD_BYTES as f64 * 8.0) / (elapsed * 1_000_000.0);
    Some((mbps * 100.0).round() / 100.0)
}

pub fn run_speedtest(
    cancel: Arc<AtomicBool>,
    on_progress: &dyn Fn(&str),
) -> Result<SpeedTestResult, String> {
    on_progress("Testing ping & jitter...");
    let (ping_ms, jitter_ms, ping_host) = measure_ping(&cancel)?;
    if cancel.load(Ordering::SeqCst) {
        return Ok(SpeedTestResult {
            cancelled: true,
            server: String::new(),
            ping_ms: 0.0,
            jitter_ms: 0.0,
            download_mbps: 0.0,
            download_mb: 0.0,
            upload_mbps: None,
        });
    }

    on_progress(&format!("Ping {ping_ms:.1} ms — testing download speed..."));
    let (down_mbps, down_server, down_mb) = measure_download(&cancel)?;
    if cancel.load(Ordering::SeqCst) {
        return Ok(SpeedTestResult {
            cancelled: true,
            server: String::new(),
            ping_ms: 0.0,
            jitter_ms: 0.0,
            download_mbps: 0.0,
            download_mb: 0.0,
            upload_mbps: None,
        });
    }

    on_progress(&format!("Download {down_mbps:.2} Mbps — testing upload speed..."));
    let up_mbps = measure_upload(&cancel);
    if cancel.load(Ordering::SeqCst) {
        return Ok(SpeedTestResult {
            cancelled: true,
            server: String::new(),
            ping_ms: 0.0,
            jitter_ms: 0.0,
            download_mbps: 0.0,
            download_mb: 0.0,
            upload_mbps: None,
        });
    }

    Ok(SpeedTestResult {
        cancelled: false,
        server: if down_server.is_empty() { ping_host } else { down_server },
        ping_ms,
        jitter_ms,
        download_mbps: down_mbps,
        download_mb: down_mb,
        upload_mbps: up_mbps,
    })
}

pub fn format_speedtest_report(res: &SpeedTestResult) -> String {
    if res.cancelled {
        return "Speed test cancelled.".into();
    }
    let server = if res.server.is_empty() { "Cloudflare" } else { &res.server };
    let up_line = match res.upload_mbps {
        Some(u) => format!("• Upload: {u:.2} Mbps"),
        None => "• Upload: N/A".into(),
    };
    format!(
        "Speed Test Results ({server}):\n• Ping: {:.1} ms (Jitter: {:.1} ms)\n• Download: {:.2} Mbps\n{up_line}",
        res.ping_ms, res.jitter_ms, res.download_mbps
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_speedtest_report() {
        let res = SpeedTestResult {
            cancelled: false,
            server: "Cloudflare".into(),
            ping_ms: 12.4,
            jitter_ms: 1.8,
            download_mbps: 245.5,
            download_mb: 16.0,
            upload_mbps: Some(82.3),
        };
        let txt = format_speedtest_report(&res);
        assert!(txt.contains("Cloudflare"));
        assert!(txt.contains("245.50 Mbps"));
        assert!(txt.contains("82.30 Mbps"));
    }
}
