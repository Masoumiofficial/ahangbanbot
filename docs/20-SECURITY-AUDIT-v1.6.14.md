# ممیزی امنیت و وضعیت پذیرش — v1.6.14

**تاریخ ممیزی:** 2026-10-18 (UTC)
**دامنه:** سورس Python، افزونهٔ WordPress موجود در checkout، Docker/systemd و تست‌های محلی.
**محدودیت مهم:** این بررسی روی checkout انجام شده است؛ به WordPress زنده، Telegram، VPS، دیتابیس Production یا تنظیمات واقعی دسترسی/تغییری داده نشده است.

## جمع‌بندی

در این تغییر، مسیر Python برای ارسال رسانه به‌جای دادن URL خام به Telegram، فایل را با HTTPS و اتصال DNS-pinned دریافت و سپس upload می‌کند. صف Broadcast Python به SQLite پایدار منتقل شده، Health محلی readiness دیتابیس و task واقعی polling را می‌سنجد، و ورودی HTTPS رادیوی FFmpeg از CONNECT proxy محلی با IP pinning و بررسی گواهی TLS عبور می‌کند.

**وضعیت: برای Production تأیید نشده است.** دو ریسک مهم در مسیرهای موجود باقی است: دریافت رسانه در حالت PHP افزونه هنوز از HTTP API وردپرس/URL-fetch تلگرام استفاده می‌کند و DNS را به IP اتصال قفل نمی‌کند؛ همچنین مقصد RTMP در خود FFmpeg با نام میزبان resolve می‌شود و RTMP key در آرگومان فرایند دیده‌شدنی است. آزمون زندهٔ WordPress/Telegram و استقرار واقعی نیز انجام نشده است.

## کنترل‌های بررسی‌شده

| حوزه | وضعیت محلی | یادداشت |
|---|---|---|
| قرارداد REST | سازگار نگه داشته شد | routeها و verbهای قبلی حفظ شده‌اند؛ مسیرهای authenticated جدید به‌صورت additive اضافه شده‌اند و `/latest` فقط پارامتر اختیاری `sort` با پیش‌فرض قبلی newest می‌پذیرد. |
| Token API | موجود | Bearer/X-Ahangban-Token، `hash_equals`، rate-limit و پاسخ Health کمینه در PHP source بررسی شد؛ مقدار Secret خوانده یا چاپ نشد. |
| مجوز پنل WordPress | موجود | کنترل capability و nonce در actionهای پنل دیده شد. |
| Webhook | موجود | هدر secret اجباری، اندازهٔ payload محدود، queue پایدار و dedupe بر اساس `update_id` در سورس دیده شد. |
| SQLite Python | تقویت شد | WAL، `synchronous=FULL`، `busy_timeout=10000` و schema افزایشی؛ users/favorites حفظ می‌شوند و فقط metadata لازم صف‌های legacy به‌شکل fail-safe اصلاح می‌شود. |
| Broadcast Python | تقویت شد | صف و وضعیت هر گیرنده قبل/بعد از درخواست تلگرام ذخیره می‌شود؛ نتیجهٔ مبهم خودکار تکرار نمی‌شود. |
| SSRF Python media | تقویت شد | همهٔ پاسخ‌های DNS باید عمومی باشند؛ socket به IP منتخب pin می‌شود و hostname برای TLS SNI باقی می‌ماند؛ redirectها جداگانه بررسی می‌شوند. |
| FFmpeg source | تقویت شد | ورودی HTTPS رادیو از CONNECT proxy loopback عبور می‌کند؛ مقصد هر CONNECT به IP عمومی pin می‌شود، `-tls_verify 1` گواهی را تأیید می‌کند و protocol whitelist دسترسی محلی/plaintext را می‌بندد. |
| RTMP output | محدود اما کامل نیست | host پیش از اجرا بررسی می‌شود، اما خود FFmpeg مقصد RTMP را بعداً resolve می‌کند؛ key در argv حضور دارد. |
| Secrets/logs | بررسی کد | مقادیر واقعی Secret در این ممیزی باز/کپی/ثبت نشدند. لاگ جدید Broadcast و FFmpeg متن پیام، URL و key را درج نمی‌کند. |
| PHP رسانه | ریسک باقیمانده | `safe_media_url`، `wp_safe_remote_get` و مسیر Telegram URL-fetch بررسی شدند؛ transport PHP در این کار به DNS pinning سفارشی مجهز نشده است. |

## ریسک‌های باقیمانده و اقدام پیشنهادی

1. **حالت PHP برای دانلود رسانه:** در `AhangBan_Telegram::send_media` ابتدا URL امن‌شده به Telegram داده می‌شود؛ fallback PHP از `wp_safe_remote_get` استفاده می‌کند. بررسی DNS/URL مفید است، اما در این ممیزی اثبات نشد که IP بررسی‌شده با IP socket واقعی یکسان بماند. برای بستن این مورد، transport pin‌شدهٔ cURL و redirectهای دستی/بازاعتبارسنجی‌شده لازم است؛ این تغییر در این بسته انجام نشده است.
2. **RTMP key:** FFmpeg کلید را در URL مقصد RTMP می‌گیرد و در command-line فرایند قابل مشاهده است. در Docker، برنامه با UID `10001` اجرا می‌شود و در systemd فایل سرویس `User=ahangban` دارد؛ با این حال root/همان UID همچنان می‌تواند argv را ببیند. برای Secret واقعی فقط از محیط سرویس با دسترسی محدود استفاده شود؛ هرگز آن را در README، issue یا command دستی وارد نکنید.
3. **DNS مقصد RTMP:** دامنهٔ مقصد پیش از ساخت command بررسی می‌شود، اما FFmpeg خروجی را مستقیم باز می‌کند؛ در برابر تغییر DNS بین بررسی و اتصال تضمین pin وجود ندارد. از hostname رسمی/قابل‌اعتماد Telegram و DNS پایدار استفاده شود. ورودی HTTPS رادیو، برعکس، از proxy pin‌شده می‌گذرد.
4. **اجرای خارجی:** تست واقعی `getUpdates`، ارسال پیام/فایل، webhook، WP-Cron، ارسال channel، RTMP، و migration روی نسخه‌های واقعی PHP/MySQL اجرا نشده‌اند.
5. **Backup:** WAL جلوی از دست‌رفتن تغییرات را تضمین مطلق نمی‌کند؛ پشتیبان با SQLite online backup یا فرمان `.backup` گرفته و بازیابی آن جداگانه آزمایش شود.

## معیارهای لازم پیش از اعلام Production-ready

- نصب آزمایشی افزونه در WordPress staging و اجرای routeهای authenticated/unauthenticated با قراردادهای قبلی.
- بررسی واقعی سه حالت دریافت update و اطمینان از فعال‌بودن فقط یک receiver برای هر Bot Token.
- آزمایش Broadcast با حساب‌های test، قطع worker وسط ارسال، راه‌اندازی مجدد، و بررسی recipientهای `ambiguous` بدون duplicate.
- بررسی DNS rebinding/redirect در PHP media path یا تصمیم مستند برای محدودکردن حالت PHP رسانه.
- تأیید مجوزهای Docker volume موجود، Backup/Restore و Health از محیط میزبان هدف.
- آزمون کانال، webhook/WP-Cron و (در صورت استفاده) RTMP روی staging؛ نه با مقصد واقعی کاربران.

تا وقتی موارد بالا اجرا و ثبت نشده‌اند، این نسخه صرفاً **آمادهٔ بررسی و استقرار آزمایشی** است، نه Production-ready.
