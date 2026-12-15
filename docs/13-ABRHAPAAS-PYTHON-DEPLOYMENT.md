# استقرار ربات polling روی AbrhaPaaS

این ربات Telegram را با polling دریافت می‌کند و برای خود Telegram به دامنه یا webhook نیاز ندارد. قالب Python این PaaS پورت ورودی می‌خواهد؛ بنابراین ربات یک HTTP health endpoint کمینه روی `0.0.0.0:$PORT` باز می‌کند. مسیرهای `/` و `/health` فقط `{"status":"ok"}` برمی‌گردانند و هیچ تنظیم یا Secretی را افشا نمی‌کنند.

## تنظیمات اپلیکیشن

| فیلد | مقدار پیشنهادی |
|---|---|
| Namespace | فضایی که به مخزن GitHub `Masoumiofficial/ahangbanbot` دسترسی دارد |
| نام پروژه | `ahangbanbot` |
| نام اپلیکیشن | `ahangbanbot-worker` |
| Sub-domain | `ahangbanbot-worker` (دامنه برای health check پنل است؛ Telegram از آن استفاده نمی‌کند) |
| نسخهٔ Python | `3.11-ubi9` |
| application port | `8000` |
| Python context directory | `/` |
| Build command | `pip install -r requirements.txt` (if the panel requires one) |
| Start command | `python app.py` |
| Build variables | خالی بگذارید |

کد از متغیر `PORT` استفاده می‌کند و اگر PaaS آن را تزریق نکند، مقدار پیش‌فرض `8000` است. در Environment Variables نیز `PORT=8000` بگذارید تا با application port یکی باشد.

### پیش‌نمایش ویس در Python App

فرمان pip در این فرم، `Dockerfile` را اجرا نمی‌کند؛ بنابراین نصب `ffmpeg` با `apt` داخل Dockerfile روی این سرویس Python اعمال نمی‌شود. وابستگی `imageio-ffmpeg` در `requirements.txt` یک باینری FFmpeg همراه خود دارد و ربات آن را پس از FFmpeg سیستم برای ساخت OGG/Opus امتحان می‌کند. پس از دریافت commit شامل این وابستگی، اپ را Redeploy کنید تا Build دوباره آن را نصب کند. اگر هشدار ویس بعد از Redeploy باقی ماند، احتمالاً منبع صوتی وردپرس از محیط PaaS قابل دریافت نیست؛ لاگ همان زمان را بررسی کنید، نه اینکه دوباره پست را منتشر کنید.

برای دسترسی به health endpoint، PaaS باید مخزن و شاخه‌ای را دریافت کند که فایل `bot/health_server.py` را دارد. در زمان این راهنما، این تغییر روی شاخهٔ `arena/0f6da245-ahangbanbot` قرار می‌گیرد؛ بعد از ادغام PR می‌توان `main` را انتخاب کرد.

## Environment Variables

این متغیرها را در بخش **متغیر محیطی** بسازید؛ Secretها را در Build Variables نگذارید و در پیام/اسکرین‌شات منتشر نکنید:

| نام | مقدار |
|---|---|
| `TELEGRAM_BOT_TOKEN` | توکن فعلی BotFather؛ نام قدیمی `BOT_TOKEN` نیز به‌عنوان alias سازگار پذیرفته می‌شود |
| `AHANGBAN_API_BASE` | `https://ahangban.ir/wp-json/ahangban/v1` |
| `AHANGBAN_API_TOKEN` | دقیقاً همان توکن ۶۴رقمی hex که افزونهٔ WordPress استفاده می‌کند |
| `ADMIN_IDS` | شناسهٔ عددی Telegram ادمین‌ها با کاما؛ اختیاری |
| `PORT` | `8000` |
| `LOG_LEVEL` | `INFO` |
| `CACHE_TTL` | `300` |
| `RATE_LIMIT_PER_MINUTE` | `20` |
| `RADIO_STREAM_URL` | آدرس مستقیم HTTPS صوت رادیو (اختیاری؛ آدرس صفحهٔ `/radio/` نیست) |
| `RADIO_RTMP_SERVER` | نشانی RTMP/RTMPS که Telegram برای Live Stream کانال می‌دهد (اختیاری) |
| `RADIO_RTMP_KEY` | کلید Live Stream تلگرام؛ Secret است و فقط در Runtime Variables قرار بگیرد |
| `AHANGBAN_DB_PATH` | فقط اگر PaaS دیسک پایدار متصل می‌کند، مسیر قابل‌نوشتن همان disk؛ مسیر را حدس نزنید |

### رادیوی آنلاین

- فرمان عمومی `/radio` و دکمهٔ منوی اصلی، صفحهٔ `https://ahangban.ir/radio/` را باز می‌کنند.
- ادمین می‌تواند `/radio_post` را در گفتگوی خصوصی ربات اجرا کند. افزونهٔ WordPress **v1.6.7 یا جدیدتر** یک پیام لینک‌دار را با مقصد کانال تنظیم‌شده در WordPress منتشر می‌کند؛ ربات باید مجاز به ارسال در کانال باشد. پس از انتشار، پیام را در Telegram سنجاق کنید تا لینک همیشه در دسترس باشد.
- این پیام لینک است، نه پخش صدای زنده داخل Telegram. Bot API به‌تنهایی Live Stream ایجاد نمی‌کند. برای پخش ۲۴/۷ باید در کانال یک Live Stream با قابلیت ورودی استریم باز باشد و آدرس مستقیم صوت (HLS/MP3 روی HTTPS) را در `RADIO_STREAM_URL`، سرور RTMP و کلیدِ همان Live Stream را در دو متغیر جداگانه قرار دهید. **کلید را در گفتگو یا Git نفرستید.** صفحهٔ وب `/radio/` به‌تنهایی آدرس مستقیم صوت نیست.
- وقتی هر سه متغیر `RADIO_STREAM_URL`, `RADIO_RTMP_SERVER`, `RADIO_RTMP_KEY` پیکربندی شوند، worker اختیاری FFmpeg با پس‌زمینهٔ تصویری سادهٔ آبی و صدای AAC به Live Stream می‌فرستد؛ در غیر این صورت ربات عادی بالا می‌آید و پخش ۲۴/۷ خاموش می‌ماند. این worker نمی‌تواند یک Live Stream بسته‌شده را از نو در Telegram ایجاد کند؛ پس از پایان نشست، نشست تازه و کلید تازه لازم است. PaaS باید پردازش طولانی‌مدت و اتصال خروجی RTMP/RTMPS را مجاز بداند.

SQLite ربات برای کاربرها، پسندها، دنبال‌کردن هنرمند و cache محلی است. اگر PaaS فایل‌سیستم موقت دارد، در مرحلهٔ منابع یک Persistent Disk اضافه کنید و `AHANGBAN_DB_PATH` را به مسیر mount آن بگذارید؛ در غیر این صورت این داده‌ها ممکن است با redeploy از بین بروند. دادهٔ اصلی موسیقی همچنان از WordPress می‌آید.

## جابه‌جایی امن از WordPress polling

تا وقتی اپلیکیشن VPS آماده نیست، حالت WordPress polling را نگه دارید. درست پیش از Deploy نهایی:

1. در WordPress حالت را به **Python polling روی VPS** تغییر دهید و ذخیره کنید؛ این کار زمان‌بندی polling وردپرس را متوقف می‌کند.
2. مطمئن شوید webhook در Telegram ثبت نیست. حذف webhook با `drop_pending_updates=false` انجام می‌شود.
3. اپلیکیشن AbrhaPaaS را Deploy/Start کنید. Python polling با `drop_pending_updates=False` بالا می‌آید و updateهای pending را دور نمی‌ریزد.
4. لاگ باید پیام `Bot is polling` را نشان دهد؛ از دامنهٔ PaaS مسیر `/health` را باز کنید و در Telegram یک `/start` بفرستید.

برای هر Bot Token فقط یک دریافت‌کننده فعال باشد. خطای `Conflict` معمولاً یعنی webhook، polling وردپرس یا یک Python worker دیگر هنوز با همین توکن فعال است.
