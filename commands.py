import re
import time
import random
import logging
from telebot.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    InputMediaAudio, InputMediaPhoto, InputMediaVideo, InputMediaDocument
)
from config import SYS_TAG, safe_auto_delete, sys_note, is_user_locked, User as UserConfig

from db import (
    get_files, get_user_id, copy_all_data,
    copy_single_folder, get_share_info, create_share_key,
    get_folder_name_safe, get_conn, find_user_by_personal_key,
    get_folders_in_folder
)


from viewer import refresh_ui_after_folder_change

def extract_int(s: str) -> int:
    """Безопасный парсер: возвращает только цифры из строки."""
    return int("".join(ch for ch in s if ch.isdigit()))


logger = logging.getLogger(__name__)


# ----------------- КОМАНДА /GET -----------------
def register_get_command(bot, users):
    """Регистрирует команду /get"""
    @bot.message_handler(commands=["get"])
    def cmd_get(message):
        tg_id = message.from_user.id
        user = users.get(tg_id)
        if not user:
            m = bot.send_message(tg_id, f"⚠️ Сначала нажми /start {SYS_TAG}")
            safe_auto_delete(bot, m, 10)
            return

        # 🔒 антиспам
        if is_user_locked(user, cooldown=2.0):
            m = bot.send_message(tg_id, f"⏳ Подожди пару секунд {SYS_TAG}")
            safe_auto_delete(bot, m, 6)
            return

        text = (message.text or "").strip().lower()
        args = text.split()
        files = get_files(user.db_id, user.current_folder)

        if not files:
            m = bot.send_message(tg_id, f"📂 Папка пуста {SYS_TAG}")
            safe_auto_delete(bot, m, 10)
            return

        if len(args) < 2:
            m = bot.send_message(tg_id, f"⚠️ Укажи диапазон: /get 1-5, /get 3 или /get all {SYS_TAG}")
            safe_auto_delete(bot, m, 12)
            return

        rng = args[1]
        selected = []

        # диапазоны
        if rng == "all":
            selected = files
        elif re.fullmatch(r"\d+-\d+", rng):
            start, end = map(int, rng.split("-"))
            start, end = max(1, start), min(len(files), end)
            if start <= end:
                selected = files[start-1:end]
        elif re.fullmatch(r"\d+", rng):
            idx = int(rng)
            if 1 <= idx <= len(files):
                selected = [files[idx-1]]

        if not selected:
            m = bot.send_message(tg_id, f"⚠️ Неверный диапазон. Пример: /get 2-8 {SYS_TAG}")
            safe_auto_delete(bot, m, 10)
            return

        total = len(selected)

        # ограничение на 100 файлов
        if total > 100:
            warning_text = (
                f"⚠️ Вы пытаетесь скачать {total} файлов.\n\n"
                "❗ Telegram ограничивает массовую отправку медиа.\n"
                "📉 Слишком большое количество файлов может вызвать ошибки, "
                "замедление или временную блокировку бота.\n\n"
                "💡 Рекомендуется скачивать не более 100 файлов за раз.\n"
                "📦 Сейчас будут отправлены только первые 100."
            )
            m = bot.send_message(tg_id, f"{warning_text} {SYS_TAG}")
            safe_auto_delete(bot, m, 25)
            selected = selected[:100]
            total = 100

        BATCH = 10
        sent = 0
        m = bot.send_message(tg_id, f"📦 Отправляю {total} файл(ов)… {SYS_TAG}")
        safe_auto_delete(bot, m, 10)

        for i in range(0, total, BATCH):
            batch = selected[i:i+BATCH]
            photos = [InputMediaPhoto(fid) for n, fid, t in batch if t == "photo"]
            videos = [InputMediaVideo(fid) for n, fid, t in batch if t in ("video", "video_note")]
            audios = [InputMediaAudio(fid) for n, fid, t in batch if t == "audio"]
            docs   = [InputMediaDocument(fid) for n, fid, t in batch if t not in ("photo", "video", "video_note", "audio")]

            try:
                if photos: bot.send_media_group(tg_id, photos)
                if videos: bot.send_media_group(tg_id, videos)
                if audios: bot.send_media_group(tg_id, audios)
                if docs:   bot.send_media_group(tg_id, docs)
                sent += len(batch)
            except Exception as e:
                logger.warning(f"[GET SEND FAIL] {e}")

            time.sleep(random.uniform(3.0, 5.0))

        m = bot.send_message(tg_id, f"✅ Отправлено {sent} из {total} файл(ов). {SYS_TAG}")
        safe_auto_delete(bot, m, 10)


def register_share_commands(bot, users):
    """Регистрирует команды /share и обработку ключей расшаривания"""
    @bot.message_handler(commands=["share"])
    def cmd_share(message):
        tg_id = message.from_user.id
        user = users.get(tg_id)
        if not user:
            sys_note(bot, tg_id, "⚠️ Сначала нажми /start", "warn")
            return

        if user.current_folder is None:
            sys_note(bot, tg_id, "⚠️ Нельзя расшарить корень. Выбери папку и повтори /share", "hint")
            return

        folder_id = user.current_folder
        folder_name = get_folder_name_safe(user.db_id, folder_id)
        share_key = create_share_key(user.db_id, folder_id)

        bot.send_message(
            tg_id,
            f"📤 Папка <b>«{folder_name}»</b> готова к расшариванию.\n\n"
            f"🔗 Ключ: <code>{share_key}</code>\n"
            f"🕒 Срок действия: 12 часов.\n\n"
            f"Отправь этот ключ другому пользователю. {SYS_TAG}",
            parse_mode="HTML"
        )

    @bot.message_handler(func=lambda m: (m.text or "").startswith("share_"))
    def handle_share_key(message):
        tg_id = message.from_user.id
        username = message.from_user.username or message.from_user.first_name or "Пользователь"
        key = message.text.strip()
        info = get_share_info(key)
        if not info:
            sys_note(bot, tg_id, "❌ Ключ недействителен", "warn")
            return

        owner_db, folder_id, owner_tg, expired = info
        if expired:
            sys_note(bot, tg_id, "⏰ Срок действия ссылки истёк", "warn")
            return

        folder_name = get_folder_name_safe(owner_db, folder_id)
        kb = InlineKeyboardMarkup()
        kb.add(
            InlineKeyboardButton("❌ Отказать", callback_data=f"share_no_{tg_id}_{folder_id}"),
            InlineKeyboardButton("✅ Разрешить", callback_data=f"share_yes_{tg_id}_{folder_id}")
        )
        bot.send_message(owner_tg, f"⚠️ @{username} хочет скопировать папку «{folder_name}». Разрешить? {SYS_TAG}", reply_markup=kb)
        sys_note(bot, tg_id, "📨 Запрос отправлен владельцу. Жди подтверждения.", "hint")

    @bot.callback_query_handler(func=lambda c: c.data.startswith("share_yes_") or c.data.startswith("share_no_"))
    def cb_handle_share_permission(call):
        try:
            owner_tg = call.from_user.id

            # -------- FIX: безопасный парсинг --------
            parts = call.data.split("_")
            requester_tg = extract_int(parts[2]) if len(parts) > 2 else None
            folder_id    = extract_int(parts[3]) if len(parts) > 3 else None

            if not requester_tg or not folder_id:
                bot.answer_callback_query(call.id)
                return

            bot.answer_callback_query(call.id)

            # Отклонение
            if call.data.startswith("share_no_"):
                sys_note(bot, requester_tg, "❌ Доступ к папке отклонён.", "warn")
                sys_note(bot, owner_tg, "🚫 Запрос отклонён.", "short")
                return

            src_user_id = get_user_id(owner_tg)
            dst_user_id = get_user_id(requester_tg)
            if not src_user_id or not dst_user_id:
                sys_note(bot, owner_tg, "⚠️ Ошибка пользователей.", "warn")
                return

            bot.send_message(owner_tg, f"📤 Разрешено. Копирую папку… {SYS_TAG}")
            bot.send_message(requester_tg, f"📥 Копирую папку… {SYS_TAG}")

            # Копирование
            copy_single_folder(src_user_id, dst_user_id, folder_id)

            sys_note(bot, requester_tg, "✅ Папка скопирована.", "info")
            sys_note(bot, owner_tg, "✅ Копирование завершено.", "info")

            # Обновление UI получателя
            user_req = users.get(requester_tg)
            if user_req:
                user_req.set_folder(None)
                if user_req.viewer and user_req.viewer.get("message_id"):
                    try:
                        bot.delete_message(requester_tg, user_req.viewer["message_id"])
                    except:
                        pass
                    user_req.clear_viewer()
                refresh_ui_after_folder_change(bot, user_req, None)

        except Exception as e:
            logger.error(f"[cb_handle_share_permission] {e}")
            sys_note(bot, call.from_user.id, f"⚠️ Ошибка: {e}", "warn")


# --- 🔑 PERSONAL KEY SYSTEM ---
def register_personal_key_handlers(bot, users):
    """Регистрирует обработчики персональных ключей"""

    @bot.message_handler(func=lambda m: bool(re.fullmatch(r"[A-Za-z]{15}", (m.text or '').strip())))
    def handle_personal_key_message(message):
        tg_id = message.from_user.id
        username = (
            message.from_user.username
            or message.from_user.first_name
            or "Пользователь"
        )

        # загрузка структуры юзера
        user = users.get(tg_id) or UserConfig(tg_id, username)
        users[tg_id] = user

        # анти-спам (20 сек)
        now = time.time()
        last_map = getattr(register_personal_key_handlers, "_last", {})
        if now - last_map.get(tg_id, 0) < 20:
            sys_note(bot, tg_id, "⏳ Подожди немного перед повторным вводом ключа.", "hint")
            return

        register_personal_key_handlers._last = last_map
        last_map[tg_id] = now

        key = (message.text or "").strip()

        # ========= БОЛЬШЕ НИКАКОГО SQL В COMMANDS =========
        row = find_user_by_personal_key(key)   # <-- новый вызов из db.py

        if not row:
            sys_note(bot, tg_id, "❌ Ключ не найден.", "warn")
            return

        target_tg, target_db = row

        if target_tg == tg_id:
            sys_note(bot, tg_id, "⚠️ Это твой собственный ключ.", "hint")
            return

        # кнопки подтверждения
        kb = InlineKeyboardMarkup()
        kb.add(
            InlineKeyboardButton("❌ Отменить", callback_data=f"copyno_{tg_id}"),
            InlineKeyboardButton("✅ Разрешить", callback_data=f"copyyes_{tg_id}")
        )

        # сообщение владельцу
        bot.send_message(
            target_tg,
            f"⚠️ @{username} хочет скопировать твои данные. Разрешить?",
            reply_markup=kb
        )

        sys_note(bot, tg_id, "📨 Запрос отправлен владельцу. Жди ответа.", "hint")


    @bot.callback_query_handler(func=lambda c: c.data.startswith("copyyes_") or c.data.startswith("copyno_"))
    def cb_copy_permission(call):
        try:
            owner_tg = call.from_user.id

            # -------- FIX: безопасный парсинг requester_id --------
            requester_tg = extract_int(call.data)

            bot.answer_callback_query(call.id)

            # Отклонение
            if call.data.startswith("copyno_"):
                sys_note(bot, requester_tg, "❌ Доступ к данным отклонён.", "warn")
                sys_note(bot, owner_tg, "🚫 Запрос отклонён.", "short")
                return

            src_id = get_user_id(owner_tg)
            dst_id = get_user_id(requester_tg)
            if not src_id or not dst_id:
                sys_note(bot, requester_tg, "⚠️ Ошибка пользователей.", "warn")
                return

            bot.send_message(owner_tg, "📤 Разрешено. Копирую данные…")
            bot.send_message(requester_tg, "📥 Копирую данные…")

            copy_all_data(src_id, dst_id)

            sys_note(bot, owner_tg, "✅ Данные скопированы.", "info")
            sys_note(bot, requester_tg, "✅ Данные получены.", "info")

            _refresh_root_ui(bot, users, requester_tg)

        except Exception as e:
            logger.warning(f"cb_copy_permission: {e}")
            sys_note(bot, call.from_user.id, f"⚠️ Ошибка копирования: {e}", "warn")


# --- 🧩 Обновление корня после копирования ---
def _refresh_root_ui(bot, users, tg_id):
    """Обновляет корень после копирования"""
    user = users.get(tg_id) or UserConfig(tg_id)
    users[tg_id] = user

    # ❗ ВАЖНО: здесь должны быть ПАПКИ, а не файлы
    folders = get_folders_in_folder(user.db_id, None)

    kb = InlineKeyboardMarkup(row_width=3)

    if folders:
        row = []
        for fid, name in folders:
            row.append(InlineKeyboardButton(f"📁 {name}", callback_data=f"cd_{fid}"))
            if len(row) == 3:
                kb.add(*row)
                row = []
        if row:
            kb.add(*row)

    kb.add(InlineKeyboardButton("🆕 Создать папку", callback_data="mkfolder"))

    try:
        if getattr(user, "folder_message_id", None):
            bot.edit_message_reply_markup(
                tg_id,
                user.folder_message_id,
                reply_markup=kb
            )
        else:
            msg = bot.send_message(
                tg_id,
                "📁 Главная — твои папки:",
                reply_markup=kb
            )
            user.folder_message_id = msg.message_id
    except Exception as e:
        logger.warning(f"_refresh_root_ui: {e}")
