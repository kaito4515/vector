"""Tests for smooth Chat <-> Browser popup transitions and dock appear/disappear animations."""

from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from config import AgentConfig
import local_store
from local_store import LocalStore
from taskbar_widget import TaskbarWidget
import win32_utils


class AnimationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_dir = Path(self._tmp.name)
        self._store_patches = [
            patch.object(local_store, "NOTES_PATH", tmp_dir / "notes.json"),
            patch.object(local_store, "REMINDERS_PATH", tmp_dir / "reminders.json"),
            patch.object(local_store, "CLIPBOARD_PATH", tmp_dir / "clipboard_history.json"),
            patch.object(local_store, "CHAT_HISTORY_PATH", tmp_dir / "chat_history.json"),
        ]
        for p in self._store_patches:
            p.start()
        self.config = AgentConfig()
        self.store = LocalStore()
        self.root = tk.Tk()
        self.root.withdraw()
        self.quit_called = False

        # Stub WebView2 startup so tests never launch or lock the live Chromium profile
        self._patch_wv = patch("browser_app.EmbeddedChromiumView.ensure_started", return_value=None)
        self._patch_wv.start()

        self.widget = TaskbarWidget(
            root=self.root,
            config=self.config,
            store=self.store,
            on_submit=lambda _c, _a: True,
            on_cancel=lambda: None,
            on_config_changed=lambda: None,
            on_quit=self._mark_quit,
        )

    def _mark_quit(self) -> None:
        self.quit_called = True

    def tearDown(self) -> None:
        self._patch_wv.stop()
        try:
            self.widget.close_browser()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        for p in self._store_patches:
            p.stop()
        self._tmp.cleanup()

    def _pump_ms(self, duration_ms: int) -> None:
        done = {"flag": False}
        self.root.after(duration_ms, lambda: done.__setitem__("flag", True))
        while not done["flag"]:
            self.root.update()

    def test_win32_set_window_alpha_with_colorkey(self) -> None:
        hwnd = int(self.widget.dock.winfo_id())
        win32_utils.set_window_alpha(hwnd, 0.5, transparent_rgb=(1, 2, 3))
        win32_utils.set_window_alpha(hwnd, 1.0, transparent_rgb=(1, 2, 3))
        self.assertTrue(hwnd > 0)

    def test_dock_startup_appear_animation_reaches_full_opacity(self) -> None:
        # Immediately after init, dock starts fading in smoothly
        self.assertTrue(self.widget._dock_animating)
        self.assertLess(self.widget._dock_alpha, 1.0)
        self._pump_ms(380)
        self.assertFalse(self.widget._dock_animating)
        self.assertAlmostEqual(self.widget._dock_alpha, 1.0, places=2)

    def test_chat_to_browser_and_back_smooth_width_transition(self) -> None:
        self._pump_ms(320)
        self.widget.open_menu(pin=True)
        self._pump_ms(260)
        self.assertTrue(self.widget._menu_open)
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_DEFAULT)

        # Record right-edge anchor before morphing to Browser
        mx_chat, _ = self.widget._compute_menu_pos(self.widget.MENU_W_DEFAULT)
        right_edge = mx_chat + self.widget.MENU_W_DEFAULT

        # Transition Chat -> Browser
        self.widget._switch_view("browser")
        self.assertTrue(self.widget._resize_animating)
        # Mid-transition width should strictly be between default and browser widths
        self._pump_ms(65)
        mid_w = self.widget._current_menu_w
        self.assertGreater(mid_w, self.widget.MENU_W_DEFAULT)
        self.assertLessEqual(mid_w, self.widget.MENU_W_BROWSER)

        # Finish transition
        self._pump_ms(240)
        self.assertFalse(self.widget._resize_animating)
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_BROWSER)
        self.assertEqual(self.widget._active_view, "browser")
        self.assertTrue(self.widget._browser_view._visible)
        mx_browser, _ = self.widget._compute_menu_pos(self.widget.MENU_W_BROWSER)
        self.assertEqual(mx_browser + self.widget.MENU_W_BROWSER, right_edge)

        # Transition Browser -> Chat
        self.widget._switch_view("chat")
        self.assertFalse(self.widget._browser_view._visible)
        self.assertTrue(self.widget._resize_animating)
        self._pump_ms(280)
        self.assertFalse(self.widget._resize_animating)
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_DEFAULT)
        self.assertEqual(self.widget._active_view, "chat")
        self.assertAlmostEqual(self.widget._menu_alpha, 1.0, places=2)

    def test_rapid_mid_transition_reversal_is_clean(self) -> None:
        self._pump_ms(320)
        self.widget.open_menu(pin=True)
        self._pump_ms(260)
        self.widget._switch_view("browser")
        self._pump_ms(55)
        # Reverse immediately mid-flight back to Chat
        self.widget._switch_view("chat")
        self._pump_ms(280)
        self.assertEqual(self.widget._active_view, "chat")
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_DEFAULT)
        self.assertFalse(self.widget._browser_view._visible)
        self.assertFalse(self.widget._resize_animating)

    def test_smooth_close_disappear_animation_invokes_callback(self) -> None:
        self._pump_ms(320)
        self.widget.open_menu(pin=True)
        self._pump_ms(240)
        finished = {"called": False}
        self.widget.animate_close(on_done=lambda: finished.__setitem__("called", True))
        self.assertTrue(self.widget._app_closing)
        self.assertFalse(finished["called"])
        self._pump_ms(320)
        self.assertTrue(finished["called"])


if __name__ == "__main__":
    unittest.main()
