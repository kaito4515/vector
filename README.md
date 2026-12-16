# Vector — Native Rust & WebView2 Desktop AI Agent (`v1.0.3`)

A fast, lightweight Windows desktop AI assistant rewritten in **native Rust** with **Windows WebView2** (`tao` + `wry`), official Microsoft `windows` Win32/COM/WASAPI/Media Foundation bindings, native SChannel TLS, a floating taskbar dock & modern popup UI, a per-pixel-alpha ghost cursor overlay, automatic local LLM detection, and universal local & cloud LLM integration.

> **Looking for the legacy Python version (`v0.6.0` – `v0.15.12`)?** It is preserved on the [`python-legacy`](https://github.com/kaito4515/vector/tree/python-legacy) branch.

---

## Prerequisites

1. **Windows 10 / 11** (includes Microsoft Edge WebView2 runtime out of the box).
2. **To build from source**: Install [Rust (`rustup`)](https://rustup.rs/).
   * Works with **MSVC** (`cargo build --release`) **or** zero-Visual-Studio **self-contained `stable-x86_64-pc-windows-gnullvm`** via `.\build.ps1`!
3. **Optional — Local or Cloud LLM**:
   * Install [Ollama](https://ollama.com/) (`ollama run llama3.2`), LM Studio, llama.cpp, vLLM, or configure OpenAI / Google Gemini / Anthropic Claude / Groq / OpenRouter / DeepSeek in **Settings → AI Engine**.
   * Without an LLM, all offline desktop commands work instantly in **Local Only** mode.

---

## Quick Start

```powershell
# Build optimized release binary (copies WebView2Loader.dll alongside vector.exe)
.\build.ps1

# Launch Vector (no console window)
.\target\release\vector.exe
```

* **Global summon hotkey**: Press `Ctrl+Shift+A` (customizable in Settings) to show or hide Vector from anywhere.
* **Portable data**: Your existing `config.json`, `chat_history.json`, `clipboard_history.json`, `notes.json`, and `reminders.json` from Python Vector are 100% compatible and preserved automatically.

---

## Key Features

### Native Rust + WebView2 UI
* **Floating Taskbar Dock**: Always-on-top rounded taskbar pill with live Ready/Working status dot, hover-to-open, click-to-pin, Dark & Light modes, 8 color themes + custom `#HEX` + live RGB Rainbow Mode.
* **5 Integrated Popup Tabs**: **Chat** (Markdown & code rendering, 1-click Copy, `/` slash autocomplete, document Q&A attachment), **Clipboard** (auto-tracks copied text while skipping Windows password-manager sensitive entries), **Reminders** (flexible natural-language due times + countdowns), **Browser** (real embedded child WebView2 Chromium tab with isolated profile, toolbar, zoom, and unscrollable Start Page), and **Settings**.
* **Configurable Sizes & Animations**: Small / Medium / Big popup presets and Instant–Slow transition timing.

### AI Engine, Live Web Research & Automation
* **3 AI Modes**: **Hybrid (Default)** (instant local desktop commands + LLM chat/writing/doc Q&A), **Local Only** (100% offline), and **Full LLM** (strictly allowlisted LLM action planning).
* **9 LLM Providers + Auto-Detect**: Ollama, LM Studio, OpenAI, Google Gemini, Anthropic Claude, Groq, OpenRouter, DeepSeek, Custom OpenAI API, plus 1-click parallel localhost auto-detection.
* **Concurrent Instant Commands**: Run `/stats`, `/screenshot`, `/calc`, `/open`, `/vol`, etc. immediately even while the AI is busy thinking.
* **Agentic ReAct Web Scraper**: Live Bing search, Yahoo Finance quotes, JSON-LD extraction, strict SSRF/DNS/redirect protection, and ephemeral `--incognito` headless Edge/Chrome SPA fallback.

### Media, Native Overlays, Plugins & Updates
* **Native Screen Capture, H.264+AAC MP4 Recording & Instant Replay**: Lossless PNG screenshots (`/screenshot`), native Media Foundation H.264 + WASAPI loopback AAC MP4 recording (`/record`), and rolling RAM Replay Buffer (`/replay`).
* **Ghost Cursor & Native Toast Alerts**: Click-through `UpdateLayeredWindow` ghost cursor with calm thinking orbit, plus Win32 floating toast notifications with synthesized WAV chimes (`chime`, `bell`, `marimba`, `pop`, or custom `.wav`).
* **Built-in Speed Test**: `/speedtest` measures Ping, Jitter, 4-stream Download Mbps, and Upload Mbps with instant cancellation.
* **Drop-in Rhai Plugins (`plugins/*.rhai`)**: Sandboxed, zero-runtime scripting engine with hot-reload (`/reload`), per-plugin enable/disable toggles, and safe helper API (`rand_int`, `parse_int`, `copy`, `ask_llm` with API keys hidden). Includes `plugins/quick_tools.rhai` (`/flip`, `/roll`).
* **1-Click GitHub Updater**: Checks `kaito4515/vector`, preserves user JSON data and custom plugins, and enforces strict ZIP traversal/symlink/decompression caps.

---

## Latest Updates (Last 3 Releases)

### `v1.0.3` — Popup Resize/Position Fixes, 60fps Animations & Visual Polish
* **Fixed**: Enabled programmatic resizing on `popup_win` + atomic Win32 `SetWindowPos` + explicit physical-pixel `popup_wv.set_bounds()` / `browser_wv.set_bounds()` so changing **Small / Medium / Big** or switching to the **Browser** tab genuinely resizes the popup and keeps its bottom-right corner pinned cleanly right above the dock pill (using unified DPI scale from `dock_win`).
* **Improved**: Added silky **60fps hardware-composited animations** for popup open (cubic ease-out slide-up + DWM alpha fade), popup close (slide-down + fade), and size/Browser-tab morphs (smootherstep interpolation), honoring `transition_duration_ms` (including `1000ms` Relaxed).
* **Visual Polish**: Eliminated WebView2 white flash via dark/light `with_background_color()`, synced theme/accent/RGB live onto the Browser Start Page and URL bar, replaced blurry emoji nav buttons with crisp monochrome inline SVG icons, removed duplicate inner CSS borders against Win11 DWM rounded corners, fixed narrow-header status pill overflow, and added a hover bridge corridor between dock and popup.

### `v1.0.2` — Bottom-Right Dock Anchor & Compact Widget Sizing
* **Fixed**: Anchored the floating dock pill cleanly in the **bottom-right corner** of the desktop work area (`SPI_GETWORKAREA`), fixing misplacement on vertical left-side or top Windows taskbars.
* **Improved**: Stripped Win32 `WS_OVERLAPPEDWINDOW` frame styles (`WS_POPUP | WS_CLIPCHILDREN`) so the dock pill renders at an exact, compact `88×26` size, tightened Small/Medium/Big popup dimensions, and clamped the popup above the dock so the chat composer is never clipped on 125%–150% DPI screens.

### `v1.0.1` — Self-Contained Single-File `vector.exe` (Fix Missing `WebView2Loader.dll`)
* **Fixed**: Embedded Microsoft's official `WebView2Loader.dll` directly inside `vector.exe` via `src/wv2_shim.rs` + `build.rs` on non-MSVC Windows builds (`gnullvm`/`gnu`), eliminating the *"WebView2Loader.dll was not found"* startup error so `vector.exe` runs anywhere as a true single-file executable.
* **Verified**: Added runtime test `embedded_webview2_loader_works_without_external_dll` (`16/16` Rust unit tests passing, zero compiler warnings) and attached standalone `vector.exe` directly to the GitHub Release.

---

## Documentation & Tests

* Full versioned changelog & progress log: `PROGRESS_DOCUMENTATION.txt`
* Run Rust unit tests:
  ```powershell
  .\build.ps1 -RunTests
  ```
