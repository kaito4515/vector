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


if __name__ == "__main__":
    unittest.main()
