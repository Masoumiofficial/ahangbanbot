# راهنمای به‌روزرسانی نمایش تاریخ شمسی در ربات

## دامنه

این اصلاح هر دو مسیر اجرای ربات را پوشش می‌دهد: Python polling و webhook/WordPress polling. مقدار فعلی REST با کلید `date_jalali` هنوز میلادی است؛ هر دو مسیر آن را هنگام ساخت کارت آهنگ به تقویم شمسی و رقم‌های فارسی تبدیل می‌کنند. کلیدها و ساختار پاسخ REST، دیتابیس و تنظیمات WordPress تغییر نمی‌کنند.

نمونه: `2026/10/18` ← `۱۴۰۵/۰۷/۲۶`.

**نسخه:** source و بستهٔ این rollout نسخهٔ `1.6.14` هستند. نسخهٔ نصب‌شده روی سرور زنده از ابزارهای این محیط قابل مشاهده نیست؛ وضعیت Release عمومی را از صفحهٔ Releases مخزن بررسی کنید.

## فایل‌های مرتبط

| فایل | لازم برای کدام مسیر؟ | نقش |
|---|---|---|
| `bot/utils/dates.py` | Python polling | تبدیل میلادی به شمسی با `jdatetime` و تبدیل ارقام به فارسی. |
| `bot/utils/formatters.py` | Python polling | استفاده از تبدیل در کپشن کارت آهنگ؛ ابتدا تاریخ محلی REST و سپس fallback تاریخ `date`. |
| `bot/requirements.txt` | نصب Python و Docker | وابستگی‌های pin‌شدهٔ `jdatetime==6.1.1` و `jalali-core==1.0.1`. |
| `requirements.txt` | میزبان‌هایی که requirements ریشه را نصب می‌کنند | همان وابستگی‌ها برای استقرار غیر Docker از ریشهٔ مخزن. |
| `wp-plugin/ahangban-connector/includes/class-telegram.php` | webhook یا WordPress polling | تبدیل تاریخ در کپشن کارت آهنگ PHP؛ REST دست‌نخورده می‌ماند. |
| `bot/tests/test_dates.py` | آزمون Python | تاریخ‌های مرزی، ارقام فارسی، ورودی نامعتبر و caption را می‌سنجد. |
| `bot/tests/test_php_taxonomy_browse_contract.py` | آزمون قرارداد PHP | تضمین می‌کند مسیر PHP تاریخ خام REST را مستقیماً نمایش ندهد. |
| `README.md`, `docs/25-CHANGELOG-v1.6.14.md` | مستندات | ثبت قابلیت و دستور آزمون. |

`wp-plugin/ahangban-connector/includes/class-search.php`، schema دیتابیس و routeهای REST برای این اصلاح نیاز به تغییر ندارند. بستهٔ محلی `releases/ahangban-connector-1.6.14.zip` از source فعلی ساخته شده، ۱۱ فایل افزونه را در بر دارد و SHA-256 آن `14b7576752b191043d813fd7e6bf2fcd5c8d7b333977072e610df2b92ff23daf` است؛ این artifact هنوز Release رسمی GitHub یا استقرار زنده نیست.

## راهنمای استقرار

1. **حالت اجرا را مشخص کنید.** از Python polling استفاده می‌کنید یا webhook/WordPress polling؟ اگر هر دو در محیط‌های جدا فعال‌اند، هر دو بخش بعد را انجام دهید؛ برای یک Bot Token آن‌ها را هم‌زمان فعال نکنید.
2. **Python polling:** کد به‌روز را در build مورد تأیید وارد کنید. Dockerfile به‌طور خودکار `bot/requirements.txt` را نصب می‌کند؛ در PaaS همان فایل requirements را نصب کنید که تنظیم build پروژه به آن اشاره می‌کند (`bot/requirements.txt` یا `requirements.txt` ریشه). پس از ساخت موفق، سرویس Python را طبق روال میزبان راه‌اندازی مجدد کنید.
3. **Webhook یا WordPress polling:** در staging از پوشهٔ افزونه backup بگیرید. در پیشخوان به **افزونه‌ها ← افزودن افزونه ← بارگذاری افزونه** بروید، `releases/ahangban-connector-1.6.14.zip` را انتخاب و نصب/جایگزینی نسخهٔ فعلی را تأیید کنید. این ZIP نسخهٔ محلی `1.6.14` است؛ اگر سرور همین شماره را دارد، ممکن است ارتقای معمولی نمایش داده نشود و جایگزینی دستی لازم باشد.
4. **روش SSH (به‌جای پیشخوان):** ZIP را به سرور منتقل کنید و متغیرها را با مسیرهای واقعی جایگزین کنید. مقصد backup باید امن و خارج از web root باشد؛ ابتدا روی staging اجرا کنید:

   ```bash
   PLUGIN_DIR='/مسیر/واقعی/wp-content/plugins'
   ZIP='/مسیر/واقعی/ahangban-connector-1.6.14.zip'
   BACKUP_DIR='/مسیر/امن/خارج-از-webroot'
   STAMP=$(date -u +%Y%m%dT%H%M%SZ)

   mkdir -p "$BACKUP_DIR"
   unzip -t "$ZIP"
   tar -czf "$BACKUP_DIR/ahangban-connector-$STAMP.tar.gz" -C "$PLUGIN_DIR" ahangban-connector
   unzip -o "$ZIP" -d "$PLUGIN_DIR"
   grep -n 'Version:' "$PLUGIN_DIR/ahangban-connector/ahangban-connector.php"
   ```

   اگر مسیرها شامل فاصله هستند، کوتیشن‌ها را حفظ کنید. فایل ZIP در ریشه، پوشهٔ `ahangban-connector/` دارد؛ بنابراین آن را در پوشهٔ plugins استخراج کنید، نه داخل پوشهٔ افزونهٔ موجود.
5. **اعتبارسنجی staging:** با جست‌وجو یا `/song <id>` یک کارت با تاریخ معلوم باز کنید. برای ورودی `2026/10/18` باید خط کارت `📅 انتشار: ۱۴۰۵/۰۷/۲۶` باشد. هیچ تاریخ میلادی یا ارقام لاتین نباید در آن خط دیده شود.
6. **آزمون مخزن:** در محیط Python نصب‌شده، `PYTHONPATH=. pytest -q bot/tests` و `python -m compileall -q bot main.py` را اجرا کنید. برای فایل PHP، `php -l` را روی میزبان دارای PHP اجرا کنید؛ lint در PHP-WASM جای build کامل WordPress یا بررسی میزبان هدف را نمی‌گیرد.

## بازگشت به نسخهٔ قبل

این تغییر migration یا نوشتن داده ندارد. در صورت مشکل، به artifact قبلی Python برگردید یا فایل افزونه را به نسخهٔ قبلی بازگردانید و سرویس مربوط را طبق رویهٔ میزبان restart کنید؛ rollback دیتابیس لازم نیست.

## وضعیت این محیط

در sandbox source، مستندات و ZIP `1.6.14` آماده و اعتبارسنجی شده‌اند. هیچ تغییری روی WordPress یا Telegram زنده اعمال نمی‌شود؛ پس از انتشار artifact، نصب آن همچنان به اجرای جداگانهٔ staging/deploy نیاز دارد. PHP-WASM lint موفق بود؛ PHP CLI بومی و Docker CLI در دسترس نبودند، پس پیش از staging، lint/build/run نهایی را روی میزبان مناسب انجام دهید.
