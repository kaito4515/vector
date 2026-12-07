"""Entry point for the Lightweight Local Cursor AI Agent."""

from __future__ import annotations

import threading
import tkinter as tk

from agent_brain import LocalAgentBrain
from config import AgentConfig
from cursor_overlay import GhostCursorOverlay
from llm_client import detect_local_llms, is_local_endpoint
from local_store import LocalStore
from plugin_manager import PluginManager
from task_runner import TaskRunner
from taskbar_widget import TaskbarWidget
from toast_notifier import ToastNotifier
import win32_utils


def main() -> None:
    win32_utils.enable_dpi_awareness()
    config = AgentConfig.load()
    store = LocalStore()

    root = tk.Tk()
    root.withdraw()
    root.title("Vector — Local Desktop Agent")
    try:
        from pathlib import Path as _Path

        _ico = _Path(__file__).resolve().parent / "vector.ico"
        if _ico.is_file():
            root.iconbitmap(str(_ico))
    except Exception:
        pass

    cursor = GhostCursorOverlay(root, config)
    plugin_manager = PluginManager(config)
    plugin_manager.reload()
    brain = LocalAgentBrain(config, plugin_manager=plugin_manager)
    notifier = ToastNotifier(root, config)
    replay_buffer = win32_utils.ReplayBuffer(
        max_seconds=int(getattr(config, "replay_max_seconds", 60) or 60),
        fps=int(getattr(config, "replay_fps", 6) or 6),
    )
    if getattr(config, "replay_buffer_enabled", True):
        replay_buffer.start()

    widget_holder: dict[str, TaskbarWidget] = {}

    def on_log(msg: str, tag: str = "agent") -> None:
        w = widget_holder.get("widget")
        if w is not None:
            w.append_log(msg, tag)

    def on_state(state: str) -> None:
        w = widget_holder.get("widget")
        if w is not None:
            w.set_state(state)

    def on_notify(title: str, message: str) -> None:
        notifier.show(title, message)

    def on_reminders_changed() -> None:
        w = widget_holder.get("widget")
        if w is not None:
            w.refresh_reminders()

    def on_clear_chat() -> None:
        brain.clear_turns()
        w = widget_holder.get("widget")
        if w is not None:
            w.clear_chat()

    def on_quit_from_runner() -> None:
        root.after(120, on_quit)

    def on_open_browser(target: str) -> None:
        w = widget_holder.get("widget")
        if w is not None:
            w.open_browser_tab(target)

    def on_plugins_changed() -> None:
        w = widget_holder.get("widget")
        if w is not None:
            w.refresh_plugins_ui()

    runner = TaskRunner(
        brain=brain,
        cursor=cursor,
        store=store,
        on_log=on_log,
        on_state=on_state,
        on_notify=on_notify,
        on_reminders_changed=on_reminders_changed,
        on_clear_chat=on_clear_chat,
        on_quit=on_quit_from_runner,
        replay_buffer=replay_buffer,
        on_open_browser=on_open_browser,
        plugin_manager=plugin_manager,
        on_plugins_changed=on_plugins_changed,
    )

    def on_hotkey_triggered() -> None:
        w = widget_holder.get("widget")
        if w is not None:
            w.toggle_menu_from_hotkey()

    hotkey_listener = win32_utils.GlobalHotkeyListener(on_trigger=on_hotkey_triggered)
    active_hotkey = {"val": config.global_hotkey}
    hotkey_listener.start(config.global_hotkey)

    def on_config_changed() -> None:
        cursor.refresh_style()
        # Only restart the Win32 hotkey thread when the hotkey binding actually changed (prevents RGB 11Hz thrash!)
        if config.global_hotkey != active_hotkey["val"]:
            active_hotkey["val"] = config.global_hotkey
            hotkey_listener.start(config.global_hotkey)
        replay_buffer.reconfigure(
            fps=int(getattr(config, "replay_fps", 12) or 12),
            max_seconds=int(getattr(config, "replay_max_seconds", 60) or 60),
        )
        if getattr(config, "replay_buffer_enabled", True):
            replay_buffer.start()
        else:
            replay_buffer.stop()
        if config.hide_on_idle and not runner.is_busy:
            cursor.hide_now()
        elif not config.hide_on_idle:
            cursor.show("")

    closing_state = {"started": False, "finalized": False}
    loop_timers: dict[str, str | None] = {"rem": None, "clip": None}

    def _cancel_main_timers() -> None:
        for k in ("rem", "clip"):
            tid = loop_timers.get(k)
            loop_timers[k] = None
            if tid:
                try:
                    root.after_cancel(tid)
                except Exception:
                    pass

    def _finalize_quit() -> None:
        if closing_state["finalized"]:
            return
        closing_state["finalized"] = True
        _cancel_main_timers()
        w = widget_holder.get("widget")
        if w is not None:
            w.close_browser()
        notifier.close_all()
        cursor.close()
        replay_buffer.stop()
        hotkey_listener.stop()
        runner.cancel()
        try:
            root.quit()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass

    def on_quit() -> None:
        if closing_state["started"]:
            return
        closing_state["started"] = True
        _cancel_main_timers()
        hotkey_listener.stop()
        runner.cancel()
        cursor.hide_now()
        w = widget_holder.get("widget")
        if w is not None:
            w.animate_close(on_done=_finalize_quit)
        else:
            _finalize_quit()

    root.protocol("WM_DELETE_WINDOW", on_quit)

    widget = TaskbarWidget(
        root=root,
        config=config,
        store=store,
        on_submit=runner.submit,
        on_cancel=runner.cancel,
        on_config_changed=on_config_changed,
        on_quit=on_quit,
        on_notify=on_notify,
        on_clear_chat=brain.clear_turns,
        plugin_manager=plugin_manager,
    )
    widget_holder["widget"] = widget

    # Non-blocking startup auto-detection for local LLM servers (Ollama, LM Studio, llama.cpp, Jan, vLLM, GPT4All, etc.)
    init_llm_snapshot = (config.llm_provider, config.llm_url, config.llm_model)

    def _startup_autodetect_local_llm() -> None:
        if not config.use_local_llm or not is_local_endpoint(config.llm_url):
            return
        found = detect_local_llms(timeout=0.65)
        if not found:
            return
        # If the currently configured local server is already reachable and has the configured model, keep it.
        cur_url = (init_llm_snapshot[1] or "").strip().lower().replace("127.0.0.1", "localhost")
        cur_model = (init_llm_snapshot[2] or "").strip()
        for item in found:
            item_url = str(item["url"]).strip().lower().replace("127.0.0.1", "localhost")
            if item_url == cur_url:
                models = item.get("models") or []
                if not models or cur_model in models or f"{cur_model}:latest" in models:
                    return
                best = item
                break
        else:
            best = found[0]

        def _apply_detected() -> None:
            if closing_state["started"]:
                return
            # Do not overwrite if the user already changed LLM settings while the scan was running
            if (config.llm_provider, config.llm_url, config.llm_model) != init_llm_snapshot:
                return
            config.llm_provider = str(best["provider"])
            config.llm_url = str(best["url"])
            config.llm_model = str(best["model"])
            config.save()
            try:
                widget._select_llm_provider(config.llm_provider)
                widget._var_llm_url.set(config.llm_url)
                widget._var_llm_model.set(config.llm_model)
            except Exception:
                pass
            widget.append_log(
                f"Auto-detected local LLM: {best['tool']} ({config.llm_model}).",
                "muted",
            )

        try:
            if not closing_state["started"]:
                root.after(0, _apply_detected)
        except Exception:
            pass

    threading.Thread(target=_startup_autodetect_local_llm, daemon=True).start()

    # Non-blocking startup update check against GitHub (silent if offline or already up to date)
    def _startup_check_updates() -> None:
        try:
            import updater

            res = updater.check_for_update(timeout=4.0)
            if not closing_state["started"] and res.get("ok") and res.get("update_available") and res.get("local_sha"):
                short_sha = str(res.get("remote_sha") or "")[:7]
                summary = str(res.get("message") or "").strip()
                note = (
                    f"Update available ({short_sha}: {summary}) — type /update or click "
                    "Check & Install Update in Settings."
                    if summary
                    else f"Update available ({short_sha}) — type /update or click Check & Install Update in Settings."
                )
                root.after(0, lambda: widget.append_log(note, "muted"))
        except Exception:
            pass

    threading.Thread(target=_startup_check_updates, daemon=True).start()
    notifier.set_anchor_provider(widget.get_notif_anchor)

    # Lightweight 1-second reminder scheduler
    def check_due_reminders() -> None:
        loop_timers["rem"] = None
        if closing_state["started"]:
            return
        try:
            due = store.pop_due_reminders()
            if due:
                sw, sh = win32_utils.get_screen_size()
                for rem in due:
                    notifier.show("Reminder", rem.message)
                    on_log(f"Reminder due: {rem.message}", "warn")
                    if not runner.is_busy:
                        cursor.show(f"Reminder: {rem.message}")
                        cursor.move_to(sw - 140, sh - 90, label=rem.message, wait=False)
                        cursor.pulse_click()
                        root.after(
                            2200,
                            lambda: (not runner.is_busy and not closing_state["started"] and cursor.mark_idle()),
                        )
                widget.refresh_reminders()
            elif widget._menu_open and widget._active_view == "reminders" and widget._editing_rem_id is None:
                # Keep reminder countdowns (e.g. 'In 5s') ticking live while viewing Reminders
                widget.refresh_reminders()
        except Exception:
            pass
        finally:
            if not closing_state["started"]:
                try:
                    loop_timers["rem"] = root.after(1000, check_due_reminders)
                except Exception:
                    pass

    # Lightweight 400ms local clipboard history watcher (respects Windows password-manager privacy markers)
    def _read_clipboard_safe() -> str:
        try:
            return str(root.clipboard_get())
        except tk.TclError:
            return win32_utils.get_clipboard_text() or ""
        except Exception:
            return ""

    last_clip_state = {
        "seq": win32_utils.get_clipboard_sequence_number(),
        "text": _read_clipboard_safe(),
    }

    def check_clipboard() -> None:
        loop_timers["clip"] = None
        if closing_state["started"]:
            return
        try:
            if config.track_clipboard:
                seq = win32_utils.get_clipboard_sequence_number()
                if seq != last_clip_state["seq"]:
                    if win32_utils.is_clipboard_excluded_from_history():
                        last_clip_state["seq"] = seq
                        last_clip_state["text"] = ""
                    else:
                        current = _read_clipboard_safe()
                        last_clip_state["seq"] = seq
                        if not current:
                            last_clip_state["text"] = ""
                        elif current != last_clip_state["text"]:
                            last_clip_state["text"] = current
                            if store.add_clip(current):
                                widget.refresh_clipboard()
        except Exception:
            pass
        finally:
            if not closing_state["started"]:
                try:
                    loop_timers["clip"] = root.after(400, check_clipboard)
                except Exception:
                    pass

    loop_timers["rem"] = root.after(1000, check_due_reminders)
    loop_timers["clip"] = root.after(400, check_clipboard)
    try:
        root.mainloop()
    finally:
        _finalize_quit()


if __name__ == "__main__":
    main()
