# Series TV Bot

بوت تيليجرام عربي لمسلسلاتك: المستخدم يفتح `/start`، يختار المسلسل ثم الحلقة، والبوت يرسلها له مباشرة. الحلقات مخزّنة في قناة تيليجرام خاصة — البوت ما ينزّل ولا يخزّن الفيديو، يحفظ فقط معرّف الرسالة و`file_id` في قاعدة البيانات (Neon Postgres على Render، أو SQLite محليًا).

## التشغيل المحلي

1. انسخ الإعدادات واملأ `.env`:
   ```
   cp .env.example .env
   ```
   المطلوب: `BOT_TOKEN` من @BotFather، و`ADMIN_IDs` رقم حسابك في تيليجرام (أو أكثر بفواصل). `CHANNEL_ID` اختياري لأنك تقدر تربط القناة من البوت. `DATABASE_URL` اختياري — لو فاضي يستخدم SQLite في `DATABASE_PATH`.

2. ثبّت الحزم وشغّل:
   ```
   pip install -r requirements.txt
   python -m app.main
   ```

## التشغيل بـ Docker

```
docker build -t seriestv-bot .
docker run -d --name seriestv-bot --restart unless-stopped --env-file .env \
  -p 8000:8000 -v seriestv_data:/data -e DATABASE_PATH=/data/seriestv.db seriestv-bot
```

أو `docker compose up -d --build`.

## إعداد تيليجرام (بالترتيب)

1. أنشئ قناة تيليجرام خاصة (هي مخزن الحلقات) وأضف البوت مشرفًا فيها. لازم يكون مشرفًا ليستلم منشورات القناة (`channel_post`) ويحذف الحلقات القديمة.
2. اكتب `/id` للبوت لتعرف رقم حسابك، وحطه في `ADMIN_IDs` ثم أعد التشغيل.
3. اربط القناة: `/setchannel @username` أو `/setchannel -100xxxxxxxxxx`، أو اكتب `/setchannel` وحوّل للبوت رسالة من القناة.
   - القناة الحالية: **seriestv** — معرّفها `-1005912204319` (البوت @Seriestv_Facebook_bot مشرف فيها، والـ ID محفوظ في سر GitHub باسم `CHANNEL_ID`).
4. أضف مسلسل: `/addseries اسم المسلسل | وصف اختياري`
5. ارفع فيديو الحلقة في القناة:
   - كابشن فيه `#s1e5` (المسلسل 1، الحلقة 5) ← تتسجل مباشرة.
   - أو `#s1` ← يأخذ رقم الحلقة التالي تلقائيًا.
   - بدون رمز ← يوصلك في البوت أزرار تختار منها المسلسل.
   - يدويًا من خاص البوت: `/addep 1 5 عنوان اختياري` ثم أرسل الفيديو.

## أوامر الإدارة (في خاص البوت)

`/admin` قائمة الأوامر · `/addseries` · `/listseries` · `/toggleseries رقم` · `/delseries رقم` · `/setchannel` · `/addep رقم_المسلسل رقم_الحلقة [عنوان]` · `/delepe رقم_المسلسل رقم_الحلقة` · `/cleanup` · `/stats` · `/id`

### حذف حلقة يدويًا (`/delepe`)

`/delepe رقم_المسلسل رقم_الحلقة` — مثال: `/delepe 1 5` يحذف الحلقة 5 من المسلسل 1:

- يحذف صف الحلقة نهائيًا من جدول `episodes` في قاعدة البيانات (Neon Postgres)، مع سجلات تسليمها في جدول `deliveries`.
- يحاول مسح رسالة الحلقة المرتبطة من القناة (`source_chat_id` / `source_message_id`) — يحتاج البوت مشرفًا بصلاحية حذف الرسائل؛ لو الرسالة محذوفة أصلًا أو ما عنده صلاحية يكمل الحذف من القاعدة ويخبرك إن رسالة القناة ما انمسحت.
- اشتراكات المشتركين بالمسلسل (`subscriptions`) تبقى كما هي لأنها مرتبطة بالمسلسل لا بالحلقة.

## الحذف التلقائي

كل حلقة تنحذف تلقائيًا بعد `EPISODE_TTL_DAYS` يوم (افتراضي 7): مهمة يومية الساعة `CLEANUP_HOUR:CLEANUP_MINUTE` بتوقيت `TIMEZONE` تحذف رسالة الحلقة من القناة وتخفيها من البوت، وبيانات المسلسل تبقى. `/cleanup` يشغّلها يدويًا.

## التنبيهات بالحلقات الجديدة

- في شاشة كل مسلسل زر **🔔 تابع الجديد**؛ يضغطه المستخدم مرة فيشترك بالمسلسل، ومرة ثانية يلغي الاشتراك. المشتركون يُحفظون في جدول `subscriptions` بقاعدة البيانات.
- لما تنزل حلقة جديدة في القناة بوسم `#sNeM` يبعت البوت لكل مشتركي المسلسل: «🔔 حلقة جديدة من «اسم المسلسل»: الحلقة M» ومعها زر ▶️ يفتح الحلقة.

## قاعدة البيانات (Neon Postgres)

Render المجاني ما عنده قرص دائم: ملف SQLite في `/data` يضيع مع كل نشر أو إعادة تشغيل. الحل: قاعدة **Neon Postgres** المجانية.

- متى ينحط `DATABASE_URL` (يبدأ بـ `postgresql://` وينتهي `?sslmode=require`) يستخدم البوت Postgres تلقائيًا بدل SQLite. لو فاضي يرجع SQLite للتطوير والاختبار.
- الجداول تنعمل تلقائيًا أول تشغيل (`series`, `episodes`, `users`, `deliveries`, `pending_media`, `subscriptions`, `settings`).
- مشروع Neon: **seriestv-bot** (منطقة Frankfurt `eu-central-1`، Postgres 18، خطة Free) — الرابط محفوظ في سر GitHub باسم `DATABASE_URL` وفي متغيرات خدمة Render، مش في أي ملف.
- خطة Neon المجانية توقّف الحوسبة بعد ~5 دقايق خمول وتصحى لحالها أول طلب (ثانية تقريبًا)، والبيانات تبقى — ما تنحذف ولا تنمسح مع إعادة النشر.
- البوت يعيد الاتصال لوحده لو انقطع (Neon يقطع الاتصالات الخاملة؛ البوت يعيد المحاولة مرة تلقائيًا).
- النشر: شغّل من GitHub ← Actions ← **Render set DATABASE_URL (Postgres) and deploy** (يحدّث متغير Render ويعيد النشر). وهو نفسه يشغّل `scripts/pg_check.py` للتحقق من Postgres قبل النشر.
- خدمة Render: `seriestv-bot` (`srv-dclfh4e1egvs73bnnk2g`) — https://seriestv-bot.onrender.com · الفحص `/healthz`.

## الاستضافة

- تشتغل على أي استضافة تدعم Docker أو Python: Railway، Render، Koyeb، Fly.io، أو VPS.
- المنفذ من `PORT` (افتراضي 8000) ومسار الفحص `/healthz`.
- تنبيه: الخطط المجانية التي تنام عند الخمول (مثل Render المجاني) توقف الـ polling. استخدم استضافة تبقى شغالة 24/7 — أو منبّه خارجي يضرب `/healthz` كل 5 دقايق (UptimeRobot).
- بديل الـ polling: `BOT_MODE=webhook` مع `WEBHOOK_BASE_URL=https://your-domain` و`WEBHOOK_SECRET` (مفتاح عشوائي).
- اختبار البوت من GitHub: تبويب Actions ← Test bot ← Run workflow (يستخدم سر `BOT_TOKEN`).

### Railway (الخطة المجانية — المقترحة)

الخطة المجانية: 5 دولار استخدام شهريًا، بلا بطاقة، وربط بحساب GitHub. البوت يضل صاحي لأن الـ polling يرسل طلبات لتليجرام باستمرار (النوم يحصل بعد 5–10 دقايق بلا اتصال خارج).

1. افتح railway.com واضغط Continue with GitHub (حساب aseelec).
2. New Project ← Deploy from GitHub repo ← اختر `aseelec/seriestv-bot` (خاص) واسمح لـ Railway بالوصول للمستودع.
3. Variables: `BOT_TOKEN` (التوكن من @BotFather)، `ADMIN_IDs=7368691536`، `CHANNEL_ID=-1005912204319`.
4. أضف Volume على المسار `/data`، وأضف المتغير `DATABASE_PATH=/data/seriestv.db` حتى تبقى قاعدة البيانات بعد إعادة النشر.
5. Railway يبني الـ Dockerfile تلقائيًا ويستخدم `PORT` ويفحص `/healthz`.

## الملفات

- `app/main.py` — نقطة التشغيل: FastAPI + aiogram (polling أو webhook)
- `app/config.py` — متغيرات البيئة
- `app/db.py` — طبقة قاعدة البيانات: Postgres (asyncpg) لو `DATABASE_URL` موجود، وإلا SQLite (aiosqlite) مع WAL وفهارس: المسلسلات، الحلقات، المستخدمون، الإرسالات، الاشتراكات، الإعدادات
- `app/gate.py` — بوابة التسليم (حاليًا تسمح بالكل؛ مكان جاهز لأي خطوة قبل الإرسال لاحقًا)
- `app/delivery.py` — دالة الإرسال الوحيدة (`copy_message`)
- `app/handlers/user.py` — `/start` والقوائم واختيار الحلقة (أزرار متجاورة: المسلسلات صفوف 2 بإيموجي 🎬، الحلقات صفوف 3 بإيموجي ▶️، وزر 🔔 تابع الجديد بجانب 🏠 الرئيسية)
- `app/handlers/admin.py` — أوامر الإدارة (منها `/delepe`)
- `app/handlers/channel.py` — استقبال منشورات القناة تلقائيًا وتنبيه المشتركين بالجديد
- `app/scheduler.py` — الحذف اليومي
- `app/state.py` — الحالة المشتركة
- `app/utils.py` — قراءة الكابشن واستخراج الوسائط وترتيب الأزرار
- `scripts/test_bot.py` — فحص سريع لـ getMe/getUpdates وإرسال رسالة تجربة
- `scripts/find_channel.py` — يطبع معرّف القناة من التحديثات المعلّقة
- `scripts/pg_check.py` — فحص كامل لطبقة Postgres (ينشئ بيانات تجربة ثم ينظفها)
- `tests/test_utils.py` — اختبارات بسيطة

## ملاحظات

- البوت يخزّن `source_chat_id` و`source_message_id` و`file_id` فقط. الحلقات نفسها تبقى في قناتك.
- لو حذفت رسالة حلقة من القناة يدويًا، تختفي من البوت أول ما أحد يختارها أو عند `/cleanup`.
- مسؤولية حقوق المحتوى على مالك القناة.
