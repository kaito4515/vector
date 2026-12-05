"""Example Vector plugin — adds /flip (coin flip) and /roll [sides] (dice roll).

Use this file as a template to create your own plugins!
Drop any `.py` file into the `plugins/` folder and click "Reload Plugins" (or type /reload).
"""

from __future__ import annotations

import random

PLUGIN_INFO = {
    "name": "Quick Tools (Example)",
    "version": "1.0.0",
    "author": "Vector",
    "description": "Adds /flip (coin flip) and /roll [sides] (dice roll) commands.",
}


def _cmd_flip(_arg: str, _api) -> str:
    return f"Coin flip: {random.choice(['Heads', 'Tails'])}!"


def _cmd_roll(arg: str, _api) -> str:
    sides = 6
    if arg.strip().isdigit():
        sides = max(2, min(10000, int(arg.strip())))
    return f"Rolled a d{sides}: {random.randint(1, sides)}"


def register(ctx) -> None:
    ctx.add_command(
        "/flip",
        _cmd_flip,
        takes_arg=False,
        usage="Flip a coin (plugin)",
    )
    ctx.add_command(
        "/roll",
        _cmd_roll,
        takes_arg=True,
        usage="[sides]  (roll a die — plugin)",
    )
