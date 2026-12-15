import html
import logging
import re
import secrets
import time
import unicodedata
from urllib.parse import urlsplit

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from ..api_client import APIError, api
from ..config import is_admin
from ..db import count_users, create_broadcast_job, get_stats, list_users_page, set_blocked
from ..utils.voice_preview import send_python_voice_preview
from .song import _download_public_media

log = logging.getLogger("ahangban.admin")


def _admin_only(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        if not user or not is_admin(user.id):
            if update.effective_message:
                await update.effective_message.reply_text("⛔ این دستور فقط برای ادمین مجاز است.")
            return
        return await func(update, context)
    wrapper.__name__ = func.__name__
    return wrapper


def _admin_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 آمار ربات", callback_data="admin:stats"), InlineKeyboardButton("🩺 سلامت سایت", callback_data="admin:health")],
        [InlineKeyboardButton("🧹 پاک‌سازی کش", callback_data="admin:cache_confirm")],
        [InlineKeyboardButton("👥 مدیریت کاربران", callback_data="admin:users"), InlineKeyboardButton("📢 پیام همگانی", callback_data="admin:broadcast_help")],
        [InlineKeyboardButton("📣 انتشار پست در کانال", callback_data="admin:channel_publish")],
        [InlineKeyboardButton("🏠 خانه", callback_data="home")],
    ])


def _authorized_callback(update: Update) -> bool:
    user = update.effective_user
    return bool(user and is_admin(user.id))


async def admin_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    await query.answer()
    text = (
        "🛠 <b>پنل مدیریت آهنگ‌بان</b>\n\n"
        "از گزینه‌ها برای دیدن آمار، بررسی اتصال، پاک‌سازی کش، مدیریت کاربران و انتشار دستی در کانال استفاده کنید.\n"
        "برای مسدود/آزاد کردن شناسهٔ عددی: <code>/block ID</code> یا <code>/unblock ID</code>."
    )
    await _edit_admin_callback_message(query, text, _admin_markup())


def _channel_publish_markup(post_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ تأیید و انتشار", callback_data=f"admin:channel_publish_confirm:{post_id}"),
            InlineKeyboardButton("لغو", callback_data=f"admin:channel_publish_cancel:{post_id}"),
        ],
        [InlineKeyboardButton("🛠 پنل مدیریت", callback_data="admin:menu")],
    ])


def _clean_channel_artist(value) -> str:
    return " ".join(re.sub(r"<[^>]*>", "", str(value or "")).split())


def _channel_artist_names(song: dict) -> list[str]:
    names = []
    for artist in song.get("artists") or []:
        if isinstance(artist, dict):
            name = _clean_channel_artist(artist.get("name"))
            if name:
                names.append(name)
    if not names:
        name = _clean_channel_artist(song.get("artist"))
        if name:
            names.append(name)
    return list(dict.fromkeys(names))


def _channel_artist_hashtags(song: dict) -> str:
    tags = []
    for name in _channel_artist_names(song):
        pieces = []
        separator = False
        for char in name.strip():
            category = unicodedata.category(char)
            if char.isspace() or char in "\u200c\u200d" or category.startswith(("P", "S")):
                if pieces and not separator:
                    pieces.append("_")
                separator = True
            else:
                pieces.append(char)
                separator = False
        tag = "".join(pieces).strip("_")
        if tag:
            tags.append("#" + tag)
    return " ".join(dict.fromkeys(tags))


def _channel_term_lines(song: dict) -> list[str]:
    definitions = (
        ("categories", "category", "🗂 دسته"),
        ("genres", "genre", "🎼 ژانر"),
        ("moods", "mood", "🎭 حال‌وهوا"),
    )
    lines = []
    for key, payload_kind, label in definitions:
        terms = song.get(key)
        if not isinstance(terms, list):
            continue
        entries = []
        seen = set()
        for term in terms:
            if not isinstance(term, dict):
                continue
            try:
                term_id = int(term.get("id") or term.get("term_id") or 0)
            except (TypeError, ValueError):
                continue
            name = str(term.get("name") or "").strip()
            if term_id <= 0 or not name or term_id in seen:
                continue
            seen.add(term_id)
            safe_name = html.escape(name[:80], quote=False)
            bot_url = str(term.get("bot_url") or "").strip()
            try:
                parsed = urlsplit(bot_url)
                username = parsed.path.lstrip("/")
                valid_link = (
                    parsed.scheme == "https"
                    and parsed.netloc == "t.me"
                    and re.fullmatch(r"[A-Za-z0-9_]{5,32}", username)
                    and parsed.query == f"start={payload_kind}_{term_id}"
                    and not parsed.fragment
                )
            except ValueError:
                valid_link = False
            if valid_link:
                safe_url = html.escape(bot_url, quote=True)
                entries.append(f'<a href="{safe_url}">{safe_name}</a>')
            else:
                entries.append(safe_name)
            if len(entries) >= 5:
                break
        if entries:
            lines.append(f"{label}: {', '.join(entries)}")
    return lines


def _channel_publish_preview(song: dict) -> str:
    post_id = int(song.get("id") or 0)
    title = html.escape(str(song.get("song") or song.get("title") or f"اثر #{post_id}")[:180])
    artist_text = _clean_channel_artist(song.get("artist")) or "، ".join(_channel_artist_names(song))
    artist = html.escape(artist_text[:140])
    hashtags = _channel_artist_hashtags(song)
    permalink = str(song.get("permalink") or "").strip()
    lines = ["📣 <b>پیش‌نمایش انتشار در کانال</b>", ""]
    if artist:
        lines.extend([f"🗣 {artist}", ""])
    lines.append(f"🎵 {title}")
    for term_line in _channel_term_lines(song):
        lines.extend(["", term_line])
    if hashtags:
        lines.extend(["", f"🎤 {hashtags}"])
    if permalink.startswith(("https://", "http://")):
        lines.extend(["", f'🔗 <a href="{html.escape(permalink, quote=True)}">مشاهده صفحه رسمی</a>'])
    else:
        lines.extend(["", "🔗 مشاهده صفحه رسمی"])
    lines.extend([
        "",
        "🆔️ @Ahangban_ir 💙",
        "",
        f"شناسهٔ پست: <code>{post_id}</code>",
        "پس از انتشار، اگر پیش‌نمایش ویس در تنظیمات WordPress روشن باشد، ابتدا WP-Cron آن را به‌صورت reply می‌فرستد؛ در حالت Python polling فقط اگر WordPress صف نسازد، ربات یک fallback امن انجام می‌دهد.",
        "این ارسال به کانال تنظیم‌شده در WordPress می‌رود و به روشن‌بودن انتشار خودکار وابسته نیست.",
    ])
    return "\n".join(lines)


async def _edit_admin_callback_message(query, text: str, reply_markup=None):
    message = query.message
    has_media = bool(message and any(getattr(message, kind, None) for kind in ("photo", "video", "audio", "document")))
    if has_media:
        await query.edit_message_caption(caption=text, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
    else:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=reply_markup)


async def admin_channel_publish_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    await query.answer()
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔍 جست‌وجوی اثر", callback_data="prompt:search")],
        [
            InlineKeyboardButton("🆕 جدیدترین‌ها", callback_data="browse:latest:1"),
            InlineKeyboardButton("🔥 محبوب‌ها", callback_data="browse:popular:1"),
        ],
        [InlineKeyboardButton("🎤 فهرست خوانندگان", callback_data="artists:page:1")],
        [InlineKeyboardButton("↩ بازگشت به مدیریت", callback_data="admin:menu")],
    ])
    await _edit_admin_callback_message(
        query,
        "📣 <b>انتشار دستی در کانال</b>\n\n"
        "یک اثر را جست‌وجو یا از جدیدترین‌ها/محبوب‌ها انتخاب کنید، کارت آن را باز کنید و «انتشار در کانال» را بزنید. "
        "پیش از ارسال، تأیید جداگانه می‌گیرید. فقط آثار منتشرشدهٔ موجود در فهرست موسیقی ربات قابل انتخاب‌اند.",
        markup,
    )


async def admin_channel_publish_prepare_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    try:
        post_id = int(query.data.rsplit(":", 1)[1])
    except (TypeError, ValueError):
        await query.answer("شناسهٔ پست نامعتبر است.", show_alert=True)
        return
    if post_id <= 0:
        await query.answer("شناسهٔ پست نامعتبر است.", show_alert=True)
        return

    await query.answer("در حال آماده‌کردن پیش‌نمایش…")
    try:
        song = await api.song(post_id)
    except APIError as exc:
        await _edit_admin_callback_message(
            query,
            "❌ اثر برای پیش‌نمایش در دسترس نیست: " + html.escape(exc.message[:240]),
            _admin_markup(),
        )
        return
    except Exception:
        log.exception("failed loading post %s for manual channel publish", post_id)
        await _edit_admin_callback_message(
            query,
            "❌ ارتباط با سایت برقرار نشد؛ دوباره کارت اثر را باز کنید.",
            _admin_markup(),
        )
        return

    qualities = song.get("qualities") if isinstance(song.get("qualities"), dict) else {}
    preview_sources = {
        quality: str(qualities.get(quality) or "")
        for quality in ("128", "320")
        if str(qualities.get(quality) or "").strip()
    }
    context.user_data["channel_publish_pending"] = {
        "post_id": post_id,
        "created_at": time.time(),
        "preview_sources": preview_sources,
    }
    await _edit_admin_callback_message(
        query,
        _channel_publish_preview(song),
        _channel_publish_markup(post_id),
    )


async def admin_channel_publish_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    try:
        post_id = int(query.data.rsplit(":", 1)[1])
    except (TypeError, ValueError):
        await query.answer("درخواست لغو نامعتبر است.", show_alert=True)
        return
    pending = context.user_data.get("channel_publish_pending") or {}
    if int(pending.get("post_id") or 0) != post_id:
        await query.answer("این پیش‌نمایش منقضی شده است.", show_alert=True)
        return
    context.user_data.pop("channel_publish_pending", None)
    await query.answer("انتشار لغو شد.")
    await _edit_admin_callback_message(query, "✅ انتشار لغو شد.", _admin_markup())


async def admin_channel_publish_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    try:
        post_id = int(query.data.rsplit(":", 1)[1])
    except (TypeError, ValueError):
        await query.answer("درخواست انتشار نامعتبر است.", show_alert=True)
        return

    pending = context.user_data.get("channel_publish_pending") or {}
    created_at = float(pending.get("created_at") or 0)
    if (
        int(pending.get("post_id") or 0) != post_id
        or created_at <= 0
        or time.time() - created_at > 600
    ):
        context.user_data.pop("channel_publish_pending", None)
        await query.answer("پیش‌نمایش منقضی شده است؛ دوباره از کارت اثر شروع کنید.", show_alert=True)
        return

    preview_sources = pending.get("preview_sources") if isinstance(pending.get("preview_sources"), dict) else {}
    # Consume the confirmation before the network request so a double click cannot trigger a second send.
    context.user_data.pop("channel_publish_pending", None)
    await query.answer("در حال انتشار…")
    publish_confirmed = False
    try:
        result = await api.publish_channel_post(post_id)
        if result.get("status") != "sent":
            raise APIError(502, "پاسخ سایت وضعیت انتشار را تأیید نکرد.")
        message_id = int(result.get("message_id") or 0)
        if message_id <= 0:
            raise APIError(502, "پاسخ سایت شناسهٔ پیام کانال را نداشت؛ نتیجه را بررسی کنید و دوباره منتشر نکنید.")
        publish_confirmed = True
        message = f"✅ پست <code>{post_id}</code> در کانال منتشر شد."
        if message_id > 0:
            message += f"\nشناسهٔ پیام کانال: <code>{message_id}</code>"
        preview_status = result.get("preview_status")
        if preview_status == "queued":
            preview_duration = int(result.get("preview_duration") or 60)
            message += f"\n🎧 ویس {preview_duration} ثانیه‌ای به صف WP-Cron افزوده شد و به‌صورت reply ارسال می‌شود؛ ربات Python عمداً fallback نمی‌فرستد."
        elif preview_status == "disabled":
            message += "\nℹ️ ارسال پیش‌نمایش ویس از تنظیمات پیشخوان خاموش است."
        elif preview_status in ("unavailable", "failed"):
            current_sources = result.get("preview_sources")
            if not isinstance(current_sources, dict):
                current_sources = preview_sources
            fallback = await send_python_voice_preview(
                bot=context.bot,
                channel_target=result.get("channel_target"),
                reply_to_message_id=message_id,
                sources=current_sources,
                duration=int(result.get("preview_duration") or 60),
                download_media=_download_public_media,
                caption=result.get("preview_caption") or "",
            )
            fallback_status = fallback.get("status")
            if fallback_status == "sent":
                voice_id = int(fallback.get("message_id") or 0)
                message += f"\n🎧 ویس {int(result.get('preview_duration') or 60)} ثانیه‌ای با ربات Python به‌صورت reply ارسال شد."
                if voice_id > 0:
                    message += f" شناسهٔ پیام ویس: <code>{voice_id}</code>"
            elif fallback_status == "unavailable":
                message += "\n⚠️ پست منتشر شد؛ ویس ساخته نشد، چون FFmpeg/libopus یا منبع صوتی در محیط Python در دسترس نیست."
            elif fallback_status == "ambiguous":
                message += "\n⚠️ نتیجهٔ ارسال ویس به تلگرام نامشخص است؛ کانال را بررسی کنید و برای جلوگیری از تکرار دوباره تلاش نکنید."
            else:
                message += "\n⚠️ پست منتشر شد، اما ساخت یا ارسال ویس در ربات Python ناموفق بود؛ ارسال دوباره انجام نشد."
        else:
            message += "\n⚠️ پست منتشر شد، اما وضعیت صف ویس از WordPress روشن نیست؛ fallback ارسال نشد تا از ویس تکراری جلوگیری شود."
    except APIError as exc:
        if exc.status == 0 or exc.status >= 500:
            message = (
                "⚠️ نتیجهٔ ارسال قطعی نیست؛ کانال را بررسی کنید و برای جلوگیری از پیام تکراری فعلاً دوباره تأیید نکنید.\n"
                + html.escape(exc.message[:220])
            )
        else:
            message = "❌ انتشار انجام نشد: " + html.escape(exc.message[:260])
    except Exception:
        log.exception("manual channel publish failed for post %s", post_id)
        if publish_confirmed:
            message = (
                f"✅ پست <code>{post_id}</code> در کانال منتشر شد.\n"
                "⚠️ وضعیت Voice Note در ربات روشن نشد؛ کانال را بررسی کنید و برای جلوگیری از تکرار دوباره منتشر نکنید."
            )
        else:
            message = "⚠️ نتیجهٔ ارسال قطعی نیست؛ کانال را بررسی کنید و فعلاً دوباره ارسال نکنید."
    await _edit_admin_callback_message(query, message, _admin_markup())


@_admin_only
async def stats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _send_stats(update.effective_message.reply_text, context)


async def admin_stats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    await query.answer()
    users = await count_users()
    stats = await get_stats()
    try:
        health = await api.health()
        health_line = "✅ اتصال سایت برقرار است" if health.get("status") == "ok" else "⚠️ پاسخ سلامت نامعتبر است"
    except Exception as exc:
        health_line = f"⚠️ Health: {html.escape(str(exc)[:160])}"
    text = (
        "📊 <b>آمار ربات آهنگ‌بان</b>\n\n"
        f"👥 کاربران ثبت‌شده: {int(users['total']):,}\n"
        f"🟢 فعال در ۷ روز: {int(users['active_7d']):,}\n"
        f"🔍 جست‌وجوها: {int(stats['searches_total']):,}\n"
        f"🎵 بازدید آهنگ: {int(stats['song_views_total']):,}\n"
        f"🎤 بازدید خواننده: {int(stats['artist_views_total']):,}\n\n"
        f"{health_line}\n🕐 {time.strftime('%Y-%m-%d %H:%M:%S')}"
    )
    await _edit_admin_callback_message(query, text, _admin_markup())


async def _send_stats(reply, context: ContextTypes.DEFAULT_TYPE):
    users = await count_users()
    stats = await get_stats()
    try:
        health = await api.health()
        health_line = "✅ اتصال سایت برقرار است" if health.get("status") == "ok" else "⚠️ پاسخ سلامت نامعتبر است"
    except Exception as exc:
        health_line = f"⚠️ Health: {html.escape(str(exc)[:160])}"
    text = (
        "📊 <b>آمار ربات آهنگ‌بان</b>\n\n"
        f"👥 کاربران ثبت‌شده: {int(users['total']):,}\n"
        f"🟢 فعال در ۷ روز: {int(users['active_7d']):,}\n"
        f"🔍 جست‌وجوها: {int(stats['searches_total']):,}\n"
        f"🎵 بازدید آهنگ: {int(stats['song_views_total']):,}\n"
        f"🎤 بازدید خواننده: {int(stats['artist_views_total']):,}\n\n"
        f"{health_line}\n🕐 {time.strftime('%Y-%m-%d %H:%M:%S')}"
    )
    await reply(text, parse_mode=ParseMode.HTML, reply_markup=_admin_markup())


@_admin_only
async def health_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        health = await api.health()
        text = "✅ سلامت سایت:\n<pre>" + html.escape(str(health)) + "</pre>"
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)
    except Exception as exc:
        await update.effective_message.reply_text("❌ " + html.escape(str(exc)[:300]), parse_mode=ParseMode.HTML)


async def admin_health_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    await query.answer()
    try:
        health = await api.health()
        text = "✅ سلامت سایت:\n<pre>" + html.escape(str(health)) + "</pre>"
    except Exception as exc:
        text = "❌ خطا در Health: " + html.escape(str(exc)[:300])
    await _edit_admin_callback_message(query, text, _admin_markup())


@_admin_only
async def cache_clear_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        await api.cache_clear()
        api.invalidate()
        await update.effective_message.reply_text("✅ کش وردپرس و کش محلی ربات پاک شد.")
    except Exception as exc:
        await update.effective_message.reply_text("❌ پاک‌سازی کش ناموفق بود: " + html.escape(str(exc)[:240]), parse_mode=ParseMode.HTML)


async def admin_cache_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    await query.answer()
    markup = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ تأیید پاک‌سازی", callback_data="admin:cache_clear"),
        InlineKeyboardButton("لغو", callback_data="admin:menu"),
    ]])
    await _edit_admin_callback_message(query, "🧹 کش نتایج آهنگ‌بان پاک شود؟ داده‌های اصلی وردپرس تغییر نمی‌کنند.", markup)


async def admin_cache_clear_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    await query.answer("در حال پاک‌سازی…")
    try:
        await api.cache_clear()
        api.invalidate()
        await _edit_admin_callback_message(query, "✅ کش افزونه و ربات پاک شد.", _admin_markup())
    except Exception as exc:
        await _edit_admin_callback_message(
            query,
            "❌ خطا در پاک‌سازی: " + html.escape(str(exc)[:240]),
            _admin_markup(),
        )


async def admin_users_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    try:
        parts = query.data.split(":")
        page = max(1, int(parts[3])) if len(parts) == 4 and parts[2] == "page" else 1
    except (AttributeError, ValueError):
        page = 1
    await query.answer()

    data = await list_users_page(page=page, per_page=10)
    total = int(data["total"])
    total_pages = max(1, (total + data["per_page"] - 1) // data["per_page"])
    page = min(max(1, page), total_pages)
    if page != data["page"]:
        data = await list_users_page(page=page, per_page=10)

    lines = [
        f"👥 <b>مدیریت کاربران</b> — {total:,} کاربر".replace(",", "٬"),
        f"صفحهٔ {page} از {total_pages}\n",
    ]
    if data["results"]:
        for user in data["results"]:
            user_id = int(user.get("user_id") or 0)
            username = str(user.get("username") or "").strip()
            name = " ".join(
                part for part in (str(user.get("first_name") or "").strip(), str(user.get("last_name") or "").strip()) if part
            )
            status = "⛔ مسدود" if bool(user.get("blocked")) else "✅ فعال"
            admin_badge = " · 🛠 ادمین" if bool(user.get("is_admin")) else ""
            last_seen = int(user.get("last_seen") or 0)
            last_seen_text = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(last_seen)) if last_seen > 0 else "نامشخص"
            details = []
            if name:
                details.append(html.escape(name[:80]))
            if username:
                details.append("@" + html.escape(username.lstrip("@")[:64]))
            identity = " — ".join(details)
            suffix = f" — {identity}" if identity else ""
            lines.append(
                f"• ID: <code>{user_id}</code>{suffix}\n"
                f"  {status}{admin_badge} · آخرین فعالیت: {last_seen_text}"
            )
    else:
        lines.append("هنوز کاربری در پایگاه محلی ربات ثبت نشده است.")
    lines.extend([
        "",
        "مسدودکردن شناسه: <code>/block 123456789</code>",
        "رفع مسدودی: <code>/unblock 123456789</code>",
    ])

    keyboard = []
    navigation = []
    if page > 1:
        navigation.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"admin:users:page:{page - 1}"))
    if total_pages > 1:
        navigation.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        navigation.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"admin:users:page:{page + 1}"))
    if navigation:
        keyboard.append(navigation)
    keyboard.extend([
        [InlineKeyboardButton("🔄 تازه‌سازی", callback_data=f"admin:users:page:{page}")],
        [InlineKeyboardButton("🛠 پنل مدیریت", callback_data="admin:menu")],
    ])
    await _edit_admin_callback_message(query, "\n".join(lines), InlineKeyboardMarkup(keyboard))


async def admin_broadcast_help_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    await query.answer()
    await _edit_admin_callback_message(
        query,
        "📢 برای ساخت پیش‌نمایش بفرستید:\n<code>/broadcast متن پیام</code>\n\n"
        "ارسال عمومی فقط پس از تأیید دکمه انجام می‌شود و به کاربران مسدودشده فرستاده نمی‌شود.",
        _admin_markup(),
    )


@_admin_only
async def block_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit() or int(context.args[0]) <= 0:
        await update.effective_message.reply_text("استفاده: /block <شناسهٔ عددی کاربر>")
        return
    user_id = int(context.args[0])
    if is_admin(user_id):
        await update.effective_message.reply_text("⚠️ ادمین را نمی‌توان مسدود کرد.")
        return
    await set_blocked(user_id, True)
    await update.effective_message.reply_text(f"⛔ کاربر {user_id} مسدود شد.", reply_markup=_admin_markup())


@_admin_only
async def unblock_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit() or int(context.args[0]) <= 0:
        await update.effective_message.reply_text("استفاده: /unblock <شناسهٔ عددی کاربر>")
        return
    user_id = int(context.args[0])
    await set_blocked(user_id, False)
    await update.effective_message.reply_text(f"✅ کاربر {user_id} آزاد شد.", reply_markup=_admin_markup())


async def broadcast_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not is_admin(user.id):
        await update.effective_message.reply_text("⛔ این دستور فقط برای ادمین مجاز است.")
        return
    text = " ".join(context.args) if context.args else ""
    if not text:
        await update.effective_message.reply_text("استفاده: /broadcast <متن>\nپیش‌نمایش ارسال می‌شود و نیاز به تأیید دارد.")
        return
    text = text[:3200]
    context.user_data["broadcast_text"] = text
    context.user_data["broadcast_confirmation_token"] = secrets.token_urlsafe(24)
    context.user_data["broadcast_created_at"] = time.time()
    markup = InlineKeyboardMarkup([[
        InlineKeyboardButton("📢 تأیید ارسال", callback_data="admin:broadcast_confirm"),
        InlineKeyboardButton("لغو", callback_data="admin:broadcast_cancel"),
    ]])
    await update.effective_message.reply_text(
        "📢 پیش‌نمایش پیام همگانی:\n\n" + text + "\n\nبا دکمهٔ زیر تأیید کنید.",
        reply_markup=markup,
    )


async def _queue_broadcast_confirmation(context: ContextTypes.DEFAULT_TYPE, admin_chat_id: int) -> dict | None:
    text = context.user_data.get("broadcast_text")
    token = str(context.user_data.get("broadcast_confirmation_token") or "")
    created_at = float(context.user_data.get("broadcast_created_at") or 0)
    if not text or not token or created_at <= 0 or time.time() - created_at > 600:
        return None
    try:
        return await create_broadcast_job(
            admin_chat_id,
            text,
            confirmation_token=token,
        )
    except Exception:
        log.exception("could not persist an administrator-confirmed broadcast")
        return None


def _broadcast_queued_text(job: dict) -> str:
    verb = "قبلاً در صف بود" if job.get("duplicate") else "در صف پایدار قرار گرفت"
    return (
        f"✅ ارسال {verb}.\n"
        f"شناسه: <code>{int(job['id'])}</code>\n"
        f"گیرندگان ثبت‌شده هنگام تأیید: <b>{int(job['total'])}</b>\n"
        "ارسال در worker پس‌زمینه انجام می‌شود؛ نتیجه پس از پایان جداگانه گزارش خواهد شد."
    )


@_admin_only
async def broadcast_confirm_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    job = await _queue_broadcast_confirmation(context, update.effective_chat.id)
    if not job:
        await update.effective_message.reply_text(
            "❌ صف پیام همگانی ذخیره نشد یا پیش‌نمایش منقضی شده است؛ وضعیت را بررسی و دوباره /broadcast را بزنید."
        )
        return
    context.user_data.pop("broadcast_text", None)
    context.user_data.pop("broadcast_confirmation_token", None)
    context.user_data.pop("broadcast_created_at", None)
    await update.effective_message.reply_text(_broadcast_queued_text(job), parse_mode=ParseMode.HTML)


async def admin_broadcast_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    job = await _queue_broadcast_confirmation(context, update.effective_chat.id)
    if not job:
        await query.answer("صف ذخیره نشد یا پیش‌نمایش منقضی شده است؛ دوباره /broadcast را بسازید.", show_alert=True)
        return
    context.user_data.pop("broadcast_text", None)
    context.user_data.pop("broadcast_confirmation_token", None)
    context.user_data.pop("broadcast_created_at", None)
    await query.answer("ارسال با موفقیت در صف پایدار ثبت شد.")
    await query.edit_message_text(_broadcast_queued_text(job), parse_mode=ParseMode.HTML, reply_markup=_admin_markup())


async def admin_broadcast_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _authorized_callback(update):
        await query.answer("⛔ دسترسی ادمین لازم است.", show_alert=True)
        return
    context.user_data.pop("broadcast_text", None)
    context.user_data.pop("broadcast_confirmation_token", None)
    context.user_data.pop("broadcast_created_at", None)
    await query.answer("ارسال لغو شد.")
    await query.edit_message_text("✅ پیام همگانی لغو شد.", reply_markup=_admin_markup())
