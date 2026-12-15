"""Durable, ambiguity-safe Python broadcast worker backed by the local SQLite database."""

from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from datetime import timedelta

from telegram.error import BadRequest, Forbidden, InvalidToken, RetryAfter, TelegramError

from . import db

log = logging.getLogger("ahangban.broadcast")

LEASE_SECONDS = 120
POLL_INTERVAL_SECONDS = 1.0
MAX_RATE_LIMIT_RETRIES = 5
MAX_RETRY_AFTER_SECONDS = 300
BROADCAST_DELAY_SECONDS = 0.05


def _retry_after_seconds(value: object) -> int:
    if isinstance(value, timedelta):
        seconds = value.total_seconds()
    else:
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            seconds = 1.0
    return max(1, min(MAX_RETRY_AFTER_SECONDS, math.ceil(seconds)))


def _summary_text(job: dict) -> str:
    status = job.get("status")
    if status == "completed":
        headline = "✅ ارسال همگانی پایان یافت"
    elif status == "failed":
        headline = "⛔ ارسال همگانی به‌دلیل خطای پیکربندی متوقف شد"
    else:
        headline = "⚠️ ارسال همگانی با موارد نیازمند بررسی پایان یافت"
    result = (
        f"{headline}\n"
        f"شناسهٔ ارسال: {int(job.get('id') or 0)}\n"
        f"گیرندگان ثبت‌شده: {int(job.get('total') or 0)} | "
        f"موفق: {int(job.get('sent') or 0)} | "
        f"ناموفق: {int(job.get('failed') or 0)} | "
        f"نتیجه نامشخص: {int(job.get('ambiguous') or 0)}"
    )
    if status == "failed":
        result += f" | در انتظار بررسی و ارسال: {int(job.get('pending') or 0)}"
    return result


async def _send_one(application, job: dict, recipient: dict, worker_token: str) -> str:
    """Attempt exactly one send; only definitive Telegram rejection is safe to classify as failed."""
    job_id = int(job["id"])
    user_id = int(recipient["user_id"])
    if not await db.mark_broadcast_recipient_sending(job_id, user_id, worker_token):
        return "skipped"

    try:
        result = await application.bot.send_message(
            chat_id=user_id,
            text=str(job["message"]),
            disable_web_page_preview=True,
        )
    except RetryAfter as exc:
        attempts = int(recipient.get("attempts") or 0) + 1
        if attempts <= MAX_RATE_LIMIT_RETRIES:
            delay = _retry_after_seconds(exc.retry_after)
            await db.set_broadcast_recipient_result(
                job_id,
                user_id,
                worker_token,
                status="queued",
                error_code="rate_limited_retry_scheduled",
                next_attempt_at=int(time.time()) + delay,
            )
            log.info("Broadcast job %s deferred a recipient after Telegram rate limiting.", job_id)
            return "retry"
        await db.set_broadcast_recipient_result(
            job_id,
            user_id,
            worker_token,
            status="failed",
            error_code="rate_limit_retry_limit",
        )
        return "failed"
    except (BadRequest, Forbidden) as exc:
        await db.set_broadcast_recipient_result(
            job_id,
            user_id,
            worker_token,
            status="failed",
            error_code=type(exc).__name__.lower(),
        )
        log.info("Broadcast job %s received a definitive rejection for one recipient (%s).", job_id, type(exc).__name__)
        return "failed"
    except InvalidToken:
        await db.set_broadcast_recipient_result(
            job_id,
            user_id,
            worker_token,
            status="failed",
            error_code="telegram_auth_rejected",
        )
        return "invalid_token"
    except asyncio.CancelledError:
        await db.set_broadcast_recipient_result(
            job_id,
            user_id,
            worker_token,
            status="ambiguous",
            error_code="worker_cancelled_during_send",
        )
        raise
    except TelegramError as exc:
        # Telegram may have accepted the request before the connection failed. Do not retry it.
        await db.set_broadcast_recipient_result(
            job_id,
            user_id,
            worker_token,
            status="ambiguous",
            error_code=type(exc).__name__.lower(),
        )
        log.warning("Broadcast job %s has an ambiguous Telegram result (%s).", job_id, type(exc).__name__)
        return "ambiguous"
    except Exception as exc:
        # Unknown transport/library errors are treated as ambiguous rather than replayed.
        await db.set_broadcast_recipient_result(
            job_id,
            user_id,
            worker_token,
            status="ambiguous",
            error_code=type(exc).__name__.lower(),
        )
        log.warning("Broadcast job %s has an ambiguous send result (%s).", job_id, type(exc).__name__)
        return "ambiguous"

    if not getattr(result, "message_id", None):
        await db.set_broadcast_recipient_result(
            job_id,
            user_id,
            worker_token,
            status="ambiguous",
            error_code="telegram_response_missing_message_id",
        )
        return "ambiguous"

    await db.set_broadcast_recipient_result(
        job_id,
        user_id,
        worker_token,
        status="sent",
    )
    return "sent"


async def _notify_admin(application, job: dict) -> None:
    try:
        await application.bot.send_message(
            chat_id=int(job["admin_chat_id"]),
            text=_summary_text(job),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        # The durable job result is authoritative; notification failure does not change it.
        log.warning("Could not deliver broadcast completion notice (job=%s, error=%s).", job.get("id"), type(exc).__name__)


async def _process_claimed_job(application, job: dict, worker_token: str) -> bool:
    """Process a claimed job; return False when Telegram credentials require stopping the job."""
    job_id = int(job["id"])
    while True:
        if not await db.renew_broadcast_job(job_id, worker_token, LEASE_SECONDS):
            return True
        recipient = await db.next_broadcast_recipient(job_id, worker_token)
        if recipient is None:
            result = await db.finalize_broadcast_job(job_id, worker_token)
            if not result:
                return True
            if result.get("status") == "continue":
                continue
            if result.get("status") in ("completed", "completed_with_warnings"):
                await _notify_admin(application, result)
            return True

        outcome = await _send_one(application, job, recipient, worker_token)
        if outcome == "invalid_token":
            result = await db.stop_broadcast_job(
                job_id,
                worker_token,
                error_code="telegram_auth_rejected",
            )
            if result:
                await _notify_admin(application, result)
            return False
        if outcome != "retry":
            await asyncio.sleep(BROADCAST_DELAY_SECONDS)


async def run_broadcast_worker(application) -> None:
    """Continuously drain persisted jobs; queued recipients survive restarts without duplicate sends."""
    worker_token = uuid.uuid4().hex
    log.info("Durable broadcast worker started.")
    try:
        while True:
            try:
                job = await db.claim_next_broadcast_job(worker_token, LEASE_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("Broadcast queue read failed (%s).", type(exc).__name__)
                await asyncio.sleep(POLL_INTERVAL_SECONDS * 3)
                continue
            if job is None:
                await asyncio.sleep(POLL_INTERVAL_SECONDS)
                continue
            try:
                should_continue = await _process_claimed_job(application, job, worker_token)
                if not should_continue:
                    # Credentials are loaded once at startup. Avoid hammering Telegram or
                    # repeatedly failing queued jobs until an operator restarts with a fix.
                    await asyncio.sleep(30)
            except asyncio.CancelledError:
                await db.release_broadcast_job(int(job["id"]), worker_token)
                raise
            except Exception as exc:
                # Leave any in-flight recipient as 'sending'. A later lease recovery changes it
                # to 'ambiguous', then safely resumes only recipients not yet attempted.
                log.exception("Broadcast worker failed for job %s (%s).", job["id"], type(exc).__name__)
                await db.release_broadcast_job(int(job["id"]), worker_token)
    finally:
        log.info("Durable broadcast worker stopped.")
