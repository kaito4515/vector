"""Background task runner that executes ActionSteps and animates the ghost cursor."""

from __future__ import annotations

import ast
import datetime
import operator
import os
from pathlib import Path
import random
import subprocess
import threading
import time
from typing import Callable, List
import urllib.parse
import webbrowser

from agent_brain import APP_ALIASES, ActionStep, LocalAgentBrain, SITE_SEARCH_URLS, is_safe_http_url
from cursor_overlay import GhostCursorOverlay
from local_store import LocalStore, parse_due_time
import win32_utils


SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_eval_math(expr: str) -> float:
    import math

    text = (expr or "").strip()
    if not text or len(text) > 200:
        raise ValueError("Math expression is empty or too long")
    node = ast.parse(text, mode="eval").body

    def _eval(n: ast.AST) -> float:
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return float(n.value)
        if isinstance(n, ast.BinOp) and type(n.op) in SAFE_OPS:
            left = _eval(n.left)
            right = _eval(n.right)
            if isinstance(n.op, ast.Pow):
                if abs(right) > 1000.0 or abs(left) > 1e9:
                    raise ValueError("Exponent or base too large")
                if left < 0 and not float(right).is_integer():
                    raise ValueError("Complex numbers are not supported")
                if abs(left) > 1.0 and abs(right) * math.log10(abs(left)) > 300.0:
                    raise ValueError("Result exceeds float range")
            try:
                res = SAFE_OPS[type(n.op)](left, right)
            except ZeroDivisionError:
                raise ValueError("Division by zero") from None
            except OverflowError:
                raise ValueError("Arithmetic overflow") from None
            if isinstance(res, complex):
                raise ValueError("Complex numbers are not supported")
            val = float(res)
            if not math.isfinite(val):
                raise ValueError("Result is not finite")
            return val
        if isinstance(n, ast.UnaryOp) and type(n.op) in SAFE_OPS:
            val = float(SAFE_OPS[type(n.op)](_eval(n.operand)))
            if not math.isfinite(val):
                raise ValueError("Result is not finite")
            return val
        raise ValueError("Unsupported math expression")

    return _eval(node)


_BLOCKED_WRITE_EXTENSIONS = {
    ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
    ".exe", ".dll", ".scr", ".com", ".msi", ".py", ".pyw", ".pyz", ".pyzw",
    ".lnk", ".url", ".pif", ".cpl", ".msc", ".jar", ".inf", ".scf", ".reg",
    ".hta", ".chm", ".html", ".htm", ".svg", ".iso", ".vhd", ".docm", ".xlsm",
}
_WINDOWS_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *{f"com{i}" for i in range(1, 10)},
    *{f"lpt{i}" for i in range(1, 10)},
}


def _resolve_safe_user_write_path(raw_path: str, safe_mode: bool = True) -> Path:
    """Resolve a user file creation path safely within Desktop/Documents/Downloads.

    Blocks NTFS alternate data streams (`::$DATA`), trailing dots/spaces extension
    bypasses (`test.bat.`, `test.bat `), reserved Windows device names, and symlinks.
    """
    home = Path.home().resolve()
    allowed_roots = [
        (home / "Desktop").resolve(),
        (home / "Documents").resolve(),
        (home / "Downloads").resolve(),
    ]
    cleaned_raw = (raw_path or "Desktop/agent_note.txt").strip()
    p = Path(cleaned_raw)
    if not p.is_absolute():
        p = home / p

    # Inspect raw filename before NTFS normalization (catches 'test.bat.', 'test.bat ', 'test.bat::$DATA')
    raw_name = p.name
    if not raw_name or raw_name in (".", ".."):
        raise PermissionError("Invalid file name.")
    if ":" in raw_name or any(ord(ch) < 32 for ch in raw_name):
        raise PermissionError("Refused filename containing NTFS alternate data stream ':' or control characters.")
    if raw_name != raw_name.rstrip(" ."):
        raise PermissionError("Refused filename with trailing dots or spaces (Windows NTFS bypass protection).")
    if p.stem.lower() in _WINDOWS_RESERVED_NAMES:
        raise PermissionError(f"Refused reserved Windows device name '{p.stem}'.")

    # Reject symlinks in existing parent chain
    cur = p
    for anc in (p, *p.parents):
        try:
            if anc.is_symlink():
                raise PermissionError("Refused writing through symbolic link.")
        except OSError:
            pass

    resolved = p.resolve()
    if not any(root == resolved.parent or root in resolved.parents for root in allowed_roots):
        raise PermissionError(
            "For safety, Vector can only create files inside Desktop, Documents, or Downloads."
        )
    # Check both resolved suffix and normalized suffix after stripping trailing dots/spaces
    eff_suffix = Path(raw_name.rstrip(" .")).suffix.lower()
    if safe_mode and (resolved.suffix.lower() in _BLOCKED_WRITE_EXTENSIONS or eff_suffix in _BLOCKED_WRITE_EXTENSIONS):
        raise PermissionError(
            f"Refused to create potentially executable file type '{eff_suffix or resolved.suffix}' in safe mode."
        )
    return resolved


def _resolve_safe_doc_read_path(raw_path: str) -> Path:
    """Restrict non-picker doc_qa paths to safe user folders (prevents reading config.json/.ssh/etc.)."""
    home = Path.home().resolve()
    allowed_roots = [
        (home / "Desktop").resolve(),
        (home / "Documents").resolve(),
        (home / "Downloads").resolve(),
    ]
    p = Path((raw_path or "").strip())
    if not p.is_absolute():
        p = home / p
    resolved = p.resolve()
    if not any(root == resolved.parent or root in resolved.parents for root in allowed_roots):
        raise PermissionError(
            "For safety, Vector can only read documents inside Desktop, Documents, or Downloads (or attach a file via the paperclip button)."
        )
    return resolved


def _resolve_safe_organize_folder(raw_folder: str) -> Path:
    """Ensure organize_folder only operates inside safe user folders (never C:\\ or home root)."""
    home = Path.home().resolve()
    known = {
        "downloads": (home / "Downloads").resolve(),
        "desktop": (home / "Desktop").resolve(),
        "documents": (home / "Documents").resolve(),
        "pictures": (home / "Pictures").resolve(),
        "videos": (home / "Videos").resolve(),
    }
    key = (raw_folder or "Downloads").strip()
    if key.lower() in known:
        return known[key.lower()]
    p = Path(key)
    if not p.is_absolute():
        p = home / p
    resolved = p.resolve()
    allowed_roots = list(known.values())
    if not any(resolved == root or root in resolved.parents for root in allowed_roots):
        raise PermissionError(
            "For safety, Vector can only organize Downloads, Desktop, Documents, Pictures, or Videos (and their subfolders)."
        )
    return resolved


class TaskRunner:
    """Runs agent tasks in a worker thread while driving the second cursor."""

    def __init__(
        self,
        brain: LocalAgentBrain,
        cursor: GhostCursorOverlay,
        store: LocalStore,
        on_log: Callable[[str, str], None],
        on_state: Callable[[str], None],
        on_notify: Callable[[str, str], None],
        on_reminders_changed: Callable[[], None],
        on_clear_chat: Callable[[], None],
        on_quit: Callable[[], None] | None = None,
        replay_buffer: win32_utils.ReplayBuffer | None = None,
        on_open_browser: Callable[[str], None] | None = None,
        plugin_manager=None,
        on_plugins_changed: Callable[[], None] | None = None,
    ) -> None:
        self.brain = brain
        self.cursor = cursor
        self.store = store
        self.on_log = on_log
        self.on_state = on_state
        self.on_notify = on_notify
        self.on_reminders_changed = on_reminders_changed
        self.on_clear_chat = on_clear_chat
        self.on_quit = on_quit
        self.replay_buffer = replay_buffer
        self.on_open_browser = on_open_browser
        self.plugin_manager = plugin_manager
        self.on_plugins_changed = on_plugins_changed

        self._lock = threading.Lock()
        self._py_exec_lock = threading.Lock()
        self._py_cancel_events: List[threading.Event] = []
        self._task_id: int = 0
        self._cancel_event = threading.Event()
        self._worker: threading.Thread | None = None

    @property
    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def submit(self, command: str, attached_file: str | None = None) -> bool:
        command = command.strip()
        if not command and not attached_file:
            return False
        if not command and attached_file:
            command = "summarize"
        with self._lock:
            if self.is_busy:
                # Allow instant Python / slash / plugin commands to run even while the AI is thinking!
                if not attached_file:
                    py_plan = self.brain.plan_python_only(command)
                    if py_plan is not None:
                        steps, source = py_plan
                        py_cancel = threading.Event()
                        self._py_cancel_events.append(py_cancel)
                        threading.Thread(
                            target=self._run_parallel_python_command,
                            args=(command, steps, source, py_cancel),
                            daemon=True,
                            name="LocalAgentPythonSidecar",
                        ).start()
                        return True
                self.on_log(
                    "AI is still thinking — you can still run Python commands (e.g. /ss, /stats, /open, /py, or 'open notepad'), or click Stop.",
                    "warn",
                )
                return False
            self._task_id += 1
            task_id = self._task_id
            task_cancel = threading.Event()
            self._cancel_event = task_cancel
            worker = threading.Thread(
                target=self._run_command,
                args=(command, attached_file, task_id, task_cancel),
                daemon=True,
                name=f"LocalAgentWorker-{task_id}",
            )
            self._worker = worker
            worker.start()
            return True

    def _run_parallel_python_command(
        self,
        command: str,
        steps: List[ActionStep],
        source: str,
        cancel_ev: threading.Event,
    ) -> None:
        """Execute a deterministic Python command alongside an active AI thinking task."""
        self.on_log(f"> {command}", "user")
        try:
            with self._py_exec_lock:
                for step in steps:
                    if cancel_ev.is_set():
                        break
                    self._execute_step(step, cancel_ev=cancel_ev)
        except Exception as exc:
            if not cancel_ev.is_set():
                self.on_log(f"Error: {exc}", "error")
        finally:
            with self._lock:
                if cancel_ev in self._py_cancel_events:
                    self._py_cancel_events.remove(cancel_ev)

    def cancel(self) -> None:
        with self._lock:
            was_busy = self.is_busy
            self._task_id += 1
            self._cancel_event.set()
            for ev in self._py_cancel_events:
                ev.set()
            self._py_cancel_events.clear()
            self._worker = None
        if was_busy:
            self.cursor.mark_idle()
            self.on_state("idle")
            self.on_log("Task stopped.", "warn")

    def _start_thinking_wander(
        self,
        label: str = "Thinking...",
        cancel_ev: threading.Event | None = None,
    ) -> threading.Event:
        """Gently glide the ghost cursor within a compact zone near the bottom-right widget while thinking."""
        stop_ev = threading.Event()
        active_cancel = cancel_ev or self._cancel_event
        work_l, work_t, work_r, work_b = win32_utils.get_work_area()
        min_x = max(work_l + 40, work_r - 420)
        max_x = max(min_x + 40, work_r - 55)
        min_y = max(work_t + 40, work_b - 260)
        max_y = max(min_y + 40, work_b - 45)

        def _wander() -> None:
            while not stop_ev.is_set() and not active_cancel.is_set():
                tx = random.randint(min_x, max_x)
                ty = random.randint(min_y, max_y)
                dur = random.randint(520, 880)
                self.cursor.move_to(tx, ty, label=label, duration_ms=dur, wait=False)
                # Calm glide + brief natural pause near the widget
                wait_s = (dur / 1000.0) + random.uniform(0.45, 0.95)
                if stop_ev.wait(wait_s) or active_cancel.is_set():
                    break

        threading.Thread(target=_wander, daemon=True).start()
        return stop_ev

    @staticmethod
    def _pick_random_web_point(sw: int, sh: int) -> tuple[int, int]:
        """Return a varied random browser/page coordinate when opening websites."""
        spots = [
            (random.randint(int(sw * 0.18), int(sw * 0.72)), random.randint(44, 68)),    # Address bar
            (random.randint(int(sw * 0.12), int(sw * 0.45)), random.randint(14, 34)),    # Tab strip
            (random.randint(int(sw * 0.15), int(sw * 0.78)), random.randint(82, 106)),   # Bookmarks / top bar
            (random.randint(int(sw * 0.22), int(sw * 0.78)), random.randint(int(sh * 0.22), int(sh * 0.45))),  # Upper page
            (random.randint(int(sw * 0.20), int(sw * 0.80)), random.randint(int(sh * 0.48), int(sh * 0.74))),  # Mid/lower page
        ]
        return random.choice(spots)

    def _run_command(
        self,
        command: str,
        attached_file: str | None = None,
        task_id: int = 0,
        task_cancel: threading.Event | None = None,
    ) -> None:
        cancel_ev = task_cancel or self._cancel_event

        def _is_stale() -> bool:
            return cancel_ev.is_set() or (task_id > 0 and self._task_id != task_id)

        self.on_state("working")
        display_cmd = f"[{Path(attached_file).name}] {command}" if attached_file else command
        self.on_log(f"> {display_cmd}", "user")
        wander_stop: threading.Event | None = None
        try:
            self.cursor.show("Thinking...")
            wander_stop = self._start_thinking_wander("Thinking...", cancel_ev=cancel_ev)

            if attached_file:
                steps = [
                    ActionStep(
                        "doc_qa",
                        {"path": attached_file, "question": command, "user_attached": True},
                        f"Reading {Path(attached_file).name}",
                    )
                ]
                source = "doc-qa"
            else:
                steps, source = self.brain.plan(command)

            if wander_stop is not None:
                wander_stop.set()
                wander_stop = None

            if _is_stale():
                return

            if not steps:
                self.on_log("No actions planned.", "muted")
                return

            if source.startswith("local-llm") and any(s.action != "reply" for s in steps):
                self.on_log(f"Planned {len(steps)} step(s) via {source}", "muted")

            self.brain.remember_turn("user", command)
            for step in steps:
                if _is_stale():
                    break
                self._execute_step(step, cancel_ev=cancel_ev)
            if not _is_stale() and not any(s.action == "reply" for s in steps):
                done_summary = ", ".join((s.description or s.action) for s in steps[:4])
                self.brain.remember_turn("assistant", f"Completed: {done_summary}")
        except Exception as exc:
            if not _is_stale():
                self.on_state("error")
                self.on_log(f"Error: {exc}", "error")
        finally:
            if wander_stop is not None:
                wander_stop.set()
            with self._lock:
                is_current = task_id == 0 or self._task_id == task_id
                if is_current:
                    self._worker = None
            if is_current:
                self.cursor.mark_idle()
                self.on_state("idle")

    def _send_whatsapp_now(
        self,
        recipient: str,
        message: str,
        mode: str,
        sw: int,
        sh: int,
        check_cancel: bool = True,
    ) -> None:
        """Immediately send a WhatsApp message via Web (default) or Desktop App."""
        digits = "".join(ch for ch in recipient if ch.isdigit())
        is_phone = len(digits) >= 7 and all(ch.isdigit() or ch in "+- ()" for ch in recipient)

        if is_phone:
            enc_msg = urllib.parse.quote(message)
            if mode == "app":
                url = f"whatsapp://send?phone={digits}&text={enc_msg}"
                self.cursor.move_to(int(sw * 0.42), int(sh * 0.45), label=f"WhatsApp App -> {recipient}")
                self.cursor.pulse_click()
                webbrowser.open(url)
                time.sleep(2.5)
            else:
                url = f"https://web.whatsapp.com/send?phone={digits}&text={enc_msg}"
                self.cursor.move_to(int(sw * 0.42), 54, label=f"WhatsApp Web -> {recipient}")
                self.cursor.pulse_click()
                webbrowser.open(url)
                for _ in range(50):
                    if check_cancel and self._cancel_event.is_set():
                        return
                    time.sleep(0.1)
            win32_utils.press_key("enter")
            self.on_log(f"Sent WhatsApp ({mode}) to {recipient}: \"{message}\"", "agent")
            return

        # Contact/Group lookup via New Chat search (filters ONLY contact & group names, never message bodies)
        if mode == "app":
            matched = win32_utils.focus_window_by_title("WhatsApp")
            if not matched:
                win32_utils.launch_application("whatsapp")
                time.sleep(2.8)
            time.sleep(0.35)
            win32_utils.press_key("esc")
            time.sleep(0.2)
            self.cursor.move_to(int(sw * 0.22), int(sh * 0.16), label=f"Searching {recipient}")
            self.cursor.pulse_click()
            win32_utils.press_hotkey("ctrl", "n")
            time.sleep(0.45)
            win32_utils.press_hotkey("ctrl", "a")
            win32_utils.press_key("backspace")
            time.sleep(0.15)
            win32_utils.type_text(recipient, char_delay=0.025)
            time.sleep(1.3)
            win32_utils.press_key("down")
            time.sleep(0.15)
            win32_utils.press_key("enter")
        else:
            matched = win32_utils.focus_window_by_title("WhatsApp")
            if not matched:
                webbrowser.open("https://web.whatsapp.com/")
                for _ in range(55):
                    if check_cancel and self._cancel_event.is_set():
                        return
                    time.sleep(0.1)
            time.sleep(0.4)
            win32_utils.press_key("esc")
            time.sleep(0.18)
            win32_utils.press_key("esc")
            time.sleep(0.2)
            self.cursor.move_to(int(sw * 0.22), int(sh * 0.16), label=f"Searching {recipient}")
            self.cursor.pulse_click()
            win32_utils.press_hotkey("ctrl", "alt", "n")
            time.sleep(0.5)
            win32_utils.press_hotkey("ctrl", "a")
            win32_utils.press_key("backspace")
            time.sleep(0.15)
            win32_utils.type_text(recipient, char_delay=0.025)
            time.sleep(1.4)
            win32_utils.press_key("enter")

        time.sleep(0.7)
        self.cursor.move_to(int(sw * 0.55), int(sh * 0.88), label="Typing message")
        win32_utils.type_text(message)
        time.sleep(0.2)
        win32_utils.press_key("enter")
        self.on_log(f"Sent WhatsApp ({mode}) to {recipient}: \"{message}\"", "agent")

    def _send_discord_now(
        self,
        recipient: str,
        message: str,
        mode: str,
        sw: int,
        sh: int,
        check_cancel: bool = True,
    ) -> None:
        """Immediately send a Discord DM, group message, or #channel message via Quick Switcher (Ctrl+K)."""
        if mode == "web":
            matched = win32_utils.focus_window_by_title("Discord")
            if not matched:
                webbrowser.open("https://discord.com/channels/@me")
                for _ in range(50):
                    if check_cancel and self._cancel_event.is_set():
                        return
                    time.sleep(0.1)
        else:
            matched = win32_utils.focus_window_by_title("Discord")
            if not matched:
                win32_utils.launch_application("discord")
                for _ in range(35):
                    if check_cancel and self._cancel_event.is_set():
                        return
                    time.sleep(0.1)
                win32_utils.focus_window_by_title("Discord")

        time.sleep(0.35)
        win32_utils.press_key("esc")
        time.sleep(0.18)
        self.cursor.move_to(int(sw * 0.48), int(sh * 0.36), label=f"Discord -> {recipient}")
        self.cursor.pulse_click()
        # Ctrl+K opens Discord's Quick Switcher (filters ONLY DMs, groups, and #channels by name)
        win32_utils.press_hotkey("ctrl", "k")
        time.sleep(0.4)
        win32_utils.press_hotkey("ctrl", "a")
        win32_utils.press_key("backspace")
        time.sleep(0.12)
        win32_utils.type_text(recipient, char_delay=0.025)
        time.sleep(0.95)
        win32_utils.press_key("enter")
        time.sleep(0.55)
        self.cursor.move_to(int(sw * 0.55), int(sh * 0.90), label="Typing Discord msg")
        win32_utils.type_text(message)
        time.sleep(0.15)
        win32_utils.press_key("enter")
        self.on_log(f"Sent Discord ({mode}) to {recipient}: \"{message}\"", "agent")

    def _type_with_moving_cursor(
        self, text: str, sw: int, sh: int, cancel_ev: threading.Event | None = None
    ) -> None:
        """Type text cleanly into the active editor without moving the ghost cursor while typing."""
        active_cancel = cancel_ev or self._cancel_event
        self.cursor.set_label("Typing...")
        lines = text.split("\n")
        for line_idx, line in enumerate(lines):
            if active_cancel.is_set():
                return
            if line:
                win32_utils.type_text(line, char_delay=0.008)
            if line_idx < len(lines) - 1:
                win32_utils.press_key("enter")

    def _execute_step(self, step: ActionStep, cancel_ev: threading.Event | None = None) -> None:
        active_cancel = cancel_ev or self._cancel_event
        act = step.action
        p = step.params
        sw, sh = win32_utils.get_screen_size()
        cx, cy = sw // 2, sh // 2

        if act == "reply":
            msg = str(p.get("message", ""))
            self.brain.remember_turn("assistant", msg)
            self.cursor.set_label("Done")
            self.on_log(msg, "agent")
            return

        if act == "exit_app":
            self.on_log("Shutting down Vector. See you later!", "muted")
            if self.on_quit is not None:
                self.on_quit()
            return

        if act == "list_plugins":
            if self.plugin_manager is None:
                self.on_log("Plugin system is not initialized.", "warn")
                return
            self.on_log(self.plugin_manager.format_summary(), "agent")
            return

        if act == "reload_plugins":
            if self.plugin_manager is None:
                self.on_log("Plugin system is not initialized.", "warn")
                return
            loaded, errs = self.plugin_manager.reload()
            if self.on_plugins_changed is not None:
                try:
                    self.on_plugins_changed()
                except Exception:
                    pass
            msg = f"Reloaded plugins: {loaded} active" + (f", {errs} error(s)." if errs else ".")
            self.on_log(msg, "agent" if errs == 0 else "warn")
            return

        if act in ("run_plugin_command", "run_plugin_keyword"):
            if self.plugin_manager is None:
                self.on_log("Plugin system is not initialized.", "warn")
                return
            from plugin_manager import PluginAPI

            api = PluginAPI(
                config=self.brain.config,
                on_log=self.on_log,
                on_notify=self.on_notify,
                on_open_browser=self.on_open_browser,
            )
            try:
                if act == "run_plugin_command":
                    cmd_name = str(p.get("command") or "")
                    arg = str(p.get("arg") or "")
                    p_cmd = self.plugin_manager.match_slash(cmd_name)
                    if p_cmd is None:
                        self.on_log(f"Plugin command '{cmd_name}' is no longer loaded.", "warn")
                        return
                    self.cursor.set_label(f"Plugin: {p_cmd.command}")
                    out = p_cmd.handler(arg, api)
                else:
                    text = str(p.get("text") or "")
                    kw = self.plugin_manager.match_keyword(text)
                    if kw is None:
                        return
                    rule, m = kw
                    self.cursor.set_label(f"Plugin: {rule.plugin_id}")
                    out = rule.handler(text, m, api)
                if out is not None and str(out).strip():
                    reply_txt = str(out).strip()
                    self.brain.remember_turn("assistant", reply_txt)
                    self.on_log(reply_txt, "agent")
            except Exception as exc:
                self.on_log(f"Plugin error: {exc}", "error")
            return

        if act == "update_vector":
            import updater

            self.cursor.set_label("Updating...")
            res = updater.apply_update(on_progress=lambda m: self.on_log(m, "muted"))
            if not res.get("ok"):
                self.on_log(f"Update check failed: {res.get('error', 'Unknown error')}", "error")
                return
            if not res.get("updated"):
                self.on_log(str(res.get("message") or "Vector is already up to date!"), "agent")
                return
            self.on_log(f"{res.get('message')} Restarting Vector...", "agent")
            if updater.relaunch_vector() and self.on_quit is not None:
                time.sleep(0.35)
                self.on_quit()
            return

        if act == "open_vector_browser":
            import browser_app

            target = str(p.get("target") or "").strip()
            if self.on_open_browser is not None:
                self.on_open_browser(target)
                display = target or "Vector Start Page"
                self.on_log(f"Opened Browser tab → {display}", "agent")
                return
            app_mode = bool(p.get("app_mode", False))
            bx, by = self._pick_random_web_point(sw, sh)
            self.cursor.move_to(bx, by, label="Vector Browser")
            ok, msg = browser_app.open_vector_browser(target=target, app_mode=app_mode)
            self.on_log(msg, "agent" if ok else "error")
            return

        if act == "speedtest":
            import speedtest_util

            wander = self._start_thinking_wander("Speed Test...", cancel_ev=active_cancel)
            try:
                res = speedtest_util.run_speedtest(
                    on_progress=lambda m: self.on_log(m, "muted"),
                    cancel_event=active_cancel,
                )
            finally:
                wander.set()

            if res.get("cancelled") or active_cancel.is_set():
                return
            report = speedtest_util.format_speedtest_report(res)
            self.brain.remember_turn("assistant", report)
            self.cursor.set_label("Done")
            self.on_log(report, "agent")
            down_mbps = res.get("download_mbps", 0.0)
            up_mbps = res.get("upload_mbps")
            ping_ms = res.get("ping_ms", 0.0)
            summary = (
                f"Ping {ping_ms:.0f} ms • Down {down_mbps:.1f} Mbps • Up {up_mbps:.1f} Mbps"
                if up_mbps is not None
                else f"Ping {ping_ms:.0f} ms • Down {down_mbps:.1f} Mbps"
            )
            self.on_notify("Speed Test Complete", summary)
            return

        if act == "resource_usage":
            stats = win32_utils.get_own_resource_usage()
            msg = (
                f"Current agent resource usage:\n"
                f"• RAM: {stats['ram_mb']} MB\n"
                f"• CPU time: {stats['cpu_sec']}s (~0% when idle)\n"
                f"• GPU: 0% (pure CPU/GDI Tkinter, no GPU acceleration)"
            )
            self.brain.remember_turn("assistant", msg)
            self.on_log(msg, "agent")
            return

        if act == "demo_patrol":
            self.on_log("Running cursor patrol demo...", "agent")
            points = [
                (int(sw * 0.25), int(sh * 0.30), "Scanning workspace"),
                (int(sw * 0.72), int(sh * 0.28), "Checking window"),
                (int(sw * 0.50), int(sh * 0.55), "Ready to assist"),
                (int(sw * 0.82), int(sh * 0.78), "Returning home"),
            ]
            for x, y, lbl in points:
                if active_cancel.is_set():
                    return
                self.cursor.move_to(x, y, label=lbl)
                self.cursor.pulse_click()
                time.sleep(0.32)
            self.on_log("Patrol complete. Cursor will hide during idle.", "agent")
            return

        if act == "move_cursor":
            x = max(0, min(sw - 1, int(p.get("x", cx))))
            y = max(0, min(sh - 1, int(p.get("y", cy))))
            self.cursor.move_to(x, y, label=step.description or f"Move ({x}, {y})")
            self.on_log(f"Moved ghost cursor to ({x}, {y}).", "agent")
            return

        if act == "click":
            cur_x, cur_y = self.cursor.get_position()
            x = max(0, min(sw - 1, int(p.get("x", cur_x))))
            y = max(0, min(sh - 1, int(p.get("y", cur_y))))
            button = str(p.get("button", "left"))
            try:
                clicks = max(1, min(5, int(p.get("clicks", 1))))
            except (TypeError, ValueError):
                clicks = 1
            self.cursor.move_to(x, y, label=step.description or "Clicking")
            self.cursor.pulse_click()
            restore = not self.cursor.config.move_real_cursor
            win32_utils.click_at(x, y, button=button, clicks=clicks, restore_cursor=restore)
            self.on_log(f"Clicked ({button} x{clicks}) at ({x}, {y}).", "agent")
            return

        if act == "scroll":
            direction = str(p.get("direction", "down")).lower()
            try:
                amount = max(1, min(50, int(p.get("amount", 3))))
            except (TypeError, ValueError):
                amount = 3
            delta = (120 * amount) if direction == "up" else (-120 * amount)
            self.cursor.move_to(cx, cy, label=f"Scrolling {direction}")
            self.cursor.pulse_click()
            restore = not self.cursor.config.move_real_cursor
            win32_utils.scroll_at(cx, cy, amount=delta, restore_cursor=restore)
            self.on_log(f"Scrolled {direction} ({amount}).", "agent")
            return

        if act == "type_text":
            text = str(p.get("text", ""))
            self._type_with_moving_cursor(text, sw, sh, cancel_ev=active_cancel)
            preview = text if len(text) <= 40 else text[:37] + "..."
            self.on_log(f"Typed: {preview}", "agent")
            return

        if act == "research_topic":
            query = str(p.get("query", "")).strip()
            target_url = str(p.get("url", "")).strip() or None
            use_llm = bool(self.brain.config.use_local_llm) and self.brain._effective_mode() != "python"

            if not use_llm:
                msg = (
                    "Web research is powered by Ollama. "
                    "Switch to Hybrid mode in Settings to let Ollama search and read the web for you."
                )
                self.brain.remember_turn("assistant", msg)
                self.on_log(msg, "warn")
                return

            from web_scraper import OllamaWebAgent

            self.cursor.move_to(int(sw * 0.42), 54, label=f"Ollama web: {query[:18]}")
            self.cursor.pulse_click()

            def _prog(msg: str) -> None:
                self.cursor.set_label(msg[:28])
                self.on_log(msg, "muted")

            agent = OllamaWebAgent(self.brain.config)
            w_stop = self._start_thinking_wander("Searching...", cancel_ev=active_cancel)
            try:
                res = agent.search_and_answer(
                    query,
                    target_url=target_url,
                    on_progress=_prog,
                    cancel_event=active_cancel,
                )
            finally:
                w_stop.set()
            if active_cancel.is_set():
                return

            answer = str(res.get("answer") or "").strip()
            sources = [str(s).strip() for s in (res.get("sources") or []) if str(s).strip()]
            found = bool(res.get("found", False))
            error = res.get("error")

            if found and answer:
                src_txt = "\nSources:\n" + "\n".join(f"• {s}" for s in sources[:3]) if sources else ""
                self.brain.remember_turn("assistant", answer)
                self.on_log(answer + src_txt, "agent")
                return

            if error and not answer:
                msg = f"I don't know — web search failed: {error}"
            elif answer:
                msg = answer
            else:
                msg = f"I don't know. Ollama searched the web for '{query}' but couldn't find a verified answer."
            src_txt = "\nSources:\n" + "\n".join(f"• {s}" for s in sources[:3]) if sources else ""
            self.brain.remember_turn("assistant", msg)
            self.on_log(msg + src_txt, "agent")
            return

        if act == "write_with_me":
            topic = str(p.get("topic", "")).strip()
            open_target = str(p.get("open_target", "")).strip().lower()
            use_web = bool(p.get("use_web", False))
            use_llm = bool(self.brain.config.use_local_llm) and self.brain._effective_mode() != "python"

            web_facts: List[str] = []
            if use_web:
                if not use_llm:
                    msg = (
                        "Web research is powered by Ollama. "
                        "Switch to Hybrid mode in Settings to let Ollama search the web and draft content for you."
                    )
                    self.brain.remember_turn("assistant", msg)
                    self.on_log(msg, "warn")
                    return

                from web_scraper import OllamaWebAgent

                clean_q = self.brain.extract_clean_topic(topic)
                self.cursor.move_to(int(sw * 0.42), 54, label=f"Ollama web: {clean_q[:20]}")
                self.cursor.pulse_click()

                def _prog(msg: str) -> None:
                    self.cursor.set_label(msg[:28])
                    self.on_log(msg, "muted")

                agent = OllamaWebAgent(self.brain.config)
                w_stop = self._start_thinking_wander("Researching...", cancel_ev=active_cancel)
                try:
                    res = agent.search_and_answer(
                        topic,
                        on_progress=_prog,
                        cancel_event=active_cancel,
                    )
                finally:
                    w_stop.set()
                if active_cancel.is_set():
                    return

                facts = [str(f).strip() for f in (res.get("facts") or []) if str(f).strip()]
                ans = str(res.get("answer") or "").strip()
                if res.get("found") and ans:
                    web_facts.append(ans)
                for f in facts:
                    if f not in web_facts:
                        web_facts.append(f)
                sources = [str(s).strip() for s in (res.get("sources") or []) if str(s).strip()]
                if sources:
                    self.on_log("Sources found:\n" + "\n".join(f"• {s}" for s in sources[:3]), "muted")
                self.on_log(f"Ollama ({self.brain.config.llm_model}) is drafting '{clean_q}'...", "muted")

            doc_name = str(p.get("doc_name", "")).strip()
            if open_target in ("docs", "google docs", "google doc", "gdocs"):
                matched_win = win32_utils.focus_window_by_title(doc_name) if doc_name else None
                if matched_win:
                    self.cursor.move_to(int(sw * 0.45), int(sh * 0.45), label=f"Found '{doc_name}'")
                    self.cursor.pulse_click()
                    win32_utils.click_at(int(sw * 0.45), int(sh * 0.45), restore_cursor=True)
                    self.on_log(f"Found existing doc '{matched_win}' — writing into it...", "agent")
                    time.sleep(0.25)
                else:
                    self.cursor.move_to(int(sw * 0.42), 54, label="Opening Google Docs")
                    self.cursor.pulse_click()
                    webbrowser.open("https://docs.google.com/document/create")
                    if doc_name:
                        self.on_log(f"Doc '{doc_name}' not found — creating a new Google Doc...", "agent")
                    else:
                        self.on_log("Opened a new Google Doc — waiting a moment before typing...", "agent")
                    for _ in range(32):
                        if active_cancel.is_set():
                            return
                        time.sleep(0.1)
            else:
                self.cursor.move_to(int(sw * 0.36), int(sh * 0.40), label="Drafting...")
                self.cursor.pulse_click()

            content = self.brain.generate_collaborative_text(topic, web_facts=web_facts or None)
            if active_cancel.is_set():
                return
            if not content:
                clean_q = self.brain.extract_clean_topic(topic)
                if use_llm:
                    self.on_log(
                        f"I don't know enough verified info to draft '{clean_q}', or Ollama couldn't be reached.",
                        "warn",
                    )
                else:
                    self.on_log(
                        f"Can't draft '{clean_q}' in Python Only mode. "
                        "Switch to Hybrid mode in Settings to let Ollama research and write for you, or say 'type <exact text>'.",
                        "warn",
                    )
                return
            self._type_with_moving_cursor(content, sw, sh, cancel_ev=active_cancel)
            preview = content.replace("\n", " ")
            if len(preview) > 55:
                preview = preview[:52] + "..."
            self.on_log(f"Wrote in editor: \"{preview}\"", "agent")
            return

        if act == "edit_action":
            cmd = str(p.get("command", "")).lower()
            base_x, base_y = int(sw * 0.42), int(sh * 0.44)
            if cmd == "select_all":
                self.cursor.move_to(base_x - 80, base_y - 40, label="Selecting all")
                win32_utils.press_hotkey("ctrl", "a")
                self.cursor.move_to(base_x + 120, base_y + 60, label="Selected all", duration_ms=260)
                self.cursor.pulse_click()
                self.on_log("Selected all text (Ctrl+A).", "agent")
            elif cmd == "select_word":
                self.cursor.move_to(base_x + 40, base_y, label="Selecting word")
                win32_utils.press_hotkey("ctrl", "shift", "left")
                self.cursor.move_to(base_x - 25, base_y, label="Word selected", duration_ms=200)
                self.cursor.pulse_click()
                self.on_log("Selected previous word.", "agent")
            elif cmd == "select_line":
                self.cursor.move_to(base_x - 100, base_y, label="Selecting line")
                win32_utils.press_key("home")
                win32_utils.press_hotkey("shift", "end")
                self.cursor.move_to(base_x + 130, base_y, label="Line selected", duration_ms=240)
                self.cursor.pulse_click()
                self.on_log("Selected current line.", "agent")
            elif cmd == "bold":
                self.cursor.move_to(base_x, base_y, label="Bold")
                self.cursor.pulse_click()
                win32_utils.press_hotkey("ctrl", "b")
                self.on_log("Toggled Bold (Ctrl+B).", "agent")
            elif cmd == "italic":
                self.cursor.move_to(base_x, base_y, label="Italic")
                self.cursor.pulse_click()
                win32_utils.press_hotkey("ctrl", "i")
                self.on_log("Toggled Italic (Ctrl+I).", "agent")
            elif cmd == "underline":
                self.cursor.move_to(base_x, base_y, label="Underline")
                self.cursor.pulse_click()
                win32_utils.press_hotkey("ctrl", "u")
                self.on_log("Toggled Underline (Ctrl+U).", "agent")
            elif cmd == "undo":
                self.cursor.move_to(base_x - 60, base_y - 30, label="Undo")
                self.cursor.pulse_click()
                win32_utils.press_hotkey("ctrl", "z")
                self.on_log("Undid last action (Ctrl+Z).", "agent")
            elif cmd == "redo":
                self.cursor.move_to(base_x + 60, base_y - 30, label="Redo")
                self.cursor.pulse_click()
                win32_utils.press_hotkey("ctrl", "y")
                self.on_log("Redid action (Ctrl+Y).", "agent")
            elif cmd == "paste":
                self.cursor.move_to(base_x, base_y, label="Pasting")
                self.cursor.pulse_click()
                win32_utils.press_hotkey("ctrl", "v")
                self.on_log("Pasted from clipboard (Ctrl+V).", "agent")
            elif cmd == "delete":
                self.cursor.move_to(base_x, base_y, label="Deleting")
                self.cursor.pulse_click()
                win32_utils.press_key("backspace")
                self.on_log("Deleted selection.", "agent")
            return

        if act == "press_key":
            key = str(p.get("key", "enter"))
            self.cursor.set_label(f"Key: {key}")
            win32_utils.press_key(key)
            self.on_log(f"Pressed key: {key}", "agent")
            return

        if act == "hotkey":
            keys = [str(k) for k in p.get("keys", [])]
            if keys:
                self.cursor.set_label("+".join(keys))
                win32_utils.press_hotkey(*keys)
                self.on_log(f"Pressed hotkey: {'+'.join(keys)}", "agent")
            return

        if act == "wait":
            secs = max(0.1, min(30.0, float(p.get("seconds", 1.0))))
            self.cursor.set_label(f"Waiting {secs:g}s")
            end = time.time() + secs
            while time.time() < end:
                if active_cancel.is_set():
                    return
                time.sleep(0.05)
            return

        if act == "open_app":
            raw_app = str(p.get("app", "")).strip().lower()
            alias = APP_ALIASES.get(raw_app)
            alias_target = alias[0] if alias else None
            # Block arbitrary URI schemes, UNC paths, or raw filesystem paths unless matched from APP_ALIASES
            if not alias_target and (
                "://" in raw_app
                or raw_app.endswith(":")
                or raw_app.startswith(("\\\\", "//"))
                or "\\" in raw_app
                or "/" in raw_app
            ):
                self.on_log(f"Blocked unsafe application target '{raw_app}'.", "warn")
                return
            friendly = alias[1] if alias else raw_app.title()
            self.cursor.move_to(int(sw * 0.38), sh - 22, label=f"Opening {friendly}", duration_ms=260)
            self.cursor.pulse_click()
            self.cursor.move_to(int(sw * 0.48), int(sh * 0.48), label=f"Launching {friendly}", duration_ms=240)
            ok, msg = win32_utils.launch_application(raw_app, alias_target=alias_target)
            if not ok and p.get("fallback_search") and raw_app:
                url = f"https://www.google.com/search?q={urllib.parse.quote_plus(raw_app)}"
                self.cursor.move_to(int(sw * 0.42), 54, label=f"Searching {raw_app}")
                self.cursor.pulse_click()
                webbrowser.open(url)
                self.on_log(f"No local app '{raw_app}' found — opened web search instead.", "agent")
                return
            self.on_log(msg, "agent" if ok else "error")
            return

        if act == "close_app":
            raw_app = str(p.get("app", "")).strip().lower()
            alias = APP_ALIASES.get(raw_app)
            alias_target = alias[0] if alias else None
            friendly = alias[1] if alias else raw_app.title()
            # Move cursor purposefully to the top-right 'X' window close button
            self.cursor.move_to(sw - 24, 18, label=f"Closing {friendly}")
            self.cursor.pulse_click("#EF4444")
            ok, msg = win32_utils.close_application(raw_app, alias_target=alias_target)
            self.on_log(msg, "agent" if ok else "warn")
            return

        if act == "open_url":
            url = str(p.get("url", "")).strip()
            wx, wy = self._pick_random_web_point(sw, sh)
            if not is_safe_http_url(url):
                q = url
                safe_url = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"
                self.cursor.move_to(wx, wy, label="Searching safely")
                self.cursor.pulse_click()
                webbrowser.open(safe_url)
                self.on_log(f"Blocked unsafe URL; searched for '{q}' instead.", "warn")
                return
            self.cursor.move_to(wx, wy, label="Opening website")
            self.cursor.pulse_click()
            webbrowser.open(url)
            wx2, wy2 = self._pick_random_web_point(sw, sh)
            self.cursor.move_to(wx2, wy2, label="Loading page", duration_ms=420, wait=False)
            self.on_log(f"Opened {url}", "agent")
            return

        if act == "web_search":
            query = str(p.get("query", "")).strip()
            site = str(p.get("site", "google")).strip().lower()
            template = SITE_SEARCH_URLS.get(site, "https://www.google.com/search?q={q}")
            url = template.format(q=urllib.parse.quote_plus(query))
            wx, wy = self._pick_random_web_point(sw, sh)
            self.cursor.move_to(wx, wy, label=f"Searching {site.title()}")
            self.cursor.pulse_click()
            webbrowser.open(url)
            wx2, wy2 = self._pick_random_web_point(sw, sh)
            self.cursor.move_to(wx2, wy2, label=f"Browsing {site.title()}", duration_ms=420, wait=False)
            self.on_log(f"Searched {site.title()} for '{query}'.", "agent")
            return

        if act == "send_whatsapp":
            recipient = str(p.get("recipient", "")).strip()
            message = str(p.get("message", "")).strip()
            mode = str(p.get("mode", "web")).strip().lower()
            when = str(p.get("when", "") or "").strip()
            if not recipient or not message:
                self.on_log("WhatsApp requires both a recipient and a message.", "warn")
                return

            if when:
                due_dt = parse_due_time(when)
                if due_dt is None:
                    self.on_log(
                        f"Couldn't understand schedule time '{when}'. Try 'in 10m', 'in 30s', or 'at 5:30pm'.",
                        "warn",
                    )
                    return
                delay = max(1.0, (due_dt - datetime.datetime.now()).total_seconds())
                now = datetime.datetime.now()
                due_str = (
                    due_dt.strftime("%I:%M:%S %p")
                    if due_dt.date() == now.date()
                    else due_dt.strftime("%b %d, %I:%M %p")
                )
                self.cursor.set_label(f"Scheduled: {due_str}")
                self.on_log(
                    f"Scheduled WhatsApp ({mode}) to {recipient} for {due_str}: \"{message}\"",
                    "agent",
                )

                def _fire_wa() -> None:
                    time.sleep(delay)
                    try:
                        cur_sw, cur_sh = win32_utils.get_screen_size()
                        self.cursor.show(f"Sending WhatsApp to {recipient}")
                        self._send_whatsapp_now(recipient, message, mode, cur_sw, cur_sh, check_cancel=False)
                        self.on_notify("Scheduled WhatsApp Sent", f"To {recipient}: {message[:80]}")
                    except Exception as exc:
                        self.on_log(f"Scheduled WhatsApp to {recipient} failed: {exc}", "error")
                    finally:
                        self.cursor.mark_idle()

                threading.Thread(target=_fire_wa, daemon=True).start()
                return

            self._send_whatsapp_now(recipient, message, mode, sw, sh, check_cancel=True)
            return

        if act == "send_discord":
            recipient = str(p.get("recipient", "")).strip()
            message = str(p.get("message", "")).strip()
            mode = str(p.get("mode", "app")).strip().lower()
            when = str(p.get("when", "") or "").strip()
            if not recipient or not message:
                self.on_log("Discord requires both a recipient/channel and a message.", "warn")
                return

            if when:
                due_dt = parse_due_time(when)
                if due_dt is None:
                    self.on_log(
                        f"Couldn't understand schedule time '{when}'. Try 'in 10m', 'in 30s', or 'at 5:30pm'.",
                        "warn",
                    )
                    return
                delay = max(1.0, (due_dt - datetime.datetime.now()).total_seconds())
                now = datetime.datetime.now()
                due_str = (
                    due_dt.strftime("%I:%M:%S %p")
                    if due_dt.date() == now.date()
                    else due_dt.strftime("%b %d, %I:%M %p")
                )
                self.cursor.set_label(f"Scheduled: {due_str}")
                self.on_log(
                    f"Scheduled Discord ({mode}) to {recipient} for {due_str}: \"{message}\"",
                    "agent",
                )

                def _fire_dc() -> None:
                    time.sleep(delay)
                    try:
                        cur_sw, cur_sh = win32_utils.get_screen_size()
                        self.cursor.show(f"Sending Discord to {recipient}")
                        self._send_discord_now(recipient, message, mode, cur_sw, cur_sh, check_cancel=False)
                        self.on_notify("Scheduled Discord Sent", f"To {recipient}: {message[:80]}")
                    except Exception as exc:
                        self.on_log(f"Scheduled Discord to {recipient} failed: {exc}", "error")
                    finally:
                        self.cursor.mark_idle()

                threading.Thread(target=_fire_dc, daemon=True).start()
                return

            self._send_discord_now(recipient, message, mode, sw, sh, check_cancel=True)
            return

        if act == "show_desktop":
            self.cursor.move_to(sw - 6, sh - 6, label="Show desktop")
            self.cursor.pulse_click()
            win32_utils.press_hotkey("win", "d")
            self.on_log("Toggled Show Desktop (Win+D).", "agent")
            return

        if act == "volume":
            action = str(p.get("action", "mute")).lower()
            self.cursor.move_to(sw - 140, sh - 24, label=f"Volume {action}")
            self.cursor.pulse_click()
            if action == "mute":
                win32_utils.press_key("volume_mute")
            elif action == "up":
                for _ in range(3):
                    win32_utils.press_key("volume_up")
            elif action == "down":
                for _ in range(3):
                    win32_utils.press_key("volume_down")
            self.on_log(f"Volume {action}.", "agent")
            return

        if act == "screenshot":
            self.cursor.move_to(cx, cy, label="Capturing screen")
            self.cursor.hide_now()  # Hide ghost cursor briefly so it's not in the screenshot
            time.sleep(0.12)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
            out_dir = Path.home() / "Pictures" / "VectorScreenshots"
            out_file = out_dir / f"screenshot_{ts}.png"
            saved = win32_utils.take_screenshot(out_file)
            self.cursor.show("Saved screenshot")
            self.cursor.pulse_click()
            self.on_log(f"Screenshot saved to {saved}", "agent")
            return

        if act == "record_screen":
            raw_secs = p.get("seconds")
            try:
                duration = float(raw_secs) if raw_secs is not None else float(self.brain.config.record_duration_sec)
            except Exception:
                duration = float(self.brain.config.record_duration_sec)
            duration = max(1.0, min(600.0, duration))
            fps = int(getattr(self.brain.config, "record_fps", 12) or 12)
            self.cursor.hide_now()
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
            out_dir = Path.home() / "Videos" / "VectorRecordings"
            out_file = out_dir / f"recording_{ts}.mp4"
            self.on_log(f"Recording screen now for {duration:g}s... (click Stop to finish early)", "muted")
            saved, frame_count = win32_utils.record_screen(
                out_file,
                duration_sec=duration,
                fps=fps,
                cancel_event=active_cancel,
            )
            self.cursor.show("Recording saved")
            self.cursor.pulse_click()
            self.on_notify("Recording Saved", f"Saved {saved.name} ({frame_count} frames)")
            self.on_log(f"Screen recording saved to {saved} ({frame_count} frames)", "agent")
            return

        if act == "record_playback":
            buf = self.replay_buffer
            if buf is None:
                self.on_log("Replay buffer is not initialized.", "warn")
                return
            pb_mode = str(p.get("mode", "")).strip().lower()
            if pb_mode == "on":
                self.brain.config.replay_buffer_enabled = True
                self.brain.config.save()
                buf.start()
                self.on_log(
                    f"Instant Replay buffer started (keeps last {buf.max_seconds}s at {buf.fps} FPS in RAM).",
                    "agent",
                )
                return
            if pb_mode == "off":
                self.brain.config.replay_buffer_enabled = False
                self.brain.config.save()
                buf.stop()
                self.on_log("Instant Replay buffer stopped (0% CPU, 0 MB RAM).", "agent")
                return
            if pb_mode == "status":
                st = buf.stats()
                state_txt = "Running" if st["running"] else "Off"
                self.on_log(
                    f"Replay Buffer: {state_txt} • Buffered: {st['buffered_sec']}s ({st['frames']} frames) • RAM: {st['ram_mb']} MB",
                    "agent",
                )
                return

            if not buf.is_running:
                self.on_log(
                    "Instant Replay buffer is currently OFF. Run '/record playback on' or enable it in Settings first.",
                    "warn",
                )
                return

            raw_secs = p.get("seconds")
            try:
                secs = float(raw_secs) if raw_secs is not None else float(self.brain.config.record_duration_sec)
            except Exception:
                secs = float(self.brain.config.record_duration_sec)
            secs = max(1.0, min(float(buf.max_seconds), secs))
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_dir = Path.home() / "Videos" / "VectorRecordings"
            out_file = out_dir / f"replay_{ts}.mp4"
            saved, frame_count, span = buf.save_last(secs, out_file)
            self.cursor.show("Replay saved")
            self.cursor.pulse_click()
            self.on_notify("Replay Saved", f"Saved last {span:.1f}s ({saved.name})")
            self.on_log(f"Saved last {span:.1f}s playback to {saved} ({frame_count} frames)", "agent")
            return

        if act == "copy_text":
            text = str(p.get("text", ""))
            self.cursor.move_to(cx, cy, label="Copied")
            self.cursor.pulse_click()
            win32_utils.copy_to_clipboard(text)
            self.on_log(f"Copied to clipboard: {text}", "agent")
            return

        if act == "calculate":
            expr = str(p.get("expression", ""))
            self.cursor.move_to(cx + random.randint(-40, 40), cy, label="Calculating")
            val = safe_eval_math(expr)
            formatted = int(val) if val.is_integer() else round(val, 6)
            win32_utils.copy_to_clipboard(str(formatted))
            self.on_log(f"{expr} = {formatted} (copied to clipboard)", "agent")
            return

        if act == "time_now":
            now = datetime.datetime.now().strftime("%A, %B %d, %Y — %I:%M %p")
            self.cursor.set_label("Local time")
            self.on_log(now, "agent")
            return

        if act == "create_file":
            rel = str(p.get("path", "Desktop/agent_note.txt"))
            content = str(p.get("content", ""))
            safe_mode = bool(getattr(self.brain.config, "safe_mode", True))
            target = _resolve_safe_user_write_path(rel, safe_mode=safe_mode)
            self.cursor.move_to(int(sw * 0.35), int(sh * 0.40), label="Writing file")
            self.cursor.pulse_click()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            self.on_log(f"Created file: {target}", "agent")
            return

        if act == "list_files":
            folder_name = str(p.get("folder", "Desktop")).strip()
            folder = _resolve_safe_organize_folder(folder_name)
            self.cursor.move_to(int(sw * 0.35), int(sh * 0.40), label=f"Scanning {folder.name}")
            if not folder.exists():
                self.on_log(f"Folder not found: {folder}", "error")
                return
            items = sorted(folder.iterdir(), key=lambda x: x.name.lower())
            names = [f"{'[D] ' if i.is_dir() else ''}{i.name}" for i in items[:15]]
            extra = f" (+{len(items) - 15} more)" if len(items) > 15 else ""
            summary = ", ".join(names) + extra if names else "(empty)"
            self.on_log(f"{folder.name}: {summary}", "agent")
            return

        if act == "add_note":
            content = str(p.get("content", "")).strip()
            if not content:
                self.on_log("Note content was empty.", "warn")
                return
            self.cursor.move_to(int(sw * 0.72), int(sh * 0.65), label="Saving note")
            self.cursor.pulse_click()
            note = self.store.add_note(content)
            self.on_log(f"Saved note: \"{note.content}\"", "agent")
            return

        if act == "list_notes":
            notes = self.store.list_notes()
            if not notes:
                self.on_log("You have no saved notes yet. Try 'note: Buy milk'.", "agent")
                return
            lines = [f"{i}. {n.content} ({n.created_at})" for i, n in enumerate(notes, 1)]
            self.on_log("Your Notes:\n" + "\n".join(lines), "agent")
            return

        if act == "delete_note":
            idx = int(p.get("index", 0))
            removed = self.store.delete_note(idx)
            if removed:
                self.on_log(f"Deleted note #{idx}: \"{removed.content}\"", "agent")
            else:
                self.on_log(f"Could not find note #{idx}.", "warn")
            return

        if act == "add_reminder":
            when_str = str(p.get("when", "")).strip()
            message = str(p.get("message", "")).strip() or "Reminder"
            due_dt = parse_due_time(when_str)
            if due_dt is None:
                self.on_log(
                    f"Couldn't understand time '{when_str}'. Try 'in 10m', 'in 2 hours', or 'at 3:30 pm'.",
                    "warn",
                )
                return
            self.cursor.move_to(int(sw * 0.76), int(sh * 0.70), label="Setting reminder")
            self.cursor.pulse_click()
            rem = self.store.add_reminder(message, due_dt)
            self.on_reminders_changed()
            self.on_log(f"Reminder set: \"{rem.message}\" ({rem.friendly_due()})", "agent")
            return

        if act == "list_reminders":
            rems = self.store.list_reminders()
            if not rems:
                self.on_log("No reminders set. Try 'remind me in 10m to stretch' or click 🔔.", "agent")
                return
            lines = [f"• {r.message} — {r.friendly_due()}" for r in rems]
            self.on_log("Your Reminders:\n" + "\n".join(lines), "agent")
            return

        if act == "clear_chat":
            self.on_clear_chat()
            return

        if act == "list_clips":
            clips = self.store.list_clips()
            if not clips:
                self.on_log("No clipboard history recorded yet. Copy any text and ask again!", "agent")
                return
            lines = []
            for i, c in enumerate(clips[:10], 1):
                preview = c.text.replace("\n", " ")
                if len(preview) > 55:
                    preview = preview[:52] + "..."
                lines.append(f"{i}. {preview} ({c.copied_at})")
            self.on_log("Recent Copies:\n" + "\n".join(lines) + "\n(Say 'copy clip 1' or open 📋)", "agent")
            return

        if act == "copy_clip":
            idx = int(p.get("index", 1))
            clips = self.store.list_clips()
            if 1 <= idx <= len(clips):
                text = clips[idx - 1].text
                win32_utils.copy_to_clipboard(text)
                preview = text if len(text) <= 45 else text[:42] + "..."
                self.on_log(f"Copied item #{idx} back to clipboard: {preview}", "agent")
            else:
                self.on_log(f"Clipboard item #{idx} not found.", "warn")
            return

        if act == "organize_folder":
            raw_folder = str(p.get("folder", "Downloads")).strip()
            dry_run = bool(p.get("dry_run", False))
            folder_path = _resolve_safe_organize_folder(raw_folder)
            self.cursor.move_to(int(sw * 0.42), int(sh * 0.48), label=f"{'Preview' if dry_run else 'Sorting'} {folder_path.name}")
            self.cursor.pulse_click()
            total, counts = win32_utils.organize_folder(folder_path, dry_run=dry_run)
            if total == 0:
                self.on_log(f"No loose files to organize in {folder_path.name}.", "agent")
                return
            breakdown = ", ".join(f"{cat}: {cnt}" for cat, cnt in sorted(counts.items()))
            if dry_run:
                self.on_log(
                    f"Preview for {folder_path.name} ({total} files would move):\n{breakdown}\n"
                    f"Say 'organize {raw_folder}' to apply.",
                    "agent",
                )
            else:
                self.on_log(f"Organized {total} file(s) in {folder_path.name}:\n{breakdown}", "agent")
            return

        if act == "doc_qa":
            raw_path = str(p.get("path", "")).strip()
            question = str(p.get("question", "summarize")).strip()
            if p.get("user_attached"):
                doc_path = Path(raw_path).resolve()
            else:
                doc_path = _resolve_safe_doc_read_path(raw_path)
            self.cursor.move_to(int(sw * 0.52), int(sh * 0.44), label=f"Reading {doc_path.name}")
            self.cursor.pulse_click()
            doc_text = win32_utils.extract_document_text(doc_path)
            answer = self.brain.answer_document_question(doc_path.name, doc_text, question)
            if active_cancel.is_set():
                return
            self.on_log(answer, "agent")
            return

        if act == "notify":
            title = str(p.get("title", "Local Agent"))
            message = str(p.get("message", "")).strip()
            self.cursor.move_to(int(sw * 0.82), int(sh * 0.78), label="Notification")
            self.cursor.pulse_click()
            self.on_notify(title, message)
            self.on_log(f"Notification sent: \"{message}\"", "agent")
            return

        if act == "timer":
            import math

            try:
                raw_secs = float(p.get("seconds", 10.0))
                if not math.isfinite(raw_secs):
                    raw_secs = 10.0
            except (TypeError, ValueError):
                raw_secs = 10.0
            secs = max(1.0, min(86400.0, raw_secs))
            label = str(p.get("label", "Timer"))
            self.cursor.set_label(f"Timer set: {secs:g}s")
            self.on_log(f"Timer '{label}' started for {secs:g}s.", "agent")

            def _fire() -> None:
                if active_cancel.wait(timeout=secs):
                    return
                self.cursor.show(f"Done: {label}")
                self.cursor.move_to(sw - 140, sh - 90, label=f"Timer: {label}!", wait=False)
                self.cursor.pulse_click("#F59E0B")
                self.on_notify("Timer Finished", label)
                self.on_log(f"Timer finished: {label}!", "agent")
                time.sleep(2.5)
                if not self.is_busy:
                    self.cursor.mark_idle()

            threading.Thread(target=_fire, daemon=True).start()
            return

        self.on_log(f"Unsupported action: {act}", "warn")
