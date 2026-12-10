import logging
import time

from telegram import Update
from telegram.ext import ContextTypes

from ..config import is_admin
from ..db import is_blocked
from ..utils.formatters import help_text, welcome_text
from ..utils.keyboards import main_inline

log = logging.getLogger("ahangban.start")


async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    context.user_data.pop("search_mode", None)
    context.user_data.pop("search_mode_expires_at", None)
    if await is_blocked(user.id):
        await update.message.reply_text("⛔ شما مسدود شده‌اید. برای پشتیبانی پیام دهید: @ahangban_support")
        return
    # Channel posts can deep-link to a song or an exact WordPress category/genre/mood term.
    if context.args and len(context.args) == 1:
        import re
        match = re.fullmatch(r"song_([1-9][0-9]*)", context.args[0])
        if match:
            from .song import _show_song
            await _show_song(update, context, int(match.group(1)), edit=False)
            return
        match = re.fullmatch(r"(category|genre|mood)_([1-9][0-9]{0,18})", context.args[0])
        if match:
            from .browse import open_browse_term
            await open_browse_term(update, match.group(1), int(match.group(2)))
            return

    name = user.first_name or ""
    admin = is_admin(user.id)
    # Keep /start to one polished message; the previous two-message menu was redundant.
    await update.message.reply_text(
        welcome_text(name),
        parse_mode="HTML",
        reply_markup=main_inline(admin),
    )

async def help_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user and await is_blocked(user.id):
        return
    await update.message.reply_text(
        help_text(),
        parse_mode="HTML",
        reply_markup=main_inline(is_admin(user.id) if user else False),
    )

async def ping_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from ..api_client import api
    try:
        data = await api.health()
        if data.get('status') != 'ok':
            raise RuntimeError('پاسخ سلامت سایت معتبر نیست')
        await update.message.reply_text("✅ اتصال امن به سرویس آهنگ‌بان برقرار است.")
    except Exception as e:
        # Keep transport/auth detail in server logs only; never echo credentials or raw errors.
        log.warning("health check failed (%s)", type(e).__name__)
        await update.message.reply_text("❌ اتصال امن به سرویس آهنگ‌بان برقرار نشد؛ بعداً دوباره تلاش کن.")

async def help_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = update.effective_user
    await query.edit_message_text(
        help_text(),
        parse_mode="HTML",
        reply_markup=main_inline(is_admin(user.id) if user else False),
    )

async def home_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = update.effective_user
    text = "🏠 <b>منوی اصلی آهنگ‌بان</b>\n\nنام آهنگ یا خواننده را بنویسید یا یکی از گزینه‌ها را انتخاب کنید."
    markup = main_inline(is_admin(user.id) if user else False)
    try:
        if query.message and any(getattr(query.message, kind, None) for kind in ("photo", "video", "audio", "document")):
            await query.edit_message_caption(caption=text, parse_mode="HTML", reply_markup=markup)
        else:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
    except Exception:
        if query.message:
            await query.message.reply_text(text, parse_mode="HTML", reply_markup=markup)


async def search_prompt_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.message:
        context.user_data.pop("search_mode", None)
        context.user_data.pop("search_mode_expires_at", None)
        await query.message.reply_text("🎵 نام آهنگ یا خواننده را بفرستید؛ مثلاً: محسن یگانه — بی‌تاب")

async def artist_search_prompt_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    context.user_data["search_mode"] = "artist"
    context.user_data["search_mode_expires_at"] = time.time() + 600
    if query.message:
        await query.message.reply_text("🎤 نام خواننده را بفرستید؛ مثلاً: معین یا گوگوش")

async def noop_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer("—")
