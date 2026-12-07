"""Local JSON persistence for Notes and Reminders."""

from __future__ import annotations

import datetime
import json
import re
import threading
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional, Tuple

DATA_DIR = Path(__file__).resolve().parent
NOTES_PATH = DATA_DIR / "notes.json"
REMINDERS_PATH = DATA_DIR / "reminders.json"
CLIPBOARD_PATH = DATA_DIR / "clipboard_history.json"
CHAT_HISTORY_PATH = DATA_DIR / "chat_history.json"


@dataclass
class ClipItem:
    id: str
    text: str
    copied_at: str


@dataclass
class ChatMessage:
    tag: str
    text: str
    timestamp: str


@dataclass
class NoteItem:
    id: str
    content: str
    created_at: str


@dataclass
class ReminderItem:
    id: str
    message: str
    due_at: str  # ISO format: YYYY-MM-DD HH:MM:SS
    triggered: bool = False
    created_at: str = ""

    def due_datetime(self) -> datetime.datetime:
        return datetime.datetime.strptime(self.due_at, "%Y-%m-%d %H:%M:%S")

    def friendly_due(self) -> str:
        try:
            dt = self.due_datetime()
        except ValueError:
            return self.due_at
        now = datetime.datetime.now()
        if self.triggered:
            return f"Done • {dt.strftime('%b %d, %I:%M %p')}"
        delta = (dt - now).total_seconds()
        if delta <= 0:
            return "Due now"
        if dt.date() == now.date():
            if delta < 60:
                secs = max(1, int(round(delta)))
                return f"In {secs}s ({dt.strftime('%I:%M:%S %p')})"
            if delta < 3600:
                mins = int(delta // 60)
                secs = int(round(delta % 60))
                if secs == 60:
                    mins += 1
                    secs = 0
                if secs > 0 and mins < 10:
                    return f"In {mins}m {secs}s ({dt.strftime('%I:%M:%S %p')})"
                return f"In {mins}m ({dt.strftime('%I:%M %p')})"
            return f"Today, {dt.strftime('%I:%M %p')}"
        if dt.date() == (now + datetime.timedelta(days=1)).date():
            return f"Tomorrow, {dt.strftime('%I:%M %p')}"
        return dt.strftime("%b %d, %I:%M %p")


def parse_due_time(time_expr: str) -> Optional[datetime.datetime]:
    """Parse flexible human time expressions like 'in 10m', '30s', '3:30 pm', '14:00', or '2026-11-28 15:00'."""
    raw = time_expr.strip().lower()
    if not raw:
        return None
    now = datetime.datetime.now()

    # 1. Relative: "in 10m", "10 min", "2 hours", "30s", "1h 30m"
    rel_matches = re.findall(r"(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\b", raw)
    if rel_matches and not re.search(r"\d+:\d+", raw):
        total_secs = 0.0
        for val_s, unit in rel_matches:
            val = float(val_s)
            if unit.startswith("s"):
                total_secs += val
            elif unit.startswith("m"):
                total_secs += val * 60.0
            elif unit.startswith("h"):
                total_secs += val * 3600.0
            elif unit.startswith("d"):
                total_secs += val * 86400.0
        if total_secs > 0:
            # Clamp to 10 years to prevent datetime.timedelta OverflowError
            max_secs = 10 * 365 * 86400.0
            if total_secs > max_secs:
                return None
            try:
                return now + datetime.timedelta(seconds=total_secs)
            except OverflowError:
                return None

    # 2. Full ISO-ish date+time: "2026-11-28 15:30" or "2026-11-28 15:30:00"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.datetime.strptime(raw, fmt)
        except ValueError:
            pass

    # 3. Clock time: "3:30 pm", "3pm", "14:30", "at 9:15am"
    cleaned = re.sub(r"^(?:at|for)\s+", "", raw).strip()
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", cleaned)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        ampm = m.group(3)
        if minute > 59:
            return None
        if ampm:
            if hour < 1 or hour > 12:
                return None
            if ampm == "pm" and hour != 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
        elif hour > 23:
            return None
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += datetime.timedelta(days=1)
        return target

    return None


def _atomic_write_json(path: Path, data: object) -> None:
    """Atomically write JSON to disk via temp file + fsync + os.replace (prevents corruption on crash)."""
    import os
    import tempfile

    tmp_path: Optional[Path] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, indent=2)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}_", suffix=".tmp")
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp_path), str(path))
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _safe_load_items(path: Path, cls: type) -> list:
    """Load dataclass records per-item so one malformed entry never wipes the whole collection."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        valid_fields = set(cls.__dataclass_fields__.keys())
        items = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            try:
                items.append(cls(**{k: v for k, v in entry.items() if k in valid_fields}))
            except Exception:
                continue
        return items
    except Exception:
        return []


class LocalStore:
    """Thread-safe local JSON store for notes and reminders."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._notes: List[NoteItem] = []
        self._reminders: List[ReminderItem] = []
        self._clips: List[ClipItem] = []
        self._chat: List[ChatMessage] = []
        self._load()

    def _load(self) -> None:
        with self._lock:
            self._notes = _safe_load_items(NOTES_PATH, NoteItem)
            self._reminders = _safe_load_items(REMINDERS_PATH, ReminderItem)
            self._clips = _safe_load_items(CLIPBOARD_PATH, ClipItem)
            self._chat = _safe_load_items(CHAT_HISTORY_PATH, ChatMessage)

    def _save_clips_locked(self) -> None:
        _atomic_write_json(CLIPBOARD_PATH, [asdict(c) for c in self._clips])

    def _save_chat_locked(self) -> None:
        _atomic_write_json(CHAT_HISTORY_PATH, [asdict(m) for m in self._chat])

    def _save_notes_locked(self) -> None:
        _atomic_write_json(NOTES_PATH, [asdict(n) for n in self._notes])

    def _save_reminders_locked(self) -> None:
        _atomic_write_json(REMINDERS_PATH, [asdict(r) for r in self._reminders])

    # --- Notes ---

    def add_note(self, content: str) -> NoteItem:
        with self._lock:
            item = NoteItem(
                id=uuid.uuid4().hex[:8],
                content=content.strip(),
                created_at=datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            )
            self._notes.append(item)
            self._save_notes_locked()
            return item

    def list_notes(self) -> List[NoteItem]:
        with self._lock:
            return list(self._notes)

    def delete_note(self, index_1based: int) -> Optional[NoteItem]:
        with self._lock:
            idx = index_1based - 1
            if 0 <= idx < len(self._notes):
                removed = self._notes.pop(idx)
                self._save_notes_locked()
                return removed
            return None

    # --- Reminders ---

    def add_reminder(self, message: str, due_dt: datetime.datetime) -> ReminderItem:
        with self._lock:
            item = ReminderItem(
                id=uuid.uuid4().hex[:8],
                message=message.strip(),
                due_at=due_dt.strftime("%Y-%m-%d %H:%M:%S"),
                triggered=False,
                created_at=datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            )
            self._reminders.append(item)
            self._reminders.sort(key=lambda r: (r.triggered, r.due_at))
            self._save_reminders_locked()
            return item

    def list_reminders(self) -> List[ReminderItem]:
        with self._lock:
            return sorted(self._reminders, key=lambda r: (r.triggered, r.due_at))

    def update_reminder(
        self,
        rem_id: str,
        message: Optional[str] = None,
        due_dt: Optional[datetime.datetime] = None,
    ) -> Tuple[bool, Optional[ReminderItem]]:
        with self._lock:
            for r in self._reminders:
                if r.id == rem_id:
                    if message is not None and message.strip():
                        r.message = message.strip()
                    if due_dt is not None:
                        r.due_at = due_dt.strftime("%Y-%m-%d %H:%M:%S")
                        r.triggered = due_dt <= datetime.datetime.now()
                    self._reminders.sort(key=lambda x: (x.triggered, x.due_at))
                    self._save_reminders_locked()
                    return True, r
            return False, None

    def delete_reminder(self, rem_id: str) -> bool:
        with self._lock:
            before = len(self._reminders)
            self._reminders = [r for r in self._reminders if r.id != rem_id]
            if len(self._reminders) != before:
                self._save_reminders_locked()
                return True
            return False

    def pop_due_reminders(self) -> List[ReminderItem]:
        """Mark any due, untriggered reminders as triggered and return them."""
        now = datetime.datetime.now()
        due: List[ReminderItem] = []
        with self._lock:
            changed = False
            for r in self._reminders:
                if not r.triggered:
                    try:
                        if r.due_datetime() <= now:
                            r.triggered = True
                            due.append(r)
                            changed = True
                    except ValueError:
                        continue
            if changed:
                self._save_reminders_locked()
        return due

    # --- Clipboard History ---

    def add_clip(self, text: str, max_items: int = 25) -> Optional[ClipItem]:
        cleaned = text.strip()
        if not cleaned or len(cleaned) > 8000:
            return None
        with self._lock:
            if self._clips and self._clips[0].text == cleaned:
                return None
            # Move duplicate to top instead of duplicating
            self._clips = [c for c in self._clips if c.text != cleaned]
            item = ClipItem(
                id=uuid.uuid4().hex[:8],
                text=cleaned,
                copied_at=datetime.datetime.now().strftime("%I:%M %p"),
            )
            self._clips.insert(0, item)
            self._clips = self._clips[:max_items]
            self._save_clips_locked()
            return item

    def list_clips(self) -> List[ClipItem]:
        with self._lock:
            return list(self._clips)

    def delete_clip(self, clip_id: str) -> bool:
        with self._lock:
            before = len(self._clips)
            self._clips = [c for c in self._clips if c.id != clip_id]
            if len(self._clips) != before:
                self._save_clips_locked()
                return True
            return False

    def clear_clips(self) -> None:
        with self._lock:
            self._clips.clear()
            self._save_clips_locked()

    # --- Conversation History ---

    def add_chat(self, tag: str, text: str, max_messages: int = 100) -> ChatMessage:
        with self._lock:
            msg = ChatMessage(
                tag=tag,
                text=text,
                timestamp=datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            )
            self._chat.append(msg)
            if len(self._chat) > max_messages:
                self._chat = self._chat[-max_messages:]
            self._save_chat_locked()
            return msg

    def list_chat(self) -> List[ChatMessage]:
        with self._lock:
            return list(self._chat)

    def clear_chat(self) -> None:
        with self._lock:
            self._chat.clear()
            self._save_chat_locked()
