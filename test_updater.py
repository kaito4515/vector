"""Unit tests for the zero-dependency 1-click Vector updater."""

from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import updater


class TestVectorUpdater(unittest.TestCase):
    def test_extract_zip_preserves_user_json_files_and_updates_code(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("vector-main/main.py", "print('new main')\n")
            zf.writestr("vector-main/config.json", '{"ai_mode": "python"}\n')
            zf.writestr("vector-main/notes.json", "[]\n")
            zf.writestr("vector-main/README.md", "# Updated README\n")
        zip_bytes = buf.getvalue()

        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td)
            (app_dir / "main.py").write_text("print('old main')\n", encoding="utf-8")
            (app_dir / "config.json").write_text('{"ai_mode": "hybrid", "llm_api_key": "secret"}\n', encoding="utf-8")
            (app_dir / "notes.json").write_text('["keep my note"]\n', encoding="utf-8")

            updated = updater._extract_zip_safely(zip_bytes, app_dir=app_dir)

            self.assertEqual(updated, 2)
            self.assertEqual((app_dir / "main.py").read_text(encoding="utf-8"), "print('new main')\n")
            self.assertEqual((app_dir / "README.md").read_text(encoding="utf-8"), "# Updated README\n")
            self.assertIn("secret", (app_dir / "config.json").read_text(encoding="utf-8"))
            self.assertIn("keep my note", (app_dir / "notes.json").read_text(encoding="utf-8"))

    def test_check_for_update_compares_shas(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td)
            (app_dir / ".vector_version").write_text("aaa111122223333\n", encoding="utf-8")
            with patch.object(updater, "fetch_remote_commit", return_value={"sha": "bbb444455556666", "message": "New release"}):
                res = updater.check_for_update(app_dir=app_dir)
            self.assertTrue(res["ok"])
            self.assertTrue(res["update_available"])
            self.assertEqual(res["remote_sha"], "bbb444455556666")

            with patch.object(updater, "fetch_remote_commit", return_value={"sha": "aaa111122223333", "message": "Same"}):
                res_same = updater.check_for_update(app_dir=app_dir)
            self.assertTrue(res_same["ok"])
            self.assertFalse(res_same["update_available"])

    def test_get_display_version_formats_version_and_sha(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td)
            self.assertEqual(updater.get_display_version(app_dir), f"v{updater.APP_VERSION}")
            (app_dir / ".vector_version").write_text("abcdef1234567890\n", encoding="utf-8")
            self.assertEqual(updater.get_display_version(app_dir), f"v{updater.APP_VERSION} (abcdef1)")


if __name__ == "__main__":
    unittest.main()
