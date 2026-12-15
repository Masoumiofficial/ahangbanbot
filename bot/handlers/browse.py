"""Browse published WordPress music by publication date or category."""

import html
import logging
import math

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from ..api_client import api
from ..utils.formatters import song_list_item

log = logging.getLogger("ahangban.browse")
PER_PAGE = 5
CATEGORY_PAGE_SIZE = 8
TAXONOMY_PAGE_SIZE = 8


async def _show_loading(update: Update, text: str) -> bool:
    """Show a loading state and return whether the final result should edit it."""
    query = update.callback_query
    if query:
        await query.answer()
        if query.message:
            try:
                await query.edit_message_text(text)
            except Exception:
                log.debug("could not edit browse loading message", exc_info=True)
        return True

    message = update.effective_message
    if message:
        await message.reply_text(text)
    return False


async def _show_result(update: Update, text: str, markup: InlineKeyboardMarkup, *, edit: bool) -> None:
    query = update.callback_query
    if edit and query:
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
            return
        except Exception:
            log.debug("could not edit browse result; sending a new message", exc_info=True)
    message = update.effective_message
    if message:
        await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


def _page_count(total: object, per_page: object) -> int:
    try:
        count = max(0, int(total or 0))
        size = max(1, int(per_page or PER_PAGE))
    except (TypeError, ValueError):
        return 1
    return max(1, math.ceil(count / size))


async def _browse(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str, page: int = 1):
    """Show newest/oldest published posts or the existing popularity feed."""
    page = max(1, min(1000, int(page)))
    edit = await _show_loading(update, "⏳ در حال بارگذاری آثار…")
    chat = update.effective_chat
    if chat:
        try:
            await chat.send_action("typing")
        except Exception:
            pass

    try:
        if kind in {"latest", "oldest"}:
            sort = "oldest" if kind == "oldest" else "newest"
            data = await api.latest(page=page, per_page=PER_PAGE, sort=sort)
            title = "🕰 آثار از قدیمی به جدید" if sort == "oldest" else "🆕 جدیدترین آثار"
        elif kind == "popular":
            data = await api.popular(page=page, per_page=PER_PAGE)
            title = "🔥 محبوب‌ترین‌های ماه"
        else:
            return
    except Exception as exc:
        log.warning("WordPress browse request failed (%s)", type(exc).__name__, exc_info=True)
        await _show_result(update, "❌ فهرست آثار فعلاً در دسترس نیست؛ کمی بعد دوباره تلاش کنید.", _home_markup(), edit=edit)
        return

    results = data.get("results") or []
    total = data.get("total") or len(results)
    per_page = data.get("per_page") or PER_PAGE
    total_pages = _page_count(total, per_page)
    if not results:
        await _show_result(update, "فعلاً اثری برای نمایش پیدا نشد.", _home_markup(), edit=edit)
        return

    header = f"{title} — صفحهٔ {page} از {total_pages}\n"
    lines = [song_list_item(item, (page - 1) * per_page + index + 1) for index, item in enumerate(results)]
    text = header + "\n" + "\n\n".join(lines)

    keyboard = []
    for item in results:
        song_id = item.get("id")
        if not song_id:
            continue
        song_title = (item.get("song") or item.get("title") or str(song_id))[:30]
        artist = (item.get("artist") or "")[:20]
        label = f"{song_title} — {artist}" if artist else song_title
        keyboard.append([InlineKeyboardButton(f"🎵 {label}", callback_data=f"song:{int(song_id)}")])

    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"browse:{kind}:{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"browse:{kind}:{page + 1}"))
    keyboard.append(nav)
    keyboard.append([InlineKeyboardButton("🏠 خانه", callback_data="home")])
    await _show_result(update, text, InlineKeyboardMarkup(keyboard), edit=edit)


async def latest_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args if hasattr(context, "args") else []
    page = int(args[0]) if args and str(args[0]).isdigit() else 1
    await _browse(update, context, "latest", page)


async def oldest_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args if hasattr(context, "args") else []
    page = int(args[0]) if args and str(args[0]).isdigit() else 1
    await _browse(update, context, "oldest", page)


async def popular_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args if hasattr(context, "args") else []
    page = int(args[0]) if args and str(args[0]).isdigit() else 1
    await _browse(update, context, "popular", page)


async def browse_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    parts = (update.callback_query.data or "").split(":")
    if len(parts) != 3 or parts[1] not in {"latest", "oldest", "popular"}:
        await update.callback_query.answer()
        return
    try:
        page = max(1, min(1000, int(parts[2])))
    except (TypeError, ValueError):
        page = 1
    await _browse(update, context, parts[1], page)


def _home_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🏠 خانه", callback_data="home")]])


def _category_list_markup(categories: list[dict], page: int, total_pages: int) -> InlineKeyboardMarkup:
    start = (page - 1) * CATEGORY_PAGE_SIZE
    rows = []
    for category in categories[start : start + CATEGORY_PAGE_SIZE]:
        category_id = category.get("id")
        if not category_id:
            continue
        label = str(category.get("name") or "دسته")[:50]
        count = int(category.get("count") or 0)
        suffix = f" ({count})" if count > 0 else ""
        rows.append([InlineKeyboardButton(f"🗂 {label}{suffix}", callback_data=f"category:{int(category_id)}:1")])

    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"categories:page:{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"categories:page:{page + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton("🏠 خانه", callback_data="home")])
    return InlineKeyboardMarkup(rows)


async def _show_categories(update: Update, page: int = 1):
    edit = await _show_loading(update, "⏳ در حال دریافت دسته‌بندی‌های آثار…")
    try:
        data = await api.categories()
    except Exception as exc:
        log.warning("WordPress categories request failed (%s)", type(exc).__name__, exc_info=True)
        await _show_result(update, "❌ دسته‌بندی آثار فعلاً در دسترس نیست؛ کمی بعد دوباره تلاش کنید.", _home_markup(), edit=edit)
        return

    categories = data.get("results") or []
    if not categories:
        await _show_result(update, "در WordPress دسته‌بندیِ دارای اثر موسیقی پیدا نشد.", _home_markup(), edit=edit)
        return

    total_pages = max(1, math.ceil(len(categories) / CATEGORY_PAGE_SIZE))
    page = max(1, min(total_pages, int(page)))
    text = "🗂 <b>دسته‌بندی آثار</b>\n\nیک دسته را انتخاب کنید؛ آثار هر دسته از قدیمی به جدید مرتب می‌شوند."
    await _show_result(update, text, _category_list_markup(categories, page, total_pages), edit=edit)


async def categories_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _show_categories(update, page=1)


async def categories_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    parts = (update.callback_query.data or "").split(":")
    try:
        page = int(parts[2]) if len(parts) == 3 and parts[:2] == ["categories", "page"] else 1
    except (TypeError, ValueError):
        page = 1
    await _show_categories(update, page=page)


async def _begin_browse_view(update: Update, text: str, *, edit: bool) -> bool:
    if edit:
        return await _show_loading(update, text)
    chat = update.effective_chat
    if chat:
        try:
            await chat.send_action("typing")
        except TelegramError:
            log.debug("could not send typing action for browse deep-link", exc_info=True)
    return False


async def _show_category_songs(update: Update, category_id: int, page: int, *, edit: bool) -> None:
    edit = await _begin_browse_view(update, "⏳ در حال دریافت آثار این دسته…", edit=edit)
    try:
        data = await api.category_songs(category_id, page=page, per_page=PER_PAGE, sort="oldest")
    except Exception as exc:
        log.warning("WordPress category browse failed (%s)", type(exc).__name__, exc_info=True)
        await _show_result(update, "❌ آثار این دسته فعلاً در دسترس نیستند.", _home_markup(), edit=edit)
        return

    results = data.get("results") or []
    category = data.get("category") or {}
    category_name = html.escape(str(category.get("name") or "دسته‌بندی"))
    total = int(data.get("total") or 0)
    per_page = int(data.get("per_page") or PER_PAGE)
    total_pages = _page_count(total, per_page)
    if not results:
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("↩️ همهٔ دسته‌بندی‌ها", callback_data="categories:page:1")],
            [InlineKeyboardButton("🏠 خانه", callback_data="home")],
        ])
        await _show_result(update, f"در دستهٔ «{category_name}» اثری پیدا نشد.", markup, edit=edit)
        return

    text = f"🗂 <b>{category_name}</b> — از قدیمی به جدید · صفحهٔ {page} از {total_pages}\n\n"
    text += "\n\n".join(
        song_list_item(item, (page - 1) * per_page + index + 1)
        for index, item in enumerate(results)
    )
    rows = []
    for item in results:
        song_id = item.get("id")
        if not song_id:
            continue
        song_title = str(item.get("song") or item.get("title") or song_id)[:35]
        artist = str(item.get("artist") or "")[:18]
        label = f"{song_title} — {artist}" if artist else song_title
        rows.append([InlineKeyboardButton(f"🎵 {label}", callback_data=f"song:{int(song_id)}")])

    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"category:{category_id}:{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"category:{category_id}:{page + 1}"))
    rows.extend([
        nav,
        [InlineKeyboardButton("↩️ همهٔ دسته‌بندی‌ها", callback_data="categories:page:1")],
        [InlineKeyboardButton("🏠 خانه", callback_data="home")],
    ])
    await _show_result(update, text, InlineKeyboardMarkup(rows), edit=edit)


async def category_songs_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    parts = (update.callback_query.data or "").split(":")
    if len(parts) != 3:
        await update.callback_query.answer()
        return
    try:
        category_id = int(parts[1])
        page = max(1, min(1000, int(parts[2])))
    except (TypeError, ValueError):
        await update.callback_query.answer("دسته‌بندی نامعتبر است.", show_alert=True)
        return
    if category_id <= 0:
        await update.callback_query.answer("دسته‌بندی نامعتبر است.", show_alert=True)
        return
    await _show_category_songs(update, category_id, page, edit=True)


_TAXONOMY_PRESENTATION = {
    "genre": {"list_name": "ژانرها", "singular": "ژانر", "emoji": "🎼"},
    "mood": {"list_name": "حال‌وهواها", "singular": "حال‌وهوا", "emoji": "🎭"},
}


def _taxonomy_list_markup(kind: str, terms: list[dict], page: int, total_pages: int) -> InlineKeyboardMarkup:
    start = (page - 1) * TAXONOMY_PAGE_SIZE
    rows = []
    for term in terms[start : start + TAXONOMY_PAGE_SIZE]:
        try:
            term_id = int(term.get("id") or 0)
            count = max(0, int(term.get("count") or 0))
        except (TypeError, ValueError):
            continue
        if term_id <= 0:
            continue
        label = str(term.get("name") or _TAXONOMY_PRESENTATION[kind]["singular"])[:50]
        suffix = f" ({count})" if count > 0 else ""
        rows.append([
            InlineKeyboardButton(
                f"{_TAXONOMY_PRESENTATION[kind]['emoji']} {label}{suffix}",
                callback_data=f"{kind}:{term_id}:1",
            )
        ])

    plural = f"{kind}s"
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"{plural}:page:{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"{plural}:page:{page + 1}"))
    rows.extend([nav, [InlineKeyboardButton("🏠 خانه", callback_data="home")]])
    return InlineKeyboardMarkup(rows)


async def _fetch_taxonomy_terms(kind: str) -> dict:
    if kind == "genre":
        return await api.genres()
    if kind == "mood":
        return await api.moods()
    raise ValueError("نوع دسته‌بندی نامعتبر است.")


async def _fetch_taxonomy_songs(kind: str, term_id: int, page: int) -> dict:
    if kind == "genre":
        return await api.genre_songs(term_id, page=page, per_page=PER_PAGE, sort="oldest")
    if kind == "mood":
        return await api.mood_songs(term_id, page=page, per_page=PER_PAGE, sort="oldest")
    raise ValueError("نوع دسته‌بندی نامعتبر است.")


async def _show_taxonomy_terms(update: Update, kind: str, page: int = 1) -> None:
    presentation = _TAXONOMY_PRESENTATION[kind]
    edit = await _show_loading(update, f"⏳ در حال دریافت {presentation['list_name']}…")
    try:
        data = await _fetch_taxonomy_terms(kind)
    except Exception as exc:
        log.warning("WordPress %s list request failed (%s)", kind, type(exc).__name__, exc_info=True)
        await _show_result(
            update,
            f"❌ فهرست {presentation['list_name']} فعلاً در دسترس نیست؛ کمی بعد دوباره تلاش کنید.",
            _home_markup(),
            edit=edit,
        )
        return

    terms = data.get("results") or []
    if not terms:
        await _show_result(
            update,
            f"در WordPress {presentation['singular']}ِ دارای اثر موسیقی پیدا نشد.",
            _home_markup(),
            edit=edit,
        )
        return

    total_pages = max(1, math.ceil(len(terms) / TAXONOMY_PAGE_SIZE))
    page = max(1, min(total_pages, int(page)))
    text = (
        f"{presentation['emoji']} <b>{presentation['list_name']}</b>\n\n"
        "یک مورد را انتخاب کنید؛ آثار آن از قدیمی به جدید مرتب می‌شوند."
    )
    await _show_result(
        update,
        text,
        _taxonomy_list_markup(kind, terms, page, total_pages),
        edit=edit,
    )


async def genres_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _show_taxonomy_terms(update, "genre", page=1)


async def moods_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _show_taxonomy_terms(update, "mood", page=1)


async def taxonomy_terms_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    parts = (update.callback_query.data or "").split(":")
    if len(parts) != 3 or parts[0] not in {"genres", "moods"} or parts[1] != "page":
        await update.callback_query.answer()
        return
    try:
        page = max(1, min(1000, int(parts[2])))
    except (TypeError, ValueError):
        page = 1
    kind = "genre" if parts[0] == "genres" else "mood"
    await _show_taxonomy_terms(update, kind, page=page)


async def _show_taxonomy_songs(update: Update, kind: str, term_id: int, page: int, *, edit: bool) -> None:
    presentation = _TAXONOMY_PRESENTATION[kind]
    edit = await _begin_browse_view(
        update,
        f"⏳ در حال دریافت آثار این {presentation['singular']}…",
        edit=edit,
    )
    try:
        data = await _fetch_taxonomy_songs(kind, term_id, page)
    except Exception as exc:
        log.warning("WordPress %s browse request failed (%s)", kind, type(exc).__name__, exc_info=True)
        await _show_result(
            update,
            f"❌ آثار این {presentation['singular']} فعلاً در دسترس نیستند.",
            _home_markup(),
            edit=edit,
        )
        return

    results = data.get("results") or []
    term = data.get("term") or {}
    term_name = html.escape(str(term.get("name") or presentation["singular"]))
    total = int(data.get("total") or 0)
    per_page = int(data.get("per_page") or PER_PAGE)
    total_pages = _page_count(total, per_page)
    list_callback = "genres:page:1" if kind == "genre" else "moods:page:1"
    if not results:
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"↩️ همهٔ {presentation['list_name']}", callback_data=list_callback)],
            [InlineKeyboardButton("🏠 خانه", callback_data="home")],
        ])
        await _show_result(
            update,
            f"در {presentation['singular']} «{term_name}» اثری پیدا نشد.",
            markup,
            edit=edit,
        )
        return

    text = (
        f"{presentation['emoji']} <b>{presentation['singular']}: {term_name}</b>"
        f" — از قدیمی به جدید · صفحهٔ {page} از {total_pages}\n\n"
    )
    text += "\n\n".join(
        song_list_item(item, (page - 1) * per_page + index + 1)
        for index, item in enumerate(results)
    )
    rows = []
    for item in results:
        song_id = item.get("id")
        if not song_id:
            continue
        song_title = str(item.get("song") or item.get("title") or song_id)[:35]
        artist = str(item.get("artist") or "")[:18]
        label = f"{song_title} — {artist}" if artist else song_title
        rows.append([InlineKeyboardButton(f"🎵 {label}", callback_data=f"song:{int(song_id)}")])

    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"{kind}:{term_id}:{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"{kind}:{term_id}:{page + 1}"))
    rows.extend([
        nav,
        [InlineKeyboardButton(f"↩️ همهٔ {presentation['list_name']}", callback_data=list_callback)],
        [InlineKeyboardButton("🏠 خانه", callback_data="home")],
    ])
    await _show_result(update, text, InlineKeyboardMarkup(rows), edit=edit)


async def taxonomy_songs_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    parts = (update.callback_query.data or "").split(":")
    if len(parts) != 3 or parts[0] not in _TAXONOMY_PRESENTATION:
        await update.callback_query.answer()
        return
    try:
        term_id = int(parts[1])
        page = max(1, min(1000, int(parts[2])))
    except (TypeError, ValueError):
        await update.callback_query.answer("شناسهٔ انتخاب‌شده معتبر نیست.", show_alert=True)
        return
    if term_id <= 0:
        await update.callback_query.answer("شناسهٔ انتخاب‌شده معتبر نیست.", show_alert=True)
        return
    await _show_taxonomy_songs(update, parts[0], term_id, page, edit=True)


async def open_browse_term(update: Update, kind: str, term_id: int) -> None:
    """Open one real WordPress category, genre, or mood from a Telegram start link."""
    try:
        term_id = int(term_id)
    except (TypeError, ValueError):
        return
    if term_id <= 0:
        return
    if kind == "category":
        await _show_category_songs(update, term_id, page=1, edit=False)
    elif kind in _TAXONOMY_PRESENTATION:
        await _show_taxonomy_songs(update, kind, term_id, page=1, edit=False)
