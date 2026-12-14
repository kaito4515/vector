use crate::config::{app_data_dir, AgentConfig};
use crate::llm::{call_llm_chat, LlmMessage};
use rand::Rng;
use rhai::{Dynamic, Engine, Map, Scope, AST};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, RwLock};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PluginCommandMeta {
    pub plugin_id: String,
    pub command: String,
    pub takes_arg: bool,
    pub usage: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LoadedPlugin {
    pub plugin_id: String,
    pub name: String,
    pub version: String,
    pub author: String,
    pub description: String,
    pub enabled: bool,
    pub error: String,
    pub commands: Vec<String>,
}

struct CompiledPlugin {
    ast: AST,
}

struct Registry {
    plugins: Vec<LoadedPlugin>,
    commands: HashMap<String, PluginCommandMeta>,
    compiled: HashMap<String, CompiledPlugin>,
}

pub struct PluginManager {
    plugins_dir: PathBuf,
    engine: Engine,
    registry: RwLock<Registry>,
}

impl PluginManager {
    pub fn new_default() -> Self {
        Self::new_in(app_data_dir().join("plugins"))
    }

    pub fn new_in(plugins_dir: PathBuf) -> Self {
        let mut engine = Engine::new();
        // Safety limits so a buggy plugin can never hang Vector
        engine.set_max_operations(50_000);
        engine.set_max_expr_depths(64, 32);
        engine.set_max_string_size(256 * 1024);

        engine.register_fn("rand_int", |low: i64, high: i64| -> i64 {
            let (a, b) = if low <= high { (low, high) } else { (high, low) };
            rand::thread_rng().gen_range(a..=b)
        });
        engine.register_fn("parse_int", |s: &str| -> i64 {
            s.trim().parse::<i64>().unwrap_or(0)
        });
        engine.register_fn("copy", |text: &str| -> bool {
            crate::win32::set_clipboard_text(text)
        });

        Self {
            plugins_dir,
            engine,
            registry: RwLock::new(Registry {
                plugins: Vec::new(),
                commands: HashMap::new(),
                compiled: HashMap::new(),
            }),
        }
    }

    pub fn plugins_dir(&self) -> &Path {
        &self.plugins_dir
    }

    pub fn reload(&self, disabled_plugins: &[String]) -> (usize, usize) {
        let _ = fs::create_dir_all(&self.plugins_dir);
        let base = self
            .plugins_dir
            .canonicalize()
            .unwrap_or_else(|_| self.plugins_dir.clone());
        let disabled: HashSet<String> = disabled_plugins
            .iter()
            .map(|s| s.trim().to_ascii_lowercase())
            .filter(|s| !s.is_empty())
            .collect();

        let mut new_plugins = Vec::new();
        let mut new_commands = HashMap::new();
        let mut new_compiled = HashMap::new();
        let mut loaded_count = 0usize;
        let mut error_count = 0usize;

        let mut entries: Vec<PathBuf> = fs::read_dir(&self.plugins_dir)
            .into_iter()
            .flatten()
            .filter_map(|e| e.ok().map(|x| x.path()))
            .filter(|p| {
                p.extension()
                    .and_then(|e| e.to_str())
                    .map(|e| e.eq_ignore_ascii_case("rhai"))
                    .unwrap_or(false)
            })
            .collect();
        entries.sort();

        for path in entries {
            let fname = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
            if fname.starts_with('_') {
                continue;
            }
            // Reject symlinks and files resolving outside plugins_dir
            let Ok(meta) = fs::symlink_metadata(&path) else {
                continue;
            };
            if meta.file_type().is_symlink() || !meta.is_file() {
                continue;
            }
            let Ok(canon) = path.canonicalize() else {
                continue;
            };
            if !canon.starts_with(&base) {
                continue;
            }

            let pid = path
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("plugin")
                .to_ascii_lowercase();
            let pretty_name = pid.replace('_', " ");

            if disabled.contains(&pid) {
                new_plugins.push(LoadedPlugin {
                    plugin_id: pid,
                    name: pretty_name,
                    version: "1.0.0".into(),
                    author: "Community".into(),
                    description: "Disabled plugin".into(),
                    enabled: false,
                    error: String::new(),
                    commands: Vec::new(),
                });
                continue;
            }

            match fs::read_to_string(&path).map_err(|e| e.to_string()).and_then(|src| {
                let ast = self.engine.compile(&src).map_err(|e| e.to_string())?;
                let mut scope = Scope::new();
                let info_map: Map = self
                    .engine
                    .call_fn(&mut scope, &ast, "plugin_info", ())
                    .map_err(|e| format!("plugin_info() error: {e}"))?;
                Ok((ast, info_map))
            }) {
                Ok((ast, info)) => {
                    let name = map_str(&info, "name").unwrap_or(pretty_name);
                    let version = map_str(&info, "version").unwrap_or_else(|| "1.0.0".into());
                    let author = map_str(&info, "author").unwrap_or_else(|| "Community".into());
                    let description = map_str(&info, "description").unwrap_or_default();
                    let mut cmd_names = Vec::new();

                    if let Some(arr) = info.get("commands").and_then(|v| v.clone().into_array().ok()) {
                        for item in arr {
                            if let Some(cmap) = item.try_cast::<Map>() {
                                if let Some(raw_cmd) = map_str(&cmap, "command") {
                                    let mut cmd = raw_cmd.trim().to_ascii_lowercase();
                                    if !cmd.starts_with('/') {
                                        cmd.insert(0, '/');
                                    }
                                    let takes_arg = cmap
                                        .get("takes_arg")
                                        .and_then(|v| v.as_bool().ok())
                                        .unwrap_or(true);
                                    let usage = map_str(&cmap, "usage")
                                        .unwrap_or_else(|| format!("Plugin command ({pid})"));
                                    if !new_commands.contains_key(&cmd) {
                                        new_commands.insert(
                                            cmd.clone(),
                                            PluginCommandMeta {
                                                plugin_id: pid.clone(),
                                                command: cmd.clone(),
                                                takes_arg,
                                                usage,
                                            },
                                        );
                                        cmd_names.push(cmd);
                                    }
                                }
                            }
                        }
                    }

                    new_compiled.insert(pid.clone(), CompiledPlugin { ast });
                    new_plugins.push(LoadedPlugin {
                        plugin_id: pid,
                        name,
                        version,
                        author,
                        description,
                        enabled: true,
                        error: String::new(),
                        commands: cmd_names,
                    });
                    loaded_count += 1;
                }
                Err(err) => {
                    error_count += 1;
                    new_plugins.push(LoadedPlugin {
                        plugin_id: pid,
                        name: pretty_name,
                        version: "1.0.0".into(),
                        author: "Community".into(),
                        description: String::new(),
                        enabled: true,
                        error: err,
                        commands: Vec::new(),
                    });
                }
            }
        }

        let mut g = self.registry.write().unwrap_or_else(|e| e.into_inner());
        g.plugins = new_plugins;
        g.commands = new_commands;
        g.compiled = new_compiled;
        (loaded_count, error_count)
    }

    pub fn list_plugins(&self) -> Vec<LoadedPlugin> {
        self.registry
            .read()
            .unwrap_or_else(|e| e.into_inner())
            .plugins
            .clone()
    }

    pub fn list_commands(&self) -> Vec<PluginCommandMeta> {
        self.registry
            .read()
            .unwrap_or_else(|e| e.into_inner())
            .commands
            .values()
            .cloned()
            .collect()
    }

    pub fn has_command(&self, cmd: &str) -> bool {
        self.registry
            .read()
            .unwrap_or_else(|e| e.into_inner())
            .commands
            .contains_key(&cmd.trim().to_ascii_lowercase())
    }

    pub fn execute_command(&self, cmd: &str, arg: &str, config: &AgentConfig) -> Result<String, String> {
        let key = cmd.trim().to_ascii_lowercase();
        let (plugin_id, ast) = {
            let g = self.registry.read().unwrap_or_else(|e| e.into_inner());
            let meta = g
                .commands
                .get(&key)
                .ok_or_else(|| format!("Unknown plugin command: {key}"))?;
            let comp = g
                .compiled
                .get(&meta.plugin_id)
                .ok_or_else(|| format!("Plugin '{}' is not loaded.", meta.plugin_id))?;
            (meta.plugin_id.clone(), comp.ast.clone())
        };

        // Per-call engine with safe ask_llm closure (API key never exposed to script scope!)
        let mut call_engine = Engine::new();
        call_engine.set_max_operations(50_000);
        call_engine.set_max_expr_depths(64, 32);
        call_engine.register_fn("rand_int", |low: i64, high: i64| -> i64 {
            let (a, b) = if low <= high { (low, high) } else { (high, low) };
            rand::thread_rng().gen_range(a..=b)
        });
        call_engine.register_fn("parse_int", |s: &str| -> i64 {
            s.trim().parse::<i64>().unwrap_or(0)
        });
        call_engine.register_fn("copy", |text: &str| -> bool {
            crate::win32::set_clipboard_text(text)
        });
        let cfg_arc = Arc::new(config.clone());
        call_engine.register_fn("ask_llm", move |prompt: &str| -> String {
            let msgs = vec![
                LlmMessage {
                    role: "system".into(),
                    content: "You are Vector, a helpful desktop assistant.".into(),
                },
                LlmMessage {
                    role: "user".into(),
                    content: prompt.to_string(),
                },
            ];
            call_llm_chat(&cfg_arc, &msgs, 0.4, false, Some(45.0), 1024)
                .unwrap_or_else(|e| format!("LLM error: {e}"))
        });

        let mut scope = Scope::new();
        let out: Dynamic = call_engine
            .call_fn(&mut scope, &ast, "on_command", (key, arg.to_string()))
            .map_err(|e| format!("Plugin '{plugin_id}' error: {e}"))?;
        Ok(out.to_string())
    }
}

fn map_str(map: &Map, key: &str) -> Option<String> {
    map.get(key)
        .and_then(|v| v.clone().into_string().ok())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn loads_executes_and_disables_rhai_plugin() {
        let dir = std::env::temp_dir().join(format!("vec_plug_{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&dir).unwrap();
        let script = r#"
fn plugin_info() {
    #{
        name: "Test Shout",
        version: "1.0.0",
        author: "Tester",
        description: "Shouts text",
        commands: [#{ command: "/shout", takes_arg: true, usage: "<text>" }]
    }
}
fn on_command(cmd, arg) {
    if cmd == "/shout" { return arg.to_upper() + "!"; }
    ""
}
"#;
        fs::write(dir.join("shout.rhai"), script).unwrap();

        let pm = PluginManager::new_in(dir.clone());
        let (loaded, errs) = pm.reload(&[]);
        assert_eq!((loaded, errs), (1, 0));
        assert!(pm.has_command("/shout"));

        let cfg = AgentConfig::default();
        let res = pm.execute_command("/shout", "hello", &cfg).unwrap();
        assert_eq!(res, "HELLO!");

        let (loaded2, _) = pm.reload(&["shout".into()]);
        assert_eq!(loaded2, 0);
        assert!(!pm.has_command("/shout"));

        let _ = fs::remove_dir_all(&dir);
    }
}
