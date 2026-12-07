"""Zero-dependency built-in internet speed test (Ping, Jitter, Download Mbps, Upload Mbps).

Uses Cloudflare's public speedtest endpoints (with fallback download mirrors) over pure Python stdlib.
Supports live progress callbacks and instant cancellation.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ssl
import threading
import time
from typing import Any, Callable, Dict, List, Optional
import urllib.request

USER_AGENT = "Vector-SpeedTest/1.0"

PING_URLS = [
    "https://speed.cloudflare.com/__down?bytes=0",
    "https://1.1.1.1/cdn-cgi/trace",
    "https://www.google.com/generate_204",
]

DOWNLOAD_ENDPOINTS = [
    # 4 parallel streams x 4 MB = 16 MB total for accurate broadband saturation
    ("Cloudflare", "https://speed.cloudflare.com/__down?bytes=4000000", 4),
    ("Hetzner", "https://ash-speed.hetzner.com/10MB.bin", 1),
    ("OVH", "https://proof.ovh.net/files/10Mb.dat", 1),
]

UPLOAD_URL = "https://speed.cloudflare.com/__up"
UPLOAD_BYTES = 2_000_000  # 2 MB


def _measure_ping(
    cancel_event: Optional[threading.Event] = None,
    samples: int = 5,
    timeout: float = 4.0,
) -> tuple[float, float, str]:
    """Measure median ping (ms) and jitter (ms) using lightweight HTTPS probes."""
    ctx = ssl.create_default_context()
    for url in PING_URLS:
        latencies: List[float] = []
        # Warm-up request to establish DNS/TLS cache
        try:
            if cancel_event and cancel_event.is_set():
                return 0.0, 0.0, ""
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                resp.read(64)
        except Exception:
            continue

        for _ in range(samples):
            if cancel_event and cancel_event.is_set():
                return 0.0, 0.0, ""
            t0 = time.perf_counter()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                    resp.read(64)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                latencies.append(dt_ms)
            except Exception:
                pass
            time.sleep(0.05)

        if latencies:
            latencies_sorted = sorted(latencies)
            median_ms = latencies_sorted[len(latencies_sorted) // 2]
            if len(latencies) >= 2:
                diffs = [abs(latencies[i] - latencies[i - 1]) for i in range(1, len(latencies))]
                jitter_ms = sum(diffs) / len(diffs)
            else:
                jitter_ms = 0.0
            host = "Cloudflare" if "cloudflare" in url or "1.1.1.1" in url else "Google"
            return round(median_ms, 1), round(jitter_ms, 1), host

    raise RuntimeError("Could not reach speed test servers — check your internet connection.")


def _download_stream(
    url: str,
    cancel_event: Optional[threading.Event],
    timeout: float = 12.0,
    max_seconds: float = 8.0,
) -> int:
    """Download chunks from a single HTTP stream, returning total bytes received."""
    total = 0
    t_start = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        while True:
            if cancel_event and cancel_event.is_set():
                break
            if time.perf_counter() - t_start > max_seconds:
                break
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
    return total


def _measure_download(
    cancel_event: Optional[threading.Event] = None,
) -> tuple[float, str, float]:
    """Measure download speed in Mbps. Returns (mbps, server_name, megabytes_transferred)."""
    last_err = ""
    for name, url, streams in DOWNLOAD_ENDPOINTS:
        if cancel_event and cancel_event.is_set():
            return 0.0, name, 0.0
        try:
            t0 = time.perf_counter()
            if streams <= 1:
                total_bytes = _download_stream(url, cancel_event)
            else:
                with ThreadPoolExecutor(max_workers=streams) as pool:
                    futs = [pool.submit(_download_stream, url, cancel_event) for _ in range(streams)]
                    total_bytes = 0
                    for f in futs:
                        try:
                            total_bytes += int(f.result())
                        except Exception as exc:
                            last_err = str(exc)
            if cancel_event and cancel_event.is_set():
                return 0.0, name, 0.0
            elapsed = max(0.05, time.perf_counter() - t0)
            if total_bytes >= 100_000:
                mbps = (total_bytes * 8.0) / (elapsed * 1_000_000.0)
                return round(mbps, 2), name, round(total_bytes / (1024.0 * 1024.0), 2)
        except Exception as exc:
            last_err = str(exc)
    if cancel_event and cancel_event.is_set():
        return 0.0, "", 0.0
    raise RuntimeError(f"Download test failed ({last_err or 'unreachable'}).")


def _measure_upload(
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 12.0,
) -> Optional[float]:
    """Measure upload speed in Mbps using Cloudflare's upload endpoint."""
    if cancel_event and cancel_event.is_set():
        return None
    payload = b"\x00" * UPLOAD_BYTES
    try:
        req = urllib.request.Request(
            UPLOAD_URL,
            data=payload,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/octet-stream",
            },
            method="POST",
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(64)
        elapsed = max(0.05, time.perf_counter() - t0)
        mbps = (len(payload) * 8.0) / (elapsed * 1_000_000.0)
        return round(mbps, 2)
    except Exception:
        return None


def run_speedtest(
    on_progress: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Run a full Ping + Jitter + Download + Upload internet speed test."""
    def _emit(msg: str) -> None:
        if on_progress:
            try:
                on_progress(msg)
            except Exception:
                pass

    _emit("Testing ping & jitter...")
    ping_ms, jitter_ms, ping_host = _measure_ping(cancel_event=cancel_event)
    if cancel_event and cancel_event.is_set():
        return {"cancelled": True}

    _emit(f"Ping {ping_ms} ms — testing download speed...")
    down_mbps, down_server, down_mb = _measure_download(cancel_event=cancel_event)
    if cancel_event and cancel_event.is_set():
        return {"cancelled": True}

    _emit(f"Download {down_mbps} Mbps — testing upload speed...")
    up_mbps = _measure_upload(cancel_event=cancel_event)
    if cancel_event and cancel_event.is_set():
        return {"cancelled": True}

    return {
        "cancelled": False,
        "server": down_server or ping_host or "Cloudflare",
        "ping_ms": ping_ms,
        "jitter_ms": jitter_ms,
        "download_mbps": down_mbps,
        "download_mb": down_mb,
        "upload_mbps": up_mbps,
    }


def format_speedtest_report(res: Dict[str, Any]) -> str:
    """Format speed test metrics into a clean, readable chat summary."""
    if res.get("cancelled"):
        return "Speed test cancelled."
    server = res.get("server") or "Cloudflare"
    ping_ms = float(res.get("ping_ms") or 0.0)
    jitter_ms = float(res.get("jitter_ms") or 0.0)
    down_mbps = float(res.get("download_mbps") or 0.0)
    up_mbps = res.get("upload_mbps")

    up_line = f"• Upload: {float(up_mbps):.2f} Mbps" if up_mbps is not None else "• Upload: N/A"
    return (
        f"Speed Test Results ({server}):\n"
        f"• Ping: {ping_ms:.1f} ms (Jitter: {jitter_ms:.1f} ms)\n"
        f"• Download: {down_mbps:.2f} Mbps\n"
        f"{up_line}"
    )
