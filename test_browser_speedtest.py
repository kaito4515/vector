"""Unit tests for Vector's built-in Chromium browser and internet speed test."""

from __future__ import annotations

import unittest

from agent_brain import LocalAgentBrain
import browser_app
from config import AgentConfig
import speedtest_util


class TestBrowserAndSpeedTest(unittest.TestCase):
    def test_normalize_browser_target(self) -> None:
        self.assertEqual(browser_app.normalize_browser_target("https://example.com"), "https://example.com")
        self.assertEqual(browser_app.normalize_browser_target("github.com/kaito4515/vector"), "https://github.com/kaito4515/vector")
        self.assertIn("google.com/search?q=python+chromium", browser_app.normalize_browser_target("python chromium"))
        self.assertTrue(browser_app.normalize_browser_target("").startswith("file:///"))

    def test_find_chromium_binary_on_windows(self) -> None:
        exe, engine = browser_app.find_chromium_binary()
        self.assertTrue(exe and engine in ("Chrome", "Edge", "Brave", "Chromium"))

    def test_find_webview2_dll_on_windows(self) -> None:
        dll = browser_app.find_webview2_dll()
        self.assertTrue(dll and dll.lower().endswith("embeddedbrowserwebview.dll"))

    def test_brain_routes_browser_and_speedtest(self) -> None:
        cfg = AgentConfig(ai_mode="python", use_local_llm=False)
        brain = LocalAgentBrain(cfg)

        steps, _ = brain.plan("/speedtest")
        self.assertEqual(steps[0].action, "speedtest")

        steps2, _ = brain.plan("test my internet speed")
        self.assertEqual(steps2[0].action, "speedtest")

        steps3, _ = brain.plan("/browser github.com")
        self.assertEqual(steps3[0].action, "open_vector_browser")
        self.assertEqual(steps3[0].params.get("target"), "github.com")

        steps4, _ = brain.plan("open built-in browser")
        self.assertEqual(steps4[0].action, "open_vector_browser")

    def test_format_speedtest_report(self) -> None:
        txt = speedtest_util.format_speedtest_report(
            {
                "server": "Cloudflare",
                "ping_ms": 12.4,
                "jitter_ms": 1.3,
                "download_mbps": 154.25,
                "upload_mbps": 42.10,
            }
        )
        self.assertIn("Cloudflare", txt)
        self.assertIn("12.4 ms", txt)
        self.assertIn("154.25 Mbps", txt)
        self.assertIn("42.10 Mbps", txt)


if __name__ == "__main__":
    unittest.main()
