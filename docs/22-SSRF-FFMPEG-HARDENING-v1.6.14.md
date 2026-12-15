# SSRF، رسانه و FFmpeg — v1.6.14

## Python: دریافت رسانه

- URL باید HTTPS روی پورت 443، بدون username/password و با hostname عمومی باشد.
- DNS به worker thread منتقل می‌شود؛ همهٔ رکوردهای IPv4/IPv6 باید global باشند. وجود حتی یک IP خصوصی/رزروشده باعث رد کل hostname می‌شود.
- پس از اعتبارسنجی، custom HTTPX transport در `httpcore==1.0.9` socket را به IP انتخاب‌شده وصل می‌کند؛ URL همچنان hostname اصلی را نگه می‌دارد تا TLS certificate/SNI و `Host` header درست بمانند. proxyهای محیطی خاموش‌اند (`trust_env=False`).
- redirect خودکار HTTPX خاموش است. هر مقصد redirect دوباره resolve/validate و به IP همان hop pin می‌شود؛ بیش از سه redirect مجاز نیست.
- محتوای متنی/JSON/XML، فایل خالی، Content-Length نامعتبر و فایل بزرگ‌تر از سقف رد می‌شود. سقف audio/video/archive برابر 49 MiB و سقف کاور 10 MiB است؛ فایل موقت هنگام موفقیت و خطا پاک می‌شود.
- Python دیگر URL خام کاور/آهنگ را به Telegram نمی‌دهد. Telegram فقط فایل local upload یا `file_id` معتبر دریافت می‌کند. خطای مبهم ارسال تکراری نمی‌سازد.

`httpcore` عمداً مستقیم pin شده است چون HTTPX 0.27.2 API عمومی برای تزریق network backend ندارد. transport، slot داخلی را guard می‌کند و اگر dependency عوض شود fail-closed می‌شود؛ تغییر نسخهٔ `httpx`/`httpcore` باید همراه بازبینی و تست transport انجام شود.

## Python: ورودی رادیوی FFmpeg

برای stream منبع HTTPS یک proxy موقت فقط روی `127.0.0.1` ساخته می‌شود. proxy فقط `CONNECT hostname:443` را می‌پذیرد، hostname را در لحظه بررسی و socket را به IP عمومی انتخاب‌شده pin می‌کند؛ همهٔ درخواست‌های nested/redirect/HLS نیز از همان مسیر عبور می‌کنند. `-protocol_whitelist https,tcp,tls,crypto,httpproxy` دسترسی HLS را به همین پروتکل‌ها محدود می‌کند و `file`, `data`, UDP و HTTP plaintext را مجاز نمی‌گذارد؛ پورت‌های دیگر، hostnameهای local و پاسخ DNS مختلط هم رد می‌شوند. گزینهٔ `-tls_verify 1` گواهی TLS را برای ورودی HTTPS/HLS بررسی می‌کند (پیش‌فرض FFmpeg خاموش است). FFmpeg با `create_subprocess_exec` و بدون shell اجرا می‌شود، `-nostdin` دارد و stdout/stderr آن در log ریخته نمی‌شود.

فایل‌های ورودی Voice Note نیز با همان downloader محدود دریافت می‌شوند؛ ffmpeg با timeout، `-vn`، bitrate/channel مشخص، حذف metadata و سقف خروجی ۱۰ MiB اجرا و فایل موقت پاک می‌شود. این‌ها دفاع لایه‌ای هستند، نه تضمین در برابر آسیب‌پذیری ناشناختهٔ خود codec.

## RTMP Secret و محدودیت‌ها

RTMP stream key برای FFmpeg باید در URL مقصد قرار گیرد؛ در این پیاده‌سازی key percent-encode می‌شود، اما **از argv حذف نمی‌شود**. همان UID یا root ممکن است command line را بخواند. اجرای برنامه با UID `10001` در Docker و `ahangban` در systemd دامنهٔ دسترسی را کمتر می‌کند، ولی پنهان‌بودن key از root تضمین نمی‌شود. خطاهای FFmpeg فقط با کد خروج ثبت می‌شوند.

مقصد RTMP قبل از اجرا از نظر scheme/hostname/DNS عمومی بررسی می‌شود، اما FFmpeg آن را جداگانه resolve می‌کند؛ برای این خروجی DNS pinning انجام نشده است. از endpoint رسمی و DNS پایدار استفاده کنید و RTMP Secret را فقط در environment خصوصی runtime نگه دارید.

## مسیر PHP افزونه

افزونهٔ موجود `safe_media_url`، سقف حجم، `wp_safe_remote_get`، redirect limit و بررسی TLS دارد؛ اما این نسخه کد آن transport را به IP تأییدشده pin نکرده است و ابتدا ممکن است URL را به Telegram remote-fetch بدهد. این یک ریسک باقیمانده برای webhook/WordPress polling است و در `docs/20-SECURITY-AUDIT-v1.6.14.md` ثبت شده؛ بستهٔ حاضر ادعای رفع کامل SSRF در مسیر PHP نمی‌کند.

## آزمون

تست‌های Python، DNS مختلط، IP pinning، redirect ناامن و CONNECT proxy را با mock/loopback بررسی می‌کنند. علاوه بر آن، smoke با FFmpeg واقعی `0.8.2`/`9.0.2`، manifest و segment ساختگی HLS روی HTTPS loopback، TLS cert موقت، CONNECT proxy و `-tls_verify 1` موفق شد؛ هر دو GET از مسیر proxy رد شدند و به null muxer encode شدند. این smoke CDN/RTMP واقعی را آزمایش نمی‌کند؛ پخش RTMP و endpoint کاربر اجرا نشده‌اند.
