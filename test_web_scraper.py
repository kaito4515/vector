"""Unit tests for the Ollama-directed Agentic Web Scraper (web_scraper.py)."""

from __future__ import annotations

import base64
import json
import threading
import unittest
from unittest.mock import patch

from config import AgentConfig
import web_scraper
from web_scraper import (
    LLMUnreachableError,
    NOT_FOUND_ANSWER,
    OllamaWebAgent,
    _decode_bing_url,
    _extract_meta_tags,
    _extract_page_links,
    _extract_structured_ld_json,
    _html_to_clean_text,
    _is_captcha_wall,
    _is_safe_public_url,
    _needs_js_rendering,
    _parse_tool_call,
    fetch_page_smart,
    find_headless_browser,
)


class TestSafePublicUrl(unittest.TestCase):
    def test_valid_public_urls(self):
        self.assertTrue(_is_safe_public_url("https://example.com"))
        self.assertTrue(_is_safe_public_url("http://www.chess.com/leaderboard"))
        self.assertTrue(_is_safe_public_url("https://www.tokopedia.com/search?q=monitor"))

    def test_rejects_unsafe_and_private_urls(self):
        bad_urls = [
            "",
            "file:///C:/Windows/System32/cmd.exe",
            "javascript:alert(1)",
            "ftp://example.com/file",
            "http://localhost:11434/api/chat",
            "http://127.0.0.1:8080/admin",
            "http://[::1]/secret",
            "http://10.0.0.5/internal",
            "http://192.168.1.1/router",
            "http://172.16.0.1/panel",
            "http://169.254.169.254/latest/meta-data/",
            "http://intranet/dashboard",
            "https://user:pass@example.com/login",
            "https://example.com/has space",
            "https://printer.local/status",
        ]
        for u in bad_urls:
            with self.subTest(url=u):
                self.assertFalse(_is_safe_public_url(u))


class TestHtmlAndStructuredExtraction(unittest.TestCase):
    def test_json_ld_and_meta_and_links_extraction(self):
        sample_html = """
        <html>
          <head>
            <title>Gaming Monitor Store</title>
            <meta name="description" content="Best 144Hz gaming monitors in Indonesia.">
            <meta property="og:description" content="Compare 144Hz monitor prices.">
            <script type="application/ld+json">
            {
              "@context": "https://schema.org",
              "@type": "Product",
              "name": "Xiaomi G24i 180Hz Monitor",
              "offers": {"@type": "Offer", "price": "1499000", "priceCurrency": "IDR"},
              "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.9", "reviewCount": "320"}
            }
            </script>
          </head>
          <body>
            <script>window.__DATA__ = {"secret": 1};</script>
            <h1>Top Monitors</h1>
            <p>Xiaomi G24i 24-inch IPS 180Hz gaming monitor available now.</p>
            <a href="/product/xiaomi-g24i">Xiaomi G24i Details</a>
            <a href="https://example.com/pricing">Pricing Guide</a>
            <a href="javascript:void(0)">Ignore JS</a>
            <a href="/logo.png">Ignore Image</a>
            <a href="http://127.0.0.1/admin">Ignore Localhost</a>
          </body>
        </html>
        """
        structured = _extract_structured_ld_json(sample_html)
        self.assertEqual(len(structured), 1)
        self.assertIn("Xiaomi G24i 180Hz Monitor", structured[0])
        self.assertIn("1499000 IDR", structured[0])
        self.assertIn("Rating 4.9 (320 reviews)", structured[0])

        metas = _extract_meta_tags(sample_html)
        self.assertTrue(any("144Hz gaming monitors" in m for m in metas))

        text = _html_to_clean_text(sample_html)
        self.assertIn("Gaming Monitor Store", text)
        self.assertIn("1499000 IDR", text)
        self.assertNotIn("window.__DATA__", text)

        links = _extract_page_links("https://shop.example.com/", sample_html)
        urls = [u for _, u in links]
        self.assertIn("https://shop.example.com/product/xiaomi-g24i", urls)
        self.assertIn("https://example.com/pricing", urls)
        self.assertFalse(any("logo.png" in u or "127.0.0.1" in u for u in urls))

    def test_decode_bing_ck_a_url(self):
        target = "https://www.chess.com/leaderboard"
        encoded = "a1" + base64.urlsafe_b64encode(target.encode("utf-8")).decode("ascii").rstrip("=")
        bing_href = f"https://www.bing.com/ck/a?u={encoded}&ntb=1"
        self.assertEqual(_decode_bing_url(bing_href), target)


class TestSpaAndCaptchaAndHeadless(unittest.TestCase):
    def test_spa_shell_detected(self):
        tokopedia_shell = '<html><head><title>Tokopedia</title></head><body><div id="zeus-root"></div><p>Memuat, mohon tunggu...</p></body></html>'
        clean = _html_to_clean_text(tokopedia_shell)
        self.assertFalse(_is_captcha_wall(tokopedia_shell, clean))
        self.assertTrue(_needs_js_rendering(tokopedia_shell, clean, status_code=200))

    def test_captcha_wall_detected_and_not_bypassed(self):
        captcha_html = (
            "<html><head><title>Just a moment...</title></head>"
            "<body><p>Please verify you are human to continue.</p>"
            '<div class="cf-turnstile"></div></body></html>'
        )
        clean = _html_to_clean_text(captcha_html)
        self.assertTrue(_is_captcha_wall(captcha_html, clean))

    def test_find_headless_browser_on_windows(self):
        # On Windows with Edge/Chrome installed, this should locate msedge.exe or chrome.exe
        path = find_headless_browser()
        self.assertIsNotNone(path)
        self.assertTrue(path.lower().endswith(("msedge.exe", "chrome.exe")))

    def test_fetch_page_smart_falls_back_to_headless_for_spa(self):
        spa_html = '<html><head><title>React App</title></head><body><div id="root"></div><noscript>Please enable JavaScript</noscript></body></html>'
        rendered_html = (
            "<html><head><title>React App - Prices</title></head>"
            "<body><h1>Live Product List</h1>"
            "<p>LG UltraGear 24GN60R - Rp 1.850.000 - Rating 4.9 stars from 500 buyers. "
            "Great IPS 144Hz 1ms gaming monitor with HDR10 and FreeSync Premium support.</p>"
            '<a href="/product/lg-24gn60r">LG UltraGear 24GN60R</a></body></html>'
        )

        class _FakeResp:
            status = 200
            headers = {"Content-Type": "text/html; charset=utf-8"}

            def geturl(self):
                return "https://spa.example.com/monitors"

            def read(self, _n=-1):
                return spa_html.encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("urllib.request.urlopen", return_value=_FakeResp()), \
             patch.object(web_scraper, "find_headless_browser", return_value=r"C:\msedge.exe"), \
             patch.object(web_scraper, "_render_page_headless", return_value=rendered_html) as mock_render:
            res = fetch_page_smart("https://spa.example.com/monitors")

        mock_render.assert_called_once()
        self.assertTrue(res["ok"])
        self.assertTrue(res["used_headless"])
        self.assertFalse(res["captcha_blocked"])
        self.assertIn("LG UltraGear 24GN60R", res["text"])
        self.assertEqual(len(res["links"]), 1)


class TestDefensiveToolCallParsing(unittest.TestCase):
    def test_parses_clean_and_messy_llm_json(self):
        self.assertEqual(
            _parse_tool_call('{"tool": "web_search", "query": "nvidia stock"}'),
            {"tool": "web_search", "query": "nvidia stock"},
        )
        self.assertEqual(
            _parse_tool_call('Sure! ```json\n{"action": "fetch_page", "arguments": {"url": "https://example.com"}}\n```'),
            {"tool": "fetch_page", "url": "https://example.com"},
        )
        self.assertEqual(
            _parse_tool_call('{"tool": "market_quote", "ticker": "NVDA"}'),
            {"tool": "market_quote", "symbol_or_name": "NVDA"},
        )
        self.assertEqual(
            _parse_tool_call('{"tool": "final_answer", "answer": "NVDA is $135.50."}'),
            {"tool": "answer", "text": "NVDA is $135.50."},
        )
        self.assertIsNone(_parse_tool_call("Just plain text without any JSON"))


class TestOllamaWebAgentLoop(unittest.TestCase):
    def setUp(self):
        self.config = AgentConfig(
            use_local_llm=True,
            llm_provider="ollama",
            llm_url="http://localhost:11434/api/chat",
            llm_model="llama3.2",
            llm_timeout=12.0,
        )
        self.agent = OllamaWebAgent(self.config)

    def test_react_search_fetch_answer_flow(self):
        llm_responses = [
            json.dumps({"tool": "web_search", "query": "chess.com highest blitz elo"}),
            json.dumps({"tool": "fetch_page", "url": "https://www.chess.com/leaderboard"}),
            json.dumps({"tool": "answer", "text": "Magnus Carlsen is #1 with 3340 blitz Elo on Chess.com."}),
        ]
        progress_msgs = []

        with patch.object(OllamaWebAgent, "_call_llm", side_effect=llm_responses), \
             patch.object(
                 web_scraper,
                 "bing_web_search",
                 return_value=[{
                     "title": "Chess.com Leaderboard",
                     "url": "https://www.chess.com/leaderboard",
                     "snippet": "Top blitz players on Chess.com",
                 }],
             ), \
             patch.object(
                 web_scraper,
                 "fetch_page_smart",
                 return_value={
                     "ok": True,
                     "url": "https://www.chess.com/leaderboard",
                     "title": "Chess.com Leaderboard",
                     "text": "#1 Magnus Carlsen 3340 Blitz Elo",
                     "links": [("Blitz", "https://www.chess.com/leaderboard/live/blitz")],
                     "structured": [],
                     "used_headless": False,
                     "captcha_blocked": False,
                     "error": None,
                 },
             ):
            result = self.agent.search_and_answer(
                "Who has the highest blitz elo on chess.com?",
                on_progress=progress_msgs.append,
            )

        self.assertTrue(result["found"])
        self.assertIsNone(result["error"])
        self.assertIn("Magnus Carlsen", result["answer"])
        self.assertIn("https://www.chess.com/leaderboard", result["sources"])
        self.assertTrue(len(result["facts"]) >= 1)
        self.assertTrue(len(progress_msgs) >= 3)

    def test_market_quote_tool_flow(self):
        llm_responses = [
            json.dumps({"tool": "market_quote", "symbol_or_name": "NVDA"}),
            json.dumps({"tool": "answer", "text": "NVIDIA (NVDA) is trading at 138.40 USD."}),
        ]
        with patch.object(OllamaWebAgent, "_call_llm", side_effect=llm_responses), \
             patch.object(
                 web_scraper,
                 "fetch_market_quote",
                 return_value={
                     "ok": True,
                     "symbol": "NVDA",
                     "name": "NVIDIA Corporation",
                     "summary": "[Live Market Quote] NVIDIA Corporation (NVDA, NMS): 138.40 USD (+2.10, +1.54%)",
                     "url": "https://finance.yahoo.com/quote/NVDA",
                     "error": None,
                 },
             ):
            result = self.agent.search_and_answer("What is Nvidia stock price?")

        self.assertTrue(result["found"])
        self.assertIn("138.40", result["answer"])
        self.assertEqual(result["sources"], ["https://finance.yahoo.com/quote/NVDA"])
        self.assertTrue(any("NVDA" in f for f in result["facts"]))

    def test_max_steps_triggers_honest_synthesis(self):
        # 4 tool calls, then 5th call is the final synthesis call
        llm_responses = [
            json.dumps({"tool": "web_search", "query": "obscure nonexistent product 99999"}),
            json.dumps({"tool": "web_search", "query": "obscure product 99999 price"}),
            json.dumps({"tool": "web_search", "query": "obscure product 99999 store"}),
            json.dumps({"tool": "web_search", "query": "obscure product 99999 review"}),
            NOT_FOUND_ANSWER,
        ]
        with patch.object(OllamaWebAgent, "_call_llm", side_effect=llm_responses) as mock_llm, \
             patch.object(web_scraper, "bing_web_search", return_value=[]):
            result = self.agent.search_and_answer("Price of obscure nonexistent product 99999?")

        self.assertEqual(mock_llm.call_count, 5)
        self.assertFalse(result["found"])
        self.assertIsNone(result["error"])
        self.assertIn("I don't know", result["answer"])

    def test_ollama_unreachable_returns_error(self):
        with patch.object(OllamaWebAgent, "_call_llm", side_effect=LLMUnreachableError("Connection refused")):
            result = self.agent.search_and_answer("What is the weather?")

        self.assertFalse(result["found"])
        self.assertIsNotNone(result["error"])
        self.assertIn("Connection refused", result["error"])

    def test_cancel_event_stops_immediately(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(OllamaWebAgent, "_call_llm") as mock_llm:
            result = self.agent.search_and_answer("Check something", cancel_event=cancel)

        mock_llm.assert_not_called()
        self.assertFalse(result["found"])
        self.assertIsNone(result["error"])


if __name__ == "__main__":
    unittest.main()
