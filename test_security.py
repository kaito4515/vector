"""Security and regression unit tests for Vector."""

from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

from agent_brain import is_safe_http_url
import browser_app
from config import AgentConfig
import llm_client
from task_runner import (
    _resolve_safe_organize_folder,
    _resolve_safe_user_write_path,
    safe_eval_math,
)
import updater


class TestSecurityGuards(unittest.TestCase):
    def test_is_safe_http_url_blocks_credential_phishing_and_raw_ip(self) -> None:
        self.assertTrue(is_safe_http_url("https://github.com/kaito4515/vector"))
        self.assertFalse(is_safe_http_url("https://google.com@evil.com/login"))
        self.assertFalse(is_safe_http_url("https://user:pass@evil.com/"))
        self.assertFalse(is_safe_http_url("http://127.0.0.1:8080/"))
        self.assertFalse(is_safe_http_url("javascript:alert(1)"))
        self.assertFalse(is_safe_http_url("file:///C:/Windows/win.ini"))

    def test_safe_eval_math_blocks_exponent_dos(self) -> None:
        self.assertEqual(safe_eval_math("2 ** 10"), 1024.0)
        with self.assertRaises(ValueError):
            safe_eval_math("9 ** 9 ** 9")
        with self.assertRaises(ValueError):
            safe_eval_math("1 + " * 80 + "1")

    def test_create_file_blocks_traversal_and_executables(self) -> None:
        ok_path = _resolve_safe_user_write_path("Desktop/notes.txt", safe_mode=True)
        self.assertTrue(str(ok_path).endswith("notes.txt"))
        with self.assertRaises(PermissionError):
            _resolve_safe_user_write_path("Desktop/../../evil.txt", safe_mode=True)
        with self.assertRaises(PermissionError):
            _resolve_safe_user_write_path(r"C:\Windows\System32\pwn.txt", safe_mode=True)
        with self.assertRaises(PermissionError):
            _resolve_safe_user_write_path("Desktop/run.bat", safe_mode=True)
        with self.assertRaises(PermissionError):
            _resolve_safe_user_write_path("Documents/script.ps1", safe_mode=True)

    def test_organize_folder_blocks_system_and_home_root(self) -> None:
        dl = _resolve_safe_organize_folder("Downloads")
        self.assertEqual(dl.name.lower(), "downloads")
        with self.assertRaises(PermissionError):
            _resolve_safe_organize_folder(r"C:\Windows")
        with self.assertRaises(PermissionError):
            _resolve_safe_organize_folder(".")

    def test_browser_blocks_unsafe_schemes_and_separates_profiles(self) -> None:
        start_uri = browser_app._ensure_start_page().as_uri()
        self.assertEqual(browser_app.normalize_browser_target("javascript:alert(1)"), start_uri)
        self.assertEqual(browser_app.normalize_browser_target("data:text/html,<h1>x</h1>"), start_uri)
        self.assertEqual(browser_app.normalize_browser_target("file:///C:/Windows/win.ini"), start_uri)
        self.assertNotEqual(browser_app.PROFILE_DIR, browser_app.EXTERNAL_PROFILE_DIR)

    def test_updater_skips_symlinks_and_enforces_size_cap(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zi = zipfile.ZipInfo("vector-main/symlink.py")
            zi.external_attr = (0o120777 << 16)
            zf.writestr(zi, "/etc/passwd")
            zf.writestr("vector-main/ok.py", "x = 1\n")
        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td)
            count = updater._extract_zip_safely(buf.getvalue(), app_dir=app_dir)
            self.assertEqual(count, 1)
            self.assertFalse((app_dir / "symlink.py").exists())
            self.assertTrue((app_dir / "ok.py").exists())

    def test_llm_client_redacts_api_key_in_errors(self) -> None:
        secret = "sk-test-supersecret-99999"
        cfg = AgentConfig(
            llm_provider="openai",
            llm_url="https://api.openai.com/v1/chat/completions",
            llm_model="gpt-4o-mini",
            llm_api_key=secret,
        )
        fake_err = urllib.error.HTTPError(
            cfg.llm_url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(f"Invalid key: {secret}".encode("utf-8")),
        )
        with patch("urllib.request.urlopen", side_effect=fake_err):
            with self.assertRaises(llm_client.LLMRequestError) as ctx:
                llm_client.call_llm_chat(cfg, [{"role": "user", "content": "hi"}])
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)

    def test_ntfs_write_bypasses_and_doc_qa_confinement(self) -> None:
        import task_runner

        # Windows NTFS trailing dot/space, ADS ::$DATA, and reserved device names must all be rejected
        for bad in (
            "Desktop/evil.bat.",
            "Desktop/evil.bat ",
            "Desktop/evil.bat::$DATA",
            "Desktop/CON.txt",
            "Desktop/payload.url",
            "Desktop/payload.html",
        ):
            with self.assertRaises(PermissionError, msg=f"Should block {bad}"):
                task_runner._resolve_safe_user_write_path(bad, safe_mode=True)

        # doc_qa without user_attached flag must block reading config.json / outside Desktop/Documents/Downloads
        with self.assertRaises(PermissionError):
            task_runner._resolve_safe_doc_read_path(r"C:\Windows\win.ini")
        with self.assertRaises(PermissionError):
            task_runner._resolve_safe_doc_read_path(".ssh/id_rsa")

    def test_ssrf_cgnat_alt_ipv4_and_redirect_handler(self) -> None:
        import web_scraper
        import win32_utils

        for bad_url in (
            "http://100.64.0.1/",
            "http://[::ffff:100.64.0.1]/",
            "http://127.1/",
            "http://0177.0.0.1/",
            "http://0x7f.0.0.1/",
            "http://localhost./",
        ):
            self.assertFalse(web_scraper._is_safe_public_url(bad_url), f"web_scraper should block {bad_url}")
            self.assertFalse(win32_utils._is_safe_public_url(bad_url), f"win32_utils should block {bad_url}")

        # Pre-hop redirect handler must block redirects to localhost or ftp://
        handler = web_scraper._SafePublicRedirectHandler()
        req = urllib.request.Request("https://example.com/start")
        for target in ("http://127.0.0.1:11434/api/tags", "ftp://example.com/file"):
            with self.assertRaises(urllib.error.URLError):
                handler.redirect_request(req, None, 302, "Found", {}, target)

    def test_llm_redirect_strips_credentials_and_local_endpoint_check(self) -> None:
        # is_local_endpoint must reject prefix-spoofed hosts and accept IPv6 [::1]
        self.assertFalse(llm_client.is_local_endpoint("https://localhost.attacker.example/v1/chat"))
        self.assertFalse(llm_client.is_local_endpoint("http://127.0.0.1.nip.io/api"))
        self.assertTrue(llm_client.is_local_endpoint("http://[::1]:11434/api/chat"))

        # Cross-origin redirect must strip API keys; HTTPS->HTTP downgrade must fail
        handler = llm_client._NoCredentialLeakRedirectHandler()
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": "Bearer sk-secret", "x-api-key": "sk-secret"},
        )
        redirected = handler.redirect_request(req, None, 302, "Found", {}, "https://other.example/v1")
        self.assertIsNotNone(redirected)
        self.assertFalse(redirected.has_header("Authorization"))
        self.assertFalse(redirected.has_header("X-api-key"))
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://api.openai.com/v1")

    def test_updater_blocks_dotdot_git_and_case_insensitive_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td)
            (app_dir / ".git").mkdir()
            (app_dir / ".git" / "config").write_text("original", encoding="utf-8")
            (app_dir / "plugins").mkdir()
            (app_dir / "plugins" / "user.py").write_text("# user plugin", encoding="utf-8")

            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("vector-main/a/../.git/config", "PWNED")
                zf.writestr("vector-main/.GIT/hooks/post-merge", "PWNED")
                zf.writestr("vector-main/PLUGINS/user.py", "PWNED")
                zf.writestr("vector-main/safe.py", "# ok")

            count = updater._extract_zip_safely(buf.getvalue(), app_dir=app_dir)
            self.assertEqual(count, 1)
            self.assertEqual((app_dir / ".git" / "config").read_text(encoding="utf-8"), "original")
            self.assertEqual((app_dir / "plugins" / "user.py").read_text(encoding="utf-8"), "# user plugin")
            self.assertFalse((app_dir / ".git" / "hooks" / "post-merge").exists())

    def test_llm_action_allowlist_and_browser_xss_sanitization(self) -> None:
        from agent_brain import ActionStep, LocalAgentBrain

        brain = LocalAgentBrain(AgentConfig())
        malicious = [
            ActionStep("update_vector", {}, "Update"),
            ActionStep("exit_app", {}, "Quit"),
            ActionStep("run_plugin_command", {"command": "/hack"}, "Plugin"),
            ActionStep("hotkey", {"keys": ["win", "r"]}, "Run"),
            ActionStep("open_app", {"app": "cmd.exe"}, "Shell"),
            ActionStep("reply", {"message": "Safe reply"}, "Reply"),
        ]
        sanitized = brain._sanitize_llm_steps("hello world", malicious)
        self.assertEqual([s.action for s in sanitized], ["reply"])

        # Browser start page sanitizes malicious theme color payloads
        html = browser_app._build_start_page_html(accent="';alert(1);//", bg_panel="</style><script>alert(1)</script>")
        self.assertNotIn("alert(1)", html)
        self.assertIn("#38BDF8", html)

    def test_media_abi_nan_math_and_plugin_key_isolation(self) -> None:
        import struct
        import audio_capture
        import mp4_encoder
        import local_store
        import plugin_manager
        import task_runner

        # GdiplusStartupInput SuppressExternalCodecs must be at offset 20 (matching Win32 BOOL ABI)
        self.assertEqual(mp4_encoder._GdiplusStartupInput.SuppressExternalCodecs.offset, 20)

        # NaN float sample must not crash audio conversion
        nan_pcm = struct.pack("<ff", float("nan"), 0.5)
        out = audio_capture._convert_to_stereo_s16(nan_pcm, 1, 2, 32, True)
        self.assertEqual(len(out), 4)

        # Math overflow / complex / div-by-zero raise clean ValueError
        for expr in ("(-1)**0.5", "10**500", "1/0"):
            with self.assertRaises(ValueError):
                task_runner.safe_eval_math(expr)

        # Huge reminder duration returns None instead of OverflowError
        self.assertIsNone(local_store.parse_due_time("in 1000000000 days"))

        # PluginAPI hides llm_api_key and blocks config mutation
        cfg = AgentConfig(llm_api_key="sk-secret-key")
        api = plugin_manager.PluginAPI(cfg, lambda *_: None, lambda *_: None)
        self.assertEqual(api.config.llm_api_key, "")
        with self.assertRaises(AttributeError):
            api.config.llm_api_key = "override"


if __name__ == "__main__":
    unittest.main()
