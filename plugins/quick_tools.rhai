// Example Vector Rhai Plugin — adds /flip (coin flip) and /roll [sides] (dice roll).
// Drop any `.rhai` file into the `plugins/` folder and click "Reload Plugins" (or type /reload).

fn plugin_info() {
    #{
        name: "Quick Tools (Example)",
        version: "1.0.0",
        author: "Vector",
        description: "Adds /flip (coin flip) and /roll [sides] (dice roll) commands.",
        commands: [
            #{ command: "/flip", takes_arg: false, usage: "Flip a coin (plugin)" },
            #{ command: "/roll", takes_arg: true, usage: "[sides]  (roll a die — plugin)" }
        ]
    }
}

fn on_command(cmd, arg) {
    if cmd == "/flip" {
        let side = if rand_int(0, 1) == 0 { "Heads" } else { "Tails" };
        return "Coin flip: " + side + "!";
    }
    if cmd == "/roll" {
        let trimmed = arg.trim();
        let sides = 6;
        if trimmed != "" {
            let parsed = parse_int(trimmed);
            if parsed >= 2 && parsed <= 10000 {
                sides = parsed;
            }
        }
        let result = rand_int(1, sides);
        return "Rolled a d" + sides + ": " + result;
    }
    ""
}
