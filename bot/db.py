"""
SQLite محلی ربات: کاربران، تاریخچه، rate-limit و کش file_id تلگرام
"""
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

log = logging.getLogger("ahangban.db")

DB_PATH = Path(__file__).parent / "ahangban.db"
# Allow override via env
if os.getenv("AHANGBAN_DB_PATH"):
    DB_PATH = Path(os.getenv("AHANGBAN_DB_PATH"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    last_name TEXT,
    lang TEXT DEFAULT 'fa',
    created_at INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    blocked INTEGER DEFAULT 0,
    is_admin INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_users_last_seen
    ON users (last_seen DESC, user_id DESC);
CREATE INDEX IF NOT EXISTS idx_users_blocked_id
    ON users (blocked, user_id);

CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    query TEXT NOT NULL,
    results_count INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS favorites (
    user_id INTEGER NOT NULL,
    song_id INTEGER NOT NULL,
    song_title TEXT,
    artist TEXT,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, song_id)
);
CREATE INDEX IF NOT EXISTS idx_favorites_user_created
    ON favorites (user_id, created_at DESC, song_id DESC);
CREATE INDEX IF NOT EXISTS idx_favorites_song_likes
    ON favorites (song_id);

CREATE TABLE IF NOT EXISTS artist_follows (
    user_id INTEGER NOT NULL,
    term_id INTEGER NOT NULL,
    artist_name TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, term_id)
);
CREATE INDEX IF NOT EXISTS idx_artist_follows_user_created
    ON artist_follows (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_artist_follows_term_id
    ON artist_follows (term_id);

CREATE TABLE IF NOT EXISTS rate_limits (
    user_id INTEGER PRIMARY KEY,
    count INTEGER DEFAULT 0,
    window_start INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS file_cache (
    url TEXT PRIMARY KEY,
    file_id TEXT NOT NULL,
    file_unique_id TEXT,
    quality TEXT,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS stats_daily (
    date TEXT PRIMARY KEY,
    searches INTEGER DEFAULT 0,
    song_views INTEGER DEFAULT 0,
    artist_views INTEGER DEFAULT 0,
    users_active INTEGER DEFAULT 0
);

-- Durable Python-polling broadcasts. Recipient status is persisted before/after each
-- Telegram request so an interrupted send is never blindly replayed after a restart.
CREATE TABLE IF NOT EXISTS broadcast_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_chat_id INTEGER NOT NULL,
    message TEXT NOT NULL,
    confirmation_token TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    total INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    ambiguous INTEGER NOT NULL DEFAULT 0,
    locked_until INTEGER NOT NULL DEFAULT 0,
    lock_token TEXT,
    last_error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS broadcast_recipients (
    job_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (job_id, user_id)
);
"""

_BROADCAST_JOB_MIGRATIONS = {
    "admin_chat_id": "INTEGER NOT NULL DEFAULT 0",
    "message": "TEXT NOT NULL DEFAULT ''",
    "confirmation_token": "TEXT",
    # A legacy row with no delivery state must never be re-enqueued automatically.
    "status": "TEXT NOT NULL DEFAULT 'failed'",
    "total": "INTEGER NOT NULL DEFAULT 0",
    "sent": "INTEGER NOT NULL DEFAULT 0",
    "failed": "INTEGER NOT NULL DEFAULT 0",
    "ambiguous": "INTEGER NOT NULL DEFAULT 0",
    "locked_until": "INTEGER NOT NULL DEFAULT 0",
    "lock_token": "TEXT",
    "last_error": "TEXT",
    "created_at": "INTEGER NOT NULL DEFAULT 0",
    "updated_at": "INTEGER NOT NULL DEFAULT 0",
}
_BROADCAST_RECIPIENT_MIGRATIONS = {
    "status": "TEXT NOT NULL DEFAULT 'queued'",
    "attempts": "INTEGER NOT NULL DEFAULT 0",
    "next_attempt_at": "INTEGER NOT NULL DEFAULT 0",
    "last_error": "TEXT",
    "updated_at": "INTEGER NOT NULL DEFAULT 0",
}


async def _table_exists(connection, table_name: str) -> bool:
    async with connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ) as cursor:
        return await cursor.fetchone() is not None


async def _table_columns(connection, table_name: str) -> set[str]:
    # Table names are internal constants, not user input.
    async with connection.execute(f'PRAGMA table_info("{table_name}")') as cursor:
        return {str(row[1]) for row in await cursor.fetchall()}


async def _ensure_columns(connection, table_name: str, migrations: dict[str, str]) -> set[str]:
    columns = await _table_columns(connection, table_name)
    for column_name, definition in migrations.items():
        if column_name not in columns:
            await connection.execute(
                f'ALTER TABLE "{table_name}" ADD COLUMN "{column_name}" {definition}'
            )
            columns.add(column_name)
    return columns


async def _migrate_broadcast_schema(connection, *, had_legacy_jobs: bool, had_legacy_recipients: bool) -> None:
    """Add missing queue fields without discarding rows from an earlier local schema."""
    job_columns = await _table_columns(connection, "broadcast_jobs")
    if "id" not in job_columns:
        raise RuntimeError("legacy broadcast_jobs table is missing its required id column")
    job_columns = await _ensure_columns(connection, "broadcast_jobs", _BROADCAST_JOB_MIGRATIONS)

    recipient_columns = await _table_columns(connection, "broadcast_recipients")
    if not {"job_id", "user_id"}.issubset(recipient_columns):
        raise RuntimeError("legacy broadcast_recipients table is missing job_id or user_id")
    await _ensure_columns(connection, "broadcast_recipients", _BROADCAST_RECIPIENT_MIGRATIONS)

    if had_legacy_jobs and not had_legacy_recipients:
        # An older job without a persisted recipient snapshot is not safe to resume.
        await connection.execute(
            "UPDATE broadcast_jobs SET status='failed',locked_until=0,lock_token=NULL,"
            "last_error=COALESCE(last_error,'legacy_job_without_recipient_snapshot') "
            "WHERE status IN ('queued','running')"
        )

    # Repair pre-existing duplicate tokens before enforcing idempotency. Keep the lowest id;
    # the other historical jobs remain intact but no longer claim that token.
    await connection.execute(
        "UPDATE broadcast_jobs SET confirmation_token=NULL "
        "WHERE confirmation_token IS NOT NULL AND id NOT IN ("
        "SELECT MIN(id) FROM broadcast_jobs WHERE confirmation_token IS NOT NULL GROUP BY confirmation_token)"
    )
    await connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_broadcast_jobs_confirmation_token "
        "ON broadcast_jobs (confirmation_token)"
    )
    await connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_broadcast_jobs_status_lock "
        "ON broadcast_jobs (status, locked_until, id)"
    )
    await connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_broadcast_recipients_job_user "
        "ON broadcast_recipients (job_id, user_id)"
    )
    await connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_broadcast_recipients_job_status_due "
        "ON broadcast_recipients (job_id, status, next_attempt_at, user_id)"
    )


async def _open_db():
    """Open a consistently configured SQLite connection with a bounded lock wait."""
    connection = await aiosqlite.connect(DB_PATH, timeout=10)
    try:
        await connection.execute("PRAGMA busy_timeout=10000")
        await connection.execute("PRAGMA synchronous=FULL")
    except Exception:
        await connection.close()
        raise
    return connection


@asynccontextmanager
async def _connect():
    connection = await _open_db()
    try:
        yield connection
    finally:
        await connection.close()


async def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with _connect() as db:
        async with db.execute("PRAGMA journal_mode=WAL") as cursor:
            await cursor.fetchone()
        await db.execute("PRAGMA wal_autocheckpoint=1000")
        had_legacy_jobs = await _table_exists(db, "broadcast_jobs")
        had_legacy_recipients = await _table_exists(db, "broadcast_recipients")
        await db.executescript(SCHEMA)
        await db.execute("BEGIN IMMEDIATE")
        await _migrate_broadcast_schema(
            db,
            had_legacy_jobs=had_legacy_jobs,
            had_legacy_recipients=had_legacy_recipients,
        )
        await db.commit()
    log.info("DB initialized at %s", DB_PATH)

async def get_db():
    db = await _open_db()
    db.row_factory = aiosqlite.Row
    return db

# --- Users ---
async def upsert_user(user_id: int, username: str = "", first_name: str = "", last_name: str = "", is_admin: bool = False):
    now = int(time.time())
    async with _connect() as db:
        await db.execute("""
            INSERT INTO users (user_id, username, first_name, last_name, created_at, last_seen, is_admin)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name,
                last_name=excluded.last_name,
                last_seen=excluded.last_seen,
                is_admin=excluded.is_admin
        """, (user_id, username or "", first_name or "", last_name or "", now, now, 1 if is_admin else 0))
        await db.commit()

async def is_blocked(user_id: int) -> bool:
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT blocked FROM users WHERE user_id=?", (user_id,)) as cur:
            row = await cur.fetchone()
            return bool(row and row["blocked"])

async def set_blocked(user_id: int, blocked: bool):
    now = int(time.time())
    async with _connect() as db:
        await db.execute("""
            INSERT INTO users (user_id, created_at, last_seen, blocked)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET blocked=excluded.blocked
        """, (user_id, now, now, 1 if blocked else 0))
        await db.commit()

async def count_users(active_days: int = 7) -> dict:
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT COUNT(*) as c FROM users WHERE blocked=0") as cur:
            total = (await cur.fetchone())["c"]
        cutoff = int(time.time()) - active_days * 86400
        async with db.execute("SELECT COUNT(*) as c FROM users WHERE last_seen >= ? AND blocked=0", (cutoff,)) as cur:
            active = (await cur.fetchone())["c"]
        return {"total": total, "active_7d": active}

# --- Rate limit ---
async def check_rate_limit(user_id: int, limit_per_min: int = 20) -> bool:
    """Atomically enforce a per-user sliding window across concurrent bot updates."""
    now = int(time.time())
    window = 60
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        # Serialize the read/modify/write so two simultaneous updates cannot both pass the limit.
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT count, window_start FROM rate_limits WHERE user_id=?", (user_id,)) as cur:
            row = await cur.fetchone()
        if not row:
            await db.execute("INSERT INTO rate_limits (user_id, count, window_start) VALUES (?, 1, ?)", (user_id, now))
            await db.commit()
            return True
        if now - int(row["window_start"]) >= window:
            await db.execute("UPDATE rate_limits SET count=1, window_start=? WHERE user_id=?", (now, user_id))
            await db.commit()
            return True
        if int(row["count"]) >= limit_per_min:
            await db.rollback()
            return False
        await db.execute("UPDATE rate_limits SET count=count+1 WHERE user_id=?", (user_id,))
        await db.commit()
        return True

# --- Searches ---
async def log_search(user_id: int, query: str, results_count: int = 0):
    async with _connect() as db:
        await db.execute("INSERT INTO searches (user_id, query, results_count, created_at) VALUES (?, ?, ?, ?)",
                         (user_id, query, results_count, int(time.time())))
        await db.commit()

async def recent_searches(user_id: int, limit: int = 5) -> list[str]:
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT query FROM searches WHERE user_id=? ORDER BY created_at DESC LIMIT ?", (user_id, limit)) as cur:
            rows = await cur.fetchall()
            return [r["query"] for r in rows]

# --- Song likes / personal favorites ---
async def add_favorite(user_id: int, song_id: int, title: str = "", artist: str = "") -> bool:
    if int(user_id) <= 0 or int(song_id) <= 0:
        return False
    try:
        async with _connect() as db:
            cursor = await db.execute(
                "INSERT OR IGNORE INTO favorites (user_id, song_id, song_title, artist, created_at) VALUES (?, ?, ?, ?, ?)",
                (int(user_id), int(song_id), str(title or "")[:250], str(artist or "")[:250], int(time.time())),
            )
            await db.commit()
            return cursor.rowcount == 1
    except aiosqlite.Error:
        log.exception("could not add song favorite")
        return False

async def toggle_favorite(user_id: int, song_id: int, title: str = "", artist: str = "") -> tuple[bool, int]:
    """Atomically toggle one user's like and return (liked_by_user, total_likes)."""
    if int(user_id) <= 0 or int(song_id) <= 0:
        return False, 0
    async with _connect() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT 1 FROM favorites WHERE user_id=? AND song_id=?", (int(user_id), int(song_id))) as cur:
            exists = await cur.fetchone() is not None
        if exists:
            await db.execute("DELETE FROM favorites WHERE user_id=? AND song_id=?", (int(user_id), int(song_id)))
            liked = False
        else:
            await db.execute(
                "INSERT OR IGNORE INTO favorites (user_id, song_id, song_title, artist, created_at) VALUES (?, ?, ?, ?, ?)",
                (int(user_id), int(song_id), str(title or "")[:250], str(artist or "")[:250], int(time.time())),
            )
            liked = True
        async with db.execute("SELECT COUNT(*) FROM favorites WHERE song_id=?", (int(song_id),)) as cur:
            row = await cur.fetchone()
            likes = int(row[0] or 0)
        await db.commit()
        return liked, likes

async def remove_favorite(user_id: int, song_id: int) -> bool:
    if int(user_id) <= 0 or int(song_id) <= 0:
        return False
    async with _connect() as db:
        cursor = await db.execute("DELETE FROM favorites WHERE user_id=? AND song_id=?", (int(user_id), int(song_id)))
        await db.commit()
        return cursor.rowcount > 0

async def list_favorites(user_id: int, limit: int = 20) -> list[dict]:
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT song_id, song_title, artist FROM favorites WHERE user_id=? ORDER BY created_at DESC, song_id DESC LIMIT ?",
            (int(user_id), max(1, min(100, int(limit)))),
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

async def list_favorites_page(user_id: int, page: int = 1, per_page: int = 8) -> dict:
    page = max(1, min(1000000, int(page)))
    per_page = max(1, min(20, int(per_page)))
    offset = (page - 1) * per_page
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT COUNT(*) AS total FROM favorites WHERE user_id=?", (int(user_id),)) as cur:
            total = int((await cur.fetchone())["total"] or 0)
        async with db.execute(
            "SELECT song_id, song_title, artist FROM favorites WHERE user_id=? ORDER BY created_at DESC, song_id DESC LIMIT ? OFFSET ?",
            (int(user_id), per_page, offset),
        ) as cur:
            rows = await cur.fetchall()
    return {"results": [dict(row) for row in rows], "total": total, "page": page, "per_page": per_page}

async def favorite_state(user_id: int, song_id: int) -> tuple[bool, int]:
    async with _connect() as db, db.execute(
        "SELECT EXISTS(SELECT 1 FROM favorites WHERE user_id=? AND song_id=?) AS liked, "
        "(SELECT COUNT(*) FROM favorites WHERE song_id=?) AS likes",
        (int(user_id), int(song_id), int(song_id)),
    ) as cur:
        row = await cur.fetchone()
        return bool(row[0]), int(row[1] or 0)

async def is_favorite(user_id: int, song_id: int) -> bool:
    liked, _ = await favorite_state(user_id, song_id)
    return liked

# --- Artist follows ---
async def add_artist_follow(user_id: int, term_id: int, artist_name: str = "") -> bool:
    if int(user_id) <= 0 or int(term_id) <= 0:
        return False
    try:
        async with _connect() as db:
            cursor = await db.execute(
                "INSERT OR IGNORE INTO artist_follows (user_id, term_id, artist_name, created_at) VALUES (?, ?, ?, ?)",
                (int(user_id), int(term_id), str(artist_name or "")[:250], int(time.time())),
            )
            await db.commit()
            return cursor.rowcount == 1
    except aiosqlite.Error:
        log.exception("could not follow artist")
        return False

async def toggle_artist_follow(user_id: int, term_id: int, artist_name: str = "") -> tuple[bool, int]:
    """Atomically toggle a follow and return (followed_by_user, follower_count)."""
    if int(user_id) <= 0 or int(term_id) <= 0:
        return False, 0
    async with _connect() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT 1 FROM artist_follows WHERE user_id=? AND term_id=?", (int(user_id), int(term_id))) as cur:
            exists = await cur.fetchone() is not None
        if exists:
            await db.execute("DELETE FROM artist_follows WHERE user_id=? AND term_id=?", (int(user_id), int(term_id)))
            followed = False
        else:
            await db.execute(
                "INSERT OR IGNORE INTO artist_follows (user_id, term_id, artist_name, created_at) VALUES (?, ?, ?, ?)",
                (int(user_id), int(term_id), str(artist_name or "")[:250], int(time.time())),
            )
            followed = True
        async with db.execute("SELECT COUNT(*) FROM artist_follows WHERE term_id=?", (int(term_id),)) as cur:
            row = await cur.fetchone()
            followers = int(row[0] or 0)
        await db.commit()
        return followed, followers

async def remove_artist_follow(user_id: int, term_id: int) -> bool:
    if int(user_id) <= 0 or int(term_id) <= 0:
        return False
    async with _connect() as db:
        cursor = await db.execute("DELETE FROM artist_follows WHERE user_id=? AND term_id=?", (int(user_id), int(term_id)))
        await db.commit()
        return cursor.rowcount > 0

async def is_artist_followed(user_id: int, term_id: int) -> bool:
    async with _connect() as db, db.execute(
        "SELECT 1 FROM artist_follows WHERE user_id=? AND term_id=?",
        (int(user_id), int(term_id)),
    ) as cur:
        return (await cur.fetchone()) is not None

async def count_artist_followers(term_id: int) -> int:
    async with _connect() as db, db.execute(
        "SELECT COUNT(*) FROM artist_follows WHERE term_id=?",
        (int(term_id),),
    ) as cur:
        row = await cur.fetchone()
        return int(row[0] or 0)

async def list_artist_follows_page(user_id: int, page: int = 1, per_page: int = 8) -> dict:
    page = max(1, min(1000000, int(page)))
    per_page = max(1, min(20, int(per_page)))
    offset = (page - 1) * per_page
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT COUNT(*) AS total FROM artist_follows WHERE user_id=?", (int(user_id),)) as cur:
            total = int((await cur.fetchone())["total"] or 0)
        async with db.execute(
            "SELECT term_id, artist_name FROM artist_follows WHERE user_id=? ORDER BY created_at DESC, term_id DESC LIMIT ? OFFSET ?",
            (int(user_id), per_page, offset),
        ) as cur:
            rows = await cur.fetchall()
    return {"results": [dict(row) for row in rows], "total": total, "page": page, "per_page": per_page}

async def list_users_page(page: int = 1, per_page: int = 10) -> dict:
    """Return Telegram user IDs and moderation status for the admin-only user browser."""
    page = max(1, min(1000000, int(page)))
    per_page = max(1, min(20, int(per_page)))
    offset = (page - 1) * per_page
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT COUNT(*) AS total FROM users") as cur:
            total = int((await cur.fetchone())["total"] or 0)
        async with db.execute(
            "SELECT user_id, username, first_name, last_name, blocked, is_admin, last_seen "
            "FROM users ORDER BY last_seen DESC, user_id DESC LIMIT ? OFFSET ?",
            (per_page, offset),
        ) as cur:
            rows = await cur.fetchall()
    return {"results": [dict(row) for row in rows], "total": total, "page": page, "per_page": per_page}

# --- File cache (Telegram file_id for same URL) ---
async def get_file_id(url: str) -> str | None:
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT file_id FROM file_cache WHERE url=?", (url,)) as cur:
            row = await cur.fetchone()
            return row["file_id"] if row else None

async def set_file_id(url: str, file_id: str, quality: str = "", unique_id: str = ""):
    async with _connect() as db:
        await db.execute("INSERT OR REPLACE INTO file_cache (url, file_id, file_unique_id, quality, created_at) VALUES (?, ?, ?, ?, ?)",
                         (url, file_id, unique_id, quality, int(time.time())))
        await db.commit()

# --- Stats ---
async def increment_stat(field: str):
    # field: searches, song_views, artist_views
    allowed = {"searches", "song_views", "artist_views"}
    if field not in allowed:
        return
    today = time.strftime("%Y-%m-%d")
    async with _connect() as db:
        await db.execute(f"INSERT INTO stats_daily (date, {field}) VALUES (?, 1) ON CONFLICT(date) DO UPDATE SET {field}={field}+1", (today,))
        await db.commit()

async def get_stats() -> dict:
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT SUM(searches) as s, SUM(song_views) as sv, SUM(artist_views) as av FROM stats_daily") as cur:
            row = await cur.fetchone()
            return {
                "searches_total": row["s"] or 0,
                "song_views_total": row["sv"] or 0,
                "artist_views_total": row["av"] or 0,
            }


async def check_database() -> bool:
    """Run a minimal read-only readiness query without exposing DB details."""
    async with _connect() as connection:
        async with connection.execute("SELECT 1") as cursor:
            row = await cursor.fetchone()
            return bool(row and int(row[0]) == 1)


async def create_broadcast_job(
    admin_chat_id: int,
    message: str,
    *,
    confirmation_token: str = "",
    retention_days: int = 90,
) -> dict:
    """Persist a broadcast and snapshot its eligible audience in one SQLite transaction."""
    try:
        chat_id = int(admin_chat_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("admin chat id must be an integer") from exc
    text = str(message or "")[:3200]
    token = str(confirmation_token or "")[:100]
    if chat_id == 0 or not text.strip():
        raise ValueError("broadcast requires a non-zero chat id and non-empty text")

    now = int(time.time())
    retention_cutoff = now - max(1, min(3650, int(retention_days))) * 86400
    async with _connect() as connection:
        connection.row_factory = aiosqlite.Row
        await connection.execute("BEGIN IMMEDIATE")
        # A repeated callback for the same preview returns its first job instead of creating
        # a second campaign. The unique token is local, opaque, and contains no user secret.
        if token:
            async with connection.execute(
                "SELECT id,admin_chat_id,message,total,status FROM broadcast_jobs WHERE confirmation_token=?",
                (token,),
            ) as existing_cursor:
                existing = await existing_cursor.fetchone()
            if existing:
                if int(existing["admin_chat_id"]) != chat_id or existing["message"] != text:
                    await connection.rollback()
                    raise ValueError("broadcast confirmation token does not match its preview")
                await connection.commit()
                return {
                    "id": int(existing["id"]),
                    "admin_chat_id": chat_id,
                    "total": int(existing["total"] or 0),
                    "status": str(existing["status"]),
                    "duplicate": True,
                }

        # New broadcast data is retained for 90 days by default; active jobs are never pruned.
        await connection.execute(
            "DELETE FROM broadcast_recipients WHERE job_id IN "
            "(SELECT id FROM broadcast_jobs WHERE status IN ('completed','completed_with_warnings','failed') AND updated_at < ?)",
            (retention_cutoff,),
        )
        await connection.execute(
            "DELETE FROM broadcast_jobs WHERE status IN ('completed','completed_with_warnings','failed') AND updated_at < ?",
            (retention_cutoff,),
        )
        cursor = await connection.execute(
            "INSERT INTO broadcast_jobs (admin_chat_id,message,confirmation_token,status,total,created_at,updated_at) "
            "VALUES (?,?,?,'queued',0,?,?)",
            (chat_id, text, token or None, now, now),
        )
        job_id = int(cursor.lastrowid)
        await connection.execute(
            "INSERT INTO broadcast_recipients (job_id,user_id,status,attempts,next_attempt_at,last_error,updated_at) "
            "SELECT ?,user_id,'queued',0,0,NULL,? FROM users WHERE blocked=0 AND user_id>0",
            (job_id, now),
        )
        async with connection.execute(
            "SELECT COUNT(*) FROM broadcast_recipients WHERE job_id=?",
            (job_id,),
        ) as count_cursor:
            total = int((await count_cursor.fetchone())[0] or 0)
        await connection.execute("UPDATE broadcast_jobs SET total=? WHERE id=?", (total, job_id))
        await connection.commit()
    return {"id": job_id, "admin_chat_id": chat_id, "total": total, "status": "queued", "duplicate": False}


async def claim_next_broadcast_job(worker_token: str, lease_seconds: int = 120) -> dict | None:
    """Atomically claim one ready job; expired in-flight requests become ambiguous, never replayed."""
    now = int(time.time())
    lease_until = now + max(15, min(600, int(lease_seconds)))
    async with _connect() as connection:
        connection.row_factory = aiosqlite.Row
        await connection.execute("BEGIN IMMEDIATE")
        async with connection.execute(
            "SELECT id,admin_chat_id,message,status FROM broadcast_jobs "
            "WHERE status IN ('queued','running') AND locked_until<=? ORDER BY id LIMIT 1",
            (now,),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            await connection.commit()
            return None
        job_id = int(row["id"])
        if row["status"] == "running":
            await connection.execute(
                "UPDATE broadcast_recipients SET status='ambiguous',last_error='worker_lease_expired',updated_at=? "
                "WHERE job_id=? AND status='sending'",
                (now, job_id),
            )
        await connection.execute(
            "UPDATE broadcast_jobs SET status='running',locked_until=?,lock_token=?,updated_at=? WHERE id=?",
            (lease_until, str(worker_token), now, job_id),
        )
        await connection.commit()
    return dict(row)


async def renew_broadcast_job(job_id: int, worker_token: str, lease_seconds: int = 120) -> bool:
    now = int(time.time())
    lease_until = now + max(15, min(600, int(lease_seconds)))
    async with _connect() as connection:
        cursor = await connection.execute(
            "UPDATE broadcast_jobs SET locked_until=?,updated_at=? "
            "WHERE id=? AND status='running' AND lock_token=?",
            (lease_until, now, int(job_id), str(worker_token)),
        )
        await connection.commit()
        return cursor.rowcount == 1


async def next_broadcast_recipient(job_id: int, worker_token: str) -> dict | None:
    now = int(time.time())
    async with _connect() as connection:
        connection.row_factory = aiosqlite.Row
        async with connection.execute(
            "SELECT recipient.user_id,recipient.attempts FROM broadcast_recipients AS recipient "
            "JOIN broadcast_jobs AS job ON job.id=recipient.job_id "
            "WHERE recipient.job_id=? AND recipient.status='queued' AND recipient.next_attempt_at<=? "
            "AND job.status='running' AND job.lock_token=? AND job.locked_until>? "
            "ORDER BY recipient.user_id LIMIT 1",
            (int(job_id), now, str(worker_token), now),
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def mark_broadcast_recipient_sending(job_id: int, user_id: int, worker_token: str) -> bool:
    now = int(time.time())
    async with _connect() as connection:
        cursor = await connection.execute(
            "UPDATE broadcast_recipients SET status='sending',attempts=attempts+1,last_error=NULL,updated_at=? "
            "WHERE job_id=? AND user_id=? AND status='queued' AND next_attempt_at<=? "
            "AND EXISTS (SELECT 1 FROM broadcast_jobs WHERE id=? AND status='running' AND lock_token=? AND locked_until>?)",
            (now, int(job_id), int(user_id), now, int(job_id), str(worker_token), now),
        )
        await connection.commit()
        return cursor.rowcount == 1


async def set_broadcast_recipient_result(
    job_id: int,
    user_id: int,
    worker_token: str,
    *,
    status: str,
    error_code: str = "",
    next_attempt_at: int = 0,
) -> bool:
    allowed = {"queued", "sent", "failed", "ambiguous"}
    if status not in allowed:
        raise ValueError("invalid broadcast recipient status")
    safe_error = "".join(char for char in str(error_code or "")[:100] if char.isalnum() or char in "_-.")
    now = int(time.time())
    async with _connect() as connection:
        cursor = await connection.execute(
            "UPDATE broadcast_recipients SET status=?,last_error=?,next_attempt_at=?,updated_at=? "
            "WHERE job_id=? AND user_id=? AND status='sending' "
            "AND EXISTS (SELECT 1 FROM broadcast_jobs WHERE id=? AND status='running' AND lock_token=?)",
            (status, safe_error or None, max(0, int(next_attempt_at)), now, int(job_id), int(user_id), int(job_id), str(worker_token)),
        )
        await connection.commit()
        return cursor.rowcount == 1


async def finalize_broadcast_job(job_id: int, worker_token: str) -> dict | None:
    """Complete a job, defer scheduled retries, or report that the caller should keep draining."""
    now = int(time.time())
    async with _connect() as connection:
        connection.row_factory = aiosqlite.Row
        await connection.execute("BEGIN IMMEDIATE")
        async with connection.execute(
            "SELECT id,admin_chat_id,status,lock_token FROM broadcast_jobs WHERE id=?",
            (int(job_id),),
        ) as cursor:
            job = await cursor.fetchone()
        if not job or job["status"] != "running" or job["lock_token"] != str(worker_token):
            await connection.rollback()
            return None

        # A worker reaching finalization with a still-sending row cannot prove delivery.
        await connection.execute(
            "UPDATE broadcast_recipients SET status='ambiguous',last_error='send_outcome_unknown',updated_at=? "
            "WHERE job_id=? AND status='sending'",
            (now, int(job_id)),
        )
        async with connection.execute(
            "SELECT status,COUNT(*) AS total,MIN(next_attempt_at) AS next_attempt "
            "FROM broadcast_recipients WHERE job_id=? GROUP BY status",
            (int(job_id),),
        ) as cursor:
            grouped = await cursor.fetchall()
        counts = {str(row["status"]): int(row["total"] or 0) for row in grouped}
        pending = counts.get("queued", 0)
        if pending:
            next_attempt = min(
                int(row["next_attempt"] or 0)
                for row in grouped
                if row["status"] == "queued"
            )
            if next_attempt > now:
                await connection.execute(
                    "UPDATE broadcast_jobs SET status='queued',locked_until=?,lock_token=NULL,updated_at=? WHERE id=?",
                    (next_attempt, now, int(job_id)),
                )
                await connection.commit()
                return {"id": int(job_id), "status": "deferred", "next_attempt_at": next_attempt}
            await connection.commit()
            return {"id": int(job_id), "status": "continue"}

        sent = counts.get("sent", 0)
        failed = counts.get("failed", 0)
        ambiguous = counts.get("ambiguous", 0)
        terminal_status = "completed_with_warnings" if failed or ambiguous else "completed"
        total = sum(counts.values())
        await connection.execute(
            "UPDATE broadcast_jobs SET status=?,total=?,sent=?,failed=?,ambiguous=?,locked_until=0,lock_token=NULL,updated_at=? WHERE id=?",
            (terminal_status, total, sent, failed, ambiguous, now, int(job_id)),
        )
        await connection.commit()
        return {
            "id": int(job_id),
            "admin_chat_id": int(job["admin_chat_id"]),
            "status": terminal_status,
            "total": total,
            "sent": sent,
            "failed": failed,
            "ambiguous": ambiguous,
        }


async def stop_broadcast_job(job_id: int, worker_token: str, *, error_code: str) -> dict | None:
    """Stop after a global Telegram configuration error; preserve unattempted recipients for review."""
    safe_error = "".join(char for char in str(error_code or "")[:100] if char.isalnum() or char in "_-.")
    now = int(time.time())
    async with _connect() as connection:
        connection.row_factory = aiosqlite.Row
        await connection.execute("BEGIN IMMEDIATE")
        async with connection.execute(
            "SELECT id,admin_chat_id FROM broadcast_jobs WHERE id=? AND status='running' AND lock_token=?",
            (int(job_id), str(worker_token)),
        ) as cursor:
            job = await cursor.fetchone()
        if not job:
            await connection.rollback()
            return None
        await connection.execute(
            "UPDATE broadcast_recipients SET status='ambiguous',last_error='send_outcome_unknown',updated_at=? "
            "WHERE job_id=? AND status='sending'",
            (now, int(job_id)),
        )
        async with connection.execute(
            "SELECT status,COUNT(*) AS total FROM broadcast_recipients WHERE job_id=? GROUP BY status",
            (int(job_id),),
        ) as cursor:
            grouped = await cursor.fetchall()
        counts = {str(row["status"]): int(row["total"] or 0) for row in grouped}
        sent = counts.get("sent", 0)
        failed = counts.get("failed", 0)
        ambiguous = counts.get("ambiguous", 0)
        total = sum(counts.values())
        pending = counts.get("queued", 0)
        await connection.execute(
            "UPDATE broadcast_jobs SET status='failed',total=?,sent=?,failed=?,ambiguous=?,last_error=?,locked_until=0,lock_token=NULL,updated_at=? WHERE id=?",
            (total, sent, failed, ambiguous, safe_error or "telegram_error", now, int(job_id)),
        )
        await connection.commit()
        return {
            "id": int(job_id),
            "admin_chat_id": int(job["admin_chat_id"]),
            "status": "failed",
            "total": total,
            "sent": sent,
            "failed": failed,
            "ambiguous": ambiguous,
            "pending": pending,
        }


async def release_broadcast_job(job_id: int, worker_token: str) -> bool:
    now = int(time.time())
    async with _connect() as connection:
        await connection.execute("BEGIN IMMEDIATE")
        await connection.execute(
            "UPDATE broadcast_recipients SET status='ambiguous',last_error='worker_released_during_send',updated_at=? "
            "WHERE job_id=? AND status='sending' AND EXISTS ("
            "SELECT 1 FROM broadcast_jobs WHERE id=? AND status='running' AND lock_token=?)",
            (now, int(job_id), int(job_id), str(worker_token)),
        )
        cursor = await connection.execute(
            "UPDATE broadcast_jobs SET status='queued',locked_until=0,lock_token=NULL,updated_at=? "
            "WHERE id=? AND status='running' AND lock_token=?",
            (now, int(job_id), str(worker_token)),
        )
        await connection.commit()
        return cursor.rowcount == 1
