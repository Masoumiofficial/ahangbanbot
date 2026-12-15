import asyncio
import html
import logging
import os
import re
import socket
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from httpcore._backends.auto import AutoBackend
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..api_client import APIError, api
from ..config import is_admin
from ..db import (
    favorite_state,
    get_file_id,
    increment_stat,
    list_favorites_page,
    remove_favorite,
    set_file_id,
    toggle_favorite,
)
from ..utils.formatters import lyrics_text, song_caption
from ..utils.keyboards import song_card
from ..utils.network_safety import resolve_public_host

log = logging.getLogger("ahangban.song")

# Keep below Telegram's hosted Bot API upload ceiling to leave room for multipart overhead.
MAX_AUDIO_BYTES = 49 * 1024 * 1024
MAX_PHOTO_BYTES = 10 * 1024 * 1024


class _PinnedNetworkBackend:
    """Connect only to a prevalidated IP while retaining the URL hostname for TLS SNI."""

    def __init__(self, hostname: str, address: str):
        self.hostname = hostname.lower().rstrip(".")
        self.address = address
        self._backend = AutoBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        requested_host = str(host).lower().rstrip(".")
        if requested_host != self.hostname or int(port) != 443:
            raise OSError("HTTPS connection did not match the validated media origin")
        return await self._backend.connect_tcp(
            self.address,
            int(port),
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise OSError("Unix sockets are disabled for media downloads")

    async def sleep(self, seconds):
        await self._backend.sleep(seconds)


class _PinnedAsyncHTTPTransport(httpx.AsyncHTTPTransport):
    """HTTPX transport whose socket connects to the exact public IP checked for this hop."""

    def __init__(self, hostname: str, address: str):
        super().__init__(verify=True, trust_env=False, proxy=None, retries=0)
        pool = getattr(self, "_pool", None)
        if pool is None or not hasattr(pool, "_network_backend"):
            raise RuntimeError("The pinned HTTPS transport is incompatible with the installed HTTPX version")
        # HTTPX 0.27.2 exposes no public network-backend hook. The dependency is pinned, and
        # this private slot is guarded so upgrades fail closed rather than silently unpin DNS.
        pool._network_backend = _PinnedNetworkBackend(hostname, address)


def _resolve_public_https_url(url: str) -> tuple[str, str]:
    """Resolve a public HTTPS URL once; reject mixed public/private DNS answers."""
    parsed = urlparse(str(url).strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("media URL must be HTTPS and cannot contain credentials")
    if parsed.port not in (None, 443):
        raise ValueError("media URL must use the standard HTTPS port")

    return resolve_public_host(parsed.hostname, 443)


def _is_public_https_url(url: str) -> bool:
    """Compatibility predicate for public HTTPS links; downloads pin the selected address."""
    try:
        _resolve_public_https_url(url)
        return True
    except (ValueError, OSError, socket.gaierror):
        return False


async def _download_public_media(url: str, *, max_bytes: int = MAX_AUDIO_BYTES):
    """Stream a bounded HTTPS media file via a DNS-pinned connection; revalidate every redirect."""
    current = str(url or "").strip()
    byte_limit = max(1, min(MAX_AUDIO_BYTES, int(max_bytes)))
    timeout = httpx.Timeout(18.0, connect=7.0)
    for _ in range(4):
        try:
            hostname, address = await asyncio.to_thread(_resolve_public_https_url, current)
        except (ValueError, OSError, socket.gaierror) as exc:
            raise ValueError("Unsafe media URL or redirect") from exc
        transport = _PinnedAsyncHTTPTransport(hostname, address)
        async with httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream("GET", current) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("Redirect without Location")
                    current = urljoin(current, location)
                    continue
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                if content_type.startswith("text/") or "json" in content_type or "xml" in content_type:
                    raise ValueError("Source returned a web page, not media")
                try:
                    declared_size = int(response.headers.get("content-length", "0") or 0)
                except ValueError as exc:
                    raise ValueError("Invalid media Content-Length") from exc
                if declared_size < 0 or declared_size > byte_limit:
                    raise ValueError("Media file exceeds upload limit")

                suffix = Path(urlparse(current).path).suffix.lower()
                if suffix not in {".mp3", ".m4a", ".aac", ".ogg", ".mp4", ".m4v", ".mov", ".webm", ".zip", ".rar", ".7z", ".jpg", ".jpeg", ".png", ".webp"}:
                    suffix = ".bin"
                fd, temp_path = tempfile.mkstemp(prefix="ahangban-media-", suffix=suffix)
                size = 0
                try:
                    with os.fdopen(fd, "wb") as output:
                        async for chunk in response.aiter_bytes(64 * 1024):
                            size += len(chunk)
                            if size > byte_limit:
                                raise ValueError("Media file exceeds upload limit")
                            output.write(chunk)
                    if size == 0:
                        raise ValueError("Media file is empty")
                    raw_name = os.path.basename(urlparse(current).path) or "ahangban-media" + suffix
                    filename = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name)[:100] or "ahangban-media" + suffix
                    return temp_path, content_type, filename
                except Exception:
                    try:
                        os.unlink(temp_path)
                    except OSError:
                        pass
                    raise
    raise ValueError("Too many media redirects")


def _media_caption(song: dict, quality: str) -> str:
    title = song.get("song") or song.get("title") or "آهنگ آهنگ‌بان"
    artist = song.get("artist") or "آهنگ‌بان"
    return f"🎵 {title} — {artist}\n💿 کیفیت: {quality}\n🔗 {song.get('permalink') or ''}"[:950]


def _file_id_from_message(message):
    for attr in ("audio", "video", "document"):
        item = getattr(message, attr, None)
        if item:
            return item
    return None


async def _send_card_photo(message, item: dict, caption: str, keyboard):
    """Upload a DNS-pinned cover; only a definite rejection permits the smaller fallback."""
    candidates = []
    for value in (item.get("cover") or item.get("image"), item.get("cover_fallback") or item.get("image_fallback")):
        url = str(value or "").strip()
        if url and url not in candidates:
            candidates.append(url)

    if not candidates:
        return "missing"
    for url in candidates:
        try:
            temp_path, _content_type, filename = await _download_public_media(
                url,
                max_bytes=MAX_PHOTO_BYTES,
            )
        except Exception as exc:
            log.info("cover retrieval rejected (%s); checking next safe variant", type(exc).__name__)
            continue
        try:
            with open(temp_path, "rb") as photo_file:
                photo = InputFile(photo_file, filename=filename)
                await message.reply_photo(
                    photo=photo,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                )
            return "sent"
        except BadRequest as exc:
            # BadRequest is a definitive rejection (e.g. Telegram's photo-size limit),
            # so trying the lower-resolution WordPress variant cannot create a duplicate.
            log.info("Telegram rejected cover variant (%s); trying fallback", type(exc).__name__)
        except Exception as exc:
            # Network failures are ambiguous: Telegram may have accepted the send before timeout.
            log.warning("cover send has ambiguous outcome (%s); suppressing duplicate fallback", type(exc).__name__)
            return "unknown"
        finally:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
    return "rejected"


async def song_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    sid = query.data.split(":")[1]
    try:
        song_id = int(sid)
    except ValueError:
        await query.edit_message_text("شناسه نامعتبر.")
        return
    await _show_song(query, context, song_id, edit=True)

async def _show_song(query_or_update, context, song_id: int, edit: bool = False):
    # query_or_update may be CallbackQuery or Update
    if hasattr(query_or_update, "edit_message_text"):
        cq = query_or_update
        chat_action_target = cq.message.chat if hasattr(cq, "message") else None
    else:
        cq = None
        chat_action_target = query_or_update.effective_chat

    if chat_action_target:
        try:
            await chat_action_target.send_action("typing")
        except Exception:
            pass

    try:
        song = await api.song(song_id)
    except APIError as e:
        msg = f"❌ {e.message}" if e.status == 404 else f"❌ خطا: {e.message}"
        if cq:
            await cq.edit_message_text(msg)
        else:
            await query_or_update.message.reply_text(msg)
        return
    except Exception as e:
        log.exception("song fetch failed")
        err = f"❌ ارتباط با سایت برقرار نشد: {e}"
        if cq:
            await cq.edit_message_text(err)
        else:
            await query_or_update.message.reply_text(err)
        return

    await increment_stat("song_views")
    caption = song_caption(song)
    actor = cq.from_user if cq else getattr(query_or_update, "effective_user", None)
    actual_song_id = int(song.get("id") or song_id)
    title = str(song.get("song") or song.get("title") or f"اثر #{actual_song_id}")
    artist = str(song.get("artist") or "")
    if context and hasattr(context, "user_data"):
        cache = context.user_data.setdefault("song_metadata", {})
        cache[str(actual_song_id)] = {"title": title[:250], "artist": artist[:250]}
        while len(cache) > 30:
            cache.pop(next(iter(cache)))
    liked, like_count = await favorite_state(actor.id, actual_song_id) if actor else (False, 0)
    keyboard = song_card(
        song,
        is_admin=bool(actor and is_admin(actor.id)),
        is_favorite=liked,
        like_count=like_count,
    )
    if cq and edit:
        photo_status = await _send_card_photo(cq.message, song, caption, keyboard)
        if "sent" == photo_status:
            # Remove the old search/list message to avoid the previous duplicate text + photo card.
            try:
                await cq.message.delete()
            except Exception:
                try:
                    await cq.edit_message_text("✅ کارت کامل اثر در پیام بعدی است.")
                except Exception:
                    pass
            return
        if "unknown" == photo_status:
            return  # Never send a second card when Telegram's first response timed out ambiguously.
        try:
            await cq.edit_message_text(caption, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        except Exception as exc:
            log.warning("editing song card failed: %s", exc)
        return

    msg_target = query_or_update.message if hasattr(query_or_update, "message") else query_or_update
    photo_status = await _send_card_photo(msg_target, song, caption, keyboard)
    if "sent" == photo_status or "unknown" == photo_status:
        return
    try:
        await msg_target.reply_text(caption, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    except Exception as exc:
        log.warning("sending text-only song card failed: %s", exc)

def _favorite_button_label(liked: bool, like_count: int) -> str:
    label = "❤️ پسندیدم" if liked else "🤍 می‌پسندم"
    return label + (f" · {int(like_count)}" if int(like_count) > 0 else "")


async def favorite_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        song_id = int(query.data.split(":", 1)[1])
    except (AttributeError, IndexError, ValueError):
        await query.answer("شناسهٔ اثر نامعتبر است.", show_alert=True)
        return
    user = update.effective_user
    if not user:
        await query.answer("حساب کاربری در دسترس نیست.", show_alert=True)
        return
    await query.answer("در حال ثبت پسند…")

    cache = context.user_data.get("song_metadata", {})
    metadata = cache.get(str(song_id)) if isinstance(cache, dict) else None
    if not metadata:
        try:
            song = await api.song(song_id)
            metadata = {
                "title": str(song.get("song") or song.get("title") or f"اثر #{song_id}"),
                "artist": str(song.get("artist") or ""),
            }
        except Exception:
            log.exception("could not load song metadata for favorite %s", song_id)
            if query.message:
                await query.message.reply_text("❌ اطلاعات اثر برای ثبت پسند در دسترس نیست؛ دوباره کارت آهنگ را باز کنید.")
            return

    try:
        liked, like_count = await toggle_favorite(
            user.id,
            song_id,
            str(metadata.get("title") or ""),
            str(metadata.get("artist") or ""),
        )
    except Exception:
        log.exception("could not toggle song favorite for user %s", user.id)
        if query.message:
            await query.message.reply_text("❌ ثبت پسند انجام نشد؛ کمی بعد دوباره تلاش کنید.")
        return

    old_markup = getattr(query.message, "reply_markup", None) if query.message else None
    rows = []
    replaced = False
    if old_markup:
        for row in old_markup.inline_keyboard:
            new_row = []
            for button in row:
                if getattr(button, "callback_data", None) == f"favorite:{song_id}":
                    button = InlineKeyboardButton(
                        _favorite_button_label(liked, like_count),
                        callback_data=f"favorite:{song_id}",
                    )
                    replaced = True
                new_row.append(button)
            rows.append(new_row)
    if replaced:
        try:
            await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(rows))
        except Exception as exc:
            log.info("favorite saved but Telegram card markup could not be refreshed: %s", type(exc).__name__)
            if query.message:
                await query.message.reply_text(
                    "❤️ به پسندیده‌ها افزوده شد." if liked else "💔 پسند از این اثر برداشته شد."
                )
    elif query.message:
        await query.message.reply_text(
            "❤️ به پسندیده‌ها افزوده شد." if liked else "💔 پسند از این اثر برداشته شد."
        )


async def _send_favorites_page(target, user_id: int, page: int = 1, *, edit: bool = False):
    data = await list_favorites_page(user_id, page=page, per_page=8)
    total = int(data["total"])
    total_pages = max(1, (total + data["per_page"] - 1) // data["per_page"])
    page = min(max(1, int(page)), total_pages)
    if page != data["page"]:
        data = await list_favorites_page(user_id, page=page, per_page=8)

    keyboard = []
    lines = [f"❤️ <b>آثار پسندیدهٔ شما</b> — {total:,} اثر".replace(",", "٬")]
    if data["results"]:
        lines.append(f"صفحهٔ {page} از {total_pages}:\n")
        semaphore = asyncio.Semaphore(4)

        async def load_current_song(song_id: int):
            try:
                async with semaphore:
                    return await api.song(song_id), "ok"
            except APIError as exc:
                return None, "missing" if exc.status == 404 else "unavailable"
            except Exception:
                log.info("could not refresh saved song %s from WordPress", song_id)
                return None, "unavailable"

        valid_items = [item for item in data["results"] if int(item.get("song_id") or 0) > 0]
        song_ids = [int(item["song_id"]) for item in valid_items]
        current_songs = await asyncio.gather(*(load_current_song(song_id) for song_id in song_ids))
        for item, (song, status) in zip(valid_items, current_songs):
            song_id = int(item["song_id"])
            if song:
                title = " ".join(str(song.get("song") or song.get("title") or f"اثر #{song_id}").split())
                artist = " ".join(str(song.get("artist") or "").split())
                status_note = ""
            else:
                title = f"اثر #{song_id}"
                artist = ""
                status_note = " — دیگر در سایت منتشر نیست" if status == "missing" else " — اطلاعات سایت فعلاً در دسترس نیست"
            display = f"🎵 {title}" + (f" — {artist}" if artist else "")
            keyboard.append([
                InlineKeyboardButton(display[:60], callback_data=f"song:{song_id}"),
                InlineKeyboardButton("🗑", callback_data=f"favorite_remove:{song_id}:{page}"),
            ])
            lines.append(
                f"• <b>{html.escape(title[:100])}</b>"
                + (f" — {html.escape(artist[:100])}" if artist else "")
                + html.escape(status_note)
            )
    else:
        lines.append("\nهنوز اثری را نپسندیده‌اید. از دکمهٔ 🤍 روی کارت آهنگ استفاده کنید.")

    navigation = []
    if page > 1:
        navigation.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"favorites:page:{page - 1}"))
    if total_pages > 1:
        navigation.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        navigation.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"favorites:page:{page + 1}"))
    if navigation:
        keyboard.append(navigation)
    keyboard.append([InlineKeyboardButton("🏠 خانه", callback_data="home")])

    method = target.edit_text if edit else target.reply_text
    await method("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard))


async def favorites_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user and update.effective_message:
        await _send_favorites_page(update.effective_message, user.id)


async def favorites_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    if not user:
        await query.answer("حساب کاربری در دسترس نیست.", show_alert=True)
        return
    try:
        page = max(1, int(query.data.rsplit(":", 1)[1]))
    except (AttributeError, ValueError):
        page = 1
    await query.answer()
    if query.message:
        await _send_favorites_page(query.message, user.id, page, edit=True)


async def favorite_remove_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    try:
        _, song_id_text, page_text = query.data.split(":", 2)
        song_id = int(song_id_text)
        page = max(1, int(page_text))
    except (AttributeError, ValueError):
        await query.answer("درخواست نامعتبر است.", show_alert=True)
        return
    if not user:
        await query.answer("حساب کاربری در دسترس نیست.", show_alert=True)
        return
    try:
        removed = await remove_favorite(user.id, song_id)
    except Exception:
        log.exception("could not remove song favorite for user %s", user.id)
        await query.answer("حذف از پسندیده‌ها انجام نشد.", show_alert=True)
        return
    await query.answer("از پسندیده‌ها حذف شد." if removed else "این اثر دیگر در فهرست نیست.")
    if query.message:
        await _send_favorites_page(query.message, user.id, page, edit=True)


async def song_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("🎵 استفاده: /song <شناسه>\nیا روی نتایج جست‌وجو بزنید.")
        return
    try:
        sid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("شناسه باید عدد باشد.")
        return
    await _show_song(update, context, sid, edit=False)

async def download_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("⏳ بررسی لینک دانلود…")
    parts = query.data.split(":")  # dl:{id}:{quality}
    if len(parts) != 3:
        return
    _, sid_str, quality = parts
    try:
        sid = int(sid_str)
    except ValueError:
        await query.message.reply_text("شناسه نامعتبر.")
        return

    try:
        song = await api.song(sid)
    except Exception as e:
        await query.message.reply_text(f"❌ دریافت اطلاعات: {e}")
        return

    quals = song.get("qualities") or {}
    url = quals.get(quality)
    if not url:
        # Try generic: 128/320
        await query.message.reply_text(f"❌ کیفیت {quality} برای این اثر موجود نیست.\nکیفیت‌های موجود: {', '.join(quals.keys()) or '—'}")
        return

    url = str(url).strip()
    if not await asyncio.to_thread(_is_public_https_url, url):
        keyboard = []
        permalink = str(song.get("permalink") or "").strip()
        if permalink and await asyncio.to_thread(_is_public_https_url, permalink):
            keyboard.append([InlineKeyboardButton("🔗 صفحهٔ اثر در آهنگ‌بان", url=permalink)])
        await query.message.reply_text(
            "⛔ لینک فایل امن یا HTTPS عمومی نیست؛ از صفحهٔ رسمی اثر استفاده کنید.",
            reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None,
        )
        return

    parsed = urlparse(url)
    extension = Path(parsed.path).suffix.lower()
    is_video = quality in {"480", "720", "1080"} or extension in {".mp4", ".m4v", ".mov", ".webm"}
    is_archive = extension in {".zip", ".rar", ".7z"}
    caption = _media_caption(song, quality)
    timeout_args = {"read_timeout": 25, "write_timeout": 25, "connect_timeout": 8, "pool_timeout": 8}

    # Reusable Telegram file IDs avoid retransfers. Only a definite BadRequest permits source retry.
    cached_file_id = await get_file_id(url) if not is_video and not is_archive else None
    if cached_file_id:
        try:
            await query.message.chat.send_action("upload_audio")
            await query.message.reply_audio(audio=cached_file_id, caption=caption, **timeout_args)
            return
        except BadRequest as exc:
            log.info("Telegram definitively rejected a cached file ID (%s); retrieving the source", type(exc).__name__)
        except Exception as exc:
            log.warning("Cached file-ID send has an ambiguous outcome (%s); not sending a duplicate", type(exc).__name__)
            await query.message.reply_text(
                "⚠️ نتیجهٔ ارسال فایل از تلگرام نامشخص است؛ برای جلوگیری از دریافت پیام تکراری، دوباره ارسال نشد."
            )
            return

    temp_path = None
    sent = None
    try:
        # Never ask Telegram to resolve a caller-controlled URL: the local downloader validates
        # every DNS answer, pins the socket to a public IP, and revalidates every redirect.
        temp_path, content_type, filename = await _download_public_media(url)
        suffix = Path(filename).suffix.lower()
        is_video = is_video or content_type.startswith("video/") or suffix in {".mp4", ".m4v", ".mov", ".webm"}
        is_archive = is_archive or suffix in {".zip", ".rar", ".7z"} or "zip" in content_type or "rar" in content_type
        await query.message.chat.send_action("upload_video" if is_video else "upload_document" if is_archive else "upload_audio")
        with open(temp_path, "rb") as file_handle:
            upload = InputFile(file_handle, filename=filename)
            if is_video:
                sent = await query.message.reply_video(video=upload, caption=caption, supports_streaming=True, **timeout_args)
            elif is_archive:
                sent = await query.message.reply_document(document=upload, caption=caption, **timeout_args)
            else:
                try:
                    sent = await query.message.reply_audio(
                        audio=upload,
                        caption=caption,
                        title=(song.get("song") or song.get("title") or "آهنگ")[:64],
                        performer=(song.get("artist") or "آهنگ‌بان")[:64],
                        **timeout_args,
                    )
                except BadRequest as exc:
                    log.info("Telegram rejected audio metadata (%s); retrying as a document", type(exc).__name__)
                    with open(temp_path, "rb") as document_handle:
                        document = InputFile(document_handle, filename=filename)
                        sent = await query.message.reply_document(document=document, caption=caption, **timeout_args)
    except Exception as exc:
        log.warning("secure media download/upload failed for song %s (%s)", sid, type(exc).__name__)
        keyboard = []
        if await asyncio.to_thread(_is_public_https_url, url):
            keyboard.append([InlineKeyboardButton("🌐 دریافت فایل از منبع", url=url)])
        permalink = str(song.get("permalink") or "").strip()
        if permalink and await asyncio.to_thread(_is_public_https_url, permalink):
            keyboard.append([InlineKeyboardButton("🔗 صفحهٔ اثر در آهنگ‌بان", url=permalink)])
        await query.message.reply_text(
            "⚠️ دریافت یا ارسال امن فایل ناموفق/نامشخص بود؛ اگر نتیجهٔ Telegram نامشخص است، پیام‌های اخیر را بررسی کنید تا از تکرار جلوگیری شود.",
            reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None,
        )
    else:
        media = _file_id_from_message(sent) if sent else None
        if media and getattr(sent, "audio", None):
            try:
                await set_file_id(url, media.file_id, quality, media.file_unique_id)
                log.info("cached Telegram audio file_id for quality %s", quality)
            except Exception as exc:
                log.warning("media sent but its reusable file ID could not be cached (%s)", type(exc).__name__)
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass

async def lyrics_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    sid = query.data.split(":")[1]
    try:
        song = await api.song(int(sid))
    except Exception as e:
        await query.message.reply_text(f"❌ {e}")
        return
    text = lyrics_text(song)
    # Paginate if too long
    if len(text) > 4000:
        # Split
        chunks = [text[i:i+4000] for i in range(0, len(text), 4000)]
        for ch in chunks:
            await query.message.reply_text(ch, parse_mode=ParseMode.HTML)
    else:
        await query.message.reply_text(text, parse_mode=ParseMode.HTML)

async def related_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    sid = query.data.split(":")[1]
    try:
        song = await api.song(int(sid))
    except Exception as e:
        await query.message.reply_text(f"❌ {e}")
        return
    related = song.get("related") or []
    if not related:
        await query.message.reply_text("اثر مرتبطی یافت نشد.")
        return
    keyboard = []
    for r in related:
        sid2 = r.get("id")
        title = (r.get("song") or r.get("title") or str(sid2))[:30]
        artist = (r.get("artist") or "")[:20]
        label = f"{title} — {artist}" if artist else title
        keyboard.append([InlineKeyboardButton(f"🎵 {label}", callback_data=f"song:{sid2}")])
    keyboard.append([InlineKeyboardButton("🏠 خانه", callback_data="home")])
    await query.message.reply_text(
        f"🎧 آثار مرتبط با «{song.get('song') or song.get('title')}»:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )

async def album_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    sid = query.data.split(":")[1]
    try:
        song = await api.song(int(sid))
    except Exception as e:
        await query.message.reply_text(f"❌ {e}")
        return
    tracks = song.get("album_tracks") or []
    if not tracks:
        await query.message.reply_text("ترکی برای این آلبوم ثبت نشده است.")
        return
    album_title = html.escape(str(song.get("song") or song.get("title") or "آلبوم"))
    lines = [f"💿 <b>ترک‌های آلبوم «{album_title}»</b>"]
    keyboard = []
    for i, track in enumerate(tracks[:30], 1):
        name = str(track.get("song_names") or f"ترک {i}")
        lines.append(f"{i}. {html.escape(name)}")
        keyboard.append([InlineKeyboardButton(f"{i}. {name[:35]}", callback_data="noop")])
        row = []
        for field, label in (("albumlink128", "⬇️128"), ("albumlink320", "⬇️320")):
            link = track.get(field)
            if link and await asyncio.to_thread(_is_public_https_url, str(link)):
                row.append(InlineKeyboardButton(f"{label} #{i}", url=link))
        if row:
            keyboard.append(row)
    keyboard.append([InlineKeyboardButton("🏠 خانه", callback_data="home")])
    await query.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard))
