# Vector — Local Desktop AI Agent (`v0.15.12`)

A lightweight Windows desktop AI assistant built in **pure Python 3** (zero third-party pip dependencies) with native Win32/GDI/GDI+ `ctypes`, a floating taskbar dock & chat UI, a natural ghost cursor overlay, automatic local LLM detection, and universal local & cloud LLM integration.

---

## Prerequisites

1. **Install Python 3** (Windows 10/11 — includes Tkinter automatically):
   * Download from [python.org/downloads](https://www.python.org/downloads/) *(check **"Add python.exe to PATH"** during setup)*, **or** install via PowerShell:
     ```powershell
     winget install Python.Python.3.13
     ```
   * **Zero `pip install` needed** — Vector uses only Python's built-in standard library and native Windows `ctypes`.
2. **Optional — Install Ollama** (for AI chat, live web scraping, and writing in Hybrid/Full LLM mode):
   * Download from [ollama.com](https://ollama.com/) and pull a model (e.g. `ollama run llama3.2`). Without Ollama, all offline desktop commands still work in **Python Only** mode.

---

## Quick Start

* **No console window (recommended)**: Double-click `run_agent.vbs`
* **With console output**: Double-click `run_agent.bat` or run:
  ```powershell
  python main.py
  ```
* **Global summon hotkey**: Press `Ctrl+Shift+A` (customizable in Settings) to open or hide Vector from anywhere.

---

## Key Features

### AI Engine & Conversation
* **3 AI Modes**:
  * **Hybrid (Default)**: Python deterministically runs desktop commands while Ollama handles chat, writing, document Q&A, and live web scraping.
  * **Python Only**: 100% offline, instant desktop control with zero LLM calls.
  * **Full LLM**: Ollama plans desktop actions and handles chat/writing.
* **Named Identity ("Vector")**: Responds when called by name (`"hey vector..."`, `"vector..."`), remembers paired short-term context, persists chat history locally, and resets both UI and memory on `/clear`.
* **Slang & Informal Language**: Understands casual phrasing, abbreviations (`rn`, `wsg`, `wtf`, `pls`, `u`, `ss`, `rec`), and profanities naturally.
* **Honest "I don't know"**: Never fabricates facts; automatically falls back to live web search when Ollama is unsure.

### Live Web Research & Scraping (Ollama-Driven)
* Multi-step ReAct web agent (`web_search`, `fetch_page`, `market_quote`, `answer`) with Bing search, Yahoo Finance live stock/crypto quotes, JSON-LD/meta extraction, and headless Edge/Chrome fallback for JS-rendered pages.

### Screen Capture, Recording & Instant Replay
* **Screenshots** (`/ss`): Instant pure-GDI+ capture saved to `Pictures\VectorScreenshots\`.
* **Immediate Screen Recording** (`/record [secs]`): Zero-dependency native Win32 GDI+ MJPEG `.avi` (or `.mp4` via `ffmpeg` if installed) saved to `Videos\VectorRecordings\`. Duration is configurable in Settings (`5s`–`60s` or custom) or by prompt, with early Stop support.
* **Instant Replay Playback** (`/record playback [secs|on|off|status]`): Ultra-lightweight rolling RAM ring buffer (~10–25 MB RAM for 60s, zero disk writes while running) with a live **Replay FPS** selector (`6 / 12 / 15 / 20 FPS`) and ON/OFF toggle in Settings.

### Messaging & Collaborative Writing
* **WhatsApp Automation** (Web default, Desktop App optional): Send messages to contacts, phone numbers, or groups using casual phrasing (no colons/quotes required).
* **Discord Automation** (Desktop App default, Web optional): Send messages to DMs (`@user`), group DMs, or server channels (`#channel` or `#channel ServerName`) via Discord's case-insensitive Quick Switcher (`Ctrl+K`).
* **Scheduled Messaging (WhatsApp & Discord)**: Send after a delay (`in 10m`, `after 30s`) or at a specific time (`at 5:30pm`, `at 18:00`) in the background.
* **Google Docs & Co-Writing**: Draft into Google Docs, write into an existing open doc by name (`docs.<name>`, case-insensitive), or create a new Google Doc automatically if not found.

### Desktop Control, Productivity & UI
* **App & System Control**: Launch/close Windows apps, open websites, click, scroll, explicit `type <text>`, hotkeys, volume control, Show Desktop (`Win+D`), and natural ghost cursor movement.
* **Productivity**: Local Document Q&A (attach `.txt`, `.md`, `.pdf`, `.csv`, `.json`, `.py`, etc.), Notes, Reminders with live countdowns, Timers, Clipboard History, Smart Folder Organizer, Calculator, and live RAM/CPU/GPU stats.
* **Customizable UI**: Scrollable `/` slash command autocomplete popup, **Dark & Light Mode**, 8 basic color themes, **Advanced Colors** (16×6 color grid, hex code input, native color picker), **RGB Rainbow Mode**, custom notification sounds & volume slider, and icon/text label mode.

---

## Slash Commands

Type `/` in the chat box to open the scrollable autocomplete menu:

| Command | Description |
| :--- | :--- |
| `/clear` | Clear chat history & reset conversation context |
| `/exit` or `/quit` | Shut down Vector |
| `/help` | Show all slash commands |
| `/search <query>` | Live Ollama web search & scrape |
| `/web <query>` | Open Google search in browser |
| `/open <app/url>` | Launch an app or open a website |
| `/close <app>` | Close a running app |
| `/record [secs]` | Record screen immediately |
| `/record playback [secs\|on\|off\|status]` | Save last N seconds from replay buffer or toggle it |
| `/ss` | Take an instant screenshot |
| `/wa [when] <contact>: <msg>` | Send or schedule a WhatsApp message |
| `/dc [when] <user/#ch>: <msg>` | Send or schedule a Discord message |
| `/schedule <when> <contact>: <msg>` | Schedule a WhatsApp message |
| `/note <text>` / `/notes` | Save or list notes |
| `/remind <when> <msg>` | Set or list reminders |
| `/timer <secs> [label]` | Start a countdown timer |
| `/clip` | Show clipboard history |
| `/stats` | Check RAM / CPU / GPU usage |
| `/ask <msg>` | Force direct Ollama chat |
| `/py <cmd>` | Force offline Python engine |

---

## Quick Tutorial: How to Use Commands

### 1. Using Slash Commands (`/`)
1. Click the **Vector** dock pill (or press `Ctrl+Shift+A`).
2. Type `/` in the chat box — a compact popup shows the top commands (`/clear`, `/search`, `/record`, `/record playback`, `/wa`, `/dc`, `/quit`).
3. Keep typing to filter any other command (e.g. `/note`, `/ss`, `/stats`), use `Up`/`Down` to highlight, and press `Enter` (or click) to select.

### 2. Sending & Scheduling Messages (WhatsApp & Discord)
* **WhatsApp (Web by default)**:
  * Immediate: `/wa Alex: dinner is ready` or `send whatsapp to Alex dinner is ready`
  * Delayed: `/wa in 10m Alex: on my way`
  * Specific time: `/wa at 6:30pm Family Group: meeting now`
  * Desktop App instead of Web: `send whatsapp app to Alex: hey`
* **Discord (Desktop App by default, case-insensitive)**:
  * DM a user: `/dc @alex: hop on` or `dm Alex on discord saying hop on`
  * Send to a server channel: `/dc #general MyServer: starting in 5`
  * Schedule for later: `/dc in 15m #announcements MyServer: live now` or `/dc at 8pm Alex: ready?`
  * Discord Web instead of App: `/dc web Alex: hey`

### 3. Screen Recording & Instant Replay
* **Record right now**: `/record` (uses default duration in Settings) or `/record 20s` (records 20 seconds; click **Stop** to finish early).
* **Save what just happened (Instant Replay)**: `/record playback 15` saves the last 15 seconds from the lightweight RAM buffer to `Videos\VectorRecordings\`.
* **Toggle replay buffer**: `/record playback off` (0% CPU, 0 MB RAM) or `/record playback on`.

### 4. Writing into Google Docs
* **New doc**: `write an essay about space in google docs`
* **Existing open doc (case-insensitive)**: `write a summary of quantum physics in docs.myessay` *(focuses the open doc titled "myessay", or creates a new Google Doc if not found)*.

### 5. Live Web Research & Local Files
* **Live web search/scrape**: `/search nvidia stock price` or `scrape tokopedia for cheap monitors`
* **Document Q&A**: Click the **📎** paperclip icon, pick any `.pdf`, `.txt`, `.md`, or `.py` file, and ask `summarize` or any question about it.

---

## Example Prompts

* `hey vector open discord` / `close notepad`
* `scrape nvidia stock price` / `research quantum computing`
* `record my screen for 20 seconds` / `clip last 15 seconds`
* `send whatsapp to Alex dinner is ready` / `whatsapp Alex at 6pm: on my way`
* `/dc #general MyServer: meeting in 5` / `dm Alex on discord in 10m: hop on`
* `write an essay about cats in docs.myessay`
* `remind me in 10m to stretch` / `note: Buy groceries`
* `preview organize downloads` / `organize downloads`
* `calc (42 * 19) + 7` / `whats my recent copies`

---

## Local LLM Setup (Ollama, Unsloth & Other Local Models)

Vector works with **Ollama** out of the box and also supports **any OpenAI-compatible local server** (LM Studio, `llama.cpp`, Jan, vLLM, etc.).

### Option A: Ollama (Standard Models)
1. Install [Ollama](https://ollama.com/) and pull a model:
   ```powershell
   ollama run llama3.2
   ```
   *(Other great local options: `qwen2.5:7b`, `mistral`, `gemma2:9b`.)*
2. Tip — keep the model warm in RAM to avoid cold-start delays on CPU:
   ```powershell
   ollama run llama3.2 --keepalive 2h
   ```
3. Open **Settings** in Vector → select **Hybrid (Best)** → set:
   * **Endpoint URL**: `http://localhost:11434/api/chat`
   * **Model Name**: `llama3.2` *(or whichever model you pulled)*
   * Click **Save**.

### Option B: Unsloth / Hugging Face GGUF Models (via Ollama)
* **Direct from Hugging Face** (Ollama supports `hf.co` GGUF repos natively):
  ```powershell
  ollama run hf.co/unsloth/Llama-3.2-3B-Instruct-GGUF:Q4_K_M
  ```
  Then set **Model Name** in Vector Settings to `hf.co/unsloth/Llama-3.2-3B-Instruct-GGUF:Q4_K_M`.
* **From a local `.gguf` file** (e.g. exported from Unsloth):
  1. Create a file named `Modelfile` next to your `.gguf`:
     ```text
     FROM ./your-unsloth-model.gguf
     ```
  2. Register it with Ollama:
     ```powershell
     ollama create my-unsloth -f Modelfile
     ```
  3. Set **Model Name** in Vector Settings to `my-unsloth`.

### Auto-Detect Any Local LLM (Zero Setup)
Vector automatically scans your machine in parallel on startup (and anytime you click **Auto-Detect Local LLMs** in **Settings**) for any running local LLM server:
* **Ollama** (`localhost:11434`)
* **LM Studio** (`localhost:1234`)
* **llama.cpp / LocalAI** (`localhost:8080`)
* **vLLM / FastChat** (`localhost:8000`)
* **Jan** (`localhost:1337`)
* **GPT4All** (`localhost:4891`)
* **Text Generation WebUI** (`localhost:5000`)
* **KoboldCpp** (`localhost:5001`)

If one is running, Vector automatically fills in its **Provider**, **Endpoint URL**, and **loaded Model Name** — no manual config needed.

### Option C: LM Studio, `llama.cpp`, vLLM, or Any OpenAI-Compatible Local Server
1. Start your local server and note its chat completions URL (e.g. LM Studio: `http://localhost:1234/v1/chat/completions`, `llama-server`: `http://localhost:8080/v1/chat/completions`, vLLM: `http://localhost:8000/v1/chat/completions`).
2. Open Vector **Settings → AI Engine & LLM Provider** and click **LM Studio** (or **Custom**).
3. Enter your server's **Endpoint URL** and loaded **Model Name**, leave **API Key** blank, and click **Save**.

### Option D: Cloud LLMs (OpenAI, Google Gemini, Anthropic Claude, Groq, OpenRouter, DeepSeek)
Vector works natively with major cloud LLM APIs — still with **zero pip installs**!

1. Open Vector **Settings → AI Engine & LLM Provider**.
2. Click your provider button (**OpenAI**, **Gemini**, **Claude**, **Groq**, **OpenRouter**, or **DeepSeek**) — Vector automatically fills in the correct **Endpoint URL** and a default **Model Name**.
3. Paste your **API Key** into the masked **API Key** box (or set the matching environment variable on Windows) and click **Save**.

| Provider | Default Endpoint URL | Example Model | Env Var Fallback |
| :--- | :--- | :--- | :--- |
| **Ollama (Local)** | `http://localhost:11434/api/chat` | `llama3.2` | *(none needed)* |
| **LM Studio / Local** | `http://localhost:1234/v1/chat/completions` | `local-model` | *(none needed)* |
| **OpenAI** | `https://api.openai.com/v1/chat/completions` | `gpt-4o-mini` | `OPENAI_API_KEY` |
| **Google Gemini** | `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` | `gemini-2.5-flash` | `GEMINI_API_KEY` |
| **Anthropic Claude** | `https://api.anthropic.com/v1/messages` | `claude-3-5-haiku-latest` | `ANTHROPIC_API_KEY` |
| **Groq** | `https://api.groq.com/openai/v1/chat/completions` | `llama-3.3-70b-versatile` | `GROQ_API_KEY` |
| **OpenRouter** | `https://openrouter.ai/api/v1/chat/completions` | `openai/gpt-4o-mini` | `OPENROUTER_API_KEY` |
| **DeepSeek** | `https://api.deepseek.com/chat/completions` | `deepseek-chat` | `DEEPSEEK_API_KEY` |

> **Security note:** `config.json` is listed in `.gitignore`, so your API key stays strictly on your PC and is never committed to Git.

---

## How to Update Vector

Your personal settings (`config.json`), notes, reminders, and chat history are preserved automatically when updating.

### 1-Click Built-In Updater (Recommended)
Works for **both** Git clones and ZIP downloads — no manual file copying needed:
1. Type **`/update`** in Vector's chat **or** open **Settings → Updates** and click **Check & Install Update** (your current version is also shown right there).
2. Vector downloads the latest release from GitHub, updates all program files while keeping your `.json` files untouched, and restarts automatically.

*(Vector also checks GitHub quietly on startup and lets you know in chat when a new update is ready.)*

### Manual Update (Alternative)
* **Git**: Close Vector (`/quit`), run `git pull` in your `vector` folder, then relaunch.
* **ZIP**: Close Vector (`/quit`), download the latest ZIP from [github.com/kaito4515/vector](https://github.com/kaito4515/vector), copy its contents into your `vector` folder, and click **Replace the files in the destination**.

---

## Custom Plugins (Extend Vector Yourself)

Anyone can add custom slash commands or natural-language triggers to Vector by dropping a `.py` file into the **`plugins/`** folder — no rebuild or `pip install` needed.

1. Open **Settings → Custom Plugins → Open Plugins Folder** (or open `vector/plugins/`).
2. Create a new `.py` file (e.g. `my_plugin.py`) — see `plugins/quick_tools.py` for a working example:
   ```python
   PLUGIN_INFO = {
       "name": "My Custom Plugin",
       "version": "1.0.0",
       "author": "You",
       "description": "Adds a /shout command.",
   }

   def register(ctx):
       ctx.add_command(
           "/shout",
           lambda arg, api: arg.upper() if arg else "SAY SOMETHING!",
           takes_arg=True,
           usage="<text>  (UPPERCASE text)",
       )
   ```
3. Click **Reload Plugins** in Settings (or type **`/reload`** in chat) — your new command immediately appears in the `/` autocomplete popup!
4. Available `api` helpers inside handlers: `api.log(msg)`, `api.notify(title, msg)`, `api.ask_llm(prompt)`, `api.open_browser(url)`, `api.copy(text)`, and `api.config`.
5. Use **`/plugins`** or the toggles in **Settings → Custom Plugins** to enable/disable plugins anytime. Custom plugins are automatically preserved when updating via `/update`.

---

## Latest Updates (Last 3 Releases)

### `v0.15.12` — Remove Ambient Gradient Overlay Layer
* **Removed**: Removed the Win32 `UpdateLayeredWindow` ambient gradient overlay (`_ambient_glow_win` / `render_radial_glow_window`) and its **Ambient gradient glow** Settings toggle for cleaner, lighter, zero-Z-order-quirk rendering across Chat, Clipboard, Reminders, and Settings tabs.
* **Kept**: Preserved the unscrollable Vector Browser Start Page styling (`overflow: hidden`, `overscroll-behavior: none`) with its native CSS radial accent glow.

### `v0.15.11` — Ambient Glow Z-Order/Sync Fix & Balanced AI Slang Tone
* **Fixed**: Owned `_ambient_glow_win` and `_body_veil` via `transient(self.menu)` and re-synced the glow in `_sync_to_taskbar()` and after chat focus so the gradient overlay never slips behind the popup when unhovering or typing in chat.
* **Fixed**: Synchronized the ambient glow slide-in and fade-in frame-by-frame with `open_menu()` (`pos_override` + `alpha_scale`) so it appears simultaneously with the popup instead of popping in late.
* **Improved**: Refined AI system prompts and offline conversational replies in `agent_brain.py` so Vector still understands casual slang naturally without forcing or overusing slang in its responses.

### `v0.15.10` — Deep Security Hardening & Cross-Module Bug Fixes
* **Security**: Hardened SSRF & redirect protection across `web_scraper.py` and `win32_utils.py` (pre-hop 30x validation blocking loopback/CGNAT `100.64.0.0/10`/alternate IPv4/`ftp://`, DNS check, ephemeral `--incognito` headless profile, 2 MB gzip/deflate decompression cap); stripped API keys on cross-origin LLM redirects and unredacted URL query strings/`__cause__` in `llm_client.py`; blocked Windows NTFS `create_file` extension bypasses (`.`, trailing spaces, `::$DATA` ADS, reserved names); enforced strict LLM action allowlist + shell/hotkey guards; confined `doc_qa` and `list_files` to safe folders; blocked `.git/` dotdot/case-insensitive traversal and spoofed `file_size` ZIP bombs in `updater.py`; sanitized Browser Start Page CSS/JS injection and fixed `find_webview2_dll` / `find_headless_browser` / `find_chromium_binary` / `desktop_shortcut` DLL/CWD binary planting; isolated `llm_api_key` from `PluginAPI.config`; and added Windows password-manager clipboard exclusion markers.
* **Fixed**: Declared all 64-bit Win32 `ctypes` prototypes at import time (`win32_utils.py`); fixed `_GdiplusStartupInput` `BOOL` ABI mismatch (`mp4_encoder.py`); fixed `NaN` audio crashes & WASAPI buffer unlock (`audio_capture.py`); fixed `close_application("exe")` mass-kill bug and non-BMP Unicode clipboard/typing truncation; made `config.json` and `LocalStore` writes atomic with locks and corrupt-file backups; fixed stale cancellation events, `plan_python_only` UI-thread LLM freeze, RGB mode rebuilding Reminders/Clipboard & restarting hotkey threads 11x/sec, `RoundedBubble` copy timer crash, `close_menu` `_menu_animating` race, WAV scaling OOM, and Windows precision touchpad scrolling (`55/55` unit tests passing).

---

## Documentation & Tests

* Full versioned changelog & progress log: `PROGRESS_DOCUMENTATION.txt`
* Run unit tests:
  ```powershell
  python -m unittest discover -p "test_*.py"
  ```
