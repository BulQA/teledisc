import time
import logging
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from config import SYS_TAG, safe_auto_delete, sys_note, User
from db import register_user, get_personal_key, set_personal_key, get_folders_in_folder

logger = logging.getLogger(__name__)

_last_start_call = {}


def register_start_command(bot, users, user_reg_lock):
    """Регистрирует обработчик команды /start с обновлением сессии."""

    @bot.message_handler(commands=["start"])
    def cmd_start(message):
        tg_id = message.from_user.id
        username = message.from_user.username or message.from_user.first_name or "Пользователь"

        now = time.time()
        if tg_id in _last_start_call and now - _last_start_call[tg_id] < 3:
            # защита от спама /start
            try:
                warn = bot.send_message(tg_id, f"⏳ Подожди пару секунд {SYS_TAG}")
                safe_auto_delete(bot, warn, 5)
            except Exception:
                pass
            return
        _last_start_call[tg_id] = now

        # --- перезапуск сессии, если уже активен ---
        if tg_id in users:
            user = users[tg_id]
            try:
                personal_key = get_personal_key(tg_id)
                if not personal_key:
                    tmp_user = User(tg_id, username)
                    personal_key = tmp_user.personal_link()
                    set_personal_key(tg_id, personal_key)
            except Exception as e:
                logger.warning(f"[START_RESTORE_KEY_FAIL] {e}")
                personal_key = None

            # очистка состояния
            user.current_folder = None
            user.viewer = None
            user.pending_delete = None
            user.awaiting_folder_name = False
            user.folder_message_id = None
            with user_reg_lock:
                if hasattr(user, "pending_media"):
                    user.pending_media.clear()

            bot.send_message(tg_id, f"♻️ Сессия обновлена. {SYS_TAG}")
        else:
            # --- регистрация нового пользователя ---
            with user_reg_lock:
                register_user(tg_id, username)
                personal_key = get_personal_key(tg_id)
                if not personal_key:
                    tmp_user = User(tg_id, username)
                    personal_key = tmp_user.personal_link()
                    set_personal_key(tg_id, personal_key)

            user = User(tg_id, username)
            users[tg_id] = user
            user.current_folder = None
            user.clear_viewer()
            user.awaiting_folder_name = False

        # --- приветственное сообщение ---
        text = (
            f"👋 <b>Привет, {username}!</b>\n\n"
            "📦 Это твой <b>TeleDisk</b> — персональная файловая система прямо в Telegram.\n\n"
            f"🔑 <b>Твой персональный ключ:</b>\n<code>{personal_key}</code>\n\n"
            "💾 Сохрани этот ключ — он нужен для восстановления данных с других устройств.\n\n"
            "👻 Чтобы перенести свои файлы, просто отправь этот ключ в бота с другого аккаунта.\n\n"
            "📂 Навигация по папкам осуществляется через кнопки ниже.\n\n"
            "📜 <b>Команды:</b>\n"
            "<code>/get 1-5</code> — скачать файлы с 1 по 5\n"
            "<code>/get all</code> — скачать все файлы из папки\n"
            "<code>/share</code> — создать ссылку для расшаривания текущей папки (12 часов)\n\n"
            "🧩 <b>Советы:</b>\n"
            "— можно хранить фото, видео, документы, аудио и голосовые;\n"
            "— GIFки пропускаются автоматически;\n"
            "— дубликаты можно найти через меню 🔍.\n\n"
        )

        # ---------------------
        #   ПАПКИ ПО 3 В РЯД
        # ---------------------
        folders = get_folders_in_folder(user.db_id, None)
        kb = InlineKeyboardMarkup(row_width=3)

        row = []
        for fid, name in folders:
            row.append(InlineKeyboardButton(f"📁 {name}", callback_data=f"cd_{fid}"))
            if len(row) == 3:
                kb.add(*row)
                row = []
        if row:
            kb.add(*row)

        # отдельная строка
        kb.add(InlineKeyboardButton("🆕 Создать папку", callback_data="mkfolder"))

        try:
            msg = bot.send_message(tg_id, text, parse_mode="HTML", reply_markup=kb)
            user.folder_message_id = msg.message_id
        except Exception as e:
            logger.warning(f"[START_SEND_FAIL] {e}")

        logger.info(f"[START] Сессия активна для {username} ({tg_id})")

