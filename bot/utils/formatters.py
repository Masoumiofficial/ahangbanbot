import html
import re

from .dates import format_jalali_date


def esc(text: str) -> str:
    return html.escape(text or "")

def song_caption(song: dict) -> str:
    """
    کپشن فارسی برای کارت آهنگ — HTML (parse_mode=HTML)
    """
    title = esc(song.get("title") or song.get("song") or "—")
    song_name = esc(song.get("song") or "")
    artist = esc(song.get("artist") or "")
    type_label = esc(song.get("type") or "")
    # Display the track's original release date, never WordPress post_date.
    date = format_jalali_date(song.get("release_date"))
    views = song.get("views")
    permalink = song.get("permalink") or ""

    lines = []
    lines.append(f"🎵 <b>{title}</b>")
    if song_name and song_name != title:
        lines.append(f"🎶 اثر: <b>{song_name}</b>")
    if artist:
        lines.append(f"👤 خواننده: <b>{artist}</b>")
    if type_label:
        lines.append(f"🏷 نوع: {type_label}")
    if date:
        lines.append(f"📅 انتشار: {date}")
    if views:
        lines.append(f"👁 بازدید: {views:,}".replace(",", "٬"))
    if permalink:
        lines.append(f'🔗 <a href="{esc(permalink)}">صفحه در آهنگ‌بان</a>')

    return "\n".join(lines)

def song_list_item(song: dict, idx: int = 0) -> str:
    prefix = f"{idx}. " if idx else "• "
    title = esc(song.get("song") or song.get("title") or "—")
    artist = esc(song.get("artist") or "")
    type_label = esc(song.get("type") or "")
    if artist:
        return f"{prefix}<b>{title}</b> — {artist} <i>({type_label})</i>"
    return f"{prefix}<b>{title}</b> <i>({type_label})</i>"

def artist_caption(term: dict, buckets: dict = None) -> str:
    name = esc(term.get("name") or "—")
    count = term.get("count", 0)
    desc = term.get("description") or ""
    # Strip HTML for description preview
    if desc:
        import re
        desc = re.sub(r"<[^>]+>", "", desc).strip()
        if len(desc) > 300:
            desc = desc[:300] + "…"
        desc = esc(desc)

    lines = [f"🎤 <b>{name}</b>"]
    if count:
        lines.append(f"🎵 تعداد آثار: <b>{count}</b>")
    if buckets:
        parts = []
        for k, label in [("audio", "آهنگ"), ("album", "آلبوم"), ("video", "موزیک‌ویدیو"), ("other", "سایر")]:
            if buckets.get(k):
                parts.append(f"{buckets[k]} {label}")
        if parts:
            lines.append("📊 " + " · ".join(parts))
    if desc:
        lines.append(f"\n{desc}")
    if term.get("link"):
        lines.append(f'\n🔗 <a href="{esc(term["link"])}">صفحه در سایت</a>')
    return "\n".join(lines)

def artist_biography_text(term: dict, max_length: int = 3500) -> str:
    """Render the full WordPress artist term description as safe Telegram HTML."""
    name = esc(term.get("name") or "هنرمند")
    description = term.get("description") or ""
    description = re.sub(r"<br\s*/?>", "\n", description, flags=re.IGNORECASE)
    description = re.sub(r"</p\s*>", "\n\n", description, flags=re.IGNORECASE)
    description = re.sub(r"<[^>]*>", "", description)
    description = html.unescape(description)
    description = re.sub(r"[ \t]+\n", "\n", description)
    description = re.sub(r"\n{3,}", "\n\n", description).strip()

    if not description:
        body = "برای این هنرمند بیوگرافی‌ای در سایت ثبت نشده است."
    else:
        body = html.escape(description)
        if len(body) > max_length:
            body = body[:max_length]
            # Don't leave a partial HTML entity at the end of the message.
            if body.rfind("&") > body.rfind(";"):
                body = body[:body.rfind("&")]
            body = body.rstrip() + "…"

    return f"📖 <b>بیوگرافی {name}</b>\n\n{body}"


def search_header(query: str, total: int, page: int, per_page: int) -> str:
    q = esc(query)
    total_fa = f"{total:,}".replace(",", "٬")
    return f"🔍 نتایج برای «<b>{q}</b>» — {total_fa} مورد (صفحه {page})"

def no_results(query: str) -> str:
    q = esc(query)
    return (
        f"😕 نتیجه‌ای برای «<b>{q}</b>» یافت نشد.\n\n"
        "پیشنهادها:\n"
        "• املای نام خواننده/آهنگ را بررسی کنید (ی/ي، ک/ك یکسان‌سازی می‌شود)\n"
        "• فقط بخشی از نام را بنویسید (مثلاً «یگانه» به‌جای نام کامل)\n"
        "• از دکمهٔ «فهرست خوانندگان» برای مرور الفبایی استفاده کنید"
    )

def lyrics_text(song: dict) -> str:
    title = esc(song.get("song") or song.get("title") or "")
    artist = esc(song.get("artist") or "")
    lyrics = song.get("lyrics") or ""
    # Keep allowed HTML but escape
    # lyrics already wp_kses_post from API — we trust it but re-escape for safety
    # For Telegram HTML we need to convert <p><br> to \n and strip tags
    if not lyrics:
        return "متنی برای این اثر ثبت نشده است."
    import re
    # Simple tag strip for Telegram
    lyrics = re.sub(r"<br\s*/?>", "\n", lyrics, flags=re.I)
    lyrics = re.sub(r"</p>", "\n\n", lyrics, flags=re.I)
    lyrics = re.sub(r"<[^>]+>", "", lyrics)
    lyrics = html.unescape(lyrics).strip()
    lyrics = html.escape(lyrics)
    lyrics = re.sub(r"\n{3,}", "\n\n", lyrics)
    # Limit for Telegram (4096)
    header = f"📝 متن ترانهٔ «{title}»"
    if artist:
        header += f" از {artist}"
    full = header + "\n" + "─" * 20 + "\n" + lyrics
    if len(full) > 4000:
        full = full[:4000] + "…\n\n(متن کامل در سایت)"
    return full

def welcome_text(name: str = "") -> str:
    n = f" {esc(name)}" if name else ""
    return (
        f"سلام{n} عزیز! 👋\n\n"
        "به <b>ربات رسمی آهنگ‌بان</b> خوش آمدید 🎶\n"
        "اینجا می‌توانید جدیدترین آهنگ‌ها را جست‌وجو، گوش دهید و دانلود کنید — مستقیم از آرشیو واقعی سایت.\n\n"
        "✨ امکانات:\n"
        "• 🔍 جست‌وجو بر اساس نام آهنگ یا خواننده (با هوش فارسی: ی/ي و ک/ك فرقی نمی‌کند)\n"
        "• 🎤 مرور همهٔ خوانندگان به ترتیب الفبای فارسی\n"
        "• ❤️ پسندیدن آهنگ‌ها و نگه‌داشتن فهرست شخصی\n"
        "• 🔗 اتصال حساب Taranehyar با کد یک‌بارمصرف\n"
        "• 🔔 دنبال‌کردن هنرمندان و دیدن تازه‌هایشان\n"
        "• 🆕 جدیدترین، 🕰 قدیمی به جدید و 🗂 مرور آثار بر اساس دسته‌بندی WordPress\n"
        "• 🎼 مرور ژانرها و 🎭 حال‌وهواهای واقعی ثبت‌شده در WordPress\n"
        "• 💿 کیفیت‌های ۱۲۸ و ۳۲۰ + موزیک‌ویدیو\n"
        "• 📻 دسترسی سریع به رادیوی آنلاین آهنگ‌بان\n"
        "• 📰 دسترسی به بخش اخبار سایت\n"
        "• 📖 مشاهدهٔ بیوگرافی کامل هنرمندان از کارت هر خواننده\n"
        "• 📝 متن ترانه و آثار مرتبط\n\n"
        "برای شروع، نام آهنگ یا خواننده را بنویسید یا یکی از دکمه‌های زیر را بزنید."
    )

def help_text() -> str:
    return (
        "ℹ️ <b>راهنمای ربات آهنگ‌بان</b>\n\n"
        "🔍 <b>جست‌وجو:</b> کافیست نام آهنگ یا خواننده را تایپ کنید و ارسال کنید. "
        "ربات به‌صورت خودکار نرمال‌سازی فارسی (ی/ي، ک/ك، نیم‌فاصله) را انجام می‌دهد.\n\n"
        "🎤 <b>فهرست خوانندگان:</b> دکمهٔ «فهرست خوانندگان» را بزنید و با حرف الفبا فیلتر کنید.\n"
        "📖 <b>بیوگرافی:</b> از کارت هر هنرمند «بیوگرافی کامل» را بزنید؛ یا /biography را همراه نام هنرمند بفرستید.\n"
        "📰 <b>اخبار:</b> /news یا دکمهٔ اخبار، بخش رسمی اخبار آهنگ‌بان را باز می‌کند.\n\n"
        "❤️ <b>پسندیده‌ها:</b> پسند/برداشتن پسند از کارت آهنگ و مرور یا حذف از فهرست شخصی.\n"
        "🔔 <b>هنرمندان دنبال‌شده:</b> دنبال‌کردن یا لغو دنبال‌کردن و دیدن فهرست شخصی؛ اعلان انتشار در این نسخه ارسال نمی‌شود.\n\n"
        "🆕 <b>ترتیب آثار:</b> تازه‌ترین‌ها، یا «قدیم به جدید» بر اساس تاریخ انتشار پست WordPress (نه تاریخ انتشار خود آهنگ).\n"
        "🗂 <b>دسته‌بندی آثار:</b> مرور دسته‌های واقعی WordPress و آثار منتشرشدهٔ هر دسته.\n"
        "🎼 <b>ژانرها</b> و 🎭 <b>حال‌وهواها:</b> مرور taxonomyهای واقعی WordPress و آثار منتشرشدهٔ هر مورد.\n"
        "🔥 <b>محبوب‌ترین:</b> پرشنونده‌ترین‌های ماه.\n\n"
        "🎵 <b>کارت آهنگ:</b> روی هر نتیجه بزنید تا کاور، کیفیت‌ها، متن ترانه و صفحهٔ سایت را ببینید. "
        "ارسال فایل در صورت مجاز بودن (حجم ≤۵۰MB) مستقیم در تلگرام انجام می‌شود؛ در غیر این صورت لینک دانلود داده می‌شود.\n\n"
        "🔗 <b>اتصال حساب Taranehyar:</b> از صفحهٔ حساب سایت کد ۸کاراکتری بگیر و آن را همین‌جا به‌صورت پیام متنی بفرست؛ کد را به شکل دستور یا deep link نفرست.\n"
        "/me — خلاصهٔ حساب متصل\n"
        "/saved — تعداد پسندیده‌های سایت و پیوند حساب (فهرست کامل از API قالب ارائه نمی‌شود)\n"
        "/follows — خوانندگان دنبال‌شده در سایت\n"
        "/latest — تازه‌های خوانندگان دنبال‌شده\n"
        "/unlink — قطع اتصال حساب سایت\n\n"
        "📌 دستورات دیگر:\n"
        "/start — شروع و منوی اصلی\n"
        "/radio — بازکردن رادیوی آنلاین آهنگ‌بان\n"
        "/news — بازکردن بخش اخبار آهنگ‌بان\n"
        "/biography [نام هنرمند] — فهرست بیوگرافی‌ها یا نمایش بیوگرافی کامل\n"
        "/radio_post — انتشار پیوند رادیو در کانال (فقط ادمین)\n"
        "/search &lt;عبارت&gt; — جست‌وجوی مستقیم\n"
        "/new — جدیدترین آثار سایت\n"
        "/oldest — آثار از قدیمی به جدید بر اساس تاریخ انتشار پست WordPress\n"
        "/categories — مرور آثار بر اساس دسته‌های واقعی WordPress\n"
        "/genres — مرور ژانرهای WordPress\n"
        "/moods — مرور حال‌وهواهای WordPress\n"
        "/popular — محبوب‌ترین‌ها\n"
        "/artist &lt;نام&gt; — صفحهٔ خواننده\n"
        "/favorites — پسندیده‌های محلی ربات\n"
        "/following — خوانندگان دنبال‌شدهٔ محلی ربات\n"
        "/help — همین راهنما\n"
        "/ping — بررسی سلامت اتصال به سایت\n\n"
        "🔗 سایت: https://ahangban.ir\n"
        "💬 پشتیبانی: @ahangban_support"
    )
