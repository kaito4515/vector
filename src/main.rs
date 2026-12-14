#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod brain;
mod config;
mod cursor_overlay;
mod llm;
mod media;
mod plugins;
mod runner;
mod speedtest;
mod store;
mod toast;
mod updater;
mod web_scraper;
mod win32;
mod wv2_shim;

use brain::{normalize_browser_target, AgentBrain, SLASH_COMMANDS};
use config::{
    app_data_dir, get_popup_size_preset, preset_palettes, AgentConfig, ColorPalette,
};
use cursor_overlay::GhostCursor;
use llm::{detect_local_llms, LLM_PROVIDERS};
use media::ReplayBuffer;
use plugins::PluginManager;
use runner::{execute_steps, read_safe_document, RunnerCallbacks};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use store::{parse_due_time, LocalStore};
use tao::dpi::{LogicalPosition, LogicalSize, PhysicalPosition, PhysicalSize};
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy};
use tao::platform::windows::WindowExtWindows;
use tao::window::{Window, WindowBuilder};
use wry::{Rect, WebContext, WebView, WebViewBuilder};

const DOCK_HTML: &str = include_str!("../ui/dock.html");
const POPUP_HTML: &str = include_str!("../ui/popup.html");
const START_PAGE_HTML: &str = include_str!("../ui/start_page.html");

const DOCK_W: i32 = 88;
const DOCK_H: i32 = 26;

#[derive(Debug)]
enum AppEvent {
    IpcMessage(String),
    GlobalHotkey,
    AppendChat { tag: String, text: String, ts: String },
    SetStatus { text: String, working: bool },
    ClearChat,
    RefreshData,
    OpenBrowserTab(String),
    Notify { title: String, message: String },
    SetAttachedFile { path: String, name: String },
    DetectResult { msg: String, detected: Option<Value> },
    UpdateResult(String),
    TimerTick,
    Exit,
}

fn build_theme_json(cfg: &AgentConfig, override_rgb: Option<(u8, u8, u8)>) -> Value {
    let mut pal: ColorPalette = cfg.get_palette();
    if let Some((r, g, b)) = override_rgb {
        let hex = format!("#{r:02X}{g:02X}{b:02X}");
        if let Some(cp) = config::build_custom_palette(&hex) {
            pal = cp;
        }
    }
    let light = cfg.ui_mode == "light";
    if light {
        json!({
            "bg_dock": "#F8FAFC",
            "bg_dock_hover": "#EEF2F6",
            "bg_panel": "#F8FAFC",
            "bg_header": "#FFFFFF",
            "bg_card": "#FFFFFF",
            "bg_card_hover": "#F1F5F9",
            "bg_input": "#F1F5F9",
            "border": "#E2E8F0",
            "text_main": "#0F172A",
            "text_sub": "#334155",
            "text_muted": "#64748B",
            "accent": pal.primary,
            "accent_light": pal.light,
            "bubble_user": pal.mid,
            "bubble_agent": "#FFFFFF",
            "btn_fg": pal.btn_fg,
            "rgb": [pal.rgb.0, pal.rgb.1, pal.rgb.2],
        })
    } else {
        json!({
            "bg_dock": "#0D1117",
            "bg_dock_hover": "#161B22",
            "bg_panel": "#0D1117",
            "bg_header": "#11161E",
            "bg_card": "#161B22",
            "bg_card_hover": "#1D2430",
            "bg_input": "#0F141B",
            "border": "#21262D",
            "text_main": "#F0F6FC",
            "text_sub": "#C9D1D9",
            "text_muted": "#8B949E",
            "accent": pal.primary,
            "accent_light": pal.light,
            "bubble_user": pal.bubble,
            "bubble_agent": "#161B22",
            "btn_fg": pal.btn_fg,
            "rgb": [pal.rgb.0, pal.rgb.1, pal.rgb.2],
        })
    }
}

fn hsv_to_rgb(h: f64, s: f64, v: f64) -> (u8, u8, u8) {
    let c = v * s;
    let x = c * (1.0 - (((h / 60.0) % 2.0) - 1.0).abs());
    let m = v - c;
    let (r1, g1, b1) = if h < 60.0 {
        (c, x, 0.0)
    } else if h < 120.0 {
        (x, c, 0.0)
    } else if h < 180.0 {
        (0.0, c, x)
    } else if h < 240.0 {
        (0.0, x, c)
    } else if h < 300.0 {
        (x, 0.0, c)
    } else {
        (c, 0.0, x)
    };
    (
        ((r1 + m) * 255.0).round() as u8,
        ((g1 + m) * 255.0).round() as u8,
        ((b1 + m) * 255.0).round() as u8,
    )
}

fn compute_dock_pos(scale: f64) -> (i32, i32, i32, i32) {
    // Always anchor cleanly in the bottom-right corner of the desktop work area
    // (automatically clears bottom, right, left, or top Windows taskbars!).
    let (wl, wt, wr, wb) = win32::get_work_area();
    let dw = (DOCK_W as f64 * scale).round() as i32;
    let dh = (DOCK_H as f64 * scale).round() as i32;
    let margin_x = (12.0 * scale).round() as i32;
    let margin_y = (10.0 * scale).round() as i32;
    let x = (wr - dw - margin_x).max(wl + 8);
    let y = (wb - dh - margin_y).max(wt + 8);
    (x, y, dw, dh)
}

fn compute_popup_rect(cfg: &AgentConfig, tab: &str, scale: f64) -> (i32, i32, i32, i32) {
    let preset = get_popup_size_preset(&cfg.popup_size);
    let log_w = if tab == "browser" {
        preset.browser_width
    } else {
        preset.width
    };
    let log_h = preset.height;
    let (wl, wt, wr, wb) = win32::get_work_area();
    let (dx, dy, dw, _) = compute_dock_pos(scale);
    let gap = (8.0 * scale).round() as i32;
    let margin = (10.0 * scale).round() as i32;

    let max_w = (wr - wl - margin * 2).max(260);
    let max_h = (dy - wt - gap - margin).max(260);
    let pw = ((log_w as f64 * scale).round() as i32).min(max_w);
    let ph = ((log_h as f64 * scale).round() as i32).min(max_h);

    let x = (dx + dw - pw).clamp(wl + margin, (wr - pw - margin).max(wl + margin));
    let y = (dy - ph - gap).max(wt + margin);
    let _ = wb;
    (x, y, pw, ph)
}

fn eval_js(wv: &WebView, script: &str) {
    let _ = wv.evaluate_script(script);
}

fn all_slash_commands_json(plugins: &PluginManager) -> Vec<Value> {
    let mut list: Vec<Value> = SLASH_COMMANDS
        .iter()
        .map(|c| json!({ "command": c.command, "takes_arg": c.takes_arg, "usage": c.usage }))
        .collect();
    for p in plugins.list_commands() {
        list.push(json!({ "command": p.command, "takes_arg": p.takes_arg, "usage": p.usage }));
    }
    list
}

fn reminders_json(store: &LocalStore) -> Vec<Value> {
    store
        .list_reminders()
        .into_iter()
        .map(|r| {
            let friendly = r.friendly_due();
            json!({
                "id": r.id,
                "message": r.message,
                "due_at": r.due_at,
                "triggered": r.triggered,
                "friendly_due": friendly,
            })
        })
        .collect()
}

fn apply_browser_bounds(browser_wv: &WebView, popup: &Window, visible: bool) {
    let scale = popup.scale_factor();
    let size = popup.inner_size();
    let log_w = (size.width as f64 / scale).round().max(100.0);
    let log_h = (size.height as f64 / scale).round().max(160.0);
    let _ = browser_wv.set_bounds(Rect {
        position: LogicalPosition::new(1.0, 92.0).into(),
        size: LogicalSize::new((log_w - 2.0).max(50.0), (log_h - 93.0).max(50.0)).into(),
    });
    let _ = browser_wv.set_visible(visible);
}

fn main() {
    win32::enable_dpi_awareness();

    let config = Arc::new(Mutex::new(AgentConfig::load()));
    let store = Arc::new(LocalStore::open_default());
    let brain = Arc::new(AgentBrain::new());
    let plugins = Arc::new(PluginManager::new_default());
    {
        let cfg = config.lock().unwrap_or_else(|e| e.into_inner());
        plugins.reload(&cfg.disabled_plugins);
    }

    let init_cfg = config.lock().unwrap_or_else(|e| e.into_inner()).clone();
    let cursor = Arc::new(GhostCursor::start(init_cfg.get_palette().rgb, init_cfg.hide_on_idle));
    let replay: Arc<Mutex<Option<ReplayBuffer>>> = Arc::new(Mutex::new(
        if init_cfg.replay_buffer_enabled {
            Some(ReplayBuffer::start(
                init_cfg.replay_max_seconds.max(5) as u32,
                init_cfg.replay_fps.max(2) as u32,
            ))
        } else {
            None
        },
    ));

    let event_loop = EventLoopBuilder::<AppEvent>::with_user_event().build();
    let proxy: EventLoopProxy<AppEvent> = event_loop.create_proxy();

    // 1. Floating Dock Window
    let dock_win = WindowBuilder::new()
        .with_title("Vector Dock")
        .with_decorations(false)
        .with_always_on_top(true)
        .with_resizable(false)
        .with_inner_size(LogicalSize::new(DOCK_W as f64, DOCK_H as f64))
        .build(&event_loop)
        .expect("Failed to create dock window");
    let dock_hwnd = dock_win.hwnd();
    win32::make_window_toolwindow(dock_hwnd);
    win32::apply_win11_rounded_corners(dock_hwnd, Some(init_cfg.get_palette().rgb));
    let scale = dock_win.scale_factor();
    let (dx, dy, dw, dh) = compute_dock_pos(scale);
    win32::set_window_bounds_topmost(dock_hwnd, dx, dy, dw, dh);

    // 2. Main Popup Window (starts hidden)
    let (px, py, pw, ph) = compute_popup_rect(&init_cfg, "chat", scale);
    let popup_win = WindowBuilder::new()
        .with_title("Vector")
        .with_decorations(false)
        .with_always_on_top(true)
        .with_resizable(false)
        .with_visible(false)
        .with_inner_size(PhysicalSize::new(pw as u32, ph as u32))
        .with_position(PhysicalPosition::new(px, py))
        .build(&event_loop)
        .expect("Failed to create popup window");
    let popup_hwnd = popup_win.hwnd();
    win32::make_window_toolwindow(popup_hwnd);
    win32::apply_win11_rounded_corners(popup_hwnd, Some(init_cfg.get_palette().rgb));

    // 3. Separate WebView2 contexts (UI profile vs Browser profile)
    let mut ui_ctx = WebContext::new(Some(app_data_dir().join(".vector_ui_profile")));
    let mut browser_ctx = WebContext::new(Some(app_data_dir().join(".vector_browser_profile")));

    let proxy_dock = proxy.clone();
    let dock_wv = WebViewBuilder::with_web_context(&mut ui_ctx)
        .with_html(DOCK_HTML)
        .with_ipc_handler(move |req| {
            let _ = proxy_dock.send_event(AppEvent::IpcMessage(req.body().to_string()));
        })
        .build(&dock_win)
        .expect("Failed to initialize dock WebView2");

    let proxy_popup = proxy.clone();
    let popup_wv = WebViewBuilder::with_web_context(&mut ui_ctx)
        .with_html(POPUP_HTML)
        .with_ipc_handler(move |req| {
            let _ = proxy_popup.send_event(AppEvent::IpcMessage(req.body().to_string()));
        })
        .build(&popup_win)
        .expect("Failed to initialize popup WebView2");

    let browser_wv = WebViewBuilder::with_web_context(&mut browser_ctx)
        .with_html(START_PAGE_HTML)
        .with_visible(false)
        .with_bounds(Rect {
            position: LogicalPosition::new(1.0, 92.0).into(),
            size: LogicalSize::new(380.0, 400.0).into(),
        })
        .build_as_child(&popup_win)
        .expect("Failed to initialize embedded browser WebView2");

    // 4. Global hotkey
    let hotkey_handle: Arc<Mutex<Option<win32::GlobalHotkeyHandle>>> = Arc::new(Mutex::new(None));
    {
        let p = proxy.clone();
        *hotkey_handle.lock().unwrap() = win32::start_global_hotkey(&init_cfg.global_hotkey, move || {
            let _ = p.send_event(AppEvent::GlobalHotkey);
        });
    }

    // 5. Background scheduler thread (clipboard watcher, due reminders, UI timer ticks)
    let bg_stop = Arc::new(AtomicBool::new(false));
    {
        let stop_c = bg_stop.clone();
        let cfg_c = config.clone();
        let store_c = store.clone();
        let proxy_c = proxy.clone();
        thread::spawn(move || {
            let mut last_clip = String::new();
            let mut tick_count = 0u64;
            while !stop_c.load(Ordering::SeqCst) {
                thread::sleep(Duration::from_millis(120));
                tick_count += 1;
                let _ = proxy_c.send_event(AppEvent::TimerTick);

                // Every ~1s: check due reminders & clipboard
                if tick_count % 8 == 0 {
                    let due = store_c.pop_due_reminders();
                    if !due.is_empty() {
                        for r in due {
                            let _ = proxy_c.send_event(AppEvent::Notify {
                                title: "Reminder".into(),
                                message: r.message.clone(),
                            });
                            let msg = store_c.add_chat("sys", &format!("Reminder: {}", r.message), 100);
                            let _ = proxy_c.send_event(AppEvent::AppendChat {
                                tag: msg.tag,
                                text: msg.text,
                                ts: msg.timestamp,
                            });
                        }
                        let _ = proxy_c.send_event(AppEvent::RefreshData);
                    }

                    let track = cfg_c.lock().map(|c| c.track_clipboard).unwrap_or(true);
                    if track && !win32::is_clipboard_sensitive() {
                        if let Some(txt) = win32::get_clipboard_text() {
                            if txt != last_clip {
                                last_clip = txt.clone();
                                if store_c.add_clip(&txt, 25).is_some() {
                                    let _ = proxy_c.send_event(AppEvent::RefreshData);
                                }
                            }
                        }
                    }
                }
            }
        });
    }

    // Runtime UI state
    let mut popup_open = false;
    let mut pinned = false;
    let mut active_tab = "chat".to_string();
    let mut browser_zoom = 1.0_f64;
    let mut hovering_dock = false;
    let mut hovering_popup = false;
    let mut hover_open_since: Option<Instant> = None;
    let mut hover_close_since: Option<Instant> = None;
    let mut rgb_hue = 200.0_f64;
    let active_cancel: Arc<Mutex<Arc<AtomicBool>>> = Arc::new(Mutex::new(Arc::new(AtomicBool::new(false))));
    let working_count = Arc::new(std::sync::atomic::AtomicUsize::new(0));

    let make_callbacks = |proxy: EventLoopProxy<AppEvent>,
                          store: Arc<LocalStore>,
                          cursor: Arc<GhostCursor>,
                          working_count: Arc<std::sync::atomic::AtomicUsize>| {
        let p1 = proxy.clone();
        let s1 = store.clone();
        let p2 = proxy.clone();
        let p3 = proxy.clone();
        let p4 = proxy.clone();
        let p5 = proxy.clone();
        let p6 = proxy.clone();
        let p7 = proxy.clone();
        let c1 = cursor.clone();
        let wc = working_count;
        RunnerCallbacks {
            on_log: Arc::new(move |text, tag| {
                let msg = s1.add_chat(tag, text, 100);
                let _ = p1.send_event(AppEvent::AppendChat {
                    tag: msg.tag,
                    text: msg.text,
                    ts: msg.timestamp,
                });
            }),
            on_status: Arc::new(move |status| {
                let busy = wc.load(Ordering::SeqCst) > 0;
                let _ = p2.send_event(AppEvent::SetStatus {
                    text: status.to_string(),
                    working: busy,
                });
            }),
            on_notify: Arc::new(move |title, message| {
                let _ = p3.send_event(AppEvent::Notify {
                    title: title.to_string(),
                    message: message.to_string(),
                });
            }),
            on_open_browser: Arc::new(move |target| {
                let _ = p4.send_event(AppEvent::OpenBrowserTab(target.to_string()));
            }),
            on_clear_chat: Arc::new(move || {
                let _ = p5.send_event(AppEvent::ClearChat);
            }),
            on_refresh_data: Arc::new(move || {
                let _ = p6.send_event(AppEvent::RefreshData);
            }),
            on_cursor_thinking: Arc::new(move |on| {
                c1.set_thinking(on);
            }),
            on_exit: Arc::new(move || {
                let _ = p7.send_event(AppEvent::Exit);
            }),
        }
    };

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;

        match event {
            Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                ..
            } => {
                // Hide instead of terminating when close is triggered on popup
                popup_win.set_visible(false);
                let _ = browser_wv.set_visible(false);
                popup_open = false;
                pinned = false;
            }
            Event::UserEvent(app_ev) => match app_ev {
                AppEvent::Exit => {
                    bg_stop.store(true, Ordering::SeqCst);
                    cursor.stop();
                    if let Ok(mut g) = hotkey_handle.lock() {
                        if let Some(h) = g.take() {
                            h.stop();
                        }
                    }
                    if let Ok(mut g) = replay.lock() {
                        if let Some(r) = g.take() {
                            r.stop();
                        }
                    }
                    *control_flow = ControlFlow::Exit;
                }
                AppEvent::GlobalHotkey => {
                    if popup_open {
                        popup_win.set_visible(false);
                        let _ = browser_wv.set_visible(false);
                        popup_open = false;
                        pinned = false;
                    } else {
                        let cfg = config.lock().unwrap().clone();
                        let s = popup_win.scale_factor();
                        let (x, y, w, h) = compute_popup_rect(&cfg, &active_tab, s);
                        popup_win.set_outer_position(PhysicalPosition::new(x, y));
                        popup_win.set_inner_size(PhysicalSize::new(w as u32, h as u32));
                        popup_win.set_visible(true);
                        popup_win.set_focus();
                        win32::keep_window_topmost(popup_hwnd);
                        popup_open = true;
                        pinned = true;
                        apply_browser_bounds(&browser_wv, &popup_win, active_tab == "browser");
                        eval_js(&popup_wv, "window.__vectorUI && window.__vectorUI.setPinned(true); window.__vectorUI && window.__vectorUI.focusInput();");
                    }
                }
                AppEvent::AppendChat { tag, text, ts } => {
                    let js = format!(
                        "window.__vectorUI && window.__vectorUI.appendMessage({}, {}, {});",
                        serde_json::to_string(&tag).unwrap_or_default(),
                        serde_json::to_string(&text).unwrap_or_default(),
                        serde_json::to_string(&ts).unwrap_or_default(),
                    );
                    eval_js(&popup_wv, &js);
                }
                AppEvent::SetStatus { text, working } => {
                    let js = format!(
                        "window.__vectorUI && window.__vectorUI.setStatus({}, {});",
                        serde_json::to_string(&text).unwrap_or_default(),
                        if working { "true" } else { "false" }
                    );
                    eval_js(&popup_wv, &js);
                    eval_js(
                        &dock_wv,
                        &format!(
                            "window.__vectorDock && window.__vectorDock.setStatus({});",
                            if working { "true" } else { "false" }
                        ),
                    );
                }
                AppEvent::ClearChat => {
                    eval_js(&popup_wv, "window.__vectorUI && window.__vectorUI.clearChat();");
                }
                AppEvent::RefreshData => {
                    let clips = serde_json::to_string(&store.list_clips()).unwrap_or_else(|_| "[]".into());
                    let rems = serde_json::to_string(&reminders_json(&store)).unwrap_or_else(|_| "[]".into());
                    let plugs = serde_json::to_string(&plugins.list_plugins()).unwrap_or_else(|_| "[]".into());
                    let cmds = serde_json::to_string(&all_slash_commands_json(&plugins)).unwrap_or_else(|_| "[]".into());
                    eval_js(
                        &popup_wv,
                        &format!(
                            "if(window.__vectorUI){{window.__vectorUI.updateClips({clips});window.__vectorUI.updateReminders({rems});window.__vectorUI.updatePlugins({plugs},{cmds});}}"
                        ),
                    );
                }
                AppEvent::OpenBrowserTab(target) => {
                    active_tab = "browser".into();
                    let cfg = config.lock().unwrap().clone();
                    let s = popup_win.scale_factor();
                    let (x, y, w, h) = compute_popup_rect(&cfg, &active_tab, s);
                    popup_win.set_outer_position(PhysicalPosition::new(x, y));
                    popup_win.set_inner_size(PhysicalSize::new(w as u32, h as u32));
                    popup_win.set_visible(true);
                    win32::keep_window_topmost(popup_hwnd);
                    popup_open = true;
                    eval_js(&popup_wv, "window.__vectorUI && window.__vectorUI.setTab('browser');");
                    apply_browser_bounds(&browser_wv, &popup_win, true);
                    if !target.trim().is_empty() {
                        let url = normalize_browser_target(&target);
                        if !url.is_empty() {
                            let _ = browser_wv.load_url(&url);
                            let js = format!(
                                "window.__vectorUI && window.__vectorUI.setBrowserUrl({});",
                                serde_json::to_string(&url).unwrap_or_default()
                            );
                            eval_js(&popup_wv, &js);
                        }
                    }
                }
                AppEvent::Notify { title, message } => {
                    let cfg = config.lock().unwrap().clone();
                    toast::show_toast(
                        &title,
                        &message,
                        cfg.get_palette().rgb,
                        cfg.ui_mode != "light",
                        cfg.notif_volume,
                        &cfg.notif_sound,
                        &cfg.notif_sound_path,
                    );
                }
                AppEvent::SetAttachedFile { path, name } => {
                    let js = format!(
                        "window.__vectorUI && window.__vectorUI.setAttachedFile({}, {});",
                        serde_json::to_string(&path).unwrap_or_default(),
                        serde_json::to_string(&name).unwrap_or_default()
                    );
                    eval_js(&popup_wv, &js);
                }
                AppEvent::DetectResult { msg, detected } => {
                    let det_s = detected
                        .map(|v| serde_json::to_string(&v).unwrap_or_else(|_| "null".into()))
                        .unwrap_or_else(|| "null".into());
                    let js = format!(
                        "window.__vectorUI && window.__vectorUI.setDetectStatus({}, {});",
                        serde_json::to_string(&msg).unwrap_or_default(),
                        det_s
                    );
                    eval_js(&popup_wv, &js);
                }
                AppEvent::UpdateResult(msg) => {
                    let js = format!(
                        "window.__vectorUI && window.__vectorUI.setUpdateStatus({});",
                        serde_json::to_string(&msg).unwrap_or_default()
                    );
                    eval_js(&popup_wv, &js);
                }
                AppEvent::TimerTick => {
                    let cfg = config.lock().unwrap().clone();
                    // Keep dock anchored in bottom-right corner & exact compact size
                    let s = dock_win.scale_factor();
                    let (nx, ny, nw, nh) = compute_dock_pos(s);
                    let cur_sz = dock_win.outer_size();
                    if let Ok(cur) = dock_win.outer_position() {
                        if (cur.x - nx).abs() > 2
                            || (cur.y - ny).abs() > 2
                            || (cur_sz.width as i32 - nw).abs() > 2
                            || (cur_sz.height as i32 - nh).abs() > 2
                        {
                            win32::set_window_bounds_topmost(dock_hwnd, nx, ny, nw, nh);
                        }
                    }
                    win32::keep_window_topmost(dock_hwnd);

                    // Hover open delay
                    if let Some(t0) = hover_open_since {
                        if hovering_dock && !popup_open && t0.elapsed() >= Duration::from_millis(cfg.hover_open_delay_ms.max(80) as u64) {
                            hover_open_since = None;
                            let ps = popup_win.scale_factor();
                            let (x, y, w, h) = compute_popup_rect(&cfg, &active_tab, ps);
                            popup_win.set_outer_position(PhysicalPosition::new(x, y));
                            popup_win.set_inner_size(PhysicalSize::new(w as u32, h as u32));
                            popup_win.set_visible(true);
                            win32::keep_window_topmost(popup_hwnd);
                            popup_open = true;
                            apply_browser_bounds(&browser_wv, &popup_win, active_tab == "browser");
                        }
                    }

                    // Hover close delay when unpinned
                    if let Some(t0) = hover_close_since {
                        if popup_open && !pinned && !hovering_dock && !hovering_popup {
                            // Double check real cursor position so hovering child browser WebView2 doesn't falsely close!
                            let (cx, cy) = win32::get_cursor_pos();
                            let inside_popup = popup_win.outer_position().ok().map(|p| {
                                let sz = popup_win.outer_size();
                                cx >= p.x && cx <= p.x + sz.width as i32 && cy >= p.y && cy <= p.y + sz.height as i32
                            }).unwrap_or(false);
                            let inside_dock = dock_win.outer_position().ok().map(|p| {
                                let sz = dock_win.outer_size();
                                cx >= p.x && cx <= p.x + sz.width as i32 && cy >= p.y && cy <= p.y + sz.height as i32
                            }).unwrap_or(false);
                            if !inside_popup && !inside_dock && t0.elapsed() >= Duration::from_millis(cfg.hover_close_delay_ms.max(150) as u64) {
                                hover_close_since = None;
                                popup_win.set_visible(false);
                                let _ = browser_wv.set_visible(false);
                                popup_open = false;
                            }
                        }
                    }

                    // RGB Rainbow live cycle
                    if cfg.rgb_mode {
                        rgb_hue = (rgb_hue + 4.5) % 360.0;
                        let rgb = hsv_to_rgb(rgb_hue, 0.85, 0.96);
                        cursor.set_color(rgb);
                        let theme = build_theme_json(&cfg, Some(rgb));
                        let ts = serde_json::to_string(&theme).unwrap_or_default();
                        eval_js(&dock_wv, &format!("window.__vectorDock && window.__vectorDock.applyTheme({ts});"));
                        if popup_open {
                            eval_js(&popup_wv, &format!("window.__vectorUI && window.__vectorUI.applyTheme({ts});"));
                        }
                    }
                }
                AppEvent::IpcMessage(raw) => {
                    let Ok(msg) = serde_json::from_str::<Value>(&raw) else {
                        return;
                    };
                    let kind = msg.get("type").and_then(|v| v.as_str()).unwrap_or("");
                    match kind {
                        "ui_ready" => {
                            let cfg = config.lock().unwrap().clone();
                            let theme = build_theme_json(&cfg, None);
                            let payload = json!({
                                "config": cfg,
                                "theme": theme,
                                "palettes": preset_palettes(),
                                "providers": LLM_PROVIDERS,
                                "slash_commands": all_slash_commands_json(&plugins),
                                "chat": store.list_chat(),
                                "clips": store.list_clips(),
                                "reminders": reminders_json(&store),
                                "plugins": plugins.list_plugins(),
                                "version": updater::get_display_version(),
                            });
                            let ps = serde_json::to_string(&payload).unwrap_or_default();
                            eval_js(&popup_wv, &format!("window.__vectorUI && window.__vectorUI.hydrate({ps});"));
                            let ts = serde_json::to_string(&theme).unwrap_or_default();
                            eval_js(&dock_wv, &format!("window.__vectorDock && window.__vectorDock.applyTheme({ts});"));
                        }
                        "dock_enter" => {
                            hovering_dock = true;
                            hover_close_since = None;
                            if !popup_open {
                                hover_open_since = Some(Instant::now());
                            }
                        }
                        "dock_leave" => {
                            hovering_dock = false;
                            hover_open_since = None;
                            if popup_open && !pinned {
                                hover_close_since = Some(Instant::now());
                            }
                        }
                        "popup_enter" => {
                            hovering_popup = true;
                            hover_close_since = None;
                        }
                        "popup_leave" => {
                            hovering_popup = false;
                            if popup_open && !pinned {
                                hover_close_since = Some(Instant::now());
                            }
                        }
                        "dock_click" => {
                            if popup_open && pinned {
                                popup_win.set_visible(false);
                                let _ = browser_wv.set_visible(false);
                                popup_open = false;
                                pinned = false;
                                eval_js(&popup_wv, "window.__vectorUI && window.__vectorUI.setPinned(false);");
                            } else {
                                let cfg = config.lock().unwrap().clone();
                                let s = popup_win.scale_factor();
                                let (x, y, w, h) = compute_popup_rect(&cfg, &active_tab, s);
                                popup_win.set_outer_position(PhysicalPosition::new(x, y));
                                popup_win.set_inner_size(PhysicalSize::new(w as u32, h as u32));
                                popup_win.set_visible(true);
                                popup_win.set_focus();
                                win32::keep_window_topmost(popup_hwnd);
                                popup_open = true;
                                pinned = true;
                                apply_browser_bounds(&browser_wv, &popup_win, active_tab == "browser");
                                eval_js(&popup_wv, "window.__vectorUI && window.__vectorUI.setPinned(true); window.__vectorUI && window.__vectorUI.focusInput();");
                            }
                        }
                        "toggle_pin" => {
                            pinned = !pinned;
                            eval_js(&popup_wv, &format!("window.__vectorUI && window.__vectorUI.setPinned({});", if pinned { "true" } else { "false" }));
                        }
                        "close_popup" => {
                            popup_win.set_visible(false);
                            let _ = browser_wv.set_visible(false);
                            popup_open = false;
                            pinned = false;
                            eval_js(&popup_wv, "window.__vectorUI && window.__vectorUI.setPinned(false);");
                        }
                        "switch_tab" => {
                            if let Some(tab) = msg.get("tab").and_then(|v| v.as_str()) {
                                active_tab = tab.to_string();
                                let cfg = config.lock().unwrap().clone();
                                let s = popup_win.scale_factor();
                                let (x, y, w, h) = compute_popup_rect(&cfg, &active_tab, s);
                                popup_win.set_outer_position(PhysicalPosition::new(x, y));
                                popup_win.set_inner_size(PhysicalSize::new(w as u32, h as u32));
                                apply_browser_bounds(&browser_wv, &popup_win, active_tab == "browser" && popup_open);
                                if active_tab == "clipboard" || active_tab == "reminders" {
                                    let _ = proxy.send_event(AppEvent::RefreshData);
                                }
                            }
                        }
                        "open_browser" => {
                            let target = msg.get("target").and_then(|v| v.as_str()).unwrap_or("").to_string();
                            let _ = proxy.send_event(AppEvent::OpenBrowserTab(target));
                        }
                        "browser_nav" => {
                            let action = msg.get("action").and_then(|v| v.as_str()).unwrap_or("");
                            match action {
                                "back" => eval_js(&browser_wv, "history.back();"),
                                "forward" => eval_js(&browser_wv, "history.forward();"),
                                "reload" => eval_js(&browser_wv, "location.reload();"),
                                "home" => {
                                    let _ = browser_wv.load_html(START_PAGE_HTML);
                                    eval_js(&popup_wv, "window.__vectorUI && window.__vectorUI.setBrowserUrl('');");
                                }
                                "zoom_in" => {
                                    browser_zoom = (browser_zoom + 0.1).clamp(0.5, 2.0);
                                    let _ = browser_wv.zoom(browser_zoom);
                                }
                                "zoom_out" => {
                                    browser_zoom = (browser_zoom - 0.1).clamp(0.5, 2.0);
                                    let _ = browser_wv.zoom(browser_zoom);
                                }
                                "go" => {
                                    let raw_u = msg.get("url").and_then(|v| v.as_str()).unwrap_or("");
                                    let target = normalize_browser_target(raw_u);
                                    if !target.is_empty() {
                                        let _ = browser_wv.load_url(&target);
                                        let js = format!(
                                            "window.__vectorUI && window.__vectorUI.setBrowserUrl({});",
                                            serde_json::to_string(&target).unwrap_or_default()
                                        );
                                        eval_js(&popup_wv, &js);
                                    }
                                }
                                _ => {}
                            }
                        }
                        "chat_send" => {
                            let text = msg.get("text").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
                            let attached = msg.get("attached_path").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
                            if text.is_empty() {
                                return;
                            }
                            let u_msg = store.add_chat("user", &text, 100);
                            let _ = proxy.send_event(AppEvent::AppendChat {
                                tag: u_msg.tag,
                                text: u_msg.text,
                                ts: u_msg.timestamp,
                            });
                            brain.remember_turn("user", &text);

                            let cfg_snap = config.lock().unwrap().clone();
                            let store_c = store.clone();
                            let plugins_c = plugins.clone();
                            let brain_c = brain.clone();
                            let replay_c = replay.clone();
                            let cursor_c = cursor.clone();
                            let proxy_c = proxy.clone();
                            let wc_c = working_count.clone();

                            // Attached document Q&A
                            if !attached.is_empty() {
                                let cancel = Arc::new(AtomicBool::new(false));
                                *active_cancel.lock().unwrap() = cancel.clone();
                                thread::spawn(move || {
                                    wc_c.fetch_add(1, Ordering::SeqCst);
                                    let _ = proxy_c.send_event(AppEvent::SetStatus { text: "Reading document...".into(), working: true });
                                    let path = PathBuf::from(&attached);
                                    let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("document").to_string();
                                    let ans = match read_safe_document(&path) {
                                        Ok(content) => brain_c.answer_document_question(&cfg_snap, &name, &content, &text),
                                        Err(e) => e,
                                    };
                                    let m = store_c.add_chat("agent", &ans, 100);
                                    let _ = proxy_c.send_event(AppEvent::AppendChat { tag: m.tag, text: m.text, ts: m.timestamp });
                                    let rem = wc_c.fetch_sub(1, Ordering::SeqCst).saturating_sub(1);
                                    let _ = proxy_c.send_event(AppEvent::SetStatus { text: if rem > 0 { "Working...".into() } else { "Ready".into() }, working: rem > 0 });
                                });
                                return;
                            }

                            // Concurrent instant command fast-path (runs immediately even while AI is thinking!)
                            if let Some((instant_steps, _)) = brain.plan_instant_only(&text, &plugins) {
                                let cancel = if text.eq_ignore_ascii_case("/stop") {
                                    active_cancel.lock().unwrap().clone()
                                } else {
                                    let c = Arc::new(AtomicBool::new(false));
                                    if matches!(instant_steps.first().map(|s| s.action.as_str()), Some("speedtest" | "record_screen" | "web_research")) {
                                        *active_cancel.lock().unwrap() = c.clone();
                                    }
                                    c
                                };
                                thread::spawn(move || {
                                    wc_c.fetch_add(1, Ordering::SeqCst);
                                    let _ = proxy_c.send_event(AppEvent::SetStatus { text: "Running...".into(), working: true });
                                    let cb = make_callbacks(proxy_c.clone(), store_c.clone(), cursor_c.clone(), wc_c.clone());
                                    execute_steps(instant_steps, &cfg_snap, &store_c, &plugins_c, &brain_c, &replay_c, cancel, &cb);
                                    let rem = wc_c.fetch_sub(1, Ordering::SeqCst).saturating_sub(1);
                                    let _ = proxy_c.send_event(AppEvent::SetStatus { text: if rem > 0 { "Working...".into() } else { "Ready".into() }, working: rem > 0 });
                                });
                                return;
                            }

                            // Full AI planning / chat thread
                            let cancel = Arc::new(AtomicBool::new(false));
                            *active_cancel.lock().unwrap() = cancel.clone();
                            thread::spawn(move || {
                                wc_c.fetch_add(1, Ordering::SeqCst);
                                cursor_c.set_thinking(true);
                                let _ = proxy_c.send_event(AppEvent::SetStatus { text: "Thinking...".into(), working: true });
                                let (steps, _) = brain_c.plan(&text, &cfg_snap, &plugins_c);
                                cursor_c.set_thinking(false);
                                if !cancel.load(Ordering::SeqCst) {
                                    let cb = make_callbacks(proxy_c.clone(), store_c.clone(), cursor_c.clone(), wc_c.clone());
                                    execute_steps(steps, &cfg_snap, &store_c, &plugins_c, &brain_c, &replay_c, cancel, &cb);
                                }
                                let rem = wc_c.fetch_sub(1, Ordering::SeqCst).saturating_sub(1);
                                let _ = proxy_c.send_event(AppEvent::SetStatus { text: if rem > 0 { "Working...".into() } else { "Ready".into() }, working: rem > 0 });
                            });
                        }
                        "stop_tasks" => {
                            active_cancel.lock().unwrap().store(true, Ordering::SeqCst);
                            cursor.set_thinking(false);
                            let _ = proxy.send_event(AppEvent::SetStatus { text: "Ready".into(), working: false });
                        }
                        "clear_chat" => {
                            store.clear_chat();
                            brain.clear_turns();
                            eval_js(&popup_wv, "window.__vectorUI && window.__vectorUI.clearChat();");
                        }
                        "pick_document" => {
                            let p = proxy.clone();
                            thread::spawn(move || {
                                if let Some(path) = win32::pick_file_dialog() {
                                    let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("file").to_string();
                                    let _ = p.send_event(AppEvent::SetAttachedFile {
                                        path: path.to_string_lossy().to_string(),
                                        name,
                                    });
                                }
                            });
                        }
                        "copy_clip" => {
                            if let Some(txt) = msg.get("text").and_then(|v| v.as_str()) {
                                win32::set_clipboard_text(txt);
                            }
                        }
                        "delete_clip" => {
                            if let Some(id) = msg.get("id").and_then(|v| v.as_str()) {
                                store.delete_clip(id);
                                let _ = proxy.send_event(AppEvent::RefreshData);
                            }
                        }
                        "clear_clips" => {
                            store.clear_clips();
                            let _ = proxy.send_event(AppEvent::RefreshData);
                        }
                        "add_reminder" => {
                            let rmsg = msg.get("message").and_then(|v| v.as_str()).unwrap_or("");
                            let rtime = msg.get("time").and_then(|v| v.as_str()).unwrap_or("");
                            if let Some(dt) = parse_due_time(rtime) {
                                store.add_reminder(rmsg, dt);
                                let _ = proxy.send_event(AppEvent::RefreshData);
                            } else {
                                let _ = proxy.send_event(AppEvent::Notify {
                                    title: "Invalid Time".into(),
                                    message: format!("Could not parse '{rtime}'. Try 10m or 3:30pm."),
                                });
                            }
                        }
                        "delete_reminder" => {
                            if let Some(id) = msg.get("id").and_then(|v| v.as_str()) {
                                store.delete_reminder(id);
                                let _ = proxy.send_event(AppEvent::RefreshData);
                            }
                        }
                        "save_settings" => {
                            if let Some(obj) = msg.get("config").and_then(|v| v.as_object()) {
                                let (old_hotkey, old_replay, updated_cfg) = {
                                    let mut cfg = config.lock().unwrap();
                                    let old_hk = cfg.global_hotkey.clone();
                                    let old_rp = cfg.replay_buffer_enabled;

                                    if let Some(v) = obj.get("ui_mode").and_then(|x| x.as_str()) { cfg.ui_mode = v.into(); }
                                    if let Some(v) = obj.get("custom_color_hex").and_then(|x| x.as_str()) { cfg.custom_color_hex = v.into(); }
                                    if let Some(v) = obj.get("theme_color").and_then(|x| x.as_str()) { cfg.apply_theme_color(v); }
                                    if let Some(v) = obj.get("rgb_mode").and_then(|x| x.as_bool()) { cfg.rgb_mode = v; }
                                    if let Some(v) = obj.get("popup_size").and_then(|x| x.as_str()) { cfg.popup_size = v.into(); }
                                    if let Some(v) = obj.get("transition_duration_ms").and_then(|x| x.as_i64()) { cfg.transition_duration_ms = v as i32; }
                                    if let Some(v) = obj.get("ai_mode").and_then(|x| x.as_str()) { cfg.set_ai_mode(v); }
                                    if let Some(v) = obj.get("llm_provider").and_then(|x| x.as_str()) { cfg.llm_provider = v.into(); }
                                    if let Some(v) = obj.get("llm_url").and_then(|x| x.as_str()) { cfg.llm_url = v.into(); }
                                    if let Some(v) = obj.get("llm_model").and_then(|x| x.as_str()) { cfg.llm_model = v.into(); }
                                    if let Some(v) = obj.get("llm_api_key").and_then(|x| x.as_str()) { cfg.llm_api_key = v.into(); }
                                    if let Some(v) = obj.get("global_hotkey").and_then(|x| x.as_str()) { cfg.global_hotkey = v.into(); }
                                    if let Some(v) = obj.get("hide_on_idle").and_then(|x| x.as_bool()) { cfg.hide_on_idle = v; }
                                    if let Some(v) = obj.get("track_clipboard").and_then(|x| x.as_bool()) { cfg.track_clipboard = v; }
                                    if let Some(v) = obj.get("replay_buffer_enabled").and_then(|x| x.as_bool()) { cfg.replay_buffer_enabled = v; }
                                    if let Some(v) = obj.get("notif_sound").and_then(|x| x.as_str()) { cfg.notif_sound = v.into(); }
                                    if let Some(v) = obj.get("notif_volume").and_then(|x| x.as_i64()) { cfg.notif_volume = v as i32; }
                                    if let Some(v) = obj.get("start_with_windows").and_then(|x| x.as_bool()) {
                                        if v != cfg.start_with_windows {
                                            let _ = win32::set_startup_enabled(v);
                                        }
                                        cfg.start_with_windows = v;
                                    }
                                    cfg.sanitize();
                                    cfg.save();
                                    (old_hk, old_rp, cfg.clone())
                                };

                                // Apply theme, cursor, popup size, hotkey, replay buffer live!
                                let pal = updated_cfg.get_palette();
                                cursor.set_color(pal.rgb);
                                cursor.set_hide_on_idle(updated_cfg.hide_on_idle);
                                win32::apply_win11_rounded_corners(dock_hwnd, Some(pal.rgb));
                                win32::apply_win11_rounded_corners(popup_hwnd, Some(pal.rgb));

                                let theme = build_theme_json(&updated_cfg, None);
                                let ts = serde_json::to_string(&theme).unwrap_or_default();
                                let cs = serde_json::to_string(&updated_cfg).unwrap_or_default();
                                eval_js(&dock_wv, &format!("window.__vectorDock && window.__vectorDock.applyTheme({ts});"));
                                eval_js(&popup_wv, &format!("if(window.__vectorUI){{window.__vectorUI.applyTheme({ts});window.__vectorUI.syncSettingsForm({cs});}}"));

                                if popup_open {
                                    let s = popup_win.scale_factor();
                                    let (x, y, w, h) = compute_popup_rect(&updated_cfg, &active_tab, s);
                                    popup_win.set_outer_position(PhysicalPosition::new(x, y));
                                    popup_win.set_inner_size(PhysicalSize::new(w as u32, h as u32));
                                    apply_browser_bounds(&browser_wv, &popup_win, active_tab == "browser");
                                }

                                if old_hotkey != updated_cfg.global_hotkey {
                                    let mut g = hotkey_handle.lock().unwrap();
                                    if let Some(h) = g.take() {
                                        h.stop();
                                    }
                                    let p = proxy.clone();
                                    *g = win32::start_global_hotkey(&updated_cfg.global_hotkey, move || {
                                        let _ = p.send_event(AppEvent::GlobalHotkey);
                                    });
                                }

                                if old_replay != updated_cfg.replay_buffer_enabled {
                                    let mut g = replay.lock().unwrap();
                                    if updated_cfg.replay_buffer_enabled {
                                        if g.is_none() {
                                            *g = Some(ReplayBuffer::start(
                                                updated_cfg.replay_max_seconds.max(5) as u32,
                                                updated_cfg.replay_fps.max(2) as u32,
                                            ));
                                        }
                                    } else if let Some(r) = g.take() {
                                        r.stop();
                                    }
                                }
                            }
                        }
                        "test_sound" => {
                            let sound = msg.get("sound").and_then(|v| v.as_str()).unwrap_or("chime");
                            let vol = msg.get("volume").and_then(|v| v.as_i64()).unwrap_or(70) as i32;
                            toast::play_notification_sound(vol, sound, "");
                        }
                        "detect_llms" => {
                            let p = proxy.clone();
                            thread::spawn(move || {
                                let found = detect_local_llms(1.5);
                                if let Some(first) = found.first() {
                                    let msg = format!("Detected {} ({} model(s): {})", first.label, first.models.len(), first.model);
                                    let _ = p.send_event(AppEvent::DetectResult {
                                        msg,
                                        detected: serde_json::to_value(first).ok(),
                                    });
                                } else {
                                    let _ = p.send_event(AppEvent::DetectResult {
                                        msg: "No local LLM servers found on localhost (11434/1234/8080/8000).".into(),
                                        detected: None,
                                    });
                                }
                            });
                        }
                        "create_shortcut" => {
                            match win32::create_desktop_shortcut() {
                                Ok(path) => {
                                    let _ = proxy.send_event(AppEvent::Notify {
                                        title: "Shortcut Created".into(),
                                        message: path.display().to_string(),
                                    });
                                }
                                Err(e) => {
                                    let _ = proxy.send_event(AppEvent::Notify {
                                        title: "Shortcut Error".into(),
                                        message: e,
                                    });
                                }
                            }
                        }
                        "toggle_plugin" => {
                            if let (Some(pid), Some(en)) = (
                                msg.get("plugin_id").and_then(|v| v.as_str()),
                                msg.get("enabled").and_then(|v| v.as_bool()),
                            ) {
                                let disabled = {
                                    let mut cfg = config.lock().unwrap();
                                    let key = pid.trim().to_ascii_lowercase();
                                    cfg.disabled_plugins.retain(|x| x.to_ascii_lowercase() != key);
                                    if !en {
                                        cfg.disabled_plugins.push(key);
                                    }
                                    cfg.save();
                                    cfg.disabled_plugins.clone()
                                };
                                plugins.reload(&disabled);
                                let _ = proxy.send_event(AppEvent::RefreshData);
                            }
                        }
                        "reload_plugins" => {
                            let disabled = config.lock().unwrap().disabled_plugins.clone();
                            let (ok_n, err_n) = plugins.reload(&disabled);
                            let _ = proxy.send_event(AppEvent::RefreshData);
                            let _ = proxy.send_event(AppEvent::Notify {
                                title: "Plugins Reloaded".into(),
                                message: format!("{ok_n} active, {err_n} error(s)."),
                            });
                        }
                        "check_update" => {
                            let p = proxy.clone();
                            thread::spawn(move || {
                                let res = updater::check_for_update();
                                let _ = p.send_event(AppEvent::UpdateResult(res.message));
                            });
                        }
                        "apply_update" => {
                            let p = proxy.clone();
                            thread::spawn(move || {
                                let msg = match updater::apply_update(&|m| {
                                    let _ = p.send_event(AppEvent::UpdateResult(m.to_string()));
                                }) {
                                    Ok(s) => s,
                                    Err(e) => e,
                                };
                                let _ = p.send_event(AppEvent::UpdateResult(msg));
                            });
                        }
                        _ => {}
                    }
                }
            },
            _ => {}
        }
    });
}
