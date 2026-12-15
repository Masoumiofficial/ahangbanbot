# Broadcast پایدار در Python — v1.6.14

## مسیر اجرا

تأیید `/broadcast` دیگر حلقهٔ ارسال را داخل update handler اجرا نمی‌کند. هنگام تأیید، یک transaction در SQLite ایجاد می‌کند و در همان transaction snapshot کاربران `blocked=0` را در `broadcast_recipients` ثبت می‌کند. Handler فقط پس از commit شناسهٔ کار و تعداد گیرندگان را اعلام می‌کند. یک worker پس‌زمینهٔ مستقل از Handlerها صف را در polling runtime تخلیه می‌کند.

SQLite با WAL، `synchronous=FULL` و `busy_timeout=10000` باز می‌شود. ایجاد job و snapshot audience اتمیک است. کلید تصادفی preview به‌عنوان idempotency token ثبت می‌شود تا دوبارکلیک/تأیید هم‌زمان از ساخت دو کمپین جلوگیری کند. گیرندگان بعد از زمان تأیید به کمپین اضافه نمی‌شوند.

## وضعیت‌ها و بازیابی

- Job: `queued` → `running` → `completed` یا `completed_with_warnings`; خطای Token می‌تواند job را `failed` کند.
- گیرنده: `queued`، `sending`، `sent`، `failed` یا `ambiguous`.
- وضعیت `sending` پیش از درخواست Telegram commit می‌شود. پاسخ موفق به `sent` و خطای قطعی `BadRequest`/`Forbidden` به `failed` تبدیل می‌شود.
- فقط پاسخ قطعی 429 (`RetryAfter`) دوباره زمان‌بندی می‌شود؛ حداکثر پنج retry پس از تلاش اولیه و حداکثر ۳۰۰ ثانیه برای هر تأخیر پذیرفته می‌شود.
- Timeout، خطای شبکه، پاسخ ناقص یا crash در میانهٔ ارسال `ambiguous` محسوب می‌شود و **خودکار دوباره فرستاده نمی‌شود**؛ Telegram برای `sendMessage` کلید idempotency عمومی نمی‌دهد، پس exactly-once قابل ادعا نیست.
- lease منقضی‌شده باعث می‌شود گیرندهٔ باقی‌مانده در `sending` به `ambiguous` تغییر کند؛ worker بعدی فقط گیرنده‌های هنوز `queued` را ادامه می‌دهد.
- در Shutdown منظم، worker لغو می‌شود؛ اگر ارسال آن لحظه در جریان باشد، نتیجه مبهم باقی می‌ماند. در crash سخت، lease پس از حداکثر ۱۲۰ ثانیه قابل بازیابی است.
- پایان کار یک خلاصهٔ موفق/ناموفق/نامشخص به chat ادمین می‌فرستد. اگر خود اعلان شکست بخورد، رکورد SQLite نتیجهٔ مرجع است؛ شکست اعلان، موفقیت ساختگی ایجاد نمی‌کند.

## نگه‌داری داده

متن Broadcast و snapshot گیرندگان در SQLite محلی ذخیره می‌شوند. دادهٔ terminal قدیمی‌تر از ۹۰ روز هنگام ایجاد Broadcast بعدی پاک می‌شود؛ jobهای فعال پاک نمی‌شوند. اگر هیچ Broadcast جدیدی ساخته نشود، پاک‌سازی دوره‌ای انجام نمی‌شود. متن در log نوشته نمی‌شود.

## WordPress

این worker فقط در حالت **Python polling** فعال است. Broadcast افزونهٔ WordPress مسیر مستقل خودش را با جدول‌های MySQL و WP-Cron دارد؛ این تغییر آن مسیر یا schema افزونه را عوض نمی‌کند. هر دو worker می‌توانند پیام همگانی جداگانه داشته باشند، اما برای دریافت update از یک Bot Token همچنان فقط یک receiver فعال باشد.

## آزمون محلی

در آخرین اجرای کامل مجموعهٔ `bot/tests`، **169 passed**؛ آزمون‌های این سند در `bot/tests/test_broadcast_queue.py` با SQLite موقت و Telegram mock، idempotency، snapshot، شمارنده‌ها، rate-limit retry و بازیابی lease را بررسی می‌کنند. هیچ پیام واقعی به Telegram فرستاده نشده است.
