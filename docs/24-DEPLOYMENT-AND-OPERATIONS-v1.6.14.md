# استقرار و عملیات — v1.6.14

## این راهنما deploy انجام نمی‌دهد

در این تغییر هیچ VPS، WordPress، دیتابیس زنده، Cron یا کانال Telegram دست‌کاری نشده است. مسیر میزبان هدف نیز تأیید نشده؛ از مسیرهای فرضی مثل `/opt/ahangbanbot` استفاده نکنید، مگر خود مالک آن را در محیطش تأیید کرده باشد.

## پیش از staging

1. مقدارهای runtime را از secret manager/environment خصوصی تأمین کنید؛ `.env` واقعی را در Git یا بستهٔ ZIP نگذارید. `.env.example` فقط placeholder است.
2. پیش از جایگزینی Python، مطمئن شوید receiver قبلی همان Bot Token متوقف است.
3. از SQLite با API backup خود SQLite استفاده کنید؛ مسیر دیتابیس را از `AHANGBAN_DB_PATH`/میزبان خود و مقصد پشتیبان را از محل امنِ تأییدشده بگیرید. پس از تنظیم این متغیرها در shell، روی اتصال محلی اجرا کنید: `sqlite3 "$AHANGBAN_DB_PATH" ".backup $BACKUP_PATH"`.
4. پیش از restore، ربات را متوقف کنید؛ restore آزمایشی را روی کپی انجام دهید. فایل WAL/SHM را جداگانه copy نکنید؛ از `.backup`/online backup استفاده کنید.
5. WordPress/MySQL backup و روش rollback افزونه را جداگانه آزمایش کنید.

## Docker

- Dockerfile نصب `ffmpeg`, `curl`, `gosu` و dependencyهای Python را انجام می‌دهد. process اصلی پس از entrypoint با UID/GID `10001:10001` اجرا می‌شود.
- `docker-entrypoint.sh` هنگام اجرای root، owner دایرکتوری `/data` و فایل‌های database/WAL موجود را به UID `10001` منتقل می‌کند و سپس privilege drop می‌کند؛ این برای volumeهایی است که از image قبلی root-owned مانده‌اند. فایل‌های runtime در volume `ahangban-data` نگه داشته می‌شوند.
- image این محیط build یا اجرا نشده است؛ وجود `docker` CLI در sandbox تأیید نشد. پیش از staging، build، healthcheck و write/backup/restore volume را در میزبان خود بررسی کنید.
- Healthcheck داخلی Docker به `/health` وصل می‌شود؛ endpoint تنها وقتی 200 می‌دهد که polling فعال و SQLite پاسخ‌گو باشد؛ در غیر این صورت 503 عمومی می‌دهد.

## systemd

فایل فعلی `systemd/ahangbanbot.service` با `User=ahangban` و محدودیت‌های systemd نوشته شده است. در محیط واقعی، کاربر سرویس باید مالک مسیر دیتابیس و فایل‌های runtime باشد. پیش از استفاده، unit و EnvironmentFile را با مسیر واقعی میزبان تطبیق دهید و مجوزهای `.env` را محدود کنید. هیچ‌یک از unitها در این کار نصب یا restart نشدند.

## تغییر دیتابیس

مهاجرت Python افزایشی است: WAL، `CREATE TABLE/INDEX IF NOT EXISTS` و افزودن ستون‌های مفقود صف Broadcast؛ داده‌های users/favorites و jobهای دارای snapshot گیرنده حفظ می‌شوند. اگر یک job قدیمی `queued/running` باشد اما جدول/فهرست گیرندگان قابل‌بازیابی نداشته باشد، برای جلوگیری از ارسال ناخواسته به `failed` می‌رود؛ duplicateهای قدیمی `confirmation_token` پاک نمی‌شوند، اما token از ردیف‌های تکراری برداشته و فقط یک ردیف برای idempotency نگه داشته می‌شود. جدول‌های terminal بعد از ۹۰ روز هنگام ایجاد Broadcast بعدی پاک می‌شوند. `sending`های باقی‌مانده پس از انقضای lease به `ambiguous` تبدیل و دوباره ارسال نمی‌شوند.

## checklist پذیرش staging

- [ ] Docker build و non-root write به volume موجود/جدید موفق است.
- [ ] health هنگام شروع/خرابی DB یا توقف updater برابر 503 و بدون جزئیات است.
- [ ] backup واقعی SQLite و restore روی کپی موفق است.
- [ ] `/start`, جست‌وجو، کارت، کاور، media upload و API response با سایت staging کار می‌کنند.
- [ ] Broadcast کوچک، rate limit Telegram، retry 429، قطع وسط ارسال و restart بررسی شده‌اند.
- [ ] فقط یک receiver برای همان Bot Token فعال است.
- [ ] در صورت استفاده، WP-Cron، webhook، channel publish و FFmpeg/RTMP روی staging بررسی شده‌اند.
- [ ] نسخهٔ PHP و WordPress واقعی از حداقل‌های header افزونه پشتیبانی می‌کنند.

**این چک‌لیست در sandbox اجرا نشده است؛ تکمیل آن پیش‌شرط Production است.**
