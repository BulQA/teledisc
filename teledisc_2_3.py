import os
import re
import time
import logging
import threading
from threading import Lock, Thread
from dotenv import load_dotenv
import telebot
from telebot.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    InputMediaAudio, InputMediaPhoto, InputMediaVideo, 
    InputMediaDocument
)

from viewer import register_viewer_handlers, refresh_ui_after_folder_change

from config import ( 
    SYS_TAG, safe_auto_delete, sys_note,
    progress_bar, is_user_locked, User

)
from config import User as UserConfig
from db import *
from commands import *
from command_start import register_start_command


# ----------------- ЛОГИ -----------------
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


# ----------------- TOKEN ----------------
load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise ValueError("BOT_TOKEN не найден в .env")
bot = telebot.TeleBot(TOKEN)


# --------------- СОСТОЯНИЕ --------------
users = {}
upload_lock = threading.Lock()
key_lock = threading.Lock()
user_reg_lock = threading.Lock()
last_key_attempt = {}


# ======================== HANDLE INCOMING MEDIA (OCCAM STABLE 3.3) ========================
@bot.message_handler(content_types=[
    "photo", "video", "video_note", "audio",
    "document", "voice", "animation"
])
def handle_incoming_media(message):
    try:
        tg_id = message.from_user.id
        user = users.get(tg_id)

        # --- Не зарегистрирован ---
        if not user:
            now = time.time()
            last_warn = getattr(handle_incoming_media, "_last_warn", {})
            if tg_id in last_warn and now - last_warn[tg_id] < 10:
                return
            warn = bot.send_message(tg_id, f"⚠️ Сначала нажми /start {SYS_TAG}")
            safe_auto_delete(bot, warn, 10)
            last_warn[tg_id] = now
            handle_incoming_media._last_warn = last_warn
            return

        chat_id = message.chat.id
        folder_id = user.current_folder
        key = (chat_id, folder_id)
        ftype = message.content_type

        # ==========================
        #      ИЗВЛЕЧЕНИЕ ФАЙЛА
        # ==========================
        if ftype == "photo":
            f = message.photo[-1]
            fid, fname, fsz = f.file_id, f"photo_{f.file_id[:8]}.jpg", f.file_size

        elif ftype == "video":
            f = message.video
            fid, fname, fsz = f.file_id, (f.file_name or f"video_{f.file_id[:8]}.mp4"), f.file_size

        elif ftype == "video_note":
            f = message.video_note
            fid, fname, fsz = f.file_id, f"circle_{f.file_id[:8]}.mp4", f.file_size

        elif ftype == "audio":
            f = message.audio
            fid, fname, fsz = f.file_id, (f.file_name or f"audio_{f.file_id[:8]}.mp3"), f.file_size

        elif ftype == "voice":
            f = message.voice
            fid, fname, fsz = f.file_id, f"voice_{f.file_id[:8]}.ogg", f.file_size

        elif ftype == "animation":
            f = message.animation
            fid, fname, fsz = f.file_id, (f.file_name or f"gif_{f.file_id[:8]}.mp4"), f.file_size
            ftype = "gif"

        elif ftype == "document":
            f = message.document
            mime = getattr(f, "mime_type", "")
            if "image/gif" in mime or (f.file_name and f.file_name.lower().endswith(".gif")):
                fid, fname, fsz, ftype = (
                    f.file_id,
                    f.file_name or f"gif_{f.file_id[:8]}.gif",
                    f.file_size,
                    "gif"
                )
            else:
                fid, fname, fsz = (
                    f.file_id,
                    f.file_name or f"file_{f.file_id[:8]}",
                    f.file_size
                )

        else:
            return

        group_id = getattr(message, "media_group_id", None)

        # ==========================
        #      ЗАПИСЬ В БУФЕР
        # ==========================
        with upload_lock:
            if key not in user.pending_media:
                user.pending_media[key] = {}

            if fid in user.pending_media[key]:  # дубликаты альбома
                return

            user.pending_media[key][fid] = {
                "name": fname,
                "type": ftype,
                "size": fsz,
                "msg_id": message.message_id,
                "group_id": group_id,
            }

        # лёгкая задержка для альбомов
        if group_id:
            time.sleep(0.18)

        # ==========================
        # прогрессовые структуры
        # ==========================
        if not hasattr(user, "pending_media_msg"):
            user.pending_media_msg = {}
        if not hasattr(user, "pending_media_timer"):
            user.pending_media_timer = {}
        if not hasattr(user, "max_buffer_seen"):
            user.max_buffer_seen = {}

        msg_id = user.pending_media_msg.get(key)

        # ==========================
        # стабильный typing
        # ==========================
        if not msg_id:
            try:
                bot.send_chat_action(chat_id, "typing")
            except:
                pass

        # ==========================
        # расчёт прогресса
        # ==========================
        files_list = list(user.pending_media[key].values())
        current_count = len(files_list)

        prev_max = user.max_buffer_seen.get(key, current_count)
        new_max = max(prev_max, current_count)
        user.max_buffer_seen[key] = new_max

        folder_name = get_folder_name_safe(user.db_id, folder_id)

        def build_text():
            actual_list = list(user.pending_media.get(key, {}).values())
            real_count = len(actual_list)

            prev_max = user.max_buffer_seen.get(key, 0)
            if real_count > prev_max:
                user.max_buffer_seen[key] = real_count
                prev_max = real_count

            max_count = prev_max
            real_bar = progress_bar(real_count, max_count)

            skipped = sum(1 for v in actual_list if v["type"] == "gif")
            nonstandard = sum(1 for v in actual_list if v["type"] in ("voice", "audio"))

            txt = (
                f"📥 В буфере {real_count} файл(ов) для папки 🗂️ «{folder_name}».\n"
                f"{real_bar}"
            )
            if nonstandard:
                txt += f"\n🎧 Нестандартных: {nonstandard}"
            if skipped:
                txt += f"\n⚠️ Пропущено GIF: {skipped}"

            txt += f" {SYS_TAG}"
            return txt

        # ==========================
        # клавиатура
        # ==========================
        kb = InlineKeyboardMarkup()
        kb.add(
            InlineKeyboardButton("❌ Отмена", callback_data="cancel_save"),
            InlineKeyboardButton("✅ Сохранить", callback_data="confirm_save")
        )

        # ============================================================
        #   ✔ если сообщение уже есть — просто обновляем
        # ============================================================
        if msg_id:
            try:
                bot.edit_message_text(build_text(), chat_id, msg_id, reply_markup=kb)
            except:
                pass
            return

        # ============================================================
        #   ✔ СОЗДАЁМ ОДИН ТАЙМЕР (УМНАЯ ЗАДЕРЖКА V2 — IDEAL)
        # ============================================================
        if key not in user.pending_media_timer:

            def delayed_create():
                try:
                    # берём самый свежий msg_id в буфере
                    try:
                        last_msg = max(v["msg_id"] for v in user.pending_media.get(key, {}).values())
                    except:
                        return

                    # ждём конца потока
                    for _ in range(15):  # 15 * 0.2 = 3 сек
                        time.sleep(0.2)

                        current_buffer = user.pending_media.get(key, {})
                        if not current_buffer:
                            return

                        latest_id = max(v["msg_id"] for v in current_buffer.values())

                        if latest_id != last_msg:
                            last_msg = latest_id
                            continue

                        break

                    # поток закончился → создаём сообщение буфера
                    if not user.pending_media.get(key):
                        return
                    if key in user.pending_media_msg:
                        return

                    m = bot.send_message(chat_id, build_text(), reply_markup=kb)
                    user.pending_media_msg[key] = m.message_id

                except Exception as e:
                    logger.exception(f"[delayed_create] {e}")

                finally:
                    user.pending_media_timer.pop(key, None)

            t = threading.Timer(0.05, delayed_create)
            user.pending_media_timer[key] = t
            t.start()

    except Exception as e:
        logger.exception("handle_incoming_media ERROR")
        m = bot.send_message(message.chat.id, f"⚠️ Ошибка: {e} {SYS_TAG}")
        safe_auto_delete(bot, m, 10)


# --- подтверждение / отмена сохранения (папочный буфер + автозапуск viewer) ---
@bot.callback_query_handler(func=lambda c: c.data in ("confirm_save", "cancel_save"))
def cb_confirm_save(call):
    tg_id = call.from_user.id
    user = users.get(tg_id)
    if not user:
        bot.answer_callback_query(call.id)
        return

    chat_id = call.message.chat.id
    folder_id = user.current_folder
    key = (chat_id, folder_id)
    msg_id = call.message.message_id

    try:
        bot.answer_callback_query(call.id)
    except:
        pass

    # =============================================
    #   ФИНАЛЬНЫЙ ТАЙМАУТ 250 МС 
    #   (ловим все "хвосты" альбомов от Telegram)
    # =============================================
    time.sleep(0.25)

    # делаем снимок буфера под локом — теперь СО ВСЕМИ файлами
    with upload_lock:
        buffer = user.pending_media.get(key, {})
        items = list(buffer.items())

    total_raw = len(items)

    # ❌ Отмена
    if call.data == "cancel_save":
        with upload_lock:
            user.pending_media.pop(key, None)

        # сбрасываем максимум прогресса для этого key
        if hasattr(user, "max_buffer_seen"):
            user.max_buffer_seen.pop(key, None)

        try:
            bot.edit_message_text("❎ Сохранение отменено", chat_id, msg_id)
            threading.Timer(4, lambda: bot.delete_message(chat_id, msg_id)).start()
        except:
            pass
        return

    # ❗ Буфер пуст
    if total_raw == 0:
        if hasattr(user, "max_buffer_seen"):
            user.max_buffer_seen.pop(key, None)

        try:
            bot.edit_message_text("⚠️ Буфер пуст", chat_id, msg_id)
            threading.Timer(4, lambda: bot.delete_message(chat_id, msg_id)).start()
        except:
            pass
        return

    # фильтруем только GIF
    filtered_items = [(fid, info) for fid, info in items if info.get("type") != "gif"]
    save_total = len(filtered_items)
    skipped = total_raw - save_total
    nonstandard = sum(1 for _, info in filtered_items if info.get("type") in ("voice", "audio"))

    # стартовый прогресс — только по реально сохраняемым файлам
    try:
        bot.edit_message_text(
            f"💾 Сохраняю {save_total} файл(ов)…\n{progress_bar(0, save_total)}",
            chat_id, msg_id
        )
    except:
        pass

    last_stage = 0

    def on_progress(idx, tot):
        nonlocal last_stage
        stages = [int(tot * 0.25), int(tot * 0.5), int(tot * 0.75), tot]

        if idx in stages and idx != last_stage:
            last_stage = idx
            try:
                bot.edit_message_text(
                    f"💾 Сохраняю {tot} файл(ов)…\n{progress_bar(idx, tot)}",
                    chat_id=chat_id,
                    message_id=msg_id
                )
            except Exception as e:
                if "message is not modified" not in str(e).lower():
                    logger.debug(f"[PROGRESS EDIT FAIL] {e}")

    # сохранение
    try:
        saved = bulk_save_files_with_progress(
            user.db_id, folder_id, filtered_items, progress_callback=on_progress
        )
    except Exception as e:
        logger.error(f"cb_confirm_save ошибка сохранения: {e}")
        saved = 0

    # чистим буфер
    with upload_lock:
        user.pending_media.pop(key, None)

    if hasattr(user, "pending_media_msg"):
        user.pending_media_msg.pop(key, None)

    # сбрасываем максимум прогресса для этого key
    if hasattr(user, "max_buffer_seen"):
        user.max_buffer_seen.pop(key, None)

    # финальный текст
    txt = f"✅ Сохранено {saved} из {save_total}"
    if nonstandard > 0:
        txt += f"\n🎧 Нестандартных: {nonstandard}"
    if skipped > 0:
        txt += f"\n⚠️ Пропущено: {skipped}"
    txt += f"\n{progress_bar(save_total, save_total)}"

    try:
        bot.edit_message_text(txt, chat_id=chat_id, message_id=msg_id)
        threading.Timer(6, lambda: bot.delete_message(chat_id, msg_id)).start()
    except:
        pass

    # чистим исходные сообщения
    def _cleanup():
        for _, info in filtered_items:
            mid = info.get("msg_id")
            if mid:
                try:
                    bot.delete_message(chat_id, mid)
                except:
                    pass

    Thread(target=_cleanup, daemon=True).start()

    # обновление UI
    try:
        refresh_ui_after_folder_change(bot, user, folder_id)
    except Exception as e:
        logger.warning(f"refresh_ui_after_folder_change ошибка: {e}")


# --- создание / отмена создания папки (финальная логика) ---
@bot.callback_query_handler(func=lambda c: c.data == "mkfolder")
def create_folder_prompt(call):
    tg_id = call.from_user.id
    user = users.get(tg_id)
    if not user:
        bot.answer_callback_query(call.id)
        return

    # сообщение с кнопкой отмены
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("❌ Отмена", callback_data="mkfolder_cancel"))
    m = bot.send_message(tg_id, "Введите имя новой папки:", reply_markup=kb)
    user.pending_mkfolder = m.message_id
    user.awaiting_folder_name = True

    # регистрируем ожидание текста
    bot.register_next_step_handler_by_chat_id(tg_id, handle_mkfolder_text)
    bot.answer_callback_query(call.id)


def handle_mkfolder_text(message):
    """Обработка имени новой папки (с улучшенной UX-логикой и системным уведомлением)."""
    tg_id = message.chat.id
    user = users.get(tg_id)
    if not user or not getattr(user, "awaiting_folder_name", False):
        return

    # 🧹 Убираем сообщение "Введите имя новой папки"
    try:
        if getattr(user, "pending_mkfolder", None):
            bot.delete_message(tg_id, user.pending_mkfolder)
            user.pending_mkfolder = None
    except Exception:
        pass

    # 📛 Проверка имени
    name = (message.text or "").strip()
    user.awaiting_folder_name = False

    if not name:
        sys_note(bot, tg_id, "⚠️ Имя папки не может быть пустым.", "warn")
        return

    # 🚫 Проверяем дубликаты
    if get_folder_by_name(user.db_id, user.current_folder, name):
        sys_note(bot, tg_id, f"⚠️ Папка «{name}» уже существует.", "warn")
        return

    # ✅ Создаём папку
    try:
        create_folder(user.db_id, name, user.current_folder)
        refresh_ui_after_folder_change(bot, user, user.current_folder)
        sys_note(bot, tg_id, f"✅ Папка «{name}» успешно создана.", "info")
    except Exception as e:
        sys_note(bot, tg_id, f"⚠️ Ошибка при создании: {e}", "warn")


@bot.callback_query_handler(func=lambda c: c.data == "mkfolder_cancel")
def cancel_mkfolder(call):
    tg_id = call.from_user.id
    user = users.get(tg_id)
    if not user:
        bot.answer_callback_query(call.id)
        return

    # удаляем сообщение "Введите имя новой папки"
    try:
        if getattr(user, "pending_mkfolder", None):
            bot.delete_message(tg_id, user.pending_mkfolder)
            user.pending_mkfolder = None
    except Exception:
        pass

    user.awaiting_folder_name = False
    m = bot.send_message(tg_id, f"❎ Создание папки отменено {SYS_TAG}")
    safe_auto_delete(bot, m, 5)
    bot.answer_callback_query(call.id)


# --- игнор мусора ---
@bot.message_handler(content_types=["sticker","contact","location","venue","dice","poll","game"])
def _ignore_trash(message):
    try: logger.info(f"[IGNORE] {message.content_type} от {message.from_user.id}")
    except Exception: pass


if __name__ == "__main__":
    # --- 🧱 Инициализация базы данных ---
    init_db()
    cleanup_expired_shares()

    # --- 🚀 Регистрация команды /start ---
    try:
        register_start_command(bot, users, user_reg_lock)
        logger.info("[INIT] Команда /start зарегистрирована успешно")
    except Exception as e:
        logger.warning(f"[INIT_FAIL] Не удалось зарегистрировать команду /start: {e}")

    # --- 🧩 Регистрация VIEWER ---
    try:
        register_viewer_handlers(bot, users, refresh_ui_after_folder_change)
        logger.info("[INIT] Viewer handlers зарегистрированы успешно")
    except Exception as e:
        logger.warning(f"[INIT_FAIL] Не удалось зарегистрировать viewer handlers: {e}")

    # --- ⚙️ Регистрация команд и ключей ---
    try:
        register_get_command(bot, users)
        register_share_commands(bot, users)
        register_personal_key_handlers(bot, users)

        logger.info("[INIT] Команды /get, /share и personal key зарегистрированы")
    except Exception as e:
        logger.warning(f"[INIT_FAIL] Не удалось зарегистрировать commands.py: {e}")

    # --- 🚀 Запуск TeleDisk ---
    logger.info("Stability Patch 3.0.0 — запущен и готов к работе")

    while True:
        try:
            bot.polling(none_stop=True, interval=0, timeout=60)
        except Exception as e:
            logger.warning(f"[Polling Restart] {e}")
            time.sleep(5)
