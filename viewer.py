import logging
from telebot.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    InputMediaPhoto, InputMediaVideo,
    InputMediaAudio, InputMediaDocument
)
from config import *
from db import *

logger = logging.getLogger(__name__)


# =======================================================
#                   INPUT MEDIA
# =======================================================
def as_input_media(fid, ftype, caption):
    if ftype == "photo":
        return InputMediaPhoto(fid, caption=caption)
    if ftype in ("video", "video_note"):
        return InputMediaVideo(fid, caption=caption)
    if ftype == "audio":
        return InputMediaAudio(fid, caption=caption)
    return InputMediaDocument(fid, caption=caption)


# =======================================================
#                   NAVIGATION KEYBOARD
# =======================================================
def build_nav_keyboard(total, index, user):
    kb = InlineKeyboardMarkup()
    row = []

    if total > 1:
        if index > 0:
            row.append(InlineKeyboardButton("◀️", callback_data="media_prev"))
        row.append(InlineKeyboardButton(f"{index + 1}/{total}", callback_data="media_pos"))
        if index < total - 1:
            row.append(InlineKeyboardButton("▶️", callback_data="media_next"))
        kb.add(*row)

    kb.add(
        InlineKeyboardButton("📁 Папки", callback_data="open_folders_view"),
        InlineKeyboardButton("🗑️ Удалить файл", callback_data="media_delete"),
        InlineKeyboardButton("🗑️ Удалить папку", callback_data="delete_current_folder"),
        InlineKeyboardButton("🆕 Создать папку", callback_data="mkfolder"),
    )
    kb.add(
        InlineKeyboardButton("🔍 Поиск дубликатов", callback_data="open_dupe_menu"),
        InlineKeyboardButton("⬆️ Вверх", callback_data="cd_up"),
    )

    return kb


# =======================================================
#               DUPES VIEWER HELPERS
# =======================================================
def build_dupe_nav_keyboard(total, index):
    kb = InlineKeyboardMarkup()
    row = []

    if total > 1:
        if index > 0:
            row.append(InlineKeyboardButton("◀️", callback_data="dupe_prev"))
        row.append(InlineKeyboardButton(f"{index + 1}/{total}", callback_data="dupe_pos"))
        if index < total - 1:
            row.append(InlineKeyboardButton("▶️", callback_data="dupe_next"))
        kb.add(*row)

    kb.add(
        InlineKeyboardButton("🗑️ Удалить файл", callback_data="dupe_delete_one"),
        InlineKeyboardButton("🗑️ Удалить все", callback_data="dupe_delete_all"),
    )
    kb.add(InlineKeyboardButton("❌ Закрыть", callback_data="dupe_close"))

    return kb


def open_dupe_viewer(bot, user, rows):
    """
    Открывает отдельный viewer только для дубликатов.
    rows: [(id, file_name, file_id, file_type), ...]
    """
    tg_id = user.tg_id

    if not rows:
        return

    # закрываем старый dupe-viewer, если был
    dv = getattr(user, "dupe_viewer", None)
    if dv and dv.get("message_id"):
        try:
            bot.delete_message(tg_id, dv["message_id"])
        except Exception:
            pass
        user.dupe_viewer = None

    files = []
    for db_id, name, fid, ftype in rows:
        files.append({
            "id": db_id,
            "name": name,
            "file_id": fid,
            "type": ftype,
        })

    total = len(files)
    index = 0
    current = files[index]

    kb = build_dupe_nav_keyboard(total, index)

    send_func = {
        "photo": bot.send_photo,
        "video": bot.send_video,
        "video_note": bot.send_video,
        "audio": bot.send_audio,
    }.get(current["type"], bot.send_document)

    caption = f"🔍 Дубликат {index + 1}/{total}\n{current['name']}"
    msg = send_func(tg_id, current["file_id"], caption=caption, reply_markup=kb)

    user.dupe_viewer = {
        "message_id": msg.message_id,
        "files": files,
        "index": index,
    }


# =======================================================
#                   MAIN UI (AUTO VIEWER)
# =======================================================
def refresh_ui_after_folder_change(bot, user, folder_id):
    db_id = user.db_id
    tg_id = user.tg_id

    try:
        folders = get_folders_in_folder(db_id, folder_id)
        files = get_files(db_id, folder_id)

        # ----------------------- ROOT -----------------------
        if folder_id is None:
            kb = InlineKeyboardMarkup(row_width=3)

            # --- три папки в ряд ---
            row = []
            for fid, name in folders:
                row.append(InlineKeyboardButton(f"📁 {name}", callback_data=f"cd_{fid}"))
                if len(row) == 3:
                    kb.add(*row)
                    row = []
            if row:
                kb.add(*row)

            # кнопка создания папки — отдельная строка
            kb.add(InlineKeyboardButton("🆕 Создать папку", callback_data="mkfolder"))

            root_id = getattr(user, "folder_message_id", None)

            # --- если root-сообщение уже существует — обновляем клавиатуру ---
            if root_id:
                try:
                    bot.edit_message_reply_markup(
                        chat_id=tg_id,
                        message_id=root_id,
                        reply_markup=kb
                    )
                    user.clear_viewer()
                    return
                except Exception as e:
                    if "message is not modified" in str(e).lower():
                        user.clear_viewer()
                        return

            # --- создаём новое root-сообщение ---
            msg = bot.send_message(tg_id, "📁 Главная — твои папки:", reply_markup=kb)
            user.folder_message_id = msg.message_id
            user.clear_viewer()
            return

        # ----------------------- EMPTY FOLDER -----------------------
        if not files:
            fname = get_folder_name_safe(db_id, folder_id)

            kb = InlineKeyboardMarkup(row_width=2)
            kb.add(
                InlineKeyboardButton("⬆️ Вверх", callback_data="cd_up"),
                InlineKeyboardButton("🗑️ Удалить папку", callback_data="delete_current_folder"),
            )

            msg = bot.send_message(
                tg_id,
                (
                    f"📂 Папка «{fname}» пустая.\n\n"
                    f"📥 Пришли сюда файлы — я сохраню их автоматически.\n"
                    f"⚠️ <b>Важно:</b> перед отправкой отключи подпись и скрой имя отправителя.\n"
                    f"Иначе я не смогу сохранить файлы. {SYS_TAG}"
                ),
                reply_markup=kb,
                parse_mode="HTML"
            )

            safe_auto_delete(bot, msg, 8)
            user.clear_viewer()
            return

        # ----------------------- AUTO VIEWER -----------------------
        total = len(files)
        index = 0
        name, fid, ftype = files[index]

        # удаляем старый viewer
        if user.viewer and user.viewer.get("message_id"):
            try:
                bot.delete_message(tg_id, user.viewer["message_id"])
            except Exception:
                pass
            user.clear_viewer()

        kb = build_nav_keyboard(total, index, user)

        send_func = {
            "photo": bot.send_photo,
            "video": bot.send_video,
            "video_note": bot.send_video,
            "audio": bot.send_audio
        }.get(ftype, bot.send_document)

        msg = send_func(tg_id, fid, caption=f"{name}", reply_markup=kb)

        user.update_viewer({"message_id": msg.message_id, "files": files, "index": index})

    except Exception as e:
        logger.warning(f"[VIEWER_UI_ERROR] {e}")


# =======================================================
#               CALLBACK HANDLERS
# =======================================================
def register_viewer_handlers(bot, users, refresh_func=None):

    # ------------------- OPEN FOLDER -------------------
    @bot.callback_query_handler(func=lambda c: c.data.startswith("cd_") and c.data != "cd_up")
    def cb_open_folder(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user:
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг навигации по папкам
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        try:
            folder_id = int(call.data.split("_", 1)[1])
        except Exception:
            bot.answer_callback_query(call.id)
            return

        user.set_folder(folder_id)

        # удаляем обычный viewer
        if user.viewer and user.viewer.get("message_id"):
            try:
                bot.delete_message(tg_id, user.viewer["message_id"])
            except Exception:
                pass
            user.clear_viewer()

        # удаляем dupe-viewer, если был
        dv = getattr(user, "dupe_viewer", None)
        if dv and dv.get("message_id"):
            try:
                bot.delete_message(tg_id, dv["message_id"])
            except Exception:
                pass
            user.dupe_viewer = None

        try:
            if refresh_func:
                refresh_func(bot, user, folder_id)
            else:
                refresh_ui_after_folder_change(bot, user, folder_id)
        except Exception as e:
            logger.warning(f"[cb_open_folder] {e}")

        bot.answer_callback_query(call.id)

    # ------------------- BUTTON UP -------------------
    @bot.callback_query_handler(func=lambda c: c.data == "cd_up")
    def cb_cd_up(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user:
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг для кнопки "Вверх"
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        try:
            # удаляем сообщение, из которого нажали кнопку
            try:
                bot.delete_message(call.message.chat.id, call.message.message_id)
            except Exception:
                pass

            # удаляем обычный viewer
            if user.viewer and user.viewer.get("message_id"):
                try:
                    bot.delete_message(tg_id, user.viewer["message_id"])
                except Exception:
                    pass
                user.clear_viewer()

            # удаляем dupe-viewer, если был
            dv = getattr(user, "dupe_viewer", None)
            if dv and dv.get("message_id"):
                try:
                    bot.delete_message(tg_id, dv["message_id"])
                except Exception:
                    pass
                user.dupe_viewer = None

            current = user.current_folder
            parent = get_parent_folder(user.db_id, current) if current is not None else None
            user.set_folder(parent)

            # всегда просто обновляем UI (корень/папка) — новый viewer сам нарисуется
            refresh_ui_after_folder_change(bot, user, parent)

        except Exception as e:
            logger.warning(f"[CD_UP_FAIL] {e}")

        bot.answer_callback_query(call.id)

    # ------------------- DELETE CURRENT FOLDER -------------------
    @bot.callback_query_handler(func=lambda c: c.data == "delete_current_folder")
    def cb_delete_current_folder(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user:
            bot.answer_callback_query(call.id)
            return

        # лёгкий анти-дребезг, чтобы не спамить попапами
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        folder_id = user.current_folder
        db_id = user.db_id

        # корень удалять нельзя
        if folder_id is None:
            bot.answer_callback_query(call.id, "Нельзя удалить корень")
            return

        try:
            # имя папки для подтверждения
            fname = get_folder_name_safe(db_id, folder_id)

            # отправляем подтверждение
            kb = InlineKeyboardMarkup()
            kb.add(
                InlineKeyboardButton("❌ Отмена", callback_data="cancel_delete_folder"),
                InlineKeyboardButton("✅ Удалить", callback_data="confirm_delete_folder")
            )
            bot.send_message(
                tg_id,
                f"🗑️ Удалить папку «{fname}» вместе со всей внутренней структурой?",
                reply_markup=kb
            )

        except Exception as e:
            logger.warning(f"[DELETE_FOLDER_PROMPT_FAIL] {e}")

        bot.answer_callback_query(call.id)

    # ------------------- CONFIRM DELETE CURRENT FOLDER -------------------
    @bot.callback_query_handler(func=lambda c: c.data in ("confirm_delete_folder", "cancel_delete_folder"))
    def cb_confirm_delete_folder(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user:
            bot.answer_callback_query(call.id)
            return

        # закрываем popup
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass

        # отмена
        if call.data == "cancel_delete_folder":
            bot.answer_callback_query(call.id)
            return

        # ---- УДАЛЕНИЕ ПАПКИ ----
        folder_id = user.current_folder
        db_id = user.db_id

        try:
            # находим родителя
            parent = get_parent_folder(db_id, folder_id)

            # удаляем папку рекурсивно
            delete_folder_recursive(db_id, folder_id)

            # очистка viewer (если открыт)
            if user.viewer and user.viewer.get("message_id"):
                try:
                    bot.delete_message(tg_id, user.viewer["message_id"])
                except Exception:
                    pass
                user.clear_viewer()

            # удаление dupe-viewer (если был)
            dv = getattr(user, "dupe_viewer", None)
            if dv and dv.get("message_id"):
                try:
                    bot.delete_message(tg_id, dv["message_id"])
                except Exception:
                    pass
                user.dupe_viewer = None

            # поднимаем пользователя наверх
            user.set_folder(parent)

            # обновляем UI
            refresh_ui_after_folder_change(bot, user, parent)

            bot.answer_callback_query(call.id, "Удалено")

        except Exception as e:
            logger.warning(f"[DELETE_FOLDER_FAIL] {e}")
            bot.answer_callback_query(call.id, f"Ошибка удаления: {e}")

    @bot.callback_query_handler(func=lambda c: c.data == "open_folders_view")
    def cb_open_folders_view(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user or not user.viewer:
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг переключения режимов viewer
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        folder_id = user.current_folder
        db_id = user.db_id

        folders = get_folders_in_folder(db_id, folder_id)

        if not folders:
            bot.answer_callback_query(call.id, "Папок нет")
            return

        kb = InlineKeyboardMarkup(row_width=2)
        for fid, name in folders:
            kb.add(InlineKeyboardButton(f"📁 {name}", callback_data=f"cd_{fid}"))

        kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="folders_back"))

        txt = "📁 Подпапки:\n\n" + "\n".join([f"• {name}" for fid, name in folders])

        try:
            bot.edit_message_caption(
                caption=txt,
                chat_id=tg_id,
                message_id=user.viewer["message_id"],
                reply_markup=kb
            )
        except Exception:
            pass

        user.viewer["mode"] = "folders"
        bot.answer_callback_query(call.id)

    @bot.callback_query_handler(func=lambda c: c.data == "folders_back")
    def cb_folders_back(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user or not user.viewer:
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг возврата
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        files = user.viewer["files"]
        index = user.viewer["index"]
        name, fid, ftype = files[index]

        kb = build_nav_keyboard(len(files), index, user)

        try:
            bot.edit_message_media(
                chat_id=tg_id,
                message_id=user.viewer["message_id"],
                media=as_input_media(fid, ftype, caption=name)
            )

            bot.edit_message_reply_markup(
                chat_id=tg_id,
                message_id=user.viewer["message_id"],
                reply_markup=kb
            )
        except Exception as e:
            logger.warning(f"[FOLDERS_BACK_FAIL] {e}")

        user.viewer["mode"] = "media"
        bot.answer_callback_query(call.id)

    # ============================================================
    #                  ДУБЛИКАТЫ (ИМЯ / РАЗМЕР)
    # ============================================================
    @bot.callback_query_handler(func=lambda c: c.data == "open_dupe_menu")
    def cb_open_dupe_menu(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user:
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг открытия меню дубликатов
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        try:
            folder_name = get_folder_name_safe(user.db_id, user.current_folder)

            kb = InlineKeyboardMarkup()
            kb.add(
                InlineKeyboardButton("📛 По имени", callback_data="find_dupes_name"),
                InlineKeyboardButton("📏 По размеру", callback_data="find_dupes_size"),
            )
            kb.add(InlineKeyboardButton("⬅️ Закрыть", callback_data="cancel_dupe_menu"))

            bot.send_message(
                tg_id,
                f"🔍 Поиск дубликатов в папке «{folder_name}».\nВыбери критерий:",
                reply_markup=kb
            )

        except Exception as e:
            logger.warning(f"[DUPE_MENU_FAIL] {e}")

        bot.answer_callback_query(call.id)

    @bot.callback_query_handler(func=lambda c: c.data in ("find_dupes_name", "find_dupes_size"))
    def cb_find_dupes(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user:
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг самого тяжёлого действия — поиска
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        mode = "name" if call.data.endswith("name") else "size"

        try:
            # получаем список "лишних" id файлов
            if mode == "name":
                dupe_ids = get_dupe_ids_by_name(user.db_id, user.current_folder)
            else:
                dupe_ids = get_dupe_ids_by_size(user.db_id, user.current_folder)

            if not dupe_ids:
                m = bot.send_message(tg_id, f"✅ Дубликаты не найдены. {SYS_TAG}")
                safe_auto_delete(bot, m, 6)
                bot.answer_callback_query(call.id)
                return

            # вытаскиваем сами файлы по этим id, чтобы показать их во viewer
            rows = get_files_by_ids(user.db_id, dupe_ids)

            if not rows:
                m = bot.send_message(tg_id, f"⚠️ Не удалось загрузить файлы-дубликаты. {SYS_TAG}")
                safe_auto_delete(bot, m, 7)
                bot.answer_callback_query(call.id)
                return

            # удаляем меню выбора критерия
            try:
                bot.delete_message(call.message.chat.id, call.message.message_id)
            except Exception:
                pass

            # короткое инфо-сообщение
            m = bot.send_message(
                tg_id,
                f"🔍 Найдено <b>{len(rows)}</b> лишних файлов-дубликатов. Открываю просмотр… {SYS_TAG}",
                parse_mode="HTML"
            )
            safe_auto_delete(bot, m, 7)

            # открываем отдельный viewer для дубликатов
            open_dupe_viewer(bot, user, rows)

        except Exception as e:
            logger.warning(f"[DUPE_SEARCH_ERROR] {e}")
            m = bot.send_message(tg_id, f"⚠️ Ошибка поиска дубликатов: {e} {SYS_TAG}")
            safe_auto_delete(bot, m, 7)

        bot.answer_callback_query(call.id)

    @bot.callback_query_handler(func=lambda c: c.data == "cancel_dupe_menu")
    def cb_cancel_dupe_menu(call):
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        bot.answer_callback_query(call.id)

    # --- dupe-viewer: навигация и удаление по одному ---
    @bot.callback_query_handler(func=lambda c: c.data in ("dupe_prev", "dupe_next", "dupe_pos", "dupe_delete_one"))
    def cb_dupe_nav(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)
        dv = getattr(user, "dupe_viewer", None) if user else None

        if not user or not dv or not dv.get("files"):
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг навигации/удаления в dupe-viewer
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        try:
            files = dv["files"]
            index = dv["index"]
            total = len(files)

            if total == 0:
                bot.answer_callback_query(call.id)
                return

            # ---------- DELETE ONE ----------
            if call.data == "dupe_delete_one":
                current = files.pop(index)

                try:
                    bulk_delete_by_ids(user.db_id, [current["id"]])
                except Exception as e:
                    logger.warning(f"[DUPE_DELETE_ONE_FAIL] {e}")

                # если после удаления пусто — закрываем viewer
                if not files:
                    try:
                        bot.delete_message(tg_id, dv["message_id"])
                    except Exception:
                        pass
                    user.dupe_viewer = None
                    refresh_ui_after_folder_change(bot, user, user.current_folder)
                    bot.answer_callback_query(call.id, "Удалено")
                    return

                # корректируем индекс
                if index >= len(files):
                    index = len(files) - 1

                dv["files"] = files
                dv["index"] = index

                current = files[index]
                kb = build_dupe_nav_keyboard(len(files), index)

                # Пытаемся изменить медиа → иначе FALLBACK
                try:
                    bot.edit_message_media(
                        chat_id=tg_id,
                        message_id=dv["message_id"],
                        media=as_input_media(
                            current["file_id"],
                            current["type"],
                            caption=f"🔍 Дубликат {index + 1}/{len(files)}\n{current['name']}"
                        )
                    )
                    bot.edit_message_reply_markup(
                        chat_id=tg_id,
                        message_id=dv["message_id"],
                        reply_markup=kb
                    )
                except Exception as e:
                    # === FALLBACK ===
                    try:
                        try:
                            bot.delete_message(tg_id, dv["message_id"])
                        except Exception:
                            pass

                        send_func = {
                            "photo": bot.send_photo,
                            "video": bot.send_video,
                            "video_note": bot.send_video,
                            "audio": bot.send_audio,
                        }.get(current["type"], bot.send_document)

                        msg = send_func(
                            tg_id,
                            current["file_id"],
                            caption=f"🔍 Дубликат {index + 1}/{len(files)}\n{current['name']}",
                            reply_markup=kb
                        )
                        dv["message_id"] = msg.message_id
                    except Exception as e2:
                        logger.warning(f"[DUPE_ONE_UPDATE_FAIL-FALLBACK] {e2}")

                bot.answer_callback_query(call.id, "Удалено")
                return

            # ---------- НАВИГАЦИЯ ----------
            if call.data == "dupe_prev" and index > 0:
                index -= 1
            elif call.data == "dupe_next" and index < total - 1:
                index += 1
            elif call.data == "dupe_pos":
                bot.answer_callback_query(call.id, f"{index + 1}/{total}")
                return

            dv["index"] = index
            current = files[index]
            kb = build_dupe_nav_keyboard(total, index)

            # Пытаемся сделать обычный edit_message_media
            try:
                bot.edit_message_media(
                    chat_id=tg_id,
                    message_id=dv["message_id"],
                    media=as_input_media(
                        current["file_id"],
                        current["type"],
                        caption=f"🔍 Дубликат {index + 1}/{total}\n{current['name']}"
                    )
                )
                bot.edit_message_reply_markup(
                    chat_id=tg_id,
                    message_id=dv["message_id"],
                    reply_markup=kb
                )

            except Exception as e:
                err = str(e).lower()

                # === ТЕЛЕГА ЗАПРЕТИЛА EDIT → FALLBACK ===
                if (
                    "media can't be edited" in err
                    or "message to edit not found" in err
                    or "media_invalid" in err
                    or "wrong file" in err
                ):
                    logger.warning(f"[DUPE_NAV_FALLBACK] {e}")

                    try:
                        # удаляем старое сообщение
                        try:
                            bot.delete_message(tg_id, dv["message_id"])
                        except Exception:
                            pass

                        # создаём новое
                        send_func = {
                            "photo": bot.send_photo,
                            "video": bot.send_video,
                            "video_note": bot.send_video,
                            "audio": bot.send_audio,
                        }.get(current["type"], bot.send_document)

                        msg = send_func(
                            tg_id,
                            current["file_id"],
                            caption=f"🔍 Дубликат {index + 1}/{total}\n{current['name']}",
                            reply_markup=kb
                        )
                        dv["message_id"] = msg.message_id

                    except Exception as e2:
                        logger.warning(f"[DUPE_NAV_RECREATE_FAIL] {e2}")

                else:
                    logger.warning(f"[DUPE_NAV_FAIL] {e}")

        except Exception as e:
            logger.warning(f"[DUPE_NAV_FAIL] {e}")

        bot.answer_callback_query(call.id)


    # --- dupe-viewer: удалить все ---
    @bot.callback_query_handler(func=lambda c: c.data == "dupe_delete_all")
    def cb_dupe_delete_all(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)
        dv = getattr(user, "dupe_viewer", None) if user else None

        if not user or not dv or not dv.get("files"):
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг массового удаления дубликатов
        if is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        try:
            ids = [f["id"] for f in dv["files"]]
            deleted = bulk_delete_by_ids(user.db_id, ids)

            try:
                bot.delete_message(tg_id, dv["message_id"])
            except Exception:
                pass
            user.dupe_viewer = None

            msg = bot.send_message(
                tg_id,
                f"🗑️ Удалено <b>{deleted}</b> дубликатов. {SYS_TAG}",
                parse_mode="HTML"
            )
            safe_auto_delete(bot, msg, 6)

            refresh_ui_after_folder_change(bot, user, user.current_folder)

        except Exception as e:
            logger.warning(f"[DUPE_DELETE_ALL_FAIL] {e}")
            msg = bot.send_message(tg_id, f"⚠️ Ошибка удаления дубликатов: {e} {SYS_TAG}")
            safe_auto_delete(bot, msg, 7)

        bot.answer_callback_query(call.id)

    # --- dupe-viewer: закрыть без удаления ---
    @bot.callback_query_handler(func=lambda c: c.data == "dupe_close")
    def cb_dupe_close(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)
        dv = getattr(user, "dupe_viewer", None) if user else None

        if user and dv and dv.get("message_id"):
            try:
                bot.delete_message(tg_id, dv["message_id"])
            except Exception:
                pass
            user.dupe_viewer = None

        bot.answer_callback_query(call.id)

    # ------------------- VIEWER NAVIGATION -------------------
    @bot.callback_query_handler(func=lambda c: c.data in (
        "media_prev", "media_next", "media_pos", "media_delete"
    ))
    def cb_nav(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user or not user.viewer:
            bot.answer_callback_query(call.id)
            return

        # анти-дребезг навигации
        if call.data in ("media_prev", "media_next", "media_pos") and is_user_locked(user):
            bot.answer_callback_query(call.id)
            return

        try:
            files = user.viewer["files"]
            index = user.viewer["index"]
            total = len(files)

            if total == 0:
                bot.answer_callback_query(call.id)
                return

            # ---------- старый файл (до смены индекса) ----------
            old_name, old_fid, old_type = files[index]

            # ---------- логика навигации ----------
            if call.data == "media_prev" and index > 0:
                index -= 1
            elif call.data == "media_next" and index < total - 1:
                index += 1
            elif call.data == "media_pos":
                bot.answer_callback_query(call.id, f"{index + 1}/{total}")
                return
            elif call.data == "media_delete":
                fname, fid, _ = files[index]
                user.pending_delete = {"fid": fid, "name": fname, "index": index}

                kb = InlineKeyboardMarkup()
                kb.add(
                    InlineKeyboardButton("❌ Отмена", callback_data="cancel_deletefile"),
                    InlineKeyboardButton("✅ Удалить", callback_data="confirm_deletefile")
                )
                bot.send_message(tg_id, f"Удалить файл «{fname}»?", reply_markup=kb)
                bot.answer_callback_query(call.id)
                return

            # сохраняем новый индекс
            user.viewer["index"] = index

            # ---------- новый файл ----------
            name, fid, new_type = files[index]
            kb = build_nav_keyboard(total, index, user)

            # =====================================================
            #    ⚠️ АНТИ-MEDIA_INVALID: тип сменился → пересоздаём
            # =====================================================
            if old_type != new_type:
                try:
                    try:
                        bot.delete_message(tg_id, user.viewer["message_id"])
                    except Exception:
                        pass

                    send_func = {
                        "photo": bot.send_photo,
                        "video": bot.send_video,
                        "video_note": bot.send_video,
                        "audio": bot.send_audio
                    }.get(new_type, bot.send_document)

                    msg = send_func(tg_id, fid, caption=name, reply_markup=kb)
                    user.viewer["message_id"] = msg.message_id

                except Exception as e:
                    logger.warning(f"[VIEWER_NAV_RECREATE_FAIL(type)] {e}")

                bot.answer_callback_query(call.id)
                return

            # =====================================================
            #     💡 Тип тот же → пытаемся edit_message_media
            # =====================================================
            try:
                bot.edit_message_media(
                    chat_id=tg_id,
                    message_id=user.viewer["message_id"],
                    media=as_input_media(fid, new_type, caption=name)
                )
                bot.edit_message_reply_markup(
                    chat_id=tg_id,
                    message_id=user.viewer["message_id"],
                    reply_markup=kb
                )

            except Exception as e:
                err = str(e).lower()
                # 👇 Телега запретила редактировать медиа или сообщение пропало
                if "message media can't be edited" in err or "message to edit not found" in err:
                    logger.debug(f"[VIEWER_NAV_FALLBACK] {e}")
                    try:
                        try:
                            bot.delete_message(tg_id, user.viewer["message_id"])
                        except Exception:
                            pass

                        send_func = {
                            "photo": bot.send_photo,
                            "video": bot.send_video,
                            "video_note": bot.send_video,
                            "audio": bot.send_audio
                        }.get(new_type, bot.send_document)

                        msg = send_func(tg_id, fid, caption=name, reply_markup=kb)
                        user.viewer["message_id"] = msg.message_id
                    except Exception as e2:
                        logger.warning(f"[VIEWER_NAV_RECREATE_FAIL(edit)] {e2}")
                else:
                    logger.warning(f"[VIEWER_NAV_FAIL] {e}")

        except Exception as e:
            logger.warning(f"[VIEWER_NAV_FAIL] {e}")

        bot.answer_callback_query(call.id)
        

    # ------------------- FILE DELETE CONFIRM -------------------
    @bot.callback_query_handler(func=lambda c: c.data in (
        "confirm_deletefile", "cancel_deletefile"
    ))
    def cb_confirm_deletefile(call):
        tg_id = call.from_user.id
        user = users.get(tg_id)

        if not user or not user.pending_delete:
            bot.answer_callback_query(call.id)
            return

        # удалить popup сообщение
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass

        # отмена
        if call.data == "cancel_deletefile":
            user.pending_delete = None
            msg = bot.send_message(tg_id, f"❎ Удаление файла отменено {SYS_TAG}")
            safe_auto_delete(bot, msg, 6)
            bot.answer_callback_query(call.id)
            return

        # подтверждение удаления
        try:
            info = user.pending_delete
            fid = info["fid"]
            idx = info["index"]

            delete_file(user.db_id, user.current_folder, fid)
            user.pending_delete = None

            files = get_files(user.db_id, user.current_folder)

            # если viewer уже нет → обновляем UI
            if not user.viewer or not user.viewer.get("message_id"):
                refresh_ui_after_folder_change(bot, user, user.current_folder)
                bot.answer_callback_query(call.id, "Удалено")
                return

            mid = user.viewer["message_id"]

            # если файлов нет → удаляем viewer
            if not files:
                try:
                    bot.delete_message(tg_id, mid)
                except Exception:
                    pass
                user.clear_viewer()
                refresh_ui_after_folder_change(bot, user, user.current_folder)
                bot.answer_callback_query(call.id, "Удалено")
                return

            # корректный новый индекс
            if idx >= len(files):
                idx = len(files) - 1

            user.viewer["files"] = files
            user.viewer["index"] = idx

            name, fid2, ftype2 = files[idx]
            kb = build_nav_keyboard(len(files), idx, user)

            try:
                bot.edit_message_media(
                    chat_id=tg_id,
                    message_id=mid,
                    media=as_input_media(fid2, ftype2, caption=name)
                )
                bot.edit_message_reply_markup(
                    chat_id=tg_id,
                    message_id=mid,
                    reply_markup=kb
                )
            except Exception as e:
                logger.warning(f"[DELETEFILE_VIEWER_UPDATE_FAIL] {e}")

            bot.answer_callback_query(call.id, "Удалено")

        except Exception as e:
            logger.warning(f"[DELETEFILE_ERROR] {e}")
            bot.answer_callback_query(call.id, "Ошибка")