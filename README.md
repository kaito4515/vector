# Vector — Local Desktop AI Agent (`v0.6.0`)

A lightweight, 100% local Windows desktop AI assistant built in **pure Python 3** (zero third-party pip dependencies) with native Win32/GDI/GDI+ `ctypes`, a floating taskbar dock & chat UI, a natural ghost cursor overlay, and local **Ollama** LLM integration.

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

## Local LLM Setup (Ollama)

1. Install and run Ollama locally (e.g. `ollama run llama3.2`).
2. Tip: To avoid cold-start delays on CPU, keep the model warm in RAM:
   ```powershell
   ollama run llama3.2 --keepalive 2h
   ```
3. Open **Settings** in Vector, select **Hybrid (Best)** (default), verify the endpoint (`http://localhost:11434/api/chat`) and model name, and click **Save**.

---

## Documentation & Tests

* Full versioned changelog & progress log: `PROGRESS_DOCUMENTATION.txt`
* Run unit tests:
  ```powershell
  python -m unittest discover -p "test_*.py"
  ```
