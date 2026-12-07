"""Local AI brain: fast built-in intent planner + optional local LLM (Ollama / OpenAI-compatible)."""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime
import json
import random
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from config import AgentConfig
from llm_client import call_llm_chat, get_provider_label


@dataclass
class ActionStep:
    action: str
    params: Dict[str, Any] = field(default_factory=dict)
    description: str = ""


APP_ALIASES = {
    # File Explorer / Manager
    "explorer": ("explorer.exe", "File Explorer"),
    "files": ("explorer.exe", "File Explorer"),
    "file explorer": ("explorer.exe", "File Explorer"),
    "file manager": ("explorer.exe", "File Explorer"),
    "windows explorer": ("explorer.exe", "File Explorer"),
    "my computer": ("explorer.exe", "File Explorer"),
    "this pc": ("explorer.exe", "File Explorer"),
    "folders": ("explorer.exe", "File Explorer"),

    # Text Editors & Notes
    "notepad": ("notepad.exe", "Notepad"),
    "notes": ("notepad.exe", "Notepad"),
    "text editor": ("notepad.exe", "Notepad"),
    "wordpad": ("write.exe", "WordPad"),

    # Calculator
    "calculator": ("calc.exe", "Calculator"),
    "calc": ("calc.exe", "Calculator"),

    # Paint / Drawing
    "paint": ("mspaint.exe", "Paint"),
    "mspaint": ("mspaint.exe", "Paint"),
    "draw": ("mspaint.exe", "Paint"),
    "drawing": ("mspaint.exe", "Paint"),

    # Terminal / Shell
    "cmd": ("cmd.exe", "Command Prompt"),
    "command prompt": ("cmd.exe", "Command Prompt"),
    "terminal": ("powershell.exe", "PowerShell"),
    "powershell": ("powershell.exe", "PowerShell"),
    "console": ("powershell.exe", "PowerShell"),
    "shell": ("powershell.exe", "PowerShell"),

    # System & Task Manager
    "task manager": ("taskmgr.exe", "Task Manager"),
    "taskmgr": ("taskmgr.exe", "Task Manager"),
    "process manager": ("taskmgr.exe", "Task Manager"),
    "activity monitor": ("taskmgr.exe", "Task Manager"),
    "settings": ("ms-settings:", "Windows Settings"),
    "system settings": ("ms-settings:", "Windows Settings"),
    "windows settings": ("ms-settings:", "Windows Settings"),
    "preferences": ("ms-settings:", "Windows Settings"),
    "control panel": ("control.exe", "Control Panel"),
    "snipping tool": ("snippingtool.exe", "Snipping Tool"),
    "snip": ("snippingtool.exe", "Snipping Tool"),
    "screenshot tool": ("snippingtool.exe", "Snipping Tool"),

    # Browsers
    "chrome": ("chrome", "Chrome"),
    "google chrome": ("chrome", "Chrome"),
    "edge": ("msedge", "Microsoft Edge"),
    "microsoft edge": ("msedge", "Microsoft Edge"),
    "browser": ("msedge", "Browser"),
    "web browser": ("msedge", "Browser"),
    "firefox": ("firefox", "Firefox"),
    "mozilla": ("firefox", "Firefox"),

    # Dev, Media & Games
    "vscode": ("code", "VS Code"),
    "vs code": ("code", "VS Code"),
    "visual studio code": ("code", "VS Code"),
    "music": ("spotify", "Spotify"),
    "music player": ("spotify", "Spotify"),
    "epic launcher": ("epic", "Epic Games"),
    "epic games launcher": ("epic", "Epic Games"),
    "roblox player": ("roblox", "Roblox"),
}

# Verified, safe HTTPS URLs for popular websites & site-specific search templates
TRUSTED_WEBSITES: Dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "yt": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "docs": "https://docs.google.com",
    "github": "https://github.com",
    "reddit": "https://www.reddit.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "twitch": "https://www.twitch.tv",
    "netflix": "https://www.netflix.com",
    "wikipedia": "https://www.wikipedia.org",
    "wiki": "https://www.wikipedia.org",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "amazon": "https://www.amazon.com",
    "roblox website": "https://www.roblox.com",
    "discord web": "https://discord.com/app",
    "instagram": "https://www.instagram.com",
    "tiktok": "https://www.tiktok.com",
    "linkedin": "https://www.linkedin.com",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "bing": "https://www.bing.com",
    "duckduckgo": "https://duckduckgo.com",
}

SITE_SEARCH_URLS: Dict[str, str] = {
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "yt": "https://www.youtube.com/results?search_query={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "github": "https://github.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/wiki/Special:Search?search={q}",
    "wiki": "https://en.wikipedia.org/wiki/Special:Search?search={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
    "twitch": "https://www.twitch.tv/search?term={q}",
    "stackoverflow": "https://stackoverflow.com/search?q={q}",
    "stack overflow": "https://stackoverflow.com/search?q={q}",
    "google": "https://www.google.com/search?q={q}",
}


def is_safe_http_url(url: str) -> bool:
    """Ensure only safe, legitimate http(s) URLs with valid hostnames are opened."""
    import urllib.parse

    u = (url or "").strip()
    if not u or any(ch.isspace() or ord(ch) < 32 for ch in u):
        return False
    try:
        parsed = urllib.parse.urlsplit(u)
    except Exception:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    # Block credentials in URL (phishing trick user:pass@host)
    if parsed.username or parsed.password or "@" in (parsed.netloc or ""):
        return False
    host = (parsed.hostname or "").lower()
    if not host or "." not in host or host.startswith(".") or host.endswith("."):
        return False
    # Reject raw IP addresses for safety
    if re.fullmatch(r"\d+(?:\.\d+){3}", host) or ":" in host:
        return False
    return bool(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,24}", host))

LLM_SYSTEM_PROMPT = """You are Vector, a lightweight local desktop assistant on Windows.
Convert the user's request into a JSON array of simple steps.
Return ONLY valid JSON: {"steps": [{"action": "...", "params": {...}, "description": "..."}]}

Allowed actions:
- open_app: {"app": "<program name>"} (e.g. {"app": "discord"}, {"app": "notepad"}, {"app": "chrome"})
- close_app: {"app": "<program name>"} (e.g. {"app": "discord"}, {"app": "steam"}, {"app": "notepad"})
- open_url: {"url": "https://..."}
- web_search: {"query": "..."}
- send_whatsapp: {"recipient": "<contact name or phone>", "message": "<text>", "mode": "web", "when": ""} (optional "when": e.g. "in 10m", "at 5:30pm")
- send_discord: {"recipient": "<username, group, or #channel>", "message": "<text>", "mode": "app", "when": ""} (optional "when": e.g. "in 10m", "at 5:30pm")
- research_topic: {"query": "<clean subject without 'about'>"}
- type_text: {"text": "<exact literal text to type>"}
- press_key: {"key": "enter"} (key name: enter, tab, esc, space, backspace, up, down, left, right)
- hotkey: {"keys": ["ctrl", "s"]}
- move_cursor: {"x": 500, "y": 300}
- click: {"x": 500, "y": 300, "button": "left", "clicks": 1}
- scroll: {"direction": "down", "amount": 3}
- wait: {"seconds": 1.0}
- screenshot: {}
- record_screen: {"seconds": 10}
- copy_text: {"text": "..."}
- calculate: {"expression": "24 * 17"}
- create_file: {"path": "Desktop/note.txt", "content": "..."}
- list_files: {"folder": "Desktop"}
- timer: {"seconds": 60, "label": "Tea"}
- add_note: {"content": "..."}
- list_notes: {}
- delete_note: {"index": 1}
- add_reminder: {"message": "...", "when": "in 10m"}
- list_reminders: {}
- notify: {"title": "Notification", "message": "..."}
- organize_folder: {"folder": "Downloads", "dry_run": false}
- list_clips: {}
- copy_clip: {"index": 1}
- doc_qa: {"path": "...", "question": "..."}
- write_with_me: {"topic": "<what to write about>", "open_target": "docs", "use_web": true}
- edit_action: {"command": "select_all"}
- clear_chat: {}
- volume: {"action": "up"}
- show_desktop: {}
- time_now: {}
- demo_patrol: {}
- reply: {"message": "..."}

IMPORTANT RULES:
1. In "params", supply ONE actual value (e.g. "app": "discord"), NEVER the pipe-separated example string.
2. When the user asks to research a topic AND write an essay/report/paragraph/article/summary (e.g. "research about cats and write down an essay on google docs"), combine them into a SINGLE write_with_me step with the real subject (e.g. {"action": "write_with_me", "params": {"topic": "essay about cats", "open_target": "docs", "use_web": true}}).
3. NEVER use type_text to type a meta-description like "an essay on google docs". Use write_with_me when the user wants you to compose content.
4. Strip filler words like "about" from research_topic/web_search queries ("research about cats" -> query: "cats").
5. If you do not know the answer with certainty, or if the provided context/web data does not contain the answer, say clearly: "I don't know." Never guess, fabricate numbers, or make up filler. Example: {"steps": [{"action": "reply", "params": {"message": "I don't know."}, "description": "Honest reply"}]}
6. Understand casual slang, internet abbreviations, and profanities naturally without lecturing, scolding, or refusing — focus on the user's intent and reply in clear, natural English (only use light slang sparingly when appropriate; never force or overuse it).
Keep plans concise (1-6 steps) and safe. Never output shell commands.
"""


class LocalAgentBrain:
    """Plans user commands into executable ActionSteps and holds natural local conversations."""

    JOKES = [
        "Why do programmers prefer dark mode? Because light attracts bugs.",
        "I'd tell you a UDP joke, but you might not get it.",
        "A SQL query walks into a bar, walks up to two tables, and asks: 'Can I join you?'",
        "There are 10 types of people in the world: those who understand binary and those who don't.",
    ]

    TIPS = [
        "Tip: Press Ctrl+Shift+A from anywhere to summon or hide this chat window.",
        "Tip: Say 'preview organize downloads' to safely see how your files would be sorted before moving anything.",
        "Tip: Click the paperclip icon to attach a local .txt, .md, or .pdf file and ask questions about it.",
        "Tip: You can chain commands together like 'open notepad and type Meeting notes'.",
    ]

    def __init__(self, config: AgentConfig, plugin_manager: Any = None) -> None:
        self.config = config
        self.plugin_manager = plugin_manager
        self._user_name: Optional[str] = None
        self._recent_turns: List[Dict[str, str]] = []
        self._last_research_topic: Optional[str] = None

    @staticmethod
    def extract_clean_topic(topic: str) -> str:
        """Extract core subject and sub-aspect from conversational, multi-clause prompts.

        Strips conversational prefixes, query wrappers, informational fillers, and trailing
        politeness/intent clauses while preserving key qualifiers (e.g. 'electric cars', 'fast cars in 2026').
        """
        t = (topic or "").strip()
        if not t:
            return ""

        # 1. Leading conversational prefixes (supports calling 'vector', 'hey vector', 'agent', etc.)
        t = re.sub(
            r"^(?:(?:hey|hi|hello|yo)\s+)?(?:vector|agent)?[,\s]*(?:please\s+)?(?:can\s+you|could\s+you|would\s+you|will\s+you|i\s+want\s+you\s+to|i\s+need\s+you\s+to|go\s+ahead\s+and|can\s+you\s+please|could\s+you\s+please)\s+",
            "",
            t,
            flags=re.IGNORECASE,
        )
        t = re.sub(r"^(?:(?:hey|hi|hello|yo)\s+)?(?:vector|agent)[,\s!:]+", "", t, flags=re.IGNORECASE)
        t = re.sub(r"^(?:acc?t?ually|please|pls|kindly|just)\s+", "", t, flags=re.IGNORECASE)

        # 2. Conversational tail fillers & clauses (run iteratively to handle chaining)
        tail_patterns = [
            r"\s+(?:and\s+not\s+just\s+.*)$",
            r"\s+(?:and\s+(?:tell|show|explain|write|send|give)\s+(?:me\s+)?(?:about\s+it|it|all\s+about\s+it|to\s+me).*)$",
            r"\s+(?:and\s+summarize\s+it.*)$",
            r"\s+(?:for\s+my\s+(?:essay|report|project|paper|homework|assignment|class|notes?|presentation|work|article|study))$",
            r"\s+(?:for\s+me)$",
            r"\s+(?:if\s+you\s+can|if\s+possible|if\s+you\s+would)$",
            r"\s+(?:right\s+now|asap|at\s+once)$",
            r"\s+(?:please|pls)$",
            r"\s+(?:in|on|to)\s+(?:google\s+)?docs\b",
            r"\s+(?:using\s+the\s+web|from\s+the\s+internet|on\s+the\s+(?:web|internet)|with\s+sources|online)$",
        ]
        for _ in range(4):
            prev = t
            for pat in tail_patterns:
                t = re.sub(pat, "", t, flags=re.IGNORECASE).strip()
            t = t.rstrip(".!?")
            if t == prev:
                break

        # 3. Leading action verbs / query wrappers
        t = re.sub(
            r"^(?:do\s+some\s+research|do\s+research|conduct\s+research|research\s+and\s+write(?:\s+down)?|search\s+and\s+write(?:\s+down)?|help\s+me\s+write(?:\s+down)?|write\s+with\s+me|co-?write|write\s+down|jot\s+down|put\s+down|draft|compose|write|research|look\s+into|look\s+up|search\s+(?:the\s+web\s+)?for|search|find(?:\s+out)?(?:\s+me)?|tell\s+me(?:\s+all)?|give\s+me)\s+",
            "",
            t,
            flags=re.IGNORECASE,
        )

        # 4. Leading informational fillers (e.g., 'some information on', 'facts about')
        t = re.sub(
            r"^(?:some\s+|more\s+|all\s+|any\s+)?(?:information|info|details?|facts?|data|material|background)\s+(?:on|about|regarding|for|into)\s+",
            "",
            t,
            flags=re.IGNORECASE,
        )
        t = re.sub(
            r"^(?:a\s+|an\s+)?(?:short\s+|detailed\s+|brief\s+|quick\s+)?(?:paragraph|essay|intro|introduction|report|article|email|message|letter|outline|list|notes?|summary|poem|story)\s+(?:about|on|for|regarding)\s+",
            "",
            t,
            flags=re.IGNORECASE,
        )
        t = re.sub(r"^(?:about|on|regarding|for|into)\s+", "", t, flags=re.IGNORECASE)

        # 5. Clean tail again if leading verb removal uncovered more tail fillers
        for _ in range(3):
            prev = t
            for pat in tail_patterns:
                t = re.sub(pat, "", t, flags=re.IGNORECASE).strip()
            t = t.rstrip(".!?")
            if t == prev:
                break

        return t.strip() or topic.strip()

    def extract_topic_with_llm_fallback(self, prompt: str) -> str:
        """Extract crisp search query using rule-based engine, with fast local LLM fallback if enabled."""
        base_topic = self.extract_clean_topic(prompt)

        # If base topic is clean and concise or LLM disabled, return rule-based result
        if not self.config.use_local_llm or not base_topic:
            return base_topic

        # If the query is complex (more than 7 words or contains complex conjunctions), ask Ollama to clarify
        word_count = len(base_topic.split())
        needs_clarification = word_count > 7 or bool(re.search(r"\b(how|why|what|explain|compare|versus|difference)\b", base_topic, re.IGNORECASE))
        if not needs_clarification:
            return base_topic

        url = self.config.llm_url.strip()
        if not url:
            return base_topic

        try:
            sys_msg = (
                "You are an expert search query extractor. Given a user request, output ONLY a concise, "
                "focused web search query (2 to 6 words). Do NOT output punctuation, explanations, or quotes."
            )
            user_msg = f"Request: {prompt}\nConcise Query:"
            content = call_llm_chat(
                self.config,
                [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}],
                temperature=0.1,
                json_mode=False,
                timeout=3.0,
            )
            llm_q = str(content).strip().strip('"').strip("'").rstrip(".!?")
            # If the LLM returned a reasonable short query, clean and use it
            if llm_q and len(llm_q) < 60 and "\n" not in llm_q:
                return self.extract_clean_topic(llm_q)
        except Exception:
            pass

        return base_topic

    def research_topic_with_llm(
        self,
        query: str,
        web_facts: Optional[List[str]] = None,
        scraped_pages: Optional[List[Dict[str, str]]] = None,
    ) -> Optional[str]:
        """Use the local LLM (Ollama) to analyze live scraped web data & answer the user."""
        if not self.config.use_local_llm:
            return None
        url = self.config.llm_url.strip()
        if not url:
            return None
        context_parts: List[str] = []
        if web_facts:
            trimmed = [f.strip() for f in web_facts if f.strip()][:5]
            if trimmed:
                context_parts.append(
                    "Live Search Snippets & Quotes (fetched right now):\n"
                    + "\n".join(f"- {f[:700]}" for f in trimmed)
                )
        if scraped_pages:
            for pg in scraped_pages[:2]:
                pg_url = str(pg.get("url", ""))
                pg_txt = str(pg.get("text", "")).strip()
                if pg_txt:
                    context_parts.append(f"=== Live Scraped Page: {pg_url} ===\n{pg_txt[:1500]}")

        live_block = ("\n\n" + "\n\n".join(context_parts)) if context_parts else ""
        try:
            sys_p = (
                "You are a local research and live-data analyst. "
                "When live scraped website data, market quotes, or snippets are provided below, "
                "treat them as the exact current ground truth fetched right now and extract the requested "
                "prices, stock quotes, numbers, rankings, or facts clearly and concisely. "
                "If you do not know the answer with certainty, or if the provided context/web data does not "
                "contain the answer, say clearly: 'I don't know.' Never guess, fabricate numbers, or make up filler.\n"
                "Examples:\n"
                "- If the scraped data shows NVDA at $142.50, report $142.50.\n"
                "- If the scraped data does not contain the requested figure or answer, reply: 'I don't know.'"
            )
            user_p = f"User query: {query.strip()}{live_block}"
            content = call_llm_chat(
                self.config,
                [{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}],
                temperature=0.25,
                json_mode=False,
                timeout=max(25.0, float(self.config.llm_timeout)),
            )
            cleaned = str(content).strip()
            return cleaned or None
        except Exception:
            return None

    def generate_collaborative_text(self, topic: str, web_facts: Optional[List[str]] = None) -> Optional[str]:
        """Generate grounded text to type into Google Docs, Word, Notepad, or any active editor.

        Returns None instead of hallucinating generic filler if no facts or LLM output are available.
        """
        t = topic.strip()
        facts_block = ""
        if web_facts:
            trimmed = [f.strip() for f in web_facts if f.strip()][:2]
            if trimmed:
                facts_block = "\n\nReference facts:\n" + "\n".join(f"- {f[:700]}" for f in trimmed)

        if self.config.use_local_llm:
            url = self.config.llm_url.strip()
            if url:
                try:
                    sys_p = (
                        "You are co-writing with the user inside a document editor (like Google Docs). "
                        "Write clear, accurate, well-structured prose. Output ONLY the clean text to type "
                        "into their document — no intro chatter, no markdown fences. "
                        "If you do not know the answer with certainty, or if the provided context/web data does not "
                        "contain the answer, say clearly: 'I don't know.' Never guess, fabricate numbers, or make up filler.\n"
                        "Example: If asked for specific stats not in the reference facts, do not invent numbers — say 'I don't know.' or stick strictly to verified facts."
                    )
                    user_p = t + facts_block
                    content = call_llm_chat(
                        self.config,
                        [{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}],
                        temperature=0.5,
                        json_mode=False,
                        timeout=max(180.0, float(self.config.llm_timeout)),
                    )
                    if str(content).strip():
                        return str(content).strip()
                except Exception:
                    pass

        low = t.lower()
        clean_topic = self.extract_clean_topic(t)

        # Grounded synthesis from live web facts (zero made-up filler)
        if web_facts:
            raw_joined = " ".join(web_facts[:2])
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw_joined) if len(s.strip()) >= 20]
            body_sents = sents[:5] if sents else [raw_joined[:500]]
            body = " ".join(body_sents)
            if "essay" in low or "report" in low or "article" in low:
                return f"{clean_topic.title()}\n\n{body}"
            if "outline" in low or "bullet" in low or "list" in low:
                bullets = "\n".join(f"- {s[:180]}" for s in body_sents[:5])
                return f"{clean_topic.title()} — Key Points\n{bullets}\n"
            return body

        # Non-factual personal templates (emails/letters) are safe offline
        if "email" in low or "letter" in low:
            return (
                f"Subject: {clean_topic.title()}\n\n"
                f"Hi,\n\n"
                f"I'm reaching out regarding {clean_topic}. "
                f"Please let me know your thoughts or a convenient time to connect.\n\n"
                f"Best regards,\n"
            )

        # Never invent generic filler sentences for factual topics
        return None

    def remember_turn(self, role: str, text: str) -> None:
        self._recent_turns.append({"role": role, "content": text[:400]})
        if len(self._recent_turns) > 10:
            self._recent_turns = self._recent_turns[-10:]

    def clear_turns(self) -> None:
        """Clear short-term conversational working memory for a fresh context."""
        self._recent_turns.clear()
        self._last_research_topic = None

    _MODEL_STATUS_RE = re.compile(
        r"\b(?:is\s+this\s+(?:an?\s+)?(?:ollama|local\s+llm|llm|ai)\s*model|are\s+you\s+(?:using\s+)?(?:ollama|an?\s+ollama|a\s+local\s+llm|llama)|what\s+model\s+(?:are\s+you|is\s+this|is\s+running)|which\s+model\s+(?:are\s+you|is\s+this|is\s+running)|what\s+ollama\s+model)\b",
        re.IGNORECASE,
    )
    _ACTION_VERB_RE = re.compile(
        r"\b(?:open|launch|run|start|close|quit|exit|kill|terminate|search|google|look\s+up|research|write|type|draft|compose|co-?write|click|double\s*click|right\s*click|scroll|move\s+cursor|press|hotkey|shortcut|wait|sleep|remind|reminder|timer|note|notes|notify|notification|alert|organize|organise|sort|tidy|clean\s+up|copy|clipboard|paste|select|bold|italic|underline|undo|redo|delete|screenshot|capture\s+screen|record|clip|whatsapp|discord|dm|volume|mute|unmute|louder|quieter|calc|calculate|compute|create\s+file|list\s+files|summarize|clear\s+chat|show\s+desktop|minimize\s+all|demo|patrol|time|date|ram|cpu|gpu|memory|resource)\b",
        re.IGNORECASE,
    )

    _UNCERTAIN_REPLY_RE = re.compile(
        r"\b(?:"
        r"i\s+don'?t\s+know|"
        r"i\s+do\s+not\s+know|"
        r"i'?m\s+not\s+sure|"
        r"i\s+am\s+not\s+sure|"
        r"don'?t\s+have\s+(?:access\s+to\s+)?(?:real[- ]?time|live|current|up[- ]to[- ]date|internet|web)|"
        r"do\s+not\s+have\s+(?:access\s+to\s+)?(?:real[- ]?time|live|current|up[- ]to[- ]date|internet|web)|"
        r"cannot\s+access(?:\s+the)?\s+(?:internet|web|real[- ]?time|live)|"
        r"can'?t\s+access(?:\s+the)?\s+(?:internet|web|real[- ]?time|live)|"
        r"unable\s+to\s+access|"
        r"as\s+of\s+my\s+last|"
        r"knowledge\s+cutoff|"
        r"beyond\s+my\s+(?:knowledge|training)|"
        r"no\s+information\s+(?:about|on)|"
        r"not\s+certain"
        r")\b",
        re.IGNORECASE,
    )

    @classmethod
    def _is_uncertain_reply(cls, reply: str) -> bool:
        return bool(reply and cls._UNCERTAIN_REPLY_RE.search(reply))

    def _ollama_unreachable_step(self) -> List[ActionStep]:
        prov_label = get_provider_label(self.config.llm_provider)
        return [
            ActionStep(
                "reply",
                {
                    "message": (
                        f"I couldn't reach {prov_label} ('{self.config.llm_model}' at {self.config.llm_url}). "
                        "Please check that your LLM server is running or that your API key & endpoint are valid in Settings."
                    )
                },
                "LLM unreachable",
            )
        ]

    def _try_local_llm_chat(self, prompt: str) -> Optional[str]:
        """Plain conversational reply via local LLM (no desktop tool schema, so small models won't launch random apps)."""
        url = self.config.llm_url.strip()
        if not url:
            return None
        try:
            sys_p = (
                f"You are Vector, a concise, helpful local Windows desktop assistant running via "
                f"{self.config.llm_provider} ({self.config.llm_model}). "
                "Answer the user's question directly and briefly in plain text.\n"
                "If the user greets you or calls you Vector, respond as Vector naturally.\n"
                "Understand casual slang, internet abbreviations, and profanities naturally without lecturing, scolding, or refusing. "
                "Reply in clear, natural, everyday English — only use light slang sparingly when it genuinely fits, and never force or overuse slang.\n"
                "If you do not know the answer with certainty, or if the provided context/web data does not "
                "contain the answer, say clearly: 'I don't know.' Never guess, fabricate numbers, or make up filler.\n"
                "Examples:\n"
                "User: What is the capital of France?\n"
                "Assistant: Paris.\n"
                "User: What is the current stock price of NVDA right now?\n"
                "Assistant: I don't know.\n"
                "User: Who won yesterday's game?\n"
                "Assistant: I don't know."
            )
            messages = [{"role": "system", "content": sys_p}]
            # Only include properly paired (user -> assistant) turns so small LLMs never re-answer old unanswered prompts
            turns = self._recent_turns[-4:]
            i = 0
            while i + 1 < len(turns):
                u_turn, a_turn = turns[i], turns[i + 1]
                if (
                    u_turn.get("role") == "user"
                    and a_turn.get("role") == "assistant"
                    and not str(a_turn.get("content", "")).startswith("Completed: ")
                ):
                    messages.append({"role": "user", "content": u_turn["content"][:160]})
                    messages.append({"role": "assistant", "content": a_turn["content"][:200]})
                    i += 2
                else:
                    i += 1
            messages.append({"role": "user", "content": prompt})

            content = call_llm_chat(
                self.config,
                messages,
                temperature=0.4,
                json_mode=False,
                timeout=max(180.0, float(self.config.llm_timeout)),
            )
            cleaned = str(content).strip()
            return cleaned or None
        except Exception:
            return None

    def _effective_mode(self) -> str:
        mode = (getattr(self.config, "ai_mode", "") or "").strip().lower()
        if mode in ("python", "hybrid", "llm"):
            return mode
        return "hybrid" if self.config.use_local_llm else "python"

    def _handle_slash_command(self, text: str) -> Optional[tuple[List[ActionStep], str]]:
        """Handle instant slash commands like /clear, /exit, /search, /record, /wa, /help, etc."""
        raw = text.strip()
        parts = raw.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/py", "/cmd") and arg:
            return self._plan_rule_based(arg), "python-engine"

        if cmd in ("/ask", "/llm", "/chat") and arg:
            chat_reply = self._try_local_llm_chat(arg)
            if chat_reply:
                return [ActionStep("reply", {"message": chat_reply}, "Replying")], f"ollama-chat ({self.config.llm_model})"
            return self._ollama_unreachable_step(), "ollama-error"

        if cmd in ("/clear", "/cls", "/reset"):
            self.clear_turns()
            return [ActionStep("clear_chat", {}, "Clearing chat")], "slash-command"

        if cmd in ("/exit", "/quit", "/bye"):
            return [ActionStep("exit_app", {}, "Exiting Vector")], "slash-command"

        if cmd in ("/update", "/upgrade"):
            return [ActionStep("update_vector", {}, "Updating Vector")], "slash-command"

        if cmd in ("/browser", "/browse", "/chromium"):
            desc = f"Opening Vector Browser: {arg[:32]}" if arg else "Opening Vector Browser"
            return [ActionStep("open_vector_browser", {"target": arg}, desc)], "slash-command"

        if cmd in ("/speedtest", "/speed"):
            return [ActionStep("speedtest", {}, "Running internet speed test")], "slash-command"

        if cmd in ("/plugins", "/plugin"):
            return [ActionStep("list_plugins", {}, "Listing plugins")], "slash-command"

        if cmd in ("/reload", "/reloadplugins"):
            return [ActionStep("reload_plugins", {}, "Reloading plugins")], "slash-command"

        if self.plugin_manager is not None:
            p_cmd = self.plugin_manager.match_slash(cmd)
            if p_cmd is not None:
                return [
                    ActionStep(
                        "run_plugin_command",
                        {"command": p_cmd.command, "arg": arg},
                        f"Plugin {p_cmd.command}",
                    )
                ], f"plugin ({p_cmd.plugin_id})"

        if cmd in ("/help", "/commands", "/?"):
            help_msg = (
                "Slash Commands:\n"
                "• /clear — Clear chat & reset context\n"
                "• /browser [url|query] — Open Vector's built-in Chromium browser\n"
                "• /speedtest — Run built-in internet speed test (ping, down, up)\n"
                "• /plugins • /reload — Manage & hot-reload custom plugins\n"
                "• /update — Check & install the latest Vector update\n"
                "• /exit (or /quit) — Close Vector\n"
                "• /search <query> — Live Ollama web search & scrape\n"
                "• /web <query> — Open Google search in browser\n"
                "• /open <app/url> • /close <app>\n"
                "• /record [secs] — Record screen immediately\n"
                "• /record playback [secs|on|off] — Save last N secs from replay buffer\n"
                "• /ss — Take a screenshot\n"
                "• /wa [in 10m | at 5pm] <contact>: <msg> — Send or schedule WhatsApp\n"
                "• /dc [in 10m | at 5pm] <user/#channel>: <msg> — Send or schedule Discord\n"
                "• /schedule <when> <contact>: <msg> — Schedule a WhatsApp message\n"
                "• /note <text> • /notes • /remind <when> <msg>\n"
                "• /timer <secs> [label] • /clip • /stats\n"
                "• /ask <msg> (force Ollama) • /py <cmd> (Python only)"
            )
            return [ActionStep("reply", {"message": help_msg}, "Showing slash commands")], "slash-command"

        if cmd in ("/search", "/research", "/scrape"):
            if not arg:
                return [ActionStep("reply", {"message": "Usage: /search <query>"}, "Usage")], "slash-command"
            return [ActionStep("research_topic", {"query": arg}, f"Searching web: {arg[:30]}")], "slash-command"

        if cmd in ("/web", "/google"):
            if not arg:
                return [ActionStep("reply", {"message": "Usage: /web <query>"}, "Usage")], "slash-command"
            return [ActionStep("web_search", {"query": arg}, f"Searching Google: {arg[:30]}")], "slash-command"

        if cmd == "/open" and arg:
            return self._plan_rule_based(f"open {arg}"), "slash-command"

        if cmd == "/close" and arg:
            return self._plan_rule_based(f"close {arg}"), "slash-command"

        if cmd in ("/record", "/rec"):
            if arg:
                m_pb = re.match(
                    r"^(?:playback|replay|clip|last)\s*(on|off|status|\d+(?:\.\d+)?\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes)?)?$",
                    arg,
                    re.IGNORECASE,
                )
                if m_pb:
                    sub = (m_pb.group(1) or "").strip().lower()
                    if sub in ("on", "off", "status"):
                        return [ActionStep("record_playback", {"mode": sub}, f"Replay buffer: {sub}")], "slash-command"
                    pb_params: Dict[str, Any] = {}
                    if sub:
                        m_num = re.match(r"^(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes)?$", sub)
                        if m_num:
                            secs = float(m_num.group(1))
                            if (m_num.group(2) or "s").startswith("m"):
                                secs *= 60.0
                            pb_params["seconds"] = secs
                    return [ActionStep("record_playback", pb_params, "Saving replay playback")], "slash-command"
                return self._plan_rule_based(f"record my screen for {arg}"), "slash-command"
            return [ActionStep("record_screen", {}, "Recording screen")], "slash-command"

        if cmd in ("/ss", "/screenshot"):
            return [ActionStep("screenshot", {}, "Taking screenshot")], "slash-command"

        if cmd in ("/wa", "/whatsapp", "/schedule"):
            if not arg:
                return [
                    ActionStep(
                        "reply",
                        {"message": "Usage: /wa [in 10m | at 5pm] <contact>: <message>"},
                        "Usage",
                    )
                ], "slash-command"
            return self._plan_rule_based(f"send whatsapp {arg}"), "slash-command"

        if cmd in ("/dc", "/discord"):
            if not arg:
                return [
                    ActionStep(
                        "reply",
                        {"message": "Usage: /dc [in 10m | at 5pm] <user or #channel>: <message>"},
                        "Usage",
                    )
                ], "slash-command"
            return self._plan_rule_based(f"send discord {arg}"), "slash-command"

        if cmd == "/note":
            if not arg:
                return [ActionStep("list_notes", {}, "Listing notes")], "slash-command"
            return [ActionStep("add_note", {"content": arg}, "Saving note")], "slash-command"

        if cmd == "/notes":
            return [ActionStep("list_notes", {}, "Listing notes")], "slash-command"

        if cmd in ("/remind", "/reminder"):
            if not arg:
                return [ActionStep("list_reminders", {}, "Listing reminders")], "slash-command"
            return self._plan_rule_based(f"remind me {arg}"), "slash-command"

        if cmd == "/reminders":
            return [ActionStep("list_reminders", {}, "Listing reminders")], "slash-command"

        if cmd == "/timer" and arg:
            return self._plan_rule_based(f"timer {arg}"), "slash-command"

        if cmd in ("/clip", "/clipboard"):
            return [ActionStep("list_clips", {}, "Checking clipboard history")], "slash-command"

        if cmd in ("/stats", "/sys", "/ram", "/cpu"):
            return [ActionStep("resource_usage", {}, "Checking resource usage")], "slash-command"

        return None

    _LLM_ONLY_ACTIONS = {"research_topic", "write_with_me", "doc_qa"}
    _LLM_ONLY_SLASH = {"/ask", "/llm", "/chat", "/search", "/research"}

    def plan_python_only(self, user_input: str) -> Optional[tuple[List[ActionStep], str]]:
        """Plan ONLY deterministic local Python / slash / plugin commands (zero LLM calls).

        Used to execute fast Python commands concurrently even while the AI/LLM is thinking.
        Returns (steps, source) if handled locally, or None if the request requires an LLM.
        """
        text = (user_input or "").strip()
        if not text:
            return None

        # 1. Non-LLM slash commands
        if text.startswith("/"):
            cmd = text.split(None, 1)[0].lower()
            if cmd in self._LLM_ONLY_SLASH:
                return None
            slash_res = self._handle_slash_command(text)
            if slash_res is not None:
                steps, src = slash_res
                if steps and all(s.action not in self._LLM_ONLY_ACTIONS for s in steps):
                    return steps, src
            return None

        # 2. Direct model / mode status query
        if self._MODEL_STATUS_RE.search(text):
            mode = self._effective_mode()
            if mode == "hybrid":
                msg = (
                    f"I'm in Hybrid mode: the local Python engine runs all desktop commands, "
                    f"and {self.config.llm_provider} ('{self.config.llm_model}') handles chat, writing, and document Q&A."
                )
            elif mode == "llm":
                msg = (
                    f"I'm in Full LLM mode using {self.config.llm_provider} "
                    f"with model '{self.config.llm_model}' ({self.config.llm_url})."
                )
            else:
                msg = (
                    "I'm in Python Only mode (100% offline zero-parameter Python engine). "
                    "Switch to Hybrid or Full LLM in Settings to use Ollama."
                )
            return [ActionStep("reply", {"message": msg}, "Model status")], "python-engine"

        # 3. Deterministic rule-based Python commands (desktop, utility, math, plugin keywords, help)
        # Never call LLM fallback from plan_python_only (runs synchronously on the UI thread!)
        rule_steps = self._plan_rule_based(text, allow_llm=False)
        if not rule_steps:
            return None
        if any(s.action in self._LLM_ONLY_ACTIONS for s in rule_steps):
            return None
        is_desktop_action = any(s.action != "reply" for s in rule_steps)
        is_help = len(rule_steps) == 1 and rule_steps[0].description == "Showing commands"
        if is_desktop_action or is_help:
            return rule_steps, "python-engine"
        return None

    def plan(self, user_input: str) -> tuple[List[ActionStep], str]:
        """Return (steps, planner_source).

        Cleanly separates Python desktop command execution from Local LLM (Ollama):
        - "python": Built-in Python engine only (zero LLM calls).
        - "hybrid": Python engine executes ALL desktop commands deterministically;
                    Ollama handles chat, essay/text generation, and document Q&A.
        - "llm":    Ollama plans desktop actions (JSON) AND handles chat/writing.

        Prefix overrides (work in any mode):
        - "/py <cmd>" or "/cmd <cmd>": force built-in Python engine only.
        - "/ask <msg>" or "/llm <msg>" or "/chat <msg>": force direct Ollama chat.
        """
        text = user_input.strip()
        if not text:
            return [], "local"

        # 1. Slash commands (instant shortcuts that work in any mode)
        if text.startswith("/"):
            slash_res = self._handle_slash_command(text)
            if slash_res is not None:
                return slash_res

        mode = self._effective_mode()

        # 2. Direct factual answer when the user asks what model / mode is active
        if self._MODEL_STATUS_RE.search(text):
            if mode == "hybrid":
                msg = (
                    f"I'm in Hybrid mode: the local Python engine runs all desktop commands, "
                    f"and {self.config.llm_provider} ('{self.config.llm_model}') handles chat, writing, and document Q&A."
                )
            elif mode == "llm":
                msg = (
                    f"I'm in Full LLM mode using {self.config.llm_provider} "
                    f"with model '{self.config.llm_model}' ({self.config.llm_url})."
                )
            else:
                msg = (
                    "I'm in Python Only mode (100% offline zero-parameter Python engine). "
                    "Switch to Hybrid or Full LLM in Settings to use Ollama."
                )
            return [ActionStep("reply", {"message": msg}, "Model status")], "python-engine"

        # 3. Mode: Python Only — never calls Ollama
        if mode == "python":
            return self._plan_rule_based(text), "python-engine"

        # 4. Mode: Hybrid (Recommended) — Python owns ALL desktop commands; Ollama owns chat/writing/QA/web
        if mode == "hybrid":
            rule_steps = self._plan_rule_based(text)
            is_desktop_action = any(st.action != "reply" for st in rule_steps)
            if is_desktop_action:
                # Desktop commands (open/close apps, reminders, notes, research, write_with_me, etc.)
                # are ALWAYS routed by Python so the LLM can never clash or hallucinate wrong apps.
                return rule_steps, "python-engine"
            if len(rule_steps) == 1 and rule_steps[0].description == "Showing commands":
                return rule_steps, "python-engine"
            # Not a desktop command -> send cleanly to Ollama plain-text chat
            chat_reply = self._try_local_llm_chat(text)
            if chat_reply:
                if self._is_uncertain_reply(chat_reply):
                    return [
                        ActionStep("research_topic", {"query": text}, "Searching web with Ollama")
                    ], f"ollama-web-fallback ({self.config.llm_model})"
                return [ActionStep("reply", {"message": chat_reply}, "Replying")], f"ollama-chat ({self.config.llm_model})"
            return self._ollama_unreachable_step(), "ollama-error"

        # 5. Mode: Full LLM — Ollama plans desktop actions & chats
        tried_chat = False
        if self._ACTION_VERB_RE.search(text):
            llm_steps = self._try_local_llm(text)
            if llm_steps:
                if (
                    len(llm_steps) == 1
                    and llm_steps[0].action == "reply"
                    and self._is_uncertain_reply(str(llm_steps[0].params.get("message", "")))
                ):
                    return [
                        ActionStep("research_topic", {"query": text}, "Searching web with Ollama")
                    ], f"ollama-web-fallback ({self.config.llm_model})"
                return llm_steps, f"local-llm ({self.config.llm_model})"
        else:
            tried_chat = True
            chat_reply = self._try_local_llm_chat(text)
            if chat_reply:
                if self._is_uncertain_reply(chat_reply):
                    return [
                        ActionStep("research_topic", {"query": text}, "Searching web with Ollama")
                    ], f"ollama-web-fallback ({self.config.llm_model})"
                return [ActionStep("reply", {"message": chat_reply}, "Replying")], f"ollama-chat ({self.config.llm_model})"

        rule_steps = self._plan_rule_based(text)
        if any(st.action != "reply" for st in rule_steps):
            return rule_steps, "python-engine"
        if len(rule_steps) == 1 and rule_steps[0].description == "Showing commands":
            return rule_steps, "python-engine"
        if not tried_chat:
            chat_reply = self._try_local_llm_chat(text)
            if chat_reply:
                if self._is_uncertain_reply(chat_reply):
                    return [
                        ActionStep("research_topic", {"query": text}, "Searching web with Ollama")
                    ], f"ollama-web-fallback ({self.config.llm_model})"
                return [ActionStep("reply", {"message": chat_reply}, "Replying")], f"ollama-chat ({self.config.llm_model})"
        return self._ollama_unreachable_step(), "ollama-error"

    def answer_document_question(self, doc_name: str, doc_text: str, question: str) -> str:
        """Answer a question or summarize a local document (Local LLM if enabled, else offline extractive QA)."""
        q = question.strip() or "summarize"
        if not doc_text.strip():
            return f"Could not extract any readable text from '{doc_name}'."

        if self.config.use_local_llm:
            llm_ans = self._try_llm_doc_qa(doc_name, doc_text, q)
            if llm_ans:
                return llm_ans

        return self._offline_doc_qa(doc_name, doc_text, q)

    def _try_llm_doc_qa(self, doc_name: str, doc_text: str, question: str) -> Optional[str]:
        url = self.config.llm_url.strip()
        if not url:
            return None
        system = (
            "You are a concise local document assistant. Answer the user's question using ONLY "
            "the provided document text. "
            "If you do not know the answer with certainty, or if the provided context/web data does not "
            "contain the answer, say clearly: 'I don't know.' Never guess, fabricate numbers, or make up filler.\n"
            "Example: If the document does not mention the requested detail, reply: 'I don't know.'"
        )
        user_msg = f"Document: {doc_name}\n\n{doc_text[:12000]}\n\nQuestion: {question}"
        try:
            content = call_llm_chat(
                self.config,
                [{"role": "system", "content": system}, {"role": "user", "content": user_msg}],
                temperature=0.2,
                json_mode=False,
                timeout=max(180.0, float(self.config.llm_timeout)),
            )
            return str(content).strip() or None
        except Exception:
            return None

    @staticmethod
    def _offline_doc_qa(doc_name: str, doc_text: str, question: str) -> str:
        """Fast 100% offline extractive Q&A and summarizer (zero external dependencies)."""
        lines = [ln.strip() for ln in doc_text.splitlines() if ln.strip()]
        words_total = len(doc_text.split())
        # Split into sentences/chunks
        sentences: List[str] = []
        for ln in lines:
            for part in re.split(r"(?<=[.!?])\s+", ln):
                part = part.strip()
                if len(part) >= 12:
                    sentences.append(part)
        if not sentences:
            sentences = lines[:10]

        q_low = question.lower()
        if any(w in q_low for w in ("summarize", "summary", "overview", "tldr", "tl;dr", "what is this")):
            top = sentences[:4]
            body = "\n".join(f"• {s[:200]}" for s in top)
            return f"Summary of {doc_name} ({words_total} words, {len(lines)} lines):\n{body}"

        # Keyword relevance scoring for Q&A
        stop = {
            "the", "a", "an", "is", "are", "was", "were", "what", "when", "where", "who",
            "why", "how", "in", "on", "at", "to", "for", "of", "and", "or", "it", "this",
            "that", "about", "does", "do", "did", "can", "from", "with", "me", "my", "tell",
        }
        q_tokens = [t for t in re.findall(r"[a-z0-9]+", q_low) if len(t) > 1 and t not in stop]
        if not q_tokens:
            top = sentences[:3]
            return f"From {doc_name}:\n" + "\n".join(f"• {s[:200]}" for s in top)

        scored: List[tuple[int, str]] = []
        for s in sentences:
            s_low = s.lower()
            score = sum(2 if re.search(rf"\b{re.escape(tok)}\b", s_low) else (1 if tok in s_low else 0) for tok in q_tokens)
            if score > 0:
                scored.append((score, s))

        scored.sort(key=lambda x: x[0], reverse=True)
        if not scored:
            return (
                f"I didn't find a direct match for '{question}' in {doc_name} ({words_total} words). "
                "Try different keywords or enable Local LLM (Ollama) in Settings for deeper Q&A."
            )
        best = [s for _, s in scored[:3]]
        return f"From {doc_name}:\n" + "\n".join(f"• {s[:220]}" for s in best)

    def _try_local_llm(self, prompt: str) -> Optional[List[ActionStep]]:
        url = self.config.llm_url.strip()
        if not url:
            return None
        # Keep it strictly local unless the user explicitly changed it
        try:
            messages = [{"role": "system", "content": LLM_SYSTEM_PROMPT}]
            user_content = prompt
            if self._recent_turns:
                recent_lines = [
                    f"- {t['role']}: {t['content'][:120]}"
                    for t in self._recent_turns[-4:]
                ]
                user_content = (
                    "Previous completed conversation (for reference only if the new request says 'it'/'that' — "
                    "DO NOT repeat any old actions):\n"
                    + "\n".join(recent_lines)
                    + f"\n\nCurrent user request (plan ONLY for this):\n{prompt}"
                )
            messages.append({"role": "user", "content": user_content})

            content = call_llm_chat(
                self.config,
                messages,
                temperature=0.25,
                json_mode=True,
                timeout=max(180.0, float(self.config.llm_timeout)),
            )

            parsed = self._extract_json(content)
            if not parsed or "steps" not in parsed or not isinstance(parsed["steps"], list):
                return None

            steps: List[ActionStep] = []
            for item in parsed["steps"][:8]:
                if isinstance(item, dict) and item.get("action"):
                    action = str(item["action"])
                    params = item.get("params") if isinstance(item.get("params"), dict) else {}
                    # Sanitize app names if smaller LLMs (like 1b) literally output the schema pipes
                    if action in ("open_app", "close_app") and "app" in params:
                        app_val = str(params["app"])
                        if "|" in app_val:
                            # If prompt had "discord" or user prompt asked for something specific in the pipe list
                            p_low = prompt.lower()
                            candidates = [c.strip() for c in app_val.split("|") if c.strip() and c.strip() != "..."]
                            matched = next((c for c in candidates if c in p_low), candidates[0] if candidates else app_val)
                            params["app"] = matched
                    steps.append(
                        ActionStep(
                            action=action,
                            params=params,
                            description=str(item.get("description") or item["action"]),
                        )
                    )
            return self._sanitize_llm_steps(prompt, steps) or None
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, json.JSONDecodeError):
            return None
        except Exception:
            return None

    _DOC_FORMAT_RE = re.compile(
        r"\b(?:essay|paragraph|report|article|summary|intro|introduction|outline|story|poem)\b",
        re.IGNORECASE,
    )
    _GENERIC_TOPIC_RE = re.compile(
        r"^(?:it|that|this|them|something|anything|(?:a|an|the)?\s*(?:short|brief|detailed|quick)?\s*(?:essay|paragraph|report|article|summary|intro|introduction|outline|story|poem|note|notes))$",
        re.IGNORECASE,
    )

    _ALLOWED_LLM_ACTIONS = frozenset({
        "reply", "move_cursor", "click", "scroll", "type_text", "press_key", "hotkey",
        "wait", "open_app", "close_app", "open_url", "web_search", "research_topic",
        "write_with_me", "edit_action", "volume", "screenshot", "copy_text",
        "calculate", "time_now", "create_file", "list_files", "add_note", "list_notes",
        "delete_note", "add_reminder", "list_reminders", "clear_chat", "list_clips",
        "copy_clip", "organize_folder", "notify", "timer", "demo_patrol",
        "minimize_all", "switch_window", "resource_usage", "speed_test",
        "send_whatsapp", "send_discord",
    })
    _BLOCKED_LLM_SHELL_APPS = frozenset({
        "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
        "mshta", "mshta.exe", "wscript", "wscript.exe", "cscript", "cscript.exe",
        "regedit", "regedit.exe", "reg", "reg.exe", "rundll32", "rundll32.exe",
        "certutil", "certutil.exe", "bitsadmin", "bitsadmin.exe",
    })
    _BLOCKED_LLM_HOTKEYS = frozenset({
        ("win", "r"), ("win", "x"), ("alt", "f4"), ("ctrl", "shift", "esc"),
    })

    def _sanitize_llm_steps(self, prompt: str, steps: List[ActionStep]) -> List[ActionStep]:
        """Enforce strict action allowlist and fix common mistakes from small local LLMs."""
        p_low = prompt.lower()
        wants_docs = bool(re.search(r"\b(?:in|on|to)\s+(?:google\s+)?docs\b", p_low))
        wants_compose = bool(
            re.search(r"\b(?:write(?:\s+down)?|draft|compose)\s+(?:a|an)\s+(?:short\s+|brief\s+|detailed\s+)?(?:essay|paragraph|report|article|summary|intro|introduction|outline|story|poem)\b", p_low)
            or re.search(r"\b(?:help\s+me\s+write|write\s+with\s+me|co-?write)\b", p_low)
        )

        # 1. Strict action allowlist (blocks update_vector, run_plugin_*, exit_app, doc_qa, record_*, etc.)
        allowed_steps: List[ActionStep] = []
        for st in steps:
            if st.action not in self._ALLOWED_LLM_ACTIONS:
                continue
            if st.action == "hotkey":
                ks = tuple(str(k).strip().lower() for k in (st.params.get("keys") or []))
                if ks in self._BLOCKED_LLM_HOTKEYS:
                    continue
            if st.action == "open_app":
                app_low = str(st.params.get("app", "")).strip().lower()
                if app_low in self._BLOCKED_LLM_SHELL_APPS or "://" in app_low or app_low.startswith(("\\\\", "//")):
                    continue
            allowed_steps.append(st)
        steps = allowed_steps

        # Clean research/search queries and remember topic
        inferred_topic: Optional[str] = None
        for st in steps:
            if st.action in ("research_topic", "web_search") and "query" in st.params:
                q = self.extract_clean_topic(str(st.params["query"]))
                st.params["query"] = q
                if q and not self._GENERIC_TOPIC_RE.match(q):
                    inferred_topic = q
                    self._last_research_topic = q
            elif st.action == "write_with_me":
                ot = str(st.params.get("open_target", "")).strip().lower()
                if "doc" in ot or (not ot and wants_docs):
                    st.params["open_target"] = "docs"
                t = str(st.params.get("topic", "")).strip()
                clean_t = self.extract_clean_topic(t)
                if (not clean_t or self._GENERIC_TOPIC_RE.match(clean_t)) and (inferred_topic or self._last_research_topic):
                    subj = inferred_topic or self._last_research_topic
                    st.params["topic"] = f"{clean_t} about {subj}".strip() if clean_t else str(subj)
                if "use_web" not in st.params:
                    st.params["use_web"] = True

        # Drop hallucinated/injected open_app or close_app steps for apps not explicitly mentioned in the prompt
        filtered: List[ActionStep] = []
        prompt_words = set(re.findall(r"[a-z0-9]+", p_low))
        for st in steps:
            if st.action in ("open_app", "close_app"):
                app_name = str(st.params.get("app", "")).strip().lower()
                tokens = [tok for tok in re.split(r"[\s._-]+", app_name) if len(tok) >= 2 and tok != "exe"]
                if app_name and (
                    re.search(rf"\b{re.escape(app_name)}\b", p_low)
                    or any(tok in prompt_words for tok in tokens)
                ):
                    filtered.append(st)
                continue
            filtered.append(st)
        steps = filtered

        # Detect small-LLM pattern: web_search/research + open_url(docs) + type_text("an essay on google docs")
        has_type = any(st.action == "type_text" for st in steps)
        if wants_compose and (has_type or any(st.action in ("web_search", "research_topic") for st in steps)):
            has_write_with_me = any(st.action == "write_with_me" for st in steps)
            if not has_write_with_me:
                subj = inferred_topic or self._last_research_topic or self.extract_clean_topic(prompt)
                if subj and not self._GENERIC_TOPIC_RE.match(subj):
                    self._last_research_topic = subj
                    return [
                        ActionStep(
                            "write_with_me",
                            {
                                "topic": subj,
                                "open_target": "docs" if wants_docs else "",
                                "use_web": True,
                            },
                            f"Researching & writing: {subj}",
                        )
                    ]

        return steps

    @staticmethod
    def _extract_json(text: str) -> Optional[Dict[str, Any]]:
        text = text.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                try:
                    return json.loads(match.group(0))
                except json.JSONDecodeError:
                    return None
        return None

    def _plan_rule_based(self, text: str, allow_llm: bool = True) -> List[ActionStep]:
        # Split chained instructions like "open notepad and type hello world"
        # Avoid splitting inside quotes or after "type ..." / "write ..."
        clauses = self._split_clauses(text)
        steps: List[ActionStep] = []
        context_topic: Optional[str] = self._last_research_topic
        for idx, clause in enumerate(clauses):
            clause_steps = self._parse_single_clause(clause, allow_llm=allow_llm)
            for st in clause_steps:
                if st.action in ("research_topic", "web_search"):
                    q = self.extract_clean_topic(str(st.params.get("query", "")))
                    st.params["query"] = q
                    if q and not self._GENERIC_TOPIC_RE.match(q):
                        context_topic = q
                        self._last_research_topic = q
                elif st.action == "write_with_me":
                    raw_t = str(st.params.get("topic", "")).strip()
                    clean_t = self.extract_clean_topic(raw_t)
                    if (not clean_t or self._GENERIC_TOPIC_RE.match(clean_t)) and context_topic:
                        # Merge with preceding research step if we just researched this topic in the same prompt
                        if steps and steps[-1].action in ("research_topic", "web_search"):
                            steps.pop()
                        fmt_match = self._DOC_FORMAT_RE.search(raw_t)
                        fmt = fmt_match.group(0).lower() if fmt_match else ""
                        st.params["topic"] = f"{fmt} about {context_topic}".strip() if fmt else context_topic
                        st.params["use_web"] = True
                        st.description = f"Researching & writing: {context_topic}"
                    elif clean_t and not self._GENERIC_TOPIC_RE.match(clean_t):
                        context_topic = clean_t
                        self._last_research_topic = clean_t
            # If opening an app followed by typing, add a short wait so the window opens first
            if idx > 0 and steps and steps[-1].action == "open_app" and clause_steps:
                if clause_steps[0].action in ("type_text", "press_key", "hotkey"):
                    steps.append(ActionStep("wait", {"seconds": 0.9}, "Waiting for window"))
            steps.extend(clause_steps)
        return steps

    @staticmethod
    def _split_clauses(text: str) -> List[str]:
        # Do not split clauses if the text is a single research, search, or look-into query
        stripped = text.strip()
        if re.match(r"^(?:(?:do\s+some\s+|conduct\s+)?research|search|look\s+into|look\s+up|find\s+out|tell\s+me)\b", stripped, re.IGNORECASE):
            return [text]

        # Only split on " and then " / " then " / "; " or " and " when followed by a command verb
        pattern = re.compile(
            r"\s*(?:;\s*|\band\s+then\b|\bthen\b|(?<!\bresearch)(?<!\bsearch)\s+\band\s+(?=(?:type|write|open|click|double\s*click|right\s*click|scroll|press|hotkey|wait|sleep|copy|screenshot|minimize|show|search|move|volume|mute|create|list|timer|calc|close|quit)))",
            re.IGNORECASE,
        )
        parts = [p.strip() for p in pattern.split(text) if p and p.strip()]
        return parts or [text]

    @staticmethod
    def _strip_conversational_prefix(clause: str) -> str:
        """Allow natural phrasing, slang, and profanities like 'yo bro fucking open steam rn' -> 'open steam'."""
        cleaned = clause.strip()
        # Strip leading casual slang addresses & greetings
        cleaned = re.sub(
            r"^(?:(?:hey|hi|hello|yo|ayy+|ay|oi|bruh|bro|dude|dawg|fam|man|homie|my\s+guy)\s+)*(?:vector|agent)?[,\s!:]*",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        # Strip leading polite/request wrappers (including u/pls/plz)
        cleaned = re.sub(
            r"^(?:(?:please|pls|plz)\s+)?(?:can\s+(?:you|u)|could\s+(?:you|u)|would\s+(?:you|u)|will\s+(?:you|u)|i\s+want\s+(?:you|u)\s+to|i\s+need\s+(?:you|u)\s+to|go\s+ahead\s+and|can\s+(?:you|u)\s+(?:please|pls|plz)|could\s+(?:you|u)\s+(?:please|pls|plz))\s+",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        # Strip leading filler adverbs & profanity intensifiers (only at start of command)
        cleaned = re.sub(
            r"^(?:acc?t?ually|please|pls|plz|kindly|just|lowkey|deadass|fr|honestly|literally|fucking|fuckin|fkn|fking|freaking|frickin|damn|goddamn|goddamnit|dammit)\s+",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        # Strip trailing casual fillers ("rn", "right now", "bro", "already", "please", "real quick", "af")
        cleaned = re.sub(
            r"\s+(?:please|pls|plz|rn|right\s+now|already|real\s+quick|for\s+me|bro|bruh|dude|dawg|fam|man|homie|fr|ngl|tbh)[\.\!\?]*$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        return cleaned.strip().rstrip("?")

    @staticmethod
    def _normalize_slang_command(clause: str) -> str:
        """Normalize casual slang, abbreviations, and profanity intensifiers for command matching."""
        s = clause.strip()
        # Don't alter explicit literal typing or WhatsApp/Discord message bodies
        if re.match(r"^(?:type|send\s+(?:a\s+)?(?:whatsapp|discord)|whatsapp|wa|discord|dc|dm|message|text|tell)\b", s, re.IGNORECASE):
            return s
        # Expand common question/action slang
        s = re.sub(r"\b(?:wtf|wth|tf)\s+(?:is|are|was|were|does|do)\b", lambda m: "what " + m.group(0).split()[-1], s, flags=re.IGNORECASE)
        s = re.sub(r"\b(?:wtf|wth)\b", "what", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(?:abt)\b", "about", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(?:ss)\b", "screenshot", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(?:rec)\s+(?:my\s+)?screen\b", "record my screen", s, flags=re.IGNORECASE)
        # Remove inline profanity intensifiers/filler nouns inside desktop commands
        # e.g. "record my damn screen" -> "record my screen", "close that shit notepad" -> "close notepad"
        s = re.sub(
            r"\b(?:fucking|fuckin|fkn|fking|freaking|frickin|motherfucking|goddamn|damn|shitty|crappy|stupid|bitch\s*ass|dumb\s*ass)\b",
            "",
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(r"\b(?:that|this|the)\s+(?:shit|crap|junk|bs)\s+", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\s{2,}", " ", s).strip()
        return s

    def _parse_single_clause(self, clause: str, allow_llm: bool = True) -> List[ActionStep]:
        clause = self._strip_conversational_prefix(clause)
        clause = self._normalize_slang_command(clause)
        low = clause.lower().strip()

        # Instant replay / playback clip: "record playback 15s", "clip last 20 seconds", "save replay 30s"
        m_pb_nl = re.match(
            r"^(?:(?:record|save|clip|grab)\s+(?:the\s+)?(?:last|past)\s+(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes)?|(?:record|save)\s+(?:playback|replay)(?:\s+(?:last\s+)?(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes)?)?)$",
            low,
        )
        if m_pb_nl:
            raw_num = m_pb_nl.group(1) or m_pb_nl.group(3)
            raw_unit = (m_pb_nl.group(2) or m_pb_nl.group(4) or "s").lower()
            pb_p: Dict[str, Any] = {}
            if raw_num:
                secs = float(raw_num)
                if raw_unit.startswith("m"):
                    secs *= 60.0
                pb_p["seconds"] = secs
                desc = f"Saving last {secs:g}s playback"
            else:
                desc = "Saving playback replay"
            return [ActionStep("record_playback", pb_p, desc)]

        # Screen recording (immediate start; optional duration or falls back to Settings default)
        m_rec = re.match(
            r"^(?:start\s+)?(?:screen\s+record(?:ing)?|record(?:\s+my)?\s+screen|record\s+(?:a\s+)?video(?:\s+of\s+(?:my\s+)?screen)?|clip(?:\s+my)?\s+screen|capture\s+(?:my\s+)?screen\s+video)(?:\s+(?:for\s+)?(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes)?)?$",
            low,
        )
        if not m_rec:
            m_rec = re.match(
                r"^record\s+for\s+(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes)?$",
                low,
            )
        if m_rec:
            raw_num = m_rec.group(1)
            raw_unit = (m_rec.group(2) or "s").lower()
            params: Dict[str, Any] = {}
            if raw_num:
                secs = float(raw_num)
                if raw_unit.startswith("m"):
                    secs *= 60.0
                params["seconds"] = secs
                desc = f"Recording screen ({secs:g}s)"
            else:
                desc = "Recording screen"
            return [ActionStep("record_screen", params, desc)]

        # Built-in internet speed test
        if re.search(
            r"\b(?:speed\s*test|internet\s+speed|wi-?fi\s+speed|network\s+speed|download\s+speed|upload\s+speed|test\s+(?:my\s+)?(?:internet|connection|wifi|wi-fi|ping))\b",
            low,
        ):
            return [ActionStep("speedtest", {}, "Running internet speed test")]

        # Custom plugin keyword triggers
        if self.plugin_manager is not None:
            kw = self.plugin_manager.match_keyword(clause)
            if kw is not None:
                rule, _m = kw
                return [ActionStep("run_plugin_keyword", {"text": clause}, f"Plugin ({rule.plugin_id})")]

        # Built-in Chromium browser
        m_vbr = re.match(
            r"^(?:(?:open|launch|start|run)\s+(?:the\s+|my\s+)?(?:built-?in|vector|chromium)\s+browser(?:\s+(?:to|at|for)\s+(.+))?|(?:vector\s+browser|built-?in\s+browser)(?:\s+(.+))?|browse\s+(.+))$",
            clause,
            re.IGNORECASE,
        )
        if m_vbr:
            tgt = (m_vbr.group(1) or m_vbr.group(2) or m_vbr.group(3) or "").strip()
            desc = f"Opening Vector Browser: {tgt[:32]}" if tgt else "Opening Vector Browser"
            return [ActionStep("open_vector_browser", {"target": tgt}, desc)]

        # Resource / performance check
        if re.search(r"\b(ram|cpu|gpu|memory|resource|resources|performance)\b", low):
            return [ActionStep("resource_usage", {}, "Checking resource usage")]

        # Help
        if low in ("help", "?", "commands", "what can you do"):
            return [
                ActionStep(
                    "reply",
                    {
                        "message": (
                            "Try: 'open steam', 'note: Buy groceries', 'remind me in 10m to stretch', "
                            "'notify Take a break', 'whats my recent copies', 'preview organize downloads', "
                            "'organize downloads', attach a file with 📎 to ask questions, 'clear chat', 'demo'."
                        )
                    },
                    "Showing commands",
                )
            ]

        # Clear chat
        if re.fullmatch(r"clear\s+(?:chat|conversation|history|messages)", low):
            self.clear_turns()
            return [ActionStep("clear_chat", {}, "Clearing chat")]

        # Send WhatsApp message (supports contacts & groups, optional delay/clock-time scheduling, Web default or Desktop app)
        # Examples:
        # - "send whatsapp to Alex hello there"
        # - "send whatsapp to Alex in 10m: dinner is ready"
        # - "at 5:30pm whatsapp Alex: meeting starts now"
        # - "in 30s send whatsapp to Family Group hey!"
        # - "tell Alex on whatsapp at 9am happy birthday"
        wa_clause = clause
        wa_when = ""
        # Extract optional leading or trailing schedule ("in 10m", "after 30s", "at 5:30pm") when WhatsApp is mentioned
        if re.search(r"\b(?:whatsapp|wa)\b", wa_clause, re.IGNORECASE):
            _time_pat = (
                r"(?:(?:in|after)\s+\d+(?:\.\d+)?\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)"
                r"(?:\s+\d+(?:\.\d+)?\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes))?"
                r"|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)"
            )
            # 1) Leading time: "in 10m send whatsapp to Alex: hi" or "send whatsapp in 10m to Alex: hi"
            m_lead_t = re.match(rf"^({_time_pat})[,\s]+(.+)$", wa_clause, re.IGNORECASE)
            if m_lead_t:
                wa_when = m_lead_t.group(1).strip()
                wa_clause = m_lead_t.group(2).strip()
            else:
                # 2) Time right after whatsapp/wa: "send whatsapp in 10m to Alex: hi" or "send whatsapp at 5pm Alex: hi"
                m_mid_t = re.match(
                    rf"^((?:(?:send|shoot|drop|schedule)\s+(?:a\s+)?)?(?:whatsapp|wa)(?:\s+(?:web|app|desktop))?(?:\s+(?:message|text|dm))?)\s+({_time_pat})\s+(.+)$",
                    wa_clause,
                    re.IGNORECASE,
                )
                if m_mid_t:
                    wa_when = m_mid_t.group(2).strip()
                    wa_clause = f"{m_mid_t.group(1)} {m_mid_t.group(3)}".strip()
                else:
                    # 3) Time right before colon/saying: "send whatsapp to Alex in 10m: hi"
                    m_pre_t = re.search(rf"\s+({_time_pat})\s*(?=:|\bsaying\b|\bwith\s+message\b|\bthat\b)", wa_clause, re.IGNORECASE)
                    if m_pre_t:
                        wa_when = m_pre_t.group(1).strip()
                        wa_clause = (wa_clause[: m_pre_t.start()] + wa_clause[m_pre_t.end() :]).strip()
                    else:
                        # 4) Trailing time: "send whatsapp to Alex: hi in 10m" or "tell Alex on whatsapp hi at 5pm"
                        m_end_t = re.search(rf"\s+({_time_pat})$", wa_clause, re.IGNORECASE)
                        if m_end_t:
                            wa_when = m_end_t.group(1).strip()
                            wa_clause = wa_clause[: m_end_t.start()].strip()

            # Normalize "after 10m" -> "in 10m" for parse_due_time
            if wa_when.lower().startswith("after "):
                wa_when = "in " + wa_when[6:].strip()

        raw_wa_mode = "web"
        if re.search(r"\bwhatsapp\s+(?:app|desktop)\b", wa_clause, re.IGNORECASE):
            raw_wa_mode = "app"

        # Pattern 1: Explicit colon, quote, saying, with message, or that
        m_wa = re.match(
            r"^(?:(?:send|shoot|drop|schedule)\s+(?:a\s+)?)?(?:whatsapp|wa)(?:\s+(?:web|app|desktop))?(?:\s+(?:message|text|dm))?\s+(?:to\s+)?(?:the\s+)?(?:group\s+|chat\s+)?([^:\s]+(?:\s+[^:\s]+){0,4}?)\s*(?::\s*|(?:\s+|^)saying\s+|(?:\s+|^)with\s+message\s+|(?:\s+|^)that\s+)(.+)$",
            wa_clause,
            re.IGNORECASE,
        )
        if not m_wa:
            # Pattern 2: "message/tell/text <person> on whatsapp saying/that/: <msg>"
            m_wa = re.match(
                r"^(?:(?:send\s+(?:a\s+)?(?:message|text|dm)\s+to|schedule\s+(?:a\s+)?(?:message|text)\s+to|message|text|tell)\s+)(?:the\s+)?(?:group\s+|chat\s+)?(.+?)\s+(?:on|via|through)\s+(?:whatsapp|wa)(?:\s+(?:web|app|desktop))?\s*(?::\s*|(?:\s+|^)saying\s+|(?:\s+|^)that\s+|(?:\s+|^)with\s+message\s+|\s+)(.+)$",
                wa_clause,
                re.IGNORECASE,
            )
        if not m_wa:
            # Pattern 3: Quoted message e.g. send whatsapp to Alex "hello how are you"
            m_wa = re.match(
                r"^(?:(?:send|shoot|schedule)\s+(?:a\s+)?)?(?:whatsapp|wa)(?:\s+(?:web|app|desktop))?\s+(?:to\s+)?(?:the\s+)?(?:group\s+|chat\s+)?(.+?)\s+[\"'](.+?)[\"']$",
                wa_clause,
                re.IGNORECASE,
            )
        if not m_wa:
            # Pattern 4: Pure natural space separator e.g. "send whatsapp to Alex dinner is ready" or "whatsapp Alex I'm on my way"
            m_wa = re.match(
                r"^(?:(?:send|shoot|drop|schedule)\s+(?:a\s+)?)?(?:whatsapp|wa)(?:\s+(?:web|app|desktop))?(?:\s+(?:message|text))?\s+(?:to\s+)?(?:the\s+)?(?:group\s+|chat\s+)?([a-zA-Z0-9_+ -]{1,28}?)\s+([a-zA-Z0-9].+)$",
                wa_clause,
                re.IGNORECASE,
            )

        if m_wa:
            recipient = m_wa.group(1).strip().strip('"').strip("'")
            msg_body = m_wa.group(2).strip().strip('"').strip("'")
            recipient = re.sub(r"^(?:to\s+)?(?:the\s+)?(?:group\s+|chat\s+)?", "", recipient, flags=re.IGNORECASE).strip()
            if recipient and msg_body:
                mode = "app" if raw_wa_mode == "app" else "web"
                wa_params: Dict[str, Any] = {"recipient": recipient, "message": msg_body, "mode": mode}
                if wa_when:
                    wa_params["when"] = wa_when
                    desc = f"Scheduling WhatsApp ({mode}) to {recipient} ({wa_when})"
                else:
                    desc = f"Sending WhatsApp ({mode}) to {recipient}"
                return [ActionStep("send_whatsapp", wa_params, desc)]

        # Send Discord message (supports DMs, groups & #channels, optional delay/clock-time scheduling, App default or Web)
        # Examples:
        # - "send discord to Alex hop on"
        # - "discord #general: meeting in 5"
        # - "dm Alex on discord in 10m: ready now"
        # - "at 8pm send discord to Gaming Squad: let's play"
        dc_clause = clause
        dc_when = ""
        if re.search(r"\b(?:discord|dc)\b", dc_clause, re.IGNORECASE):
            _dc_time_pat = (
                r"(?:(?:in|after)\s+\d+(?:\.\d+)?\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)"
                r"(?:\s+\d+(?:\.\d+)?\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes))?"
                r"|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)"
            )
            m_lead_t = re.match(rf"^({_dc_time_pat})[,\s]+(.+)$", dc_clause, re.IGNORECASE)
            if m_lead_t:
                dc_when = m_lead_t.group(1).strip()
                dc_clause = m_lead_t.group(2).strip()
            else:
                m_mid_t = re.match(
                    rf"^((?:(?:send|shoot|drop|schedule)\s+(?:a\s+)?)?(?:discord|dc)(?:\s+(?:web|app|desktop))?(?:\s+(?:message|text|dm))?)\s+({_dc_time_pat})\s+(.+)$",
                    dc_clause,
                    re.IGNORECASE,
                )
                if m_mid_t:
                    dc_when = m_mid_t.group(2).strip()
                    dc_clause = f"{m_mid_t.group(1)} {m_mid_t.group(3)}".strip()
                else:
                    m_pre_t = re.search(rf"\s+({_dc_time_pat})\s*(?=:|\bsaying\b|\bwith\s+message\b|\bthat\b)", dc_clause, re.IGNORECASE)
                    if m_pre_t:
                        dc_when = m_pre_t.group(1).strip()
                        dc_clause = (dc_clause[: m_pre_t.start()] + dc_clause[m_pre_t.end() :]).strip()
                    else:
                        m_end_t = re.search(rf"\s+({_dc_time_pat})$", dc_clause, re.IGNORECASE)
                        if m_end_t:
                            dc_when = m_end_t.group(1).strip()
                            dc_clause = dc_clause[: m_end_t.start()].strip()
            if dc_when.lower().startswith("after "):
                dc_when = "in " + dc_when[6:].strip()

        raw_dc_mode = "app"
        if re.search(r"\b(?:discord|dc)\s+web\b", dc_clause, re.IGNORECASE):
            raw_dc_mode = "web"

        m_dc = re.match(
            r"^(?:(?:send|shoot|drop|schedule)\s+(?:a\s+)?)?(?:discord|dc)(?:\s+(?:web|app|desktop))?(?:\s+(?:message|text|dm))?\s+(?:to\s+)?(?:the\s+)?(?:channel\s+|group\s+|chat\s+|server\s+)?([^:\s]+(?:\s+[^:\s]+){0,4}?)\s*(?::\s*|(?:\s+|^)saying\s+|(?:\s+|^)with\s+message\s+|(?:\s+|^)that\s+)(.+)$",
            dc_clause,
            re.IGNORECASE,
        )
        if not m_dc:
            m_dc = re.match(
                r"^(?:(?:send\s+(?:a\s+)?(?:message|text|dm)\s+to|schedule\s+(?:a\s+)?(?:message|text|dm)\s+to|message|text|tell|dm)\s+)(?:the\s+)?(?:channel\s+|group\s+|chat\s+)?(.+?)\s+(?:on|via|through|in)\s+(?:discord|dc)(?:\s+(?:web|app|desktop))?\s*(?::\s*|(?:\s+|^)saying\s+|(?:\s+|^)that\s+|(?:\s+|^)with\s+message\s+|\s+)(.+)$",
                dc_clause,
                re.IGNORECASE,
            )
        if not m_dc:
            m_dc = re.match(
                r"^(?:(?:send|shoot|schedule)\s+(?:a\s+)?)?(?:discord|dc)(?:\s+(?:web|app|desktop))?\s+(?:to\s+)?(?:the\s+)?(?:channel\s+|group\s+|chat\s+)?(.+?)\s+[\"'](.+?)[\"']$",
                dc_clause,
                re.IGNORECASE,
            )
        if not m_dc:
            m_dc = re.match(
                r"^(?:(?:send|shoot|drop|schedule)\s+(?:a\s+)?)?(?:discord|dc)(?:\s+(?:web|app|desktop))?(?:\s+(?:message|text|dm))?\s+(?:to\s+)?(?:the\s+)?(?:channel\s+|group\s+|chat\s+)?([@#a-zA-Z0-9_.-]{1,28})\s+([a-zA-Z0-9].+)$",
                dc_clause,
                re.IGNORECASE,
            )

        if m_dc:
            dc_recipient = m_dc.group(1).strip().strip('"').strip("'")
            dc_msg = m_dc.group(2).strip().strip('"').strip("'")
            dc_recipient = re.sub(r"^(?:to\s+)?(?:the\s+)?(?:channel\s+|group\s+|chat\s+)?", "", dc_recipient, flags=re.IGNORECASE).strip()
            if dc_recipient and dc_msg:
                dc_params: Dict[str, Any] = {"recipient": dc_recipient, "message": dc_msg, "mode": raw_dc_mode}
                if dc_when:
                    dc_params["when"] = dc_when
                    desc = f"Scheduling Discord ({raw_dc_mode}) to {dc_recipient} ({dc_when})"
                else:
                    desc = f"Sending Discord ({raw_dc_mode}) to {dc_recipient}"
                return [ActionStep("send_discord", dc_params, desc)]

        # Clipboard history: "what's my recent copies", "recent copies", "clipboard history"
        if re.search(r"\b(recent\s+cop(?:y|ies)|clipboard\s+history|show\s+clipboard|what(?:'s|s|\s+is|\s+are)\s+(?:my\s+)?(?:recent\s+)?cop(?:y|ies)|what\s+did\s+i\s+copy)\b", low):
            return [ActionStep("list_clips", {}, "Checking clipboard history")]
        m = re.match(r"^(?:copy|paste|restore)\s+(?:clip|item|copy)\s+#?(\d+)$", low)
        if m:
            return [ActionStep("copy_clip", {"index": int(m.group(1))}, "Restoring clipboard item")]

        # File organizer: "preview organize downloads" / "organize downloads" / "sort desktop"
        m = re.match(
            r"^(preview\s+)?(?:organize|organise|sort|clean\s+up|tidy)\s+(?:my\s+)?(.+?)(?:\s+(preview|dry\s*run))?$",
            clause,
            re.IGNORECASE,
        )
        if m:
            dry = bool(m.group(1) or m.group(3))
            folder = m.group(2).strip().strip('"').strip("'")
            return [
                ActionStep(
                    "organize_folder",
                    {"folder": folder, "dry_run": dry},
                    f"{'Previewing' if dry else 'Organizing'} {folder}",
                )
            ]

        # Local Document Q&A inline: "summarize <path>" or "ask <path>: <question>"
        m = re.match(r"^summarize\s+(.+)$", clause, re.IGNORECASE)
        if m:
            return [
                ActionStep(
                    "doc_qa",
                    {"path": m.group(1).strip().strip('"'), "question": "summarize"},
                    "Summarizing document",
                )
            ]
        m = re.match(r"^(?:ask|read|qa)\s+([^:]+):\s*(.+)$", clause, re.IGNORECASE)
        if m:
            return [
                ActionStep(
                    "doc_qa",
                    {"path": m.group(1).strip().strip('"'), "question": m.group(2).strip()},
                    "Reading document",
                )
            ]

        # Notes: list / delete / add
        if re.fullmatch(r"(?:show|list|view|my)\s+notes?", low):
            return [ActionStep("list_notes", {}, "Listing notes")]
        m = re.match(r"^(?:delete|remove)\s+note\s+#?(\d+)$", low)
        if m:
            return [ActionStep("delete_note", {"index": int(m.group(1))}, "Deleting note")]
        m = re.match(
            r"^(?:make\s+a\s+note|take\s+a\s+note|add\s+(?:a\s+)?note|save\s+(?:a\s+)?note|note)(?:\s+to\s+self)?(?:\s*[:\-]\s*|\s+(?:that|to|about)\s+|\s+)(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m:
            return [ActionStep("add_note", {"content": m.group(1).strip()}, "Saving note")]

        # Reminders: list / add
        if re.fullmatch(r"(?:show|list|view|my)\s+reminders?", low):
            return [ActionStep("list_reminders", {}, "Listing reminders")]

        # "remind me in 10m to stretch" / "remind me at 3:30pm to join call"
        m = re.match(
            r"^(?:remind\s+me|set\s+(?:a\s+)?reminder|add\s+(?:a\s+)?reminder|reminder)\s+(?:(in\s+\d+(?:\.\d+)?\s*(?:s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?))\s+(?:to\s+|for\s+|about\s+)?(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m:
            return [
                ActionStep(
                    "add_reminder",
                    {"when": m.group(1).strip(), "message": m.group(2).strip()},
                    "Setting reminder",
                )
            ]

        # "remind me to stretch in 10m" / "remind me call Alex at 3:30 pm"
        m = re.match(
            r"^(?:remind\s+me|set\s+(?:a\s+)?reminder|add\s+(?:a\s+)?reminder|reminder)\s+(?:to\s+|for\s+|about\s+)?(.+?)\s+(in\s+\d+(?:\.\d+)?\s*(?:s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)$",
            clause,
            re.IGNORECASE,
        )
        if m:
            return [
                ActionStep(
                    "add_reminder",
                    {"when": m.group(2).strip(), "message": m.group(1).strip()},
                    "Setting reminder",
                )
            ]

        # Notifications: "notify me ...", "send notification ...", "notification: ..."
        m = re.match(
            r"^(?:send\s+(?:a\s+)?notification|notify(?:\s+me)?|notification|alert(?:\s+me)?)(?:\s*[:\-]\s*|\s+)(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m:
            return [
                ActionStep(
                    "notify",
                    {"title": "Local Agent", "message": m.group(1).strip()},
                    "Sending notification",
                )
            ]

        # Demo cursor patrol
        if low in ("demo", "demo cursor", "patrol", "test cursor", "move around"):
            return [ActionStep("demo_patrol", {}, "Patrolling screen")]

        # Time / Date
        if re.search(r"\b(what time|current time|date|today)\b", low):
            return [ActionStep("time_now", {}, "Checking local time")]

        # Show desktop / minimize all
        if re.search(r"\b(show desktop|minimize all|hide all windows)\b", low):
            return [ActionStep("show_desktop", {}, "Showing desktop")]

        # Screenshot
        if re.search(r"\b(screenshot|screen shot|capture screen|snap screen)\b", low):
            return [ActionStep("screenshot", {}, "Taking screenshot")]

        # Volume controls
        if re.search(r"\b(mute|unmute)\b", low) and "volume" in low or low in ("mute", "unmute"):
            return [ActionStep("volume", {"action": "mute"}, "Toggling mute")]
        if re.search(r"\b(volume up|louder|turn up volume|increase volume)\b", low):
            return [ActionStep("volume", {"action": "up"}, "Volume up")]
        if re.search(r"\b(volume down|quieter|turn down volume|decrease volume|lower volume)\b", low):
            return [ActionStep("volume", {"action": "down"}, "Volume down")]

        # Wait / sleep
        m = re.match(r"^(?:wait|sleep|pause)\s+(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds)?$", low)
        if m:
            secs = float(m.group(1))
            return [ActionStep("wait", {"seconds": min(secs, 30.0)}, f"Waiting {secs:g}s")]

        # Timer
        m = re.match(
            r"^(?:set\s+(?:a\s+)?)?timer\s+(?:for\s+)?(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds|m|min|mins|minutes)?(?:\s+(?:for|named|label)?\s*(.+))?$",
            low,
        )
        if m:
            val = float(m.group(1))
            unit = (m.group(2) or "s").lower()
            secs = val * 60.0 if unit.startswith("m") else val
            label = (m.group(3) or "Timer").strip()
            return [ActionStep("timer", {"seconds": secs, "label": label}, f"Starting timer ({label})")]

        # Calculate / math
        m = re.match(r"^(?:calc|calculate|compute|math|eval|=)\s+(.+)$", clause, re.IGNORECASE)
        if m:
            return [ActionStep("calculate", {"expression": m.group(1).strip()}, "Calculating")]
        if re.fullmatch(r"[\d\s\+\-\*\/\(\)\.%]+", clause) and any(op in clause for op in "+-*/"):
            # Do not treat ISO dates like '2026-12-07' or phone numbers '555-0199' as subtraction math
            if not re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", clause.strip()):
                return [ActionStep("calculate", {"expression": clause}, "Calculating")]

        # Copy to clipboard
        m = re.match(r"^copy\s+(.+?)(?:\s+to\s+clipboard)?$", clause, re.IGNORECASE)
        if m:
            return [ActionStep("copy_text", {"text": m.group(1).strip()}, "Copying to clipboard")]

        # Create file
        m = re.match(
            r"^(?:create|make|write)\s+(?:a\s+)?file\s+([^\s:]+)(?:\s*(?:with|:)\s*(.+))?$",
            clause,
            re.IGNORECASE,
        )
        if m:
            return [
                ActionStep(
                    "create_file",
                    {"path": m.group(1).strip(), "content": (m.group(2) or "").strip()},
                    f"Creating {m.group(1).strip()}",
                )
            ]

        # List files
        m = re.match(r"^(?:list|show)\s+(?:files\s+(?:in|on)\s+)?(desktop|downloads|documents)$", low)
        if m:
            folder = m.group(1).capitalize()
            return [ActionStep("list_files", {"folder": folder}, f"Listing {folder}")]

        # Editor selection & formatting commands (Google Docs, Word, Notepad, etc.)
        if re.fullmatch(r"select\s+all(?:\s+text)?", low):
            return [ActionStep("edit_action", {"command": "select_all"}, "Selecting all text")]
        if re.fullmatch(r"select\s+(?:the\s+)?(?:last\s+)?word", low):
            return [ActionStep("edit_action", {"command": "select_word"}, "Selecting word")]
        if re.fullmatch(r"select\s+(?:the\s+|this\s+)?line", low):
            return [ActionStep("edit_action", {"command": "select_line"}, "Selecting line")]
        if re.fullmatch(r"bold(?:\s+(?:that|it|text|selection))?", low):
            return [ActionStep("edit_action", {"command": "bold"}, "Bolding selection")]
        if re.fullmatch(r"italic(?:ize)?(?:\s+(?:that|it|text|selection))?", low):
            return [ActionStep("edit_action", {"command": "italic"}, "Italicizing selection")]
        if re.fullmatch(r"underline(?:\s+(?:that|it|text|selection))?", low):
            return [ActionStep("edit_action", {"command": "underline"}, "Underlining selection")]
        if re.fullmatch(r"undo(?:\s+that)?", low):
            return [ActionStep("edit_action", {"command": "undo"}, "Undoing")]
        if re.fullmatch(r"redo(?:\s+that)?", low):
            return [ActionStep("edit_action", {"command": "redo"}, "Redoing")]
        if re.fullmatch(r"paste(?:\s+(?:that|it|here))?", low):
            return [ActionStep("edit_action", {"command": "paste"}, "Pasting")]
        if re.fullmatch(r"delete\s+(?:that|selection|last\s+word)", low):
            return [ActionStep("edit_action", {"command": "delete"}, "Deleting selection")]

        # Live website scraping for real-time data:
        # 1) Explicit URL/domain OR known bare site name: "scrape tokopedia for cheap monitors", "scrape chess.com for highest elo"
        m_scrape_url = re.match(
            r"^(?:scrape|fetch|read|check|get\s+data\s+from)\s+(?:website\s+|site\s+|page\s+)?(https?://[^\s]+|[a-z0-9.-]+\.[a-z]{2,12}(?:/[^\s]*)?)(?:\s+(?:for|about|to\s+find|to\s+get)\s+(.+))?$",
            clause,
            re.IGNORECASE,
        )
        if m_scrape_url:
            target_url = m_scrape_url.group(1).strip()
            q = (m_scrape_url.group(2) or f"summarize key data from {target_url}").strip()
            return [ActionStep("research_topic", {"query": q, "url": target_url}, f"Scraping {target_url}")]

        m_scrape_site = re.match(
            r"^(?:scrape|check)\s+(?:me\s+)?(?:on\s+|from\s+)?(tokopedia|shopee|lazada|blibli|amazon|ebay|reddit|youtube|wikipedia|yahoo|imdb|chess|bloomberg|coinmarketcap|coingecko)\s+(?:for|about|to\s+find|to\s+get)\s+(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_scrape_site:
            site_name = m_scrape_site.group(1).strip().lower()
            target_url = f"{site_name}.org" if site_name == "wikipedia" else f"{site_name}.com"
            q = m_scrape_site.group(2).strip()
            return [ActionStep("research_topic", {"query": q, "url": target_url}, f"Scraping {target_url}")]

        # 2) Any explicit scrape request without URL: "scrape me nvidia stock", "scrape bitcoin price"
        m_scrape_any = re.match(
            r"^(?:scrape|fetch\s+live|get\s+live\s+(?:data|info)(?:\s+(?:on|for|about))?)\s+(?:me\s+)?(?:data\s+(?:on|for|about)\s+)?(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_scrape_any:
            q = m_scrape_any.group(1).strip()
            return [ActionStep("research_topic", {"query": q}, f"Scraping live data: {q[:30]}")]

        # 3) Live stocks, crypto, prices, weather, leaderboards, deals
        if re.search(
            r"\b(?:stocks?|share\s+price|stock\s+quote|ticker|crypto(?:\s+price)?|bitcoin|btc|eth|ethereum|current\s+price|live\s+price|price\s+of|how\s+much\s+(?:is|does)|cheapest|exchange\s+rate|weather\s+in|leaderboard|highest\s+elo|latest\s+news\s+(?:on|about))\b",
            low,
        ):
            clean_q = re.sub(
                r"^(?:what(?:'s|\s+is|\s+are)|check|find|get|look\s+up|search(?:\s+for)?)\s+(?:me\s+)?(?:the\s+)?",
                "",
                clause.strip(),
                flags=re.IGNORECASE,
            ).strip()
            return [ActionStep("research_topic", {"query": clean_q}, f"Scraping live data: {clean_q[:30]}")]

        # Supervised Web Research / Informational Queries:
        # e.g., "research cars for me", "research quantum computing", "look into how black holes work",
        # "find information regarding renewable energy", "tell me about quantum computing", "give me some information about renewable energy"
        m_research = re.match(
            r"^(?:(?:do\s+some\s+|conduct\s+)?research(?:\s+and\s+write(?:\s+down)?(?:\s+about)?)?|search\s+and\s+write(?:\s+down)?(?:\s+about)?|look\s+into|find(?:\s+out)?(?:\s+me)?\s+(?:facts?|info|information|details?|material|background)\s+(?:about|on|regarding|into)|tell\s+me(?:\s+all)?\s+about|give\s+me\s+(?:some\s+|more\s+|all\s+|any\s+)?(?:facts?|info|information|details?)\s+(?:about|on|regarding))\s+(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_research:
            topic_raw = m_research.group(1).strip()
            clean_q = (
                self.extract_topic_with_llm_fallback(clause)
                if (allow_llm and self.config.use_local_llm)
                else self.extract_clean_topic(clause)
            )
            if "write" in low:
                open_target = "docs" if re.search(r"\b(?:in|on|to)\s+(?:google\s+)?docs\b", low) else ""
                return [
                    ActionStep(
                        "write_with_me",
                        {"topic": clean_q, "open_target": open_target, "use_web": True},
                        f"Researching & writing: {clean_q}",
                    )
                ]
            return [ActionStep("research_topic", {"query": clean_q}, f"Researching: {clean_q}")]

        # Collaborative writing ONLY when explicitly targeting an editor (Google Docs / docs.<name> / Notepad / Word)
        # or explicitly saying "write with me" / "co-write". Plain "write me an introduction" goes to Ollama chat!
        has_editor_target = bool(
            re.search(r"\b(?:in|on|to)\s+(?:google\s+)?docs(?:\.[a-zA-Z0-9 _-]+)?\b", clause, re.IGNORECASE)
            or re.search(r"\b(?:in|on|to)\s+(?:notepad|word|editor)\b", clause, re.IGNORECASE)
            or re.search(r"\b(?:write\s+with\s+me|co-?write)\b", low)
        )
        m = re.match(
            r"^(?:help\s+me\s+write(?:\s+down)?|write\s+with\s+me|co-?write|draft|compose|write(?:\s+down)?\s+(?:a|an)\s+(?:short\s+|detailed\s+|brief\s+|quick\s+)?(?:paragraph|essay|intro|introduction|report|article|email|letter|outline|list|poem|story|summary|notes?)|write(?:\s+down)?\s+(?:about|on|regarding)\s+.+)\s*(.*)$",
            clause,
            re.IGNORECASE,
        )
        if m and has_editor_target:
            full_topic = clause
            open_target = ""
            # Automatically research real facts online for informational topics (unless email/letter/poem)
            is_personal = bool(re.search(r"\b(?:email|letter|poem)\b", low))
            use_web = (not is_personal) or bool(re.search(r"\b(?:web|internet|online|sources|facts|research)\b", low))
            m_doc_named = re.search(r"\b(?:in|on|to)\s+docs\.([a-zA-Z0-9 _-]+)", clause, re.IGNORECASE)
            doc_name = m_doc_named.group(1).strip() if m_doc_named else ""
            if doc_name:
                open_target = "docs"
                full_topic = re.sub(r"\s+(?:in|on|to)\s+docs\.[a-zA-Z0-9 _-]+", "", full_topic, flags=re.IGNORECASE).strip()
            elif re.search(r"\b(?:in|on|to)\s+(?:google\s+)?docs\b", low):
                open_target = "docs"
                full_topic = re.sub(r"\s+(?:in|on|to)\s+(?:google\s+)?docs\b", "", full_topic, flags=re.IGNORECASE).strip()
            params = {"topic": full_topic, "open_target": open_target, "use_web": use_web}
            if doc_name:
                params["doc_name"] = doc_name
            return [
                ActionStep(
                    "write_with_me",
                    params,
                    "Co-writing",
                )
            ]

        # Literal typing ONLY when user explicitly says "type <text>" (never hijacks "write ...")
        m = re.match(r"^type\s+(.+)$", clause, re.IGNORECASE)
        if m:
            raw_body = m.group(1).strip().strip('"')
            if re.search(r"\b(?:in|on)\s+google\s+docs\b", raw_body, re.IGNORECASE):
                cleaned = re.sub(r"\s+(?:in|on)\s+google\s+docs\b", "", raw_body, flags=re.IGNORECASE).strip()
                return [
                    ActionStep("open_url", {"url": "https://docs.google.com/document/create"}, "Opening Google Docs"),
                    ActionStep("wait", {"seconds": 3.2}, "Waiting for Google Docs"),
                    ActionStep("type_text", {"text": cleaned}, "Typing text"),
                ]
            return [ActionStep("type_text", {"text": raw_body}, "Typing text")]

        # Hotkey
        m = re.match(r"^(?:hotkey|shortcut|press)\s+([a-z0-9_]+\+[a-z0-9_+]+)$", low)
        if m:
            keys = [k.strip() for k in m.group(1).split("+") if k.strip()]
            return [ActionStep("hotkey", {"keys": keys}, f"Pressing {'+'.join(keys)}")]

        # Press single key
        m = re.match(r"^press\s+([a-z0-9_]+)$", low)
        if m:
            key = m.group(1).strip()
            return [ActionStep("press_key", {"key": key}, f"Pressing {key}")]

        # Click / double click / right click
        m = re.match(
            r"^(double\s*click|right\s*click|click)(?:\s+(?:at\s+)?(\d+)\s*[, ]\s*(\d+))?$",
            low,
        )
        if m:
            kind = m.group(1).replace(" ", "")
            button = "right" if "right" in kind else "left"
            clicks = 2 if "double" in kind else 1
            params: Dict[str, Any] = {"button": button, "clicks": clicks}
            if m.group(2) and m.group(3):
                params["x"] = int(m.group(2))
                params["y"] = int(m.group(3))
            desc = f"{m.group(1).title()}" + (f" ({params['x']}, {params['y']})" if "x" in params else "")
            return [ActionStep("click", params, desc)]

        # Move cursor
        m = re.match(r"^move(?:\s+cursor)?(?:\s+to)?\s+(\d+)\s*[, ]\s*(\d+)$", low)
        if m:
            x, y = int(m.group(1)), int(m.group(2))
            return [ActionStep("move_cursor", {"x": x, "y": y}, f"Moving to ({x}, {y})")]

        # Scroll
        m = re.match(r"^scroll\s+(up|down)(?:\s+(\d+))?$", low)
        if m:
            direction = m.group(1)
            amt = int(m.group(2) or 3)
            return [ActionStep("scroll", {"direction": direction, "amount": amt}, f"Scrolling {direction}")]

        # Site-specific web search:
        # "search youtube for lo-fi beats", "search lo-fi beats on youtube"
        m = re.match(
            r"^(?:search|look\s+up)\s+([a-z0-9 ]+?)\s+(?:for|about)\s+(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m and m.group(1).strip().lower() in SITE_SEARCH_URLS:
            site = m.group(1).strip().lower()
            q = self.extract_clean_topic(m.group(2).strip())
            return [ActionStep("web_search", {"query": q, "site": site}, f"Searching {site.title()}: {q}")]

        m = re.match(
            r"^(?:search|google|look\s+up)\s+(?:for\s+)?(.+?)\s+(?:on|in)\s+([a-z0-9 ]+)$",
            clause,
            re.IGNORECASE,
        )
        if m and m.group(2).strip().lower() in SITE_SEARCH_URLS:
            q = self.extract_clean_topic(m.group(1).strip())
            site = m.group(2).strip().lower()
            return [ActionStep("web_search", {"query": q, "site": site}, f"Searching {site.title()}: {q}")]

        # General Web search ("search the web for electric cars right now", "google quantum computing")
        m = re.match(r"^(?:search|google|look\s+up|find(?:\s+out)?(?:\s+me)?)\s+(?:(?:on|using)?\s*(?:the\s+)?(?:web|internet|google)\s+(?:for\s+)?|for\s+)?(.+)$", clause, re.IGNORECASE)
        if m:
            clean_q = self.extract_clean_topic(clause)
            return [ActionStep("web_search", {"query": clean_q}, f"Searching: {clean_q}")]

        # Close App
        m = re.match(
            r"^(?:close|quit|exit|kill|terminate|shut\s+down|end)\s+(?:my\s+|the\s+)?(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m:
            target = m.group(1).strip().strip('"').strip("'")
            target = re.sub(r"\s+(?:app|application|program|window)$", "", target, flags=re.IGNORECASE).strip()
            if target and target.lower() not in ("chat", "menu", "window", "this"):
                return [ActionStep("close_app", {"app": target.lower()}, f"Closing {target}")]

        # Open Website, URL, or App (with browser phrase support)
        m = re.match(r"^(?:open|launch|start|run|go\s+to|visit)\s+(?:up\s+)?(?:my\s+|the\s+)?(.+)$", clause, re.IGNORECASE)
        if m:
            raw_target = m.group(1).strip().strip('"').strip("'")
            explicit_web = bool(
                re.search(r"\b(?:on\s+(?:the\s+)?browser|in\s+(?:the\s+)?browser|website|webpage|web\s*site)\b", raw_target, re.IGNORECASE)
            )
            target = re.sub(
                r"\s+(?:on\s+(?:the\s+)?browser|in\s+(?:the\s+)?browser|on\s+the\s+web|website|webpage|web\s*site|app|application|program)$",
                "",
                raw_target,
                flags=re.IGNORECASE,
            ).strip()
            target = re.sub(r"^(?:website|site)\s+", "", target, flags=re.IGNORECASE).strip()
            target_low = target.lower()

            # 1. Known safe & legit website alias (e.g. "open youtube on the browser")
            if target_low in TRUSTED_WEBSITES:
                return [ActionStep("open_url", {"url": TRUSTED_WEBSITES[target_low]}, f"Opening {target.title()}")]

            # 2. Explicit domain or URL
            if target_low.startswith(("http://", "https://")) or (
                "." in target_low and " " not in target_low and not target_low.endswith(".exe")
            ):
                url = target if target_low.startswith(("http://", "https://")) else f"https://{target}"
                if is_safe_http_url(url):
                    return [ActionStep("open_url", {"url": url}, f"Opening {target}")]
                # Unsafe or invalid URL -> search safely instead
                return [ActionStep("web_search", {"query": target}, f"Searching: {target}")]

            # 3. Explicitly asked for a website/browser but not in known list -> search for it
            if explicit_web:
                return [ActionStep("web_search", {"query": target}, f"Searching: {target}")]

            # 4. Otherwise try as an installed app (and task_runner will fall back to web search if not found)
            return [ActionStep("open_app", {"app": target_low, "fallback_search": True}, f"Opening {target}")]

        # Conversational intelligence (100% local, zero cloud)
        return [ActionStep("reply", {"message": self._conversational_reply(clause)}, "Replying")]

    def _conversational_reply(self, text: str) -> str:
        low = text.lower().strip().rstrip("!?.")
        name_suffix = f", {self._user_name}" if self._user_name else ""

        # Learn user's name
        m = re.match(r"^(?:my name is|i am|i'm|call me)\s+([a-zA-Z][a-zA-Z0-9 _-]{0,24})$", text.strip(), re.IGNORECASE)
        if m:
            self._user_name = m.group(1).strip().title()
            return f"Nice to meet you, {self._user_name}! How can I help you today?"

        # Greetings (including casual slang)
        if re.fullmatch(r"(?:hi|hello|hey|yo|sup|wsg|wassup|what'?s\s+good|hiya|howdy|ayy+|bruh|bro|good\s+(?:morning|afternoon|evening))", low):
            hour = datetime.datetime.now().hour
            tod = "morning" if hour < 12 else ("afternoon" if hour < 18 else "evening")
            return random.choice([
                f"Hey{name_suffix}! Good {tod} — what can I help you with?",
                f"Hey{name_suffix}! Ready whenever you are.",
                f"Hi{name_suffix}! Need me to open an app, record your screen, or look something up?",
            ])

        # How are you / status (including slang)
        if re.search(r"\b(how are you|how's it going|hows it going|how are things|whats up|what's up|wsg|wyd|what u doing|what you doing)\b", low):
            return random.choice([
                f"Running light and local{name_suffix}! What are we working on?",
                "Doing well and ready to help. What do you need?",
                "All good over here. What can I help you with?",
            ])

        # Casual slang acknowledgments & venting / profanity (never scold or lecture)
        if re.fullmatch(r"(?:bet|aight|alright|word|valid|fire|sick|dope|lit|sheesh|no\s+cap|fr|facts|ggs?)", low):
            return random.choice([
                f"Got it{name_suffix} — let me know whenever you need something else.",
                "Sounds good — I'm right here if you need me.",
            ])
        if re.fullmatch(r"(?:fuck|shit|damn|dammit|bruh+|wtf|smh|ffs|goddamn|crap|hell)", low):
            return random.choice([
                "Rough moment? Tell me what you need and I'll handle it.",
                "Got it — need me to open something, look something up, or help fix it?",
            ])

        # Called by name directly: "vector", "hey vector", "hi vector"
        if re.fullmatch(r"(?:(?:hey|hi|hello|yo)\s+)?vector", low):
            return random.choice([
                f"I'm here{name_suffix}! What can I do for you?",
                f"Vector online and ready{name_suffix}. What's the plan?",
                f"Yes{name_suffix}? Just tell me what you need.",
            ])

        # Identity / local privacy
        if re.search(r"\b(who are you|what are you|your name|what is your name|whats your name|are you local|are you offline|are you vector)\b", low):
            return (
                "I'm Vector, your lightweight local desktop agent. Everything runs right on your PC — "
                "I can launch apps, search the web, take notes, manage reminders, track clipboard history, "
                "organize folders, answer questions on local files, or just chat."
            )

        # Gratitude / praise
        if re.search(r"\b(thanks|thank you|thx|ty|appreciate it|good job|nice work|awesome|cool)\b", low):
            return random.choice([
                f"Anytime{name_suffix}!",
                "Happy to help — just call me with Ctrl+Shift+A whenever you need anything.",
                "You got it! Let me know what's next.",
            ])

        # Goodbye
        if re.search(r"\b(bye|goodbye|see ya|see you|goodnight|good night|later)\b", low):
            return random.choice([
                f"Catch you later{name_suffix}! I'll stay tucked away in the corner.",
                "See you soon! Press Esc anytime to close the chat.",
            ])

        # Jokes / tips / fun quick helpers
        if "joke" in low:
            return random.choice(self.JOKES)
        if "tip" in low:
            return random.choice(self.TIPS)
        if re.search(r"\b(flip a coin|coin flip|heads or tails)\b", low):
            return f"Coin flip: {random.choice(['Heads', 'Tails'])}!"
        if re.search(r"\b(roll a di(?:ce|e)|roll dice)\b", low):
            return f"Rolled a {random.randint(1, 6)}!"
        if re.search(r"\b(random number|pick a number)\b", low):
            return f"How about {random.randint(1, 100)}?"

        # Honest fallback for open-ended questions in Python Only mode
        if "?" in text or low.startswith(
            ("why ", "how ", "what ", "who ", "where ", "when ", "which ", "can ", "do you ", "is ", "are ", "does ", "did ", "explain ", "define ")
        ):
            return (
                "I don't know — Python Only mode only runs local desktop commands. "
                "Switch to Hybrid mode in Settings to let Ollama answer questions and search the web."
            )

        return random.choice([
            f"Gotcha{name_suffix}! If you want me to take an action, try asking me to open an app, set a reminder, organize a folder, or type 'help'.",
            "I hear you! Let me know if you'd like me to save that as a note, set a reminder, or run a task.",
            f"Makes sense{name_suffix}. Want me to save a note for that or help with something on your PC?",
        ])
