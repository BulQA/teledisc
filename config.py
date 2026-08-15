import random
import string
import threading, time
from db import get_user_id 
from collections import defaultdict
from telebot.types import Message

class User:
    """Инкапсулирует состояние пользователя в TeleDisk"""
    def __init__(self, tg_id: int, username: str = None):
        self.tg_id = tg_id
        self.username = username
        self.db_id = get_user_id(tg_id)
        self.current_folder = None
        self.folder_message_id = None
        self.viewer = None
        self.pending_delete = None
        self.pending_media = defaultdict(dict)

    def set_folder(self, folder_id: int):
        self.current_folder = folder_id

    def update_viewer(self, data: dict):
        self.viewer = data

    def clear_viewer(self):
        self.viewer = None

    def personal_link(self) -> str:
        alphabet = string.ascii_letters
        return ''.join(random.choices(alphabet, k=15))

# --- Невидимый тег для автоудаляемых системных сообщений ---
SYS_TAG = "\u2063"

# --- Безопасное автоудаление сообщений ---
def safe_auto_delete(bot, msg_or_id, delay_seconds: int = 8):
    def _del(chat_id: int, message_id: int, text_preview: str):
        try:
            if SYS_TAG not in (text_preview or ""):
                return
            bot.delete_message(chat_id, message_id)
        except Exception:
            pass

    try:
        if isinstance(msg_or_id, Message):
            chat_id = msg_or_id.chat.id
            message_id = msg_or_id.message_id
            text_preview = (msg_or_id.text or msg_or_id.caption or "")[:200]
        else:
            chat_id, message_id = msg_or_id if isinstance(msg_or_id, tuple) else (None, None)
            text_preview = ""
            if not chat_id or not message_id:
                return

        threading.Timer(delay_seconds, lambda: _del(chat_id, message_id, text_preview)).start()
    except Exception:
        pass

# --- Унифицированная отправка системных сообщений ---
def sys_note(bot, chat_id, text: str, level: str = "info"):
    delay_map = {"info": 8, "warn": 15, "hint": 12, "short": 5}
    delay = delay_map.get(level, 8)
    msg = bot.send_message(chat_id, f"{text} {SYS_TAG}")
    safe_auto_delete(bot, msg, delay)
    return msg

# --- Прогресс-бар ---
def progress_bar(done: int, total: int, width: int = 20) -> str:
    if total <= 0:
        total = 1
    done = min(max(done, 0), total)
    filled = int(width * done / total)
    bar = "█" * filled + "░" * (width - filled)
    return f"[{bar}] {int(done * 100 / total)}%"

# --- Анти-дребезг ---
def is_user_locked(user, cooldown=0.8):
    now = time.time()
    last = getattr(user, "_last_click", 0)
    if now - last < cooldown:
        return True
    user._last_click = now
    return False
