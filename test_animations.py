"""Tests for smooth skeleton transitions, header layout, Browser auto-hide, dock animations,
and running Python commands concurrently while the AI is thinking."""

from __future__ import annotations

import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agent_brain import ActionStep, LocalAgentBrain
import config as config_mod
from config import AgentConfig, POPUP_SIZE_PRESETS
import local_store
from local_store import LocalStore
from task_runner import TaskRunner
from taskbar_widget import TaskbarWidget
import win32_utils


class AnimationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_dir = Path(self._tmp.name)
        self._store_patches = [
            patch.object(config_mod, "CONFIG_PATH", tmp_dir / "config.json"),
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
        self.submitted: list[tuple[str, str | None]] = []
        self.cancel_count = 0

        # Stub WebView2 startup so tests never launch or lock the live Chromium profile
        self._patch_wv = patch("browser_app.EmbeddedChromiumView.ensure_started", return_value=None)
        self._patch_wv.start()

        self.widget = TaskbarWidget(
            root=self.root,
            config=self.config,
            store=self.store,
            on_submit=self._on_submit,
            on_cancel=self._on_cancel,
            on_config_changed=lambda: None,
            on_quit=self._mark_quit,
        )

    def _on_submit(self, cmd: str, attached: str | None) -> bool:
        self.submitted.append((cmd, attached))
        return True

    def _on_cancel(self) -> None:
        self.cancel_count += 1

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

    def _wait_until(self, predicate, timeout_ms: int = 1200) -> bool:
        deadline = time.time() + (timeout_ms / 1000.0)
        while time.time() < deadline:
            self.root.update()
            if predicate():
                return True
            time.sleep(0.002)
        return bool(predicate())

    def test_win32_set_window_alpha_with_colorkey(self) -> None:
        hwnd = int(self.widget.dock.winfo_id())
        win32_utils.set_window_alpha(hwnd, 0.5, transparent_rgb=(1, 2, 3))
        win32_utils.set_window_alpha(hwnd, 1.0, transparent_rgb=(1, 2, 3))
        self.assertTrue(hwnd > 0)

    def test_dock_startup_appear_animation_reaches_full_opacity(self) -> None:
        self.assertTrue(self.widget._dock_animating)
        self.assertLess(self.widget._dock_alpha, 1.0)
        self._pump_ms(380)
        self.assertFalse(self.widget._dock_animating)
        self.assertAlmostEqual(self.widget._dock_alpha, 1.0, places=2)

    def test_chat_to_browser_skeleton_title_and_clean_morph(self) -> None:
        self._pump_ms(320)
        self.widget.open_menu(pin=True)
        self._pump_ms(260)
        self.assertTrue(self.widget._menu_open)
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_DEFAULT)

        mx_chat, _ = self.widget._compute_menu_pos(self.widget.MENU_W_DEFAULT)
        right_edge = mx_chat + self.widget.MENU_W_DEFAULT

        # Transition Chat -> Browser: title, status pill, and nav icons all become skeletons,
        # Browser view stays hidden during morph, and window opacity stays locked at 1.0
        self.widget._switch_view("browser")
        self.assertTrue(self.widget._resize_animating)
        self.assertTrue(self.widget._title_skeleton_active)
        self.assertFalse(bool(self.widget._nav_bar.winfo_manager()))
        self.assertTrue(bool(self.widget._nav_skeleton.winfo_manager()))
        self.assertFalse(self.widget._browser_view._visible)
        self.assertAlmostEqual(self.widget._menu_alpha, 1.0, places=2)

        # Mid-morph (during Phase 2): width is expanding and window stays 100% opaque
        self.assertTrue(self._wait_until(lambda: self.widget._current_menu_w > self.widget.MENU_W_DEFAULT, 800))
        mid_w = self.widget._current_menu_w
        self.assertGreater(mid_w, self.widget.MENU_W_DEFAULT)
        self.assertLessEqual(mid_w, self.widget.MENU_W_BROWSER)
        if self.widget._resize_animating:
            self.assertFalse(self.widget._browser_view._visible)
        self.assertAlmostEqual(self.widget._menu_alpha, 1.0, places=2)

        # Finish transition (Phase 3 completes)
        self.assertTrue(self._wait_until(lambda: not self.widget._resize_animating, 1200))
        self.assertFalse(self.widget._resize_animating)
        self.assertFalse(self.widget._title_skeleton_active)
        self.assertEqual(self.widget._title_lbl.cget("text"), "Browser")
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_BROWSER)
        self.assertEqual(self.widget._active_view, "browser")
        self.assertTrue(self.widget._browser_view._visible)
        mx_browser, _ = self.widget._compute_menu_pos(self.widget.MENU_W_BROWSER)
        self.assertEqual(mx_browser + self.widget.MENU_W_BROWSER, right_edge)

        # Transition Browser -> Chat: body veil fades Browser out, skeleton shows during morph
        self.widget._switch_view("chat")
        self.assertTrue(self.widget._body_veil_visible)
        self.assertTrue(self.widget._title_skeleton_active)
        self.assertTrue(self.widget._resize_animating)
        self.assertTrue(self._wait_until(lambda: not self.widget._resize_animating, 1200))
        self.assertFalse(self.widget._resize_animating)
        self.assertFalse(self.widget._body_veil_visible)
        self.assertFalse(self.widget._browser_view._visible)
        self.assertFalse(self.widget._title_skeleton_active)
        self.assertEqual(self.widget._title_lbl.cget("text"), "Vector")
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_DEFAULT)
        self.assertEqual(self.widget._active_view, "chat")
        self.assertAlmostEqual(self.widget._menu_alpha, 1.0, places=2)

    def test_rapid_mid_transition_reversal_is_clean(self) -> None:
        self._pump_ms(320)
        self.widget.open_menu(pin=True)
        self._pump_ms(260)
        self.widget._switch_view("browser")
        self._pump_ms(110)
        # Reverse immediately mid-flight back to Chat
        self.widget._switch_view("chat")
        self.assertTrue(self._wait_until(lambda: not self.widget._resize_animating, 1200))
        self.assertEqual(self.widget._active_view, "chat")
        self.assertFalse(self.widget._title_skeleton_active)
        self.assertEqual(self.widget._title_lbl.cget("text"), "Vector")
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_DEFAULT)
        self.assertFalse(self.widget._browser_view._visible)
        self.assertFalse(self.widget._resize_animating)

    def test_working_pill_fixed_width_does_not_push_clear_chat_button(self) -> None:
        self._pump_ms(320)
        self.widget.open_menu(pin=True)
        self._pump_ms(260)
        self.root.update_idletasks()
        x_idle = self.widget._clear_chat_btn.winfo_x()
        w_pill_idle = self.widget._status_pill.winfo_width()

        self.widget._set_state_ui("working")
        self.root.update_idletasks()
        x_working = self.widget._clear_chat_btn.winfo_x()
        w_pill_working = self.widget._status_pill.winfo_width()

        self.assertEqual(w_pill_idle, w_pill_working)
        self.assertEqual(x_idle, x_working)
        # Ensure Clear Chat button is never compressed/clipped on Small (392px)
        self.assertEqual(self.widget._clear_chat_btn.winfo_width(), 24)
        # Ensure '● Working' fits cleanly inside the pill with margin on both sides (never clipped!)
        self.assertGreaterEqual(w_pill_working, self.widget._status_inner.winfo_reqwidth() + 6)

    def test_browser_tab_does_not_force_pin_and_hides_when_not_hovered(self) -> None:
        self._pump_ms(320)
        # Open via hover (unpinned)
        self.widget.open_menu(pin=False)
        self._pump_ms(260)
        self.assertFalse(self.widget._pinned)

        self.widget._switch_view("browser")
        self._pump_ms(450)
        self.assertEqual(self.widget._active_view, "browser")
        self.assertFalse(self.widget._pinned)

        # Simulate pointer far away from both popup and dock -> hover watcher closes popup
        with patch("win32_utils.get_real_cursor_pos", return_value=(0, 0)):
            self._pump_ms(max(650, int(self.config.hover_close_delay_ms) + 450))
        self.assertFalse(self.widget._menu_open)

    def test_composer_allows_submitting_command_while_working(self) -> None:
        self._pump_ms(320)
        self.widget.open_menu(pin=True)
        self._pump_ms(240)
        self.widget._set_state_ui("working")

        # Empty input + submit while working -> cancels active AI task
        self.widget._handle_submit()
        self.assertEqual(self.cancel_count, 1)
        self.assertEqual(self.submitted, [])

        # Typed Python command while working -> submits instead of cancelling
        self.widget._clear_placeholder()
        self.widget._input_text.insert("1.0", "/py 6 * 7")
        self.widget._refresh_send_btn()
        self.assertEqual(self.widget._send_btn._icon, "send")
        self.widget._handle_submit()
        self.assertEqual(self.cancel_count, 1)
        self.assertEqual(self.submitted, [("/py 6 * 7", None)])
        # After submitting, empty input reverts button back to Stop while still working
        self.assertEqual(self.widget._send_btn._icon, "stop")

    def test_popup_size_presets_default_small_and_resize_live(self) -> None:
        self._pump_ms(340)
        self.assertEqual(self.config.popup_size, "small")
        self.assertEqual(self.widget.MENU_W_DEFAULT, POPUP_SIZE_PRESETS["small"]["width"])
        self.widget.open_menu(pin=True)
        self.assertTrue(self._wait_until(lambda: not self.widget._menu_animating, 1000))

        # Switch to Medium -> DWM body veil fades live tab out, unpacks for zero-jitter resize, then fades back in
        self.widget._select_popup_size("medium")
        self.assertEqual(self.config.popup_size, "medium")
        self.assertTrue(self.widget._resize_animating)
        self.assertTrue(self.widget._body_veil_visible)
        self.assertTrue(self.widget._title_skeleton_active)
        self.assertFalse(bool(self.widget._status_pill.winfo_manager()))
        self.assertFalse(bool(self.widget._nav_bar.winfo_manager()))
        self.assertTrue(bool(self.widget._nav_skeleton.winfo_manager()))
        self.assertTrue(self._wait_until(lambda: not self.widget._resize_animating, 1200))
        self.assertFalse(self.widget._body_veil_visible)
        self.assertFalse(self.widget._title_skeleton_active)
        self.assertTrue(bool(self.widget._chat_view.winfo_manager()))
        self.assertTrue(bool(self.widget._status_pill.winfo_manager()))
        self.assertTrue(bool(self.widget._nav_bar.winfo_manager()))
        self.assertFalse(bool(self.widget._nav_skeleton.winfo_manager()))
        exp_m_w, exp_m_br, exp_m_h = self.widget._resolve_popup_dimensions("medium")
        self.assertEqual(self.widget._current_menu_w, exp_m_w)
        self.assertEqual(self.widget._current_menu_h, exp_m_h)
        self.assertEqual(self.widget.MENU_W_BROWSER, exp_m_br)

        # Switch to Big -> grows further and clamps to screen bounds
        self.widget._select_popup_size("big")
        self.assertEqual(self.config.popup_size, "big")
        self.assertTrue(self._wait_until(lambda: not self.widget._resize_animating, 1200))
        exp_b_w, exp_b_br, exp_b_h = self.widget._resolve_popup_dimensions("big")
        self.assertEqual(self.widget._current_menu_w, exp_b_w)
        self.assertEqual(self.widget._current_menu_h, exp_b_h)
        self.assertEqual(self.widget.MENU_W_BROWSER, exp_b_br)

        # Back to Small
        self.widget._select_popup_size("small")
        self.assertTrue(self._wait_until(lambda: not self.widget._resize_animating, 1200))
        self.assertEqual(self.widget._current_menu_w, POPUP_SIZE_PRESETS["small"]["width"])

    def test_transition_duration_setting_and_instant_mode(self) -> None:
        self._pump_ms(340)
        self.widget.open_menu(pin=True)
        self.assertTrue(self._wait_until(lambda: not self.widget._menu_animating, 1000))

        # Custom duration clamping (0..1000ms)
        self.widget._var_trans_ms.set("2500")
        self.widget._apply_custom_transition_ms()
        self.assertEqual(self.config.transition_duration_ms, 1000)

        self.widget._var_trans_ms.set("-20")
        self.widget._apply_custom_transition_ms()
        self.assertEqual(self.config.transition_duration_ms, 0)

        # At 0ms (Instant), switching Chat -> Browser completes synchronously without animating
        self.widget._switch_view("browser")
        self.assertFalse(self.widget._resize_animating)
        self.assertFalse(self.widget._title_skeleton_active)
        self.assertEqual(self.widget._current_menu_w, self.widget.MENU_W_BROWSER)
        self.assertEqual(self.widget._title_lbl.cget("text"), "Browser")
        self.assertTrue(self.widget._browser_view._visible)

    def test_ambient_glow_setting_and_browser_html_sync(self) -> None:
        from browser_app import _build_start_page_html

        # Default config enables ambient glow
        self.assertTrue(self.config.ambient_glow)
        html_on = _build_start_page_html(accent="#38BDF8", ambient_glow=True)
        html_off = _build_start_page_html(accent="#38BDF8", ambient_glow=False)
        self.assertIn("rgba(56, 189, 248, 0.16)", html_on)
        self.assertIn("rgba(56, 189, 248, 0.0)", html_off)
        self.assertIn("overflow: hidden;", html_on)
        self.assertIn("overscroll-behavior: none;", html_on)
        self.assertIn("background: var(--bg);", html_on)

        self._pump_ms(320)
        self.widget.open_menu(pin=True)
        # Glow must appear immediately with open_menu() (not delayed until after slide-in finishes!)
        self.assertTrue(self.widget._ambient_glow_visible)
        self.assertTrue(self._wait_until(lambda: not self.widget._menu_animating, 1000))
        # Glow stays visible after taskbar sync and chat focus
        self.widget._sync_to_taskbar(force=True)
        self.assertTrue(self.widget._ambient_glow_visible)

        # Turning off the Settings toggle hides it immediately
        self.widget._var_ambient_glow.set(False)
        self.widget._on_ambient_glow_toggle()
        self.assertFalse(self.config.ambient_glow)
        self.assertFalse(self.widget._ambient_glow_visible)

        # Turning it back on restores it on non-Browser tabs
        self.widget._var_ambient_glow.set(True)
        self.widget._on_ambient_glow_toggle()
        self.assertTrue(self.config.ambient_glow)
        self.assertTrue(self.widget._ambient_glow_visible)

        # Switching to Browser tab hides the overlay (Browser start page renders its own CSS glow)
        self.config.transition_duration_ms = 0
        self.widget._switch_view("browser")
        self.assertFalse(self.widget._ambient_glow_visible)

        # Back to Chat restores it, and closing the popup hides it cleanly
        self.widget._switch_view("chat")
        self.assertTrue(self.widget._ambient_glow_visible)
        self.widget.close_menu(force=True)
        self.assertFalse(self.widget._ambient_glow_visible)
        self.assertTrue(self._wait_until(lambda: not self.widget._menu_closing, 1000))
        self.assertFalse(self.widget._ambient_glow_visible)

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


class ConcurrentPythonCommandsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_dir = Path(self._tmp.name)
        self._store_patches = [
            patch.object(config_mod, "CONFIG_PATH", tmp_dir / "config.json"),
            patch.object(local_store, "NOTES_PATH", tmp_dir / "notes.json"),
            patch.object(local_store, "REMINDERS_PATH", tmp_dir / "reminders.json"),
            patch.object(local_store, "CLIPBOARD_PATH", tmp_dir / "clipboard_history.json"),
            patch.object(local_store, "CHAT_HISTORY_PATH", tmp_dir / "chat_history.json"),
        ]
        for p in self._store_patches:
            p.start()
        self.config = AgentConfig(ai_mode="hybrid")
        self.store = LocalStore()
        self.brain = LocalAgentBrain(self.config)

    def tearDown(self) -> None:
        for p in self._store_patches:
            p.stop()
        self._tmp.cleanup()

    def test_plan_python_only_separates_python_from_llm(self) -> None:
        self.assertIsNotNone(self.brain.plan_python_only("/py 2 + 2"))
        self.assertIsNotNone(self.brain.plan_python_only("/stats"))
        self.assertIsNotNone(self.brain.plan_python_only("open notepad"))
        self.assertIsNotNone(self.brain.plan_python_only("calculate 12 * 12"))
        # LLM-only prompts return None
        self.assertIsNone(self.brain.plan_python_only("/ask tell me a poem"))
        self.assertIsNone(self.brain.plan_python_only("/search latest gpu benchmarks"))
        self.assertIsNone(self.brain.plan_python_only("explain quantum entanglement in detail"))

    def test_python_command_executes_while_ai_is_thinking(self) -> None:
        ai_release = threading.Event()
        ai_started = threading.Event()
        logs: list[tuple[str, str]] = []
        states: list[str] = []

        orig_plan = self.brain.plan

        def slow_plan(cmd: str):
            if cmd == "explain gravity":
                ai_started.set()
                ai_release.wait(timeout=3.0)
                return [ActionStep("reply", {"message": "Gravity pulls masses together."}, "Replying")], "ollama-chat"
            return orig_plan(cmd)

        cursor = MagicMock()
        runner = TaskRunner(
            brain=self.brain,
            cursor=cursor,
            store=self.store,
            on_log=lambda m, t="agent": logs.append((m, t)),
            on_state=lambda s: states.append(s),
            on_notify=lambda _t, _m: None,
            on_reminders_changed=lambda: None,
            on_clear_chat=lambda: None,
        )

        with patch.object(self.brain, "plan", side_effect=slow_plan):
            self.assertTrue(runner.submit("explain gravity"))
            self.assertTrue(ai_started.wait(timeout=1.0))
            self.assertTrue(runner.is_busy)

            # While AI is blocked thinking, a Python command executes immediately!
            self.assertTrue(runner.submit("calculate 6 * 7"))
            deadline = time.time() + 1.5
            while time.time() < deadline:
                if any("42" in m for m, _t in logs):
                    break
                time.sleep(0.02)
            self.assertTrue(any("42" in m for m, _t in logs), f"Expected 42 in logs, got {logs}")
            # AI task is STILL running and has NOT been cancelled or marked idle!
            self.assertTrue(runner.is_busy)

            # Another LLM-only prompt while AI is thinking is politely rejected
            self.assertFalse(runner.submit("/ask write a haiku"))

            # Now release AI task -> finishes cleanly
            ai_release.set()
            deadline = time.time() + 1.5
            while time.time() < deadline and runner.is_busy:
                time.sleep(0.02)
            self.assertFalse(runner.is_busy)
            self.assertTrue(any("Gravity pulls masses together." in m for m, _t in logs))


if __name__ == "__main__":
    unittest.main()
