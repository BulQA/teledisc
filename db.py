import os
import sqlite3
import logging
import random
import string
import time
from datetime import datetime

logger = logging.getLogger(__name__)
DB_NAME = os.path.join(os.path.dirname(__file__), "telediscDB")


def get_conn():
    abs_path = os.path.abspath(DB_NAME)
    logger.debug(f"Открытие соединения с БД: {abs_path}")
    # Таймаут 5 секунд для избежания ошибок "database is locked"
    return sqlite3.connect(DB_NAME, timeout=5, check_same_thread=False)

def init_db():
    conn = None
    try:
        conn = get_conn()
        cur = conn.cursor()

        # Пользователи
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER UNIQUE,
            username TEXT,
            personal_key TEXT,
            created_at TEXT
        )
        """)

        # 🔧 Проверка и добавление недостающего столбца personal_key
        cur.execute("PRAGMA table_info(users)")
        columns = [r[1] for r in cur.fetchall()]
        if "personal_key" not in columns:
            try:
                cur.execute("ALTER TABLE users ADD COLUMN personal_key TEXT;")
                logger.info("Поле personal_key добавлено в таблицу users.")
            except sqlite3.OperationalError:
                pass  # если уже добавлено

        # Папки
        cur.execute("""
        CREATE TABLE IF NOT EXISTS folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            name TEXT,
            parent_id INTEGER,
            created_at TEXT,
            FOREIGN KEY (user_id) REFERENCES users (id),
            FOREIGN KEY (parent_id) REFERENCES folders (id)
        )
        """)

        # Файлы
        cur.execute("""
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            folder_id INTEGER,
            file_id TEXT,
            file_name TEXT,
            file_type TEXT,
            created_at TEXT,
            FOREIGN KEY (user_id) REFERENCES users (id),
            FOREIGN KEY (folder_id) REFERENCES folders (id)
        )
        """)

        # Расшаренные папки
        cur.execute("""
        CREATE TABLE IF NOT EXISTS shared_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER,
            folder_id INTEGER,
            share_key TEXT UNIQUE,
            created_at TEXT,
            expires_at TEXT,
            FOREIGN KEY (owner_id) REFERENCES users(id),
            FOREIGN KEY (folder_id) REFERENCES folders(id)
        )
        """)

        # 🔧 Проверка и добавление недостающего столбца expires_at
        cur.execute("PRAGMA table_info(shared_folders)")
        share_cols = [r[1] for r in cur.fetchall()]
        if "expires_at" not in share_cols:
            try:
                cur.execute("ALTER TABLE shared_folders ADD COLUMN expires_at TEXT;")
                logger.info("Поле expires_at добавлено в таблицу shared_folders.")
            except sqlite3.OperationalError:
                pass  # если уже добавлено

        conn.commit()
        logger.info("Инициализация БД завершена.")

    except sqlite3.Error as e:
        logger.error(f"Ошибка при инициализации БД: {e}")
        raise

    finally:
        if conn:
            ensure_file_size_column()
            conn.close()

def ensure_file_size_column():
    try:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(files)")
            cols = [row[1] for row in cur.fetchall()]
            if "file_size" not in cols:
                cur.execute("ALTER TABLE files ADD COLUMN file_size INTEGER")
                conn.commit()
    except Exception as e:
        logger.warning(f"ensure_file_size_column: {e}")

def register_user(tg_id, username):
    """
    Регистрирует пользователя и возвращает персональный ключ.
    Генерация ключа перенесена в teledisc.py, чтобы исключить циклические импорты.
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT personal_key FROM users WHERE tg_id=?", (tg_id,))
        row = cur.fetchone()
        if row:
            return row[0]
        # Плейсхолдер для вставки — реальный ключ генерируется в teledisc.py
        cur.execute(
            "INSERT INTO users (tg_id, username, personal_key, created_at) VALUES (?, ?, ?, ?)",
            (tg_id, username, None, datetime.now().isoformat(timespec="seconds"))
        )
        conn.commit()
        return None  # создаётся без ключа, он обновляется позже

def set_personal_key(tg_id, key):
    """Сохраняет сгенерированный персональный ключ в БД."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE users SET personal_key=? WHERE tg_id=?", (key, tg_id))
        conn.commit()

def get_personal_key(tg_id):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT personal_key FROM users WHERE tg_id=?", (tg_id,))
        row = cur.fetchone()
        return row[0] if row else None

def get_user_id(tg_id):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id FROM users WHERE tg_id=?", (tg_id,))
        row = cur.fetchone()
        return row[0] if row else None

def create_folder(user_id, name, parent_id):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO folders (user_id, name, parent_id, created_at) VALUES (?, ?, ?, ?)",
            (user_id, name, parent_id, datetime.now().isoformat(timespec="seconds"))
        )
        conn.commit()

def get_folders_in_folder(user_id, parent_id):
    with get_conn() as conn:
        cur = conn.cursor()
        if parent_id is None:
            cur.execute(
                "SELECT id, name FROM folders WHERE user_id=? AND parent_id IS NULL ORDER BY name COLLATE NOCASE",
                (user_id,)
            )
        else:
            cur.execute(
                "SELECT id, name FROM folders WHERE user_id=? AND parent_id=? ORDER BY name COLLATE NOCASE",
                (user_id, parent_id)
            )
        return cur.fetchall()

def get_folder_by_name(user_id, parent_id, name):
    with get_conn() as conn:
        cur = conn.cursor()
        if parent_id is None:
            cur.execute(
                "SELECT id, name FROM folders WHERE user_id=? AND parent_id IS NULL AND name=?",
                (user_id, name)
            )
        else:
            cur.execute(
                "SELECT id, name FROM folders WHERE user_id=? AND parent_id=? AND name=?",
                (user_id, parent_id, name)
            )
        return cur.fetchone()

def get_parent_folder(user_id, folder_id):
    if folder_id is None:
        return None
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT parent_id FROM folders WHERE user_id=? AND id=?", (user_id, folder_id))
        row = cur.fetchone()
        return row[0] if row else None

def delete_folder_recursive(user_id, folder_id):
    """Безопасно удаляет папку и всё содержимое в одной транзакции."""
    try:
        with get_conn() as conn:
            cur = conn.cursor()

            def _delete(fid):
                cur.execute("DELETE FROM files WHERE user_id=? AND folder_id=?", (user_id, fid))
                cur.execute("SELECT id FROM folders WHERE user_id=? AND parent_id=?", (user_id, fid))
                for (cid,) in cur.fetchall():
                    _delete(cid)
                cur.execute("DELETE FROM folders WHERE user_id=? AND id=?", (user_id, fid))

            _delete(folder_id)
            conn.commit()
            logger.info(f"✅ Полное удаление папки {folder_id} завершено")
    except Exception as e:
        logger.error(f"delete_folder_recursive rollback due to {e}")
        raise

def save_file(user_id, folder_id, file_id, file_name, file_type, file_size=None):
    """Сохраняет файл с указанием размера (если доступен)."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO files (user_id, folder_id, file_id, file_name, file_type, file_size, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, folder_id, file_id, file_name, file_type, file_size, datetime.now().isoformat(timespec='seconds'))
        )
        conn.commit()

def get_files(user_id, folder_id):
    """Возвращает список (file_name, file_id, file_type) для корректной работы viewer."""
    with get_conn() as conn:
        cur = conn.cursor()
        if folder_id is None:
            cur.execute(
                "SELECT file_name, file_id, file_type FROM files WHERE user_id=? AND folder_id IS NULL ORDER BY created_at DESC",
                (user_id,)
            )
        else:
            cur.execute(
                "SELECT file_name, file_id, file_type FROM files WHERE user_id=? AND folder_id=? ORDER BY created_at DESC",
                (user_id, folder_id)
            )
        return cur.fetchall()

# --- FIX: корректное удаление одного файла с учётом NULL-папки
def delete_file(user_id, folder_id, file_id):
    with get_conn() as conn:
        cur = conn.cursor()
        if folder_id is None:
            cur.execute(
                "DELETE FROM files WHERE user_id=? AND folder_id IS NULL AND file_id=?",
                (user_id, file_id)
            )
        else:
            cur.execute(
                "DELETE FROM files WHERE user_id=? AND folder_id=? AND file_id=?",
                (user_id, folder_id, file_id)
            )
        conn.commit()

# --- Выбрать id файлов-дублей по имени (кроме MIN(id) в группе)
def get_dupe_ids_by_name(user_id: int, folder_id: int | None) -> list[int]:
    with get_conn() as conn:
        cur = conn.cursor()
        if folder_id is None:
            cur.execute("""
                WITH keep AS (
                  SELECT MIN(id) AS id_keep
                  FROM files
                  WHERE user_id=? AND folder_id IS NULL
                  GROUP BY file_name
                )
                SELECT f.id
                FROM files f
                LEFT JOIN keep k ON f.id = k.id_keep
                WHERE f.user_id=? AND f.folder_id IS NULL AND k.id_keep IS NULL
            """, (user_id, user_id))
        else:
            cur.execute("""
                WITH keep AS (
                  SELECT MIN(id) AS id_keep
                  FROM files
                  WHERE user_id=? AND folder_id=?
                  GROUP BY file_name
                )
                SELECT f.id
                FROM files f
                LEFT JOIN keep k ON f.id = k.id_keep
                WHERE f.user_id=? AND f.folder_id=? AND k.id_keep IS NULL
            """, (user_id, folder_id, user_id, folder_id))
        rows = cur.fetchall()
        return [r[0] for r in rows]


def get_dupe_ids_by_size(user_id: int, folder_id: int | None) -> list[int]:
    with get_conn() as conn:
        cur = conn.cursor()
        if folder_id is None:
            cur.execute("""
                WITH keep AS (
                  SELECT MIN(id) AS id_keep
                  FROM files
                  WHERE user_id=? AND folder_id IS NULL AND file_size IS NOT NULL
                  GROUP BY file_size
                )
                SELECT f.id
                FROM files f
                LEFT JOIN keep k ON f.id = k.id_keep
                WHERE f.user_id=? AND f.folder_id IS NULL AND f.file_size IS NOT NULL AND k.id_keep IS NULL
            """, (user_id, user_id))
        else:
            cur.execute("""
                WITH keep AS (
                  SELECT MIN(id) AS id_keep
                  FROM files
                  WHERE user_id=? AND folder_id=? AND file_size IS NOT NULL
                  GROUP BY file_size
                )
                SELECT f.id
                FROM files f
                LEFT JOIN keep k ON f.id = k.id_keep
                WHERE f.user_id=? AND f.folder_id=? AND f.file_size IS NOT NULL AND k.id_keep IS NULL
            """, (user_id, folder_id, user_id, folder_id))
        rows = cur.fetchall()
        return [r[0] for r in rows]

# --- Пакетное удаление по id

def bulk_delete_by_ids(user_id: int, ids: list[int]) -> int:
    if not ids:
        return 0
    with get_conn() as conn:
        cur = conn.cursor()
        CHUNK = 500  # безопасность против лимитов SQL
        deleted = 0
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i:i+CHUNK]
            qmarks = ",".join("?" * len(chunk))
            cur.execute(f"DELETE FROM files WHERE user_id=? AND id IN ({qmarks})", (user_id, *chunk))
            deleted += cur.rowcount
        conn.commit()
        return deleted


def copy_all_data(source_user_id, target_user_id):
    """Копирует все папки и файлы между пользователями с сохранением структуры."""
    with get_conn() as conn:
        cur = conn.cursor()

        # 1️⃣ Загружаем все папки исходного пользователя
        cur.execute("SELECT id, name, parent_id FROM folders WHERE user_id=?", (source_user_id,))
        folders = cur.fetchall()
        id_map = {}

        # 2️⃣ Копируем по слоям: сначала корни, потом дочерние
        remaining = folders.copy()
        while remaining:
            progress = False
            for f in remaining[:]:
                old_id, name, parent_id = f
                if parent_id is None or parent_id in id_map:
                    new_parent = id_map.get(parent_id)
                    cur.execute(
                        "INSERT INTO folders (user_id, name, parent_id, created_at) VALUES (?, ?, ?, datetime('now'))",
                        (target_user_id, name, new_parent)
                    )
                    id_map[old_id] = cur.lastrowid
                    remaining.remove(f)
                    progress = True

            if not progress:
                logging.warning("⚠️ copy_all_data: зацикливание — возможно, битая структура.")
                break

        # 3️⃣ Копируем файлы
        cur.execute("SELECT file_id, file_name, file_type, folder_id FROM files WHERE user_id=?", (source_user_id,))
        for file_id, file_name, file_type, folder_id in cur.fetchall():
            new_folder_id = id_map.get(folder_id)
            cur.execute(
                "INSERT INTO files (user_id, folder_id, file_id, file_name, file_type, created_at) "
                "VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (target_user_id, new_folder_id, file_id, file_name, file_type)
            )

        conn.commit()
        logging.info(f"✅ copy_all_data: скопировано {len(id_map)} папок и {cur.rowcount} файлов.")


def get_all_files_with_size(user_id: int, folder_id: int | None):
    """Возвращает все файлы с размерами в указанной папке (одним запросом)."""
    try:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT file_name, file_id, file_type, file_size
                FROM files
                WHERE user_id=? AND (folder_id IS ? OR folder_id=?) AND file_size IS NOT NULL
                ORDER BY file_size DESC, file_name COLLATE NOCASE
            """, (user_id, folder_id, folder_id))
            return cur.fetchall()
    except Exception as e:
        logger.error(f"get_all_files_with_size: {e}")
        return []


def bulk_save_files_with_progress(user_id: int, folder_id: int | None, items: list[tuple[str, dict]], progress_callback=None) -> int:
    """
    Массовое сохранение файлов с прогрессом и защитой от блокировок БД.
    ⚙️ Автоматически пропускает GIF-анимации, даже если они пришли как document.
    """
    saved = 0
    total = len(items)
    max_retries = 3

    try:
        with get_conn() as conn:
            cur = conn.cursor()
            for idx, (fid, info) in enumerate(items, start=1):
                # --- 🧱 АНТИ-GIF-ФИЛЬТР ---
                ftype = (info.get("type") or "").lower()
                fname = (info.get("name") or "").lower()
                if ftype == "gif" or fname.endswith(".gif"):
                    logger.debug(f"[SKIP GIF] {fname}")
                    continue

                for attempt in range(max_retries):
                    try:
                        cur.execute("""
                            INSERT INTO files (user_id, folder_id, file_id, file_name, file_type, file_size, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
                        """, (
                            user_id,
                            folder_id,
                            fid,
                            info.get("name"),
                            info.get("type"),
                            info.get("size")
                        ))
                        saved += 1
                        break
                    except sqlite3.OperationalError as e:
                        if "database is locked" in str(e).lower() and attempt < max_retries - 1:
                            time.sleep(0.25)
                            continue
                        logger.warning(f"[SKIP INSERT] {info.get('name')} — {e}")
                        break
                    except Exception as e:
                        logger.warning(f"[INSERT FAIL] {info.get('name')} — {e}")
                        break

                # --- Обновление прогресса ---
                if progress_callback:
                    try:
                        progress_callback(idx, total)
                    except Exception:
                        pass

            conn.commit()
    except Exception as e:
        logger.error(f"bulk_save_files_with_progress: {e}")

    return saved


def find_duplicates(user_id: int, folder_id: int | None, criterion: str = "name"):
    """
    Универсальный поиск дубликатов файлов.
    criterion: "name" — поиск по имени; "size" — поиск по размеру.
    Возвращает список:
        - [(file_name, count)] при criterion="name"
        - [(file_size, count)] при criterion="size"
    """
    if criterion not in ("name", "size"):
        raise ValueError("criterion must be 'name' or 'size'")

    field = "file_name" if criterion == "name" else "file_size"
    not_null = "AND file_size IS NOT NULL" if criterion == "size" else ""

    try:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(f"""
                SELECT {field}, COUNT(*) as cnt
                FROM files
                WHERE user_id=? AND (folder_id IS ? OR folder_id=?) {not_null}
                GROUP BY {field}
                HAVING cnt > 1
                ORDER BY cnt DESC, {field}
            """, (user_id, folder_id, folder_id))
            rows = cur.fetchall()
            return rows
    except Exception as e:
        logger.error(f"find_duplicates({criterion}): {e}")
        return []


def get_all_files(user_id: int, folder_id: int | None, include_size: bool = False):
    """
    Универсальная выборка файлов в папке.
    Если include_size=True — возвращает (file_name, file_id, file_type, file_size),
    иначе (file_name, file_id, file_type).
    """
    fields = "file_name, file_id, file_type, file_size" if include_size else "file_name, file_id, file_type"
    order = "ORDER BY file_size DESC, file_name COLLATE NOCASE" if include_size else "ORDER BY created_at DESC"

    try:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(f"""
                SELECT {fields}
                FROM files
                WHERE user_id=? AND (folder_id IS ? OR folder_id=?) 
                { 'AND file_size IS NOT NULL' if include_size else '' }
                {order}
            """, (user_id, folder_id, folder_id))
            return cur.fetchall()
    except Exception as e:
        logger.error(f"get_all_files(include_size={include_size}): {e}")
        return []

# --- SHARE SYSTEM ---

def create_share_key(owner_id: int, folder_id: int) -> str:
    """Создаёт временный ключ доступа к одной папке (12 часов)."""
    key = "share_" + ''.join(random.choices(string.ascii_letters + string.digits, k=10))
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO shared_folders (owner_id, folder_id, share_key, created_at, expires_at)
            VALUES (?, ?, ?, datetime('now'), datetime('now','+12 hours'))
        """, (owner_id, folder_id, key))
        conn.commit()
    return key


def get_share_info(share_key: str):
    """Возвращает (owner_id, folder_id, owner_tg, expired: bool) по ключу share_..."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT sf.owner_id, sf.folder_id, u.tg_id,
                   datetime(sf.expires_at) < datetime('now') AS expired
            FROM shared_folders sf
            JOIN users u ON u.id = sf.owner_id
            WHERE sf.share_key=?
        """, (share_key,))
        return cur.fetchone()


def cleanup_expired_shares() -> int:
    """Удаляет все просроченные share_ключи. Возвращает количество удалённых."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            DELETE FROM shared_folders
            WHERE expires_at IS NOT NULL
            AND datetime(expires_at) < datetime('now')
        """)
        deleted = cur.rowcount
        conn.commit()
    if deleted:
        logger.info(f"🧹 Очистка: удалено {deleted} просроченных share_ключей.")
    return deleted


def copy_single_folder(src_user_id: int, dst_user_id: int, folder_id: int):
    """Копирует только одну папку и её содержимое в корень получателя."""
    try:
        with get_conn() as conn:
            cur = conn.cursor()

            cur.execute("SELECT name FROM folders WHERE id=? AND user_id=?", (folder_id, src_user_id))
            row = cur.fetchone()
            if not row:
                return
            folder_name = row[0]

            # создаём папку в корне получателя
            cur.execute(
                "INSERT INTO folders (user_id, name, parent_id, created_at) VALUES (?, ?, NULL, datetime('now'))",
                (dst_user_id, folder_name)
            )
            new_folder_id = cur.lastrowid

            # копируем только файлы из этой папки (без подпапок)
            cur.execute("""
                SELECT file_id, file_name, file_type
                FROM files
                WHERE folder_id=? AND user_id=?
            """, (folder_id, src_user_id))
            for file_id, file_name, file_type in cur.fetchall():
                cur.execute("""
                    INSERT INTO files (user_id, folder_id, file_id, file_name, file_type, created_at)
                    VALUES (?, ?, ?, ?, ?, datetime('now'))
                """, (dst_user_id, new_folder_id, file_id, file_name, file_type))

            conn.commit()
            logger.info(f"✅ copy_single_folder: Папка {folder_name} скопирована пользователю {dst_user_id}")
    except Exception as e:
        logger.error(f"copy_single_folder: {e}")

def get_folder_name_safe(user_id: int, folder_id: int | None) -> str:
    """Возвращает имя папки по id или читаемый fallback.
    Используется viewer при отображении пустой папки.
    """
    if folder_id is None:
        return "Главная"
    try:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT name FROM folders WHERE id=? AND user_id=?", (folder_id, user_id))
            row = cur.fetchone()
            return row[0] if row and row[0] else f"#{folder_id}"
    except Exception as e:
        logger.warning(f"get_folder_name_safe: {e}")
        return f"#{folder_id}"

def get_files_by_ids(user_id: int, ids: list[int]):
    """Возвращает файлы по списку ID в правильном порядке (для дуал-вьювера)."""
    if not ids:
        return []

    try:
        with get_conn() as conn:
            cur = conn.cursor()
            qmarks = ",".join("?" * len(ids))
            cur.execute(
                f"""
                SELECT id, file_name, file_id, file_type
                FROM files
                WHERE user_id=? AND id IN ({qmarks})
                ORDER BY created_at DESC
                """,
                (user_id, *ids)
            )
            return cur.fetchall()
    except Exception as e:
        logger.error(f"get_files_by_ids: {e}")
        return []

def find_user_by_personal_key(key: str):
    """Возвращает (tg_id, db_id) владельца персонального ключа, либо None."""
    try:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT tg_id, id FROM users WHERE personal_key=?",
                (key,)
            )
            return cur.fetchone()
    except Exception as e:
        logger.error(f"find_user_by_personal_key: {e}")
        return None
