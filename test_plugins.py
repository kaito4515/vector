"""Unit tests for Vector's zero-dependency custom plugin system."""

from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from agent_brain import LocalAgentBrain
from config import AgentConfig
from plugin_manager import PluginAPI, PluginManager
import updater


class TestCustomPlugins(unittest.TestCase):
    def test_load_execute_disable_and_error_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            (pdir / "greeter.py").write_text(
                'PLUGIN_INFO = {"name": "Greeter", "version": "1.2.0", "author": "Tester"}\n'
                'def register(ctx):\n'
                '    ctx.add_command("/hello", lambda arg, api: f"Hello {arg or \'world\'}!", usage="<name>")\n'
                '    ctx.add_keyword(r"\\bping\\s+bot\\b", lambda txt, m, api: "Pong from plugin!")\n',
                encoding="utf-8",
            )
            (pdir / "broken.py").write_text("def register(ctx): raise RuntimeError('boom')\n", encoding="utf-8")
            (pdir / "_ignored.py").write_text("raise RuntimeError('should never load')\n", encoding="utf-8")

            cfg = AgentConfig(ai_mode="python", use_local_llm=False)
            pm = PluginManager(cfg, plugins_dir=pdir)
            loaded, errs = pm.reload()

            self.assertEqual(loaded, 1)
            self.assertEqual(errs, 1)
            self.assertIn("greeter", pm.plugins)
            self.assertIn("broken", pm.plugins)
            self.assertNotIn("_ignored", pm.plugins)
            self.assertTrue(pm.plugins["broken"].error)

            # Slash command & keyword routing in LocalAgentBrain
            brain = LocalAgentBrain(cfg, plugin_manager=pm)
            steps, src = brain.plan("/hello Vector")
            self.assertEqual(steps[0].action, "run_plugin_command")
            self.assertEqual(steps[0].params["command"], "/hello")
            self.assertEqual(steps[0].params["arg"], "Vector")
            self.assertIn("greeter", src)

            api = PluginAPI(cfg, on_log=lambda m, t: None, on_notify=lambda ti, m: None)
            cmd = pm.match_slash("/hello")
            self.assertIsNotNone(cmd)
            self.assertEqual(cmd.handler("Peter", api), "Hello Peter!")

            steps_kw, _ = brain.plan("ping bot")
            self.assertEqual(steps_kw[0].action, "run_plugin_keyword")

            # Disabling removes its commands cleanly without saving to live config.json
            cfg.disabled_plugins = ["greeter"]
            loaded2, _ = pm.reload()
            self.assertEqual(loaded2, 0)
            self.assertIsNone(pm.match_slash("/hello"))
            self.assertFalse(pm.plugins["greeter"].enabled)

    def test_updater_preserves_existing_custom_plugins(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("vector-main/plugins/quick_tools.py", "# stock version\n")
            zf.writestr("vector-main/main.py", "# updated main\n")
        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td)
            (app_dir / "plugins").mkdir()
            (app_dir / "plugins" / "quick_tools.py").write_text("# user edited\n", encoding="utf-8")
            updater._extract_zip_safely(buf.getvalue(), app_dir=app_dir)
            self.assertEqual((app_dir / "plugins" / "quick_tools.py").read_text(encoding="utf-8"), "# user edited\n")
            self.assertEqual((app_dir / "main.py").read_text(encoding="utf-8"), "# updated main\n")


if __name__ == "__main__":
    unittest.main()
