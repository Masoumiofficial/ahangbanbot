from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from bot import db
from bot import broadcast_queue
from bot.handlers import admin as admin_handlers
from telegram.error import RetryAfter


@pytest.mark.asyncio
async def test_sqlite_migration_enables_wal_and_preserves_existing_user_data(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "bot.db")
    await db.init_db()
    await db.upsert_user(1001, username="existing")
    await db.add_favorite(1001, 77, "Song", "Artist")

    async with db._connect() as connection:
        async with connection.execute("PRAGMA journal_mode") as cursor:
            assert (await cursor.fetchone())[0].lower() == "wal"
        async with connection.execute("SELECT username FROM users WHERE user_id=1001") as cursor:
            assert (await cursor.fetchone())[0] == "existing"
        async with connection.execute("SELECT song_id FROM favorites WHERE user_id=1001") as cursor:
            assert (await cursor.fetchone())[0] == 77

    # Re-running the additive schema setup is idempotent and keeps pre-existing tables/rows.
    await db.init_db()
    async with db._connect() as connection:
        async with connection.execute("SELECT COUNT(*) FROM favorites WHERE user_id=1001") as cursor:
            assert (await cursor.fetchone())[0] == 1
        async with connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='broadcast_jobs'"
        ) as cursor:
            assert await cursor.fetchone()


@pytest.mark.asyncio
async def test_legacy_broadcast_schema_with_confirmation_token_is_migrated_additively(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "legacy-token.db")
    async with aiosqlite.connect(db.DB_PATH) as connection:
        await connection.executescript("""
            CREATE TABLE broadcast_jobs (
                id INTEGER PRIMARY KEY,
                admin_chat_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                confirmation_token TEXT,
                status TEXT NOT NULL,
                total INTEGER NOT NULL DEFAULT 0,
                sent INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE broadcast_recipients (
                job_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                status TEXT NOT NULL
            );
            INSERT INTO broadcast_jobs
                (id,admin_chat_id,message,confirmation_token,status,total,created_at,updated_at)
                VALUES (7,9001,'Legacy campaign','legacy-preview','queued',1,10,11);
            INSERT INTO broadcast_jobs
                (id,admin_chat_id,message,confirmation_token,status,total,created_at,updated_at)
                VALUES (8,9001,'Duplicate legacy campaign','legacy-preview','completed',0,12,13);
            INSERT INTO broadcast_recipients (job_id,user_id,status)
                VALUES (7,1001,'queued');
        """)

    await db.init_db()

    async with db._connect() as connection:
        connection.row_factory = aiosqlite.Row
        async with connection.execute("SELECT * FROM broadcast_jobs WHERE id=7") as cursor:
            saved_job = dict(await cursor.fetchone())
        async with connection.execute("SELECT confirmation_token FROM broadcast_jobs WHERE id=8") as cursor:
            duplicate_token = (await cursor.fetchone())[0]
        async with connection.execute(
            "SELECT status,attempts,next_attempt_at FROM broadcast_recipients WHERE job_id=7 AND user_id=1001"
        ) as cursor:
            saved_recipient = dict(zip(("status", "attempts", "next_attempt_at"), await cursor.fetchone()))
        async with connection.execute("PRAGMA index_list('broadcast_jobs')") as cursor:
            job_indexes = {row[1]: bool(row[2]) for row in await cursor.fetchall()}
        async with connection.execute("PRAGMA index_list('broadcast_recipients')") as cursor:
            recipient_indexes = {row[1]: bool(row[2]) for row in await cursor.fetchall()}

    assert saved_job["confirmation_token"] == "legacy-preview"
    assert duplicate_token is None
    assert saved_job["status"] == "queued"
    assert saved_job["ambiguous"] == 0
    assert saved_recipient == {"status": "queued", "attempts": 0, "next_attempt_at": 0}
    assert job_indexes["idx_broadcast_jobs_confirmation_token"] is True
    assert recipient_indexes["idx_broadcast_recipients_job_user"] is True
    duplicate = await db.create_broadcast_job(9001, "Legacy campaign", confirmation_token="legacy-preview")
    assert duplicate["id"] == 7
    assert duplicate["duplicate"] is True


@pytest.mark.asyncio
async def test_legacy_queued_job_without_recipient_snapshot_is_not_replayed(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "legacy-no-audience.db")
    async with aiosqlite.connect(db.DB_PATH) as connection:
        await connection.executescript("""
            CREATE TABLE broadcast_jobs (
                id INTEGER PRIMARY KEY,
                admin_chat_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            INSERT INTO broadcast_jobs (id,admin_chat_id,message,status,created_at)
                VALUES (9,9002,'Unconfirmed legacy work','queued',10);
        """)

    await db.init_db()

    async with db._connect() as connection:
        async with connection.execute(
            "SELECT status,last_error,confirmation_token FROM broadcast_jobs WHERE id=9"
        ) as cursor:
            saved = await cursor.fetchone()
    assert saved[0] == "failed"
    assert saved[1] == "legacy_job_without_recipient_snapshot"
    assert saved[2] is None
    assert await db.claim_next_broadcast_job("new-worker") is None


@pytest.mark.asyncio
async def test_broadcast_creation_snapshots_nonblocked_users_and_is_idempotent(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "broadcast.db")
    await db.init_db()
    await db.upsert_user(1001)
    await db.upsert_user(1002)
    await db.set_blocked(1002, True)

    first, second = await __import__("asyncio").gather(
        db.create_broadcast_job(-10012345, "Hello", confirmation_token="preview-token"),
        db.create_broadcast_job(-10012345, "Hello", confirmation_token="preview-token"),
    )
    assert first["id"] == second["id"]
    assert first["total"] == second["total"] == 1
    assert first["duplicate"] != second["duplicate"]

    # Users who arrive later are not silently added to an already-confirmed campaign.
    await db.upsert_user(1003)
    async with db._connect() as connection:
        async with connection.execute(
            "SELECT user_id FROM broadcast_recipients WHERE job_id=? ORDER BY user_id",
            (first["id"],),
        ) as cursor:
            recipients = [row[0] for row in await cursor.fetchall()]
    assert recipients == [1001]


@pytest.mark.asyncio
async def test_durable_worker_sends_each_recipient_and_persists_terminal_counts(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "worker.db")
    monkeypatch.setattr(broadcast_queue, "BROADCAST_DELAY_SECONDS", 0)
    await db.init_db()
    await db.upsert_user(101)
    await db.upsert_user(102)
    job = await db.create_broadcast_job(9001, "A durable message", confirmation_token="confirm-1")
    token = "worker-one"
    claimed = await db.claim_next_broadcast_job(token)
    assert claimed and claimed["id"] == job["id"]

    bot = SimpleNamespace(send_message=AsyncMock(side_effect=[
        SimpleNamespace(message_id=11),
        SimpleNamespace(message_id=12),
        SimpleNamespace(message_id=13),
    ]))
    await broadcast_queue._process_claimed_job(SimpleNamespace(bot=bot), claimed, token)

    assert [call.kwargs["chat_id"] for call in bot.send_message.await_args_list] == [101, 102, 9001]
    async with db._connect() as connection:
        connection.row_factory = aiosqlite.Row
        async with connection.execute("SELECT * FROM broadcast_jobs WHERE id=?", (job["id"],)) as cursor:
            saved = dict(await cursor.fetchone())
        async with connection.execute(
            "SELECT status,COUNT(*) AS total FROM broadcast_recipients WHERE job_id=? GROUP BY status",
            (job["id"],),
        ) as cursor:
            recipient_states = {row["status"]: row["total"] for row in await cursor.fetchall()}
    assert saved["status"] == "completed"
    assert (saved["total"], saved["sent"], saved["failed"], saved["ambiguous"]) == (2, 2, 0, 0)
    assert recipient_states == {"sent": 2}


@pytest.mark.asyncio
async def test_ambiguous_telegram_outcome_is_never_replayed(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ambiguous.db")
    monkeypatch.setattr(broadcast_queue, "BROADCAST_DELAY_SECONDS", 0)
    await db.init_db()
    await db.upsert_user(202)
    job = await db.create_broadcast_job(9002, "Do not duplicate", confirmation_token="confirm-2")
    token = "worker-two"
    claimed = await db.claim_next_broadcast_job(token)
    bot = SimpleNamespace(send_message=AsyncMock(side_effect=[TimeoutError("response lost"), None]))

    await broadcast_queue._process_claimed_job(SimpleNamespace(bot=bot), claimed, token)

    assert bot.send_message.await_count == 2  # one recipient attempt, plus the admin summary
    assert bot.send_message.await_args_list[0].kwargs["chat_id"] == 202
    assert bot.send_message.await_args_list[1].kwargs["chat_id"] == 9002
    async with db._connect() as connection:
        async with connection.execute(
            "SELECT status,last_error FROM broadcast_recipients WHERE job_id=? AND user_id=202",
            (job["id"],),
        ) as cursor:
            recipient = await cursor.fetchone()
        async with connection.execute("SELECT status,ambiguous FROM broadcast_jobs WHERE id=?", (job["id"],)) as cursor:
            saved_job = await cursor.fetchone()
    assert recipient[0] == "ambiguous"
    assert recipient[1] == "timeouterror"
    assert saved_job[0] == "completed_with_warnings"
    assert saved_job[1] == 1
    assert await db.claim_next_broadcast_job("worker-three") is None


@pytest.mark.asyncio
async def test_expired_worker_lease_marks_inflight_send_ambiguous(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "lease.db")
    await db.init_db()
    await db.upsert_user(301)
    await db.upsert_user(302)
    job = await db.create_broadcast_job(9003, "Continue safely", confirmation_token="confirm-3")
    first_claim = await db.claim_next_broadcast_job("old-worker")
    recipient = await db.next_broadcast_recipient(job["id"], "old-worker")
    assert recipient["user_id"] == 301
    assert await db.mark_broadcast_recipient_sending(job["id"], 301, "old-worker")

    async with db._connect() as connection:
        await connection.execute("UPDATE broadcast_jobs SET locked_until=0 WHERE id=?", (job["id"],))
        await connection.commit()
    second_claim = await db.claim_next_broadcast_job("new-worker")

    assert first_claim and second_claim and second_claim["id"] == job["id"]
    async with db._connect() as connection:
        async with connection.execute(
            "SELECT status,last_error FROM broadcast_recipients WHERE job_id=? AND user_id=301",
            (job["id"],),
        ) as cursor:
            interrupted = await cursor.fetchone()
    assert interrupted[0] == "ambiguous"
    assert interrupted[1] == "worker_lease_expired"
    next_recipient = await db.next_broadcast_recipient(job["id"], "new-worker")
    assert next_recipient["user_id"] == 302


@pytest.mark.asyncio
async def test_releasing_a_worker_marks_inflight_recipient_ambiguous(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "release.db")
    await db.init_db()
    await db.upsert_user(351)
    job = await db.create_broadcast_job(9051, "Do not replay on shutdown", confirmation_token="release-token")
    await db.claim_next_broadcast_job("release-worker")
    recipient = await db.next_broadcast_recipient(job["id"], "release-worker")
    assert recipient and recipient["user_id"] == 351
    assert await db.mark_broadcast_recipient_sending(job["id"], 351, "release-worker")

    assert await db.release_broadcast_job(job["id"], "release-worker")
    async with db._connect() as connection:
        async with connection.execute(
            "SELECT status,last_error FROM broadcast_recipients WHERE job_id=? AND user_id=351",
            (job["id"],),
        ) as cursor:
            saved = await cursor.fetchone()
    assert saved[0] == "ambiguous"
    assert saved[1] == "worker_released_during_send"
    next_claim = await db.claim_next_broadcast_job("resumed-worker")
    assert next_claim and next_claim["id"] == job["id"]
    assert await db.next_broadcast_recipient(job["id"], "resumed-worker") is None


@pytest.mark.asyncio
async def test_telegram_retry_after_is_persisted_as_scheduled_retry(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "retry.db")
    await db.init_db()
    await db.upsert_user(401)
    job = await db.create_broadcast_job(9004, "Retry only on definitive 429", confirmation_token="confirm-4")
    token = "worker-four"
    claimed = await db.claim_next_broadcast_job(token)
    recipient = await db.next_broadcast_recipient(job["id"], token)
    bot = SimpleNamespace(send_message=AsyncMock(side_effect=RetryAfter(1)))

    outcome = await broadcast_queue._send_one(SimpleNamespace(bot=bot), claimed, recipient, token)

    assert outcome == "retry"
    async with db._connect() as connection:
        async with connection.execute(
            "SELECT status,attempts,next_attempt_at,last_error FROM broadcast_recipients WHERE job_id=? AND user_id=401",
            (job["id"],),
        ) as cursor:
            saved = await cursor.fetchone()
    assert saved[0] == "queued"
    assert saved[1] == 1
    assert saved[2] > 0
    assert saved[3] == "rate_limited_retry_scheduled"


@pytest.mark.asyncio
async def test_admin_confirmation_only_persists_job_and_returns_without_sending(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "admin-confirm.db")
    monkeypatch.setattr(admin_handlers, "is_admin", lambda _user_id: True)
    await db.init_db()
    await db.upsert_user(501)
    import time

    message = SimpleNamespace(reply_text=AsyncMock())
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=9500),
        effective_chat=SimpleNamespace(id=9500),
        effective_message=message,
    )
    context = SimpleNamespace(user_data={
        "broadcast_text": "Stored before the acknowledgement",
        "broadcast_confirmation_token": "admin-preview-token",
        "broadcast_created_at": time.time(),
    })

    await admin_handlers.broadcast_confirm_handler(update, context)

    message.reply_text.assert_awaited_once()
    assert "در صف پایدار" in message.reply_text.await_args.args[0]
    assert not context.user_data
    async with db._connect() as connection:
        connection.row_factory = aiosqlite.Row
        async with connection.execute("SELECT status,total FROM broadcast_jobs") as cursor:
            saved = await cursor.fetchone()
    assert dict(saved) == {"status": "queued", "total": 1}
