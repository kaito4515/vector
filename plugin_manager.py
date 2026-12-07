"""Zero-dependency custom plugin loader & manager for Vector.

Users can drop any `.py` file into the `plugins/` folder to add custom slash commands
and natural-language triggers. Plugins are isolated so errors never crash Vector.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
from pathlib import Path
import re
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

APP_DIR = Path(__file__).resolve().parent
PLUGINS_DIR = APP_DIR / "plugins"


@dataclass
class PluginCommand:
    plugin_id: str
    command: str  # e.g. "/flip"
    takes_arg: bool
    usage: str
    handler: Callable[[str, "PluginAPI"], Optional[str]]


@dataclass
class PluginKeywordRule:
    plugin_id: str
    pattern: re.Pattern
    handler: Callable[[str, re.Match, "PluginAPI"], Optional[str]]


@dataclass
class LoadedPlugin:
    plugin_id: str
    path: Path
    name: str
    version: str = "1.0.0"
    author: str = "Community"
    description: str = ""
    enabled: bool = True
    error: str = ""
    commands: List[str] = field(default_factory=list)


class _SafePluginConfig:
    """Read-only sanitized proxy over AgentConfig that hides secret API keys from plugins."""

    def __init__(self, real_config: Any) -> None:
        object.__setattr__(self, "_real", real_config)

    def __getattr__(self, name: str) -> Any:
        if name == "llm_api_key":
            return ""
        return getattr(object.__getattribute__(self, "_real"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("PluginAPI.config is read-only.")


class PluginAPI:
    """Safe helper API passed to plugin handlers at runtime."""

    def __init__(
        self,
        config: Any,
        on_log: Callable[[str, str], None],
        on_notify: Callable[[str, str], None],
        on_open_browser: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._raw_config = config
        self.config = _SafePluginConfig(config)
        self._on_log = on_log
        self._on_notify = on_notify
        self._on_open_browser = on_open_browser

    def log(self, message: str, tag: str = "agent") -> None:
        self._on_log(str(message), tag)

    def notify(self, title: str, message: str) -> None:
        self._on_notify(str(title), str(message))

    def open_browser(self, target: str = "") -> None:
        if self._on_open_browser is not None:
            self._on_open_browser(str(target))
        else:
            import browser_app

            browser_app.open_vector_browser(str(target))

    def copy(self, text: str) -> None:
        import win32_utils

        win32_utils.copy_to_clipboard(str(text))

    def ask_llm(self, prompt: str, system: str = "You are Vector, a helpful desktop assistant.") -> str:
        """Query whichever local or cloud LLM the user has configured in Vector Settings."""
        from llm_client import call_llm_chat

        return call_llm_chat(
            self._raw_config,
            [
                {"role": "system", "content": system},
                {"role": "user", "content": str(prompt)},
            ],
            temperature=0.4,
        )


class PluginContext:
    """Registration builder passed to a plugin's `register(ctx)` function."""

    def __init__(self, plugin_id: str) -> None:
        self.plugin_id = plugin_id
        self.commands: List[PluginCommand] = []
        self.keywords: List[PluginKeywordRule] = []

    def add_command(
        self,
        command: str,
        handler: Callable[[str, PluginAPI], Optional[str]],
        *,
        usage: str = "",
        takes_arg: bool = True,
    ) -> None:
        cmd = (command or "").strip().lower()
        if not cmd:
            return
        if not cmd.startswith("/"):
            cmd = "/" + cmd
        self.commands.append(
            PluginCommand(
                plugin_id=self.plugin_id,
                command=cmd,
                takes_arg=bool(takes_arg),
                usage=usage.strip() or f"Plugin command ({self.plugin_id})",
                handler=handler,
            )
        )

    def add_keyword(
        self,
        pattern: str,
        handler: Callable[[str, re.Match, PluginAPI], Optional[str]],
    ) -> None:
        compiled = re.compile(pattern, re.IGNORECASE)
        self.keywords.append(
            PluginKeywordRule(
                plugin_id=self.plugin_id,
                pattern=compiled,
                handler=handler,
            )
        )


class PluginManager:
    """Discovers, loads, enables/disables, and executes custom Python plugins in `plugins/`."""

    def __init__(self, config: Any, plugins_dir: Path = PLUGINS_DIR) -> None:
        import threading

        self.config = config
        self.plugins_dir = Path(plugins_dir)
        self._lock = threading.RLock()
        self.plugins: Dict[str, LoadedPlugin] = {}
        self.commands: Dict[str, PluginCommand] = {}
        self.keywords: List[PluginKeywordRule] = []

    def ensure_dir(self) -> Path:
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        return self.plugins_dir

    def _disabled_set(self) -> set[str]:
        raw = getattr(self.config, "disabled_plugins", None)
        if isinstance(raw, list):
            return {str(x).strip().lower() for x in raw if str(x).strip()}
        return set()

    def is_enabled(self, plugin_id: str) -> bool:
        return plugin_id.strip().lower() not in self._disabled_set()

    def set_enabled(self, plugin_id: str, enabled: bool) -> None:
        pid = plugin_id.strip().lower()
        disabled = self._disabled_set()
        if enabled:
            disabled.discard(pid)
        else:
            disabled.add(pid)
        self.config.disabled_plugins = sorted(disabled)
        try:
            self.config.save()
        except Exception:
            pass
        self.reload()

    def reload(self) -> Tuple[int, int]:
        """Scan `plugins/` and reload all enabled `.py` plugins atomically. Returns (loaded_count, error_count)."""
        self.ensure_dir()
        base_dir = self.plugins_dir.resolve()
        new_plugins: Dict[str, LoadedPlugin] = {}
        new_commands: Dict[str, PluginCommand] = {}
        new_keywords: List[PluginKeywordRule] = []
        active_mod_names: set[str] = set()

        disabled = self._disabled_set()
        loaded_count = 0
        error_count = 0

        for py_file in sorted(self.plugins_dir.glob("*.py"), key=lambda p: p.name.lower()):
            if py_file.name.startswith("_"):
                continue
            # Reject directories, symlinks, and anything resolving outside plugins_dir
            try:
                if py_file.is_symlink() or not py_file.is_file():
                    continue
                if not py_file.resolve().is_relative_to(base_dir):
                    continue
            except OSError:
                continue

            pid = py_file.stem.lower()
            enabled = pid not in disabled

            if not enabled:
                meta = self._peek_metadata(py_file, pid)
                new_plugins[pid] = LoadedPlugin(
                    plugin_id=pid,
                    path=py_file,
                    name=meta["name"],
                    version=meta["version"],
                    author=meta["author"],
                    description=meta["description"],
                    enabled=False,
                )
                continue

            mod_name = f"vector_plugin_{pid}"
            try:
                sys.modules.pop(mod_name, None)
                spec = importlib.util.spec_from_file_location(mod_name, str(py_file))
                if spec is None or spec.loader is None:
                    raise RuntimeError("Could not load plugin module spec.")
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)

                info = getattr(mod, "PLUGIN_INFO", {}) or {}
                name = str(info.get("name") or py_file.stem.replace("_", " ").title())
                version = str(info.get("version") or "1.0.0")
                author = str(info.get("author") or "Community")
                desc = str(info.get("description") or "")

                reg_fn = getattr(mod, "register", None)
                if not callable(reg_fn):
                    raise RuntimeError("Plugin must define a `register(ctx)` function.")

                ctx = PluginContext(pid)
                reg_fn(ctx)

                cmd_names: List[str] = []
                for c in ctx.commands:
                    if c.command not in new_commands:
                        new_commands[c.command] = c
                        cmd_names.append(c.command)
                new_keywords.extend(ctx.keywords)
                active_mod_names.add(mod_name)

                new_plugins[pid] = LoadedPlugin(
                    plugin_id=pid,
                    path=py_file,
                    name=name,
                    version=version,
                    author=author,
                    description=desc,
                    enabled=True,
                    commands=cmd_names,
                )
                loaded_count += 1
            except Exception as exc:
                sys.modules.pop(mod_name, None)
                error_count += 1
                new_plugins[pid] = LoadedPlugin(
                    plugin_id=pid,
                    path=py_file,
                    name=py_file.stem.replace("_", " ").title(),
                    enabled=True,
                    error=str(exc),
                )

        # Prune stale plugin modules from sys.modules and swap registries atomically
        for k in [m for m in list(sys.modules.keys()) if m.startswith("vector_plugin_") and m not in active_mod_names]:
            sys.modules.pop(k, None)
        with self._lock:
            self.plugins = new_plugins
            self.commands = new_commands
            self.keywords = new_keywords

        return loaded_count, error_count

    @staticmethod
    def _peek_metadata(py_file: Path, pid: str) -> Dict[str, str]:
        """Read basic PLUGIN_INFO safely via AST without executing a disabled plugin."""
        import ast

        fallback = {
            "name": pid.replace("_", " ").title(),
            "version": "1.0.0",
            "author": "Community",
            "description": "Disabled plugin",
        }
        try:
            src = py_file.read_text(encoding="utf-8", errors="ignore")[:16384]
            tree = ast.parse(src)
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == "PLUGIN_INFO":
                            info = ast.literal_eval(node.value)
                            if isinstance(info, dict):
                                for key in ("name", "version", "author", "description"):
                                    if info.get(key):
                                        fallback[key] = str(info[key])
                            return fallback
        except Exception:
            pass
        return fallback

    def get_slash_command_entries(self) -> List[Tuple[str, bool, str]]:
        """Return (cmd, takes_arg, usage) tuples for Vector's '/' autocomplete popup."""
        return [
            (c.command, c.takes_arg, c.usage)
            for c in self.commands.values()
        ]

    def match_slash(self, cmd: str) -> Optional[PluginCommand]:
        return self.commands.get((cmd or "").strip().lower())

    def match_keyword(self, text: str) -> Optional[Tuple[PluginKeywordRule, re.Match]]:
        for rule in self.keywords:
            m = rule.pattern.search(text)
            if m:
                return rule, m
        return None

    def format_summary(self) -> str:
        if not self.plugins:
            return f"No plugins installed yet.\nDrop `.py` plugin files into: {self.plugins_dir}"
        lines = [f"Installed Plugins ({len(self.plugins)}):"]
        for p in self.plugins.values():
            if not p.enabled:
                status = "Disabled"
            elif p.error:
                status = f"Error: {p.error[:60]}"
            else:
                cmds = ", ".join(p.commands) if p.commands else "keyword triggers"
                status = f"Active ({cmds})"
            lines.append(f"• {p.name} v{p.version} — {status}")
        lines.append("Tip: Type /reload after adding or editing a plugin.")
        return "\n".join(lines)
