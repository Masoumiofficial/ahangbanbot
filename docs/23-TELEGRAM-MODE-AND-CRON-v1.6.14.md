# سازگاری Python polling، WordPress webhook و Cron — v1.6.14

## قانون اصلی

برای هر Bot Token دقیقاً **یک مصرف‌کنندهٔ `getUpdates`/webhook** فعال باشد. این سه حالت را با هم روشن نکنید:

| حالت | مصرف‌کنندهٔ update | نیاز عملیاتی |
|---|---|---|
| `webhook` | Telegram → endpoint افزونه در WordPress | HTTPS عمومی، secret header و Cron برای worker صف webhook |
| `wordpress_polling` | WP-Cron → Telegram `getUpdates` | رویداد افزونه هر ۳۰ ثانیه؛ Cron هاست ترجیحاً هر ۳۰ ثانیه و حداقل هر دقیقه |
| Python polling | `bot.main` → Telegram `getUpdates` | یک process ماندگار؛ health server برای readiness، نه webhook |

Webhook فعال معمولاً با `getUpdates` تعارض دارد. ذخیره‌کردن mode در پیشخوان به‌تنهایی process Python بیرونی را خاموش نمی‌کند؛ مالک باید process واقعی قبلی را هم متوقف کند. افزونه امکان پاک‌کردن webhook دارد و pending updateها در Python با `drop_pending_updates=False` نگه داشته می‌شوند.

## صف‌ها از هم جدا هستند

- **Broadcast:** Python polling از SQLite محلی استفاده می‌کند؛ WordPress webhook/polling از جدول‌های MySQL افزونه و WP-Cron. اجرای یکی، دیگری را drain نمی‌کند.
- **Webhook update queue:** payload پیش از تأیید به Telegram در MySQL ثبت و با `update_id` deduplicate می‌شود.
- **WordPress polling:** offset فقط پس از ثبت durable updateها جلو می‌رود و lock از `getUpdates` هم‌زمان جلوگیری می‌کند.
- **پست کانال/Voice Note:** انتشار دستی از route افزونه است؛ Voice Note با WP-Cron صف می‌شود. در Python polling، fallback محلی فقط برای پاسخ `unavailable` یا `failed` مجاز است؛ پاسخ `queued` باعث ارسال دوم نمی‌شود.

## جابه‌جایی کنترل‌شده

این checklist فقط راهنمای staging است و هیچ تغییری در سرویس زنده انجام نمی‌دهد:

1. قبل از تغییر، نوع mode فعلی در WordPress، webhook واقعی Telegram و processهای Python را ثبت کنید؛ Secret را در ticket یا log کپی نکنید.
2. SQLite و WordPress/MySQL را با روش backup مستقل خودشان پشتیبان بگیرید.
3. در staging، منبع قبلی update را غیرفعال کنید؛ سپس mode جدید را انتخاب کنید و فقط یک receiver را start کنید.
4. Health، آخرین موفقیت/خطای WP polling یا log شروع Python را ببینید؛ سپس update آزمایشی با حساب test بفرستید.
5. اگر Telegram `Conflict` گزارش شد، receiver قدیمی یا webhook را پیدا و متوقف کنید؛ Secret را rotate نکنید مگر اینکه واقعاً افشا شده باشد.
6. بازگشت به mode قبلی را با همان ترتیب تک‌receiver انجام دهید.

## نکتهٔ Cron

افزونه event را هر ۳۰ ثانیه زمان‌بندی می‌کند، اما cadence واقعی به Cron هاست وابسته است. اگر میزبان فقط اجرای دقیقه‌ای دارد، پاسخ ممکن است نزدیک یک دقیقه طول بکشد؛ کد افزونه نمی‌تواند cadence سیستم Cron را تضمین کند. در این کار هیچ Cron یا bot mode زنده‌ای تغییر داده نشد.
