# تغییرات v1.6.14

## Python

- Broadcast از ارسال طولانی داخل handler به صف durable SQLite منتقل شد؛ گیرنده‌ها هنگام تأیید snapshot می‌شوند و callbackهای تکراری با token محلی idempotent هستند.
- وضعیت هر گیرنده قبل/بعد از درخواست Telegram ثبت می‌شود؛ خطای مبهم/قطع وسط ارسال دیگر بی‌قیدوشرط retry نمی‌شود. فقط rate-limit قطعی Telegram زمان‌بندی retry می‌شود.
- SQLite با WAL، `synchronous=FULL` و timeout قفل یکنواخت باز می‌شود؛ migration افزایشی است.
- Health محلی تا آماده‌شدن polling و SQLite 503 عمومی می‌دهد؛ فقط status کلی بازمی‌گرداند.
- دریافت media/cover به انتقال local upload با DNS-pinned HTTPS تغییر کرد؛ تمام DNS answerها و redirectها کنترل می‌شوند و سقف اندازه اعمال می‌شود.
- رادیوی FFmpeg برای ورودی HTTPS از CONNECT proxy محدود به loopback و IP pin‌شده، `-tls_verify 1` و protocol whitelist بدون `file`/HTTP plaintext استفاده می‌کند؛ `imageio-ffmpeg` به نسخهٔ `0.8.2` ارتقا یافت تا HLS/MPEG-TS روی runtime بدون FFmpeg سیستم هم کار کند.
- Docker process با UID `10001` اجرا می‌شود؛ entrypoint برای حفظ volumeهای قبلی root-owned، مالکیت دایرکتوری داده و فایل‌های سطح اول را پیش از privilege drop اصلاح می‌کند.
- کارت آهنگ در Python تاریخ `date_jalali` قدیمی REST را که فعلاً میلادی است با تبدیل تقویمی واقعی به شمسی و رقم‌های فارسی نشان می‌دهد؛ مسیر PHP افزونه نیز در `class-telegram.php` همین تاریخ را پیش از نمایش تبدیل می‌کند. ساختار REST تغییر نکرده است. وابستگی‌های `jdatetime` و `jalali-core` در نیازمندی‌های Python اضافه شدند.

## WordPress و سازگاری

- routeهای REST قبلی و HTTP verbهایشان حفظ شده‌اند؛ endpointهای authenticated مرور دسته/ژانر/حال‌وهوا و `/channel/radio` به‌شکل additive اضافه شده‌اند، و `/latest` پارامتر اختیاری `sort` با پیش‌فرض newest دارد.
- source و بستهٔ افزونه نسخهٔ `1.6.14` هستند. `releases/ahangban-connector-1.6.14.zip` از ۱۱ فایل source افزونه ساخته و صحت محتوا/آرشیو آن بررسی شد؛ این بسته شامل اصلاح تاریخ شمسی PHP است. SHA-256: `14b7576752b191043d813fd7e6bf2fcd5c8d7b333977072e610df2b92ff23daf`.
- مسیر PHP رسانه همچنان ریسک DNS-pinning باقیمانده دارد؛ جزئیات در ممیزی امنیت آمده است.

## آزمون محلی ثبت‌شده

- تست‌های Python: **169 passed** در `bot/tests` (SQLite موقت/mock؛ بدون پیام واقعی Telegram یا سایت زنده).
- `PYTHONPATH=. .venv/bin/python -m compileall -q bot main.py`: موفق؛ `git diff --check`: موفق؛ `sh -n docker-entrypoint.sh`: موفق.
- آزمون smoke واقعی FFmpeg `0.8.2`/`9.0.2`: manifest و segment یک HLS ساختگیِ محلی از HTTPS loopback با TLS گواهی‌شده، از مسیر CONNECT proxy و `-tls_verify 1` خوانده و به null muxer encode شد؛ هر دو درخواست از proxy عبور کردند و موفق شدند. این آزمون RTMP را آزمایش نکرد.
- PHP-WASM CLI نسخهٔ `8.5.13` با `-l` هر ۸ فایل افزونه را بدون خطای syntax lint کرد. خروجی converter PHP برای ۷۳٬۴۱۴ روزِ بازهٔ ۱۹۰۰ تا ۲۱۰۰ با `jdatetime` مقایسه شد و mismatch نداشت؛ PHP CLI بومی و Docker CLI در sandbox نبودند، پس Docker build/run انجام نشد.
- سرویس‌های زنده، Cron، migration Production، CDN، channel publish و RTMP live **اجرا نشده‌اند**.

## انتشار و وضعیت

این changelog تغییرات source نسخهٔ `1.6.14` را ثبت می‌کند. انتشار GitHub و نصب روی WordPress زنده دو مرحلهٔ جدا هستند؛ این کار به WordPress، Telegram یا سرویس Production دست نمی‌زند.
