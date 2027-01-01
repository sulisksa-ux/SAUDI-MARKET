# SAUDI-MARKET

منصة محلية باللغة العربية لمتابعة وتحليل السوق المالية السعودية (تاسي ونمو). المشروع مخصص للتحليل فقط ولا ينفذ أوامر شراء أو بيع.

## مكونات المشروع المعتمدة
- `backend/`: FastAPI مع مكتبة SAHMK Python الرسمية `sahmk==1.5.0`.
- `frontend/`: واجهة عربية، وNginx يعمل كبوابة عكسية للـ API من نفس النطاق.
- `database/`: PostgreSQL؛ يحتوي على دليل الشركات وأسعار يومية تاريخية.
- `docker-compose.yml`: تشغيل محلي مع تثبيت اسم Volume الحالي `saudi_market_db_data`.
- GitHub لحفظ الكود فقط؛ قاعدة البيانات تبقى محلية على جهاز Windows.

## مصادر المشاريع التي استُخدمت
- [SAHMK Python SDK الرسمي](https://github.com/sahmk-sa/sahmk-python) — ربط أسعار السوق، ملخص السوق، الشركات، OHLCV التاريخي، القوائم المالية والنسب. الترخيص MIT.
- [Tadawul Data Lake](https://github.com/alanezi-lang/tadawul-data-lake) — مرجع لأفكار جمع البيانات اليومية وفحص جودتها والبيانات الخارجية؛ لم ننسخ جامع البيانات منه لأنه يعتمد على Yahoo Finance ومصادر خارجية تحتاج تحققاً منفصلاً من الدقة والترخيص.
- [Tadawul Stock App](https://github.com/ikramu/tadawul-stock-app) — مرجع لتصميم لوحة متابعة الأسهم والرسوم؛ ليس قاعدة التشغيل الأساسية لأنه تطبيق Flask/SQLite قديم نسبياً.

## بيانات SAHMK والتراخيص
- الخطة المجانية: حتى 100 طلب يومياً وأسعار متأخرة نحو 15 دقيقة.
- التاريخ OHLCV والقوائم المالية والنسب المالية تتطلب Starter أو أعلى وفق جدول المزود.
- السعر اللحظي وWebSocket يتطلبان Pro أو أعلى.
- قبل عرض البيانات لمستخدمين أو بيع خدمة تحليلية، راجع شروط الترخيص التجاري لدى SAHMK والسوق المالية السعودية. لا يعني امتلاك مفتاح API تلقائياً السماح بإعادة توزيع البيانات الخام.
- لا تعرض السعر على أنه لحظي إلا بعد قراءة `is_delayed` من رد المزود.
- لا توجد في هذه النسخة توصيات شراء/بيع آلية أو تنفيذ صفقات.

## الإعداد المحلي على Windows
1. انسخ `.env.example` إلى ملف محلي باسم `.env`.
2. أدخل كلمة مرور قاعدة البيانات ورمز إدارة عشوائيين وطويلين. أضف مفتاح SAHMK إذا كان لديك.
3. من مجلد المشروع نفّذ:
   ```powershell
   docker compose config
   docker compose up -d --build
   docker compose ps
   ```
4. الواجهة: http://127.0.0.1:8092
5. فحص API: `curl http://127.0.0.1:8093/health`
6. توثيق API عبر الواجهة: http://127.0.0.1:8092/docs

## نقاط API
- `GET /health`: فحص API وقاعدة البيانات.
- `GET /api/companies`: دليل الشركات المحلي.
- `GET /api/provider/companies?market=TASI`: دليل SAHMK (TASI أو NOMU).
- `GET /api/provider/quote/{symbol}`: سعر سهم.
- `GET /api/provider/market-summary?index=TASI`: ملخص السوق.
- `GET /api/provider/historical/{symbol}?interval=1d`: بيانات OHLCV التاريخية (حسب الخطة).
- `GET /api/provider/financials/{symbol}`: القوائم المالية (حسب الخطة).
- `GET /api/provider/ratios/{symbol}`: النسب المالية (حسب الخطة).
- `GET /api/prices/{symbol}`: الأسعار اليومية المخزنة محلياً.
- `POST /api/admin/companies/import-csv`: استيراد CSV باستخدام ترويسة `X-Admin-Token`.
- `POST /api/admin/companies/sync-provider?market=TASI`: تحديث دليل الشركات من SAHMK باستخدام ترويسة `X-Admin-Token`.
- `POST /api/admin/provider/sync-daily/{symbol}`: حفظ التاريخ اليومي محلياً باستخدام ترويسة `X-Admin-Token`.

## حماية قاعدة البيانات والملفات
- لا ترفع `.env` أو مفاتيح API أو كلمات المرور إلى GitHub.
- `.env.example` قالب بلا أسرار؛ `.gitignore` يستثني ملفات البيئة.
- مزامنة الأسعار تستخدم `INSERT ... ON CONFLICT DO UPDATE` ولا تحذف سجلات قديمة.
- Volume قاعدة البيانات اسمه ثابت: `saudi_market_db_data`.
- لا تنفذ `docker compose down -v` ولا تحذف الـ Volume.
- خذ نسخة احتياطية قبل أي ترقية أو تغيير في بنية قاعدة البيانات.
- لا يؤثر هذا المستودع على n8n أو SAFQAT أو Nbot أو Cloudflare.

## حدود التنفيذ الحالية
تم تجهيز موصل SAHMK ومسارات البيانات التاريخية والمالية ومزامنة دليل الشركات والأسعار اليومية. لم يُختبر اتصال SAHMK الفعلي بعد بمفتاح حسابك، ولم تُنفذ بعد اختبارات تشغيل على جهازك المحلي. محرك المؤشرات الفنية والاختبارات التاريخية وإشارات التحليل ما زالت مرحلة لاحقة؛ لا تعتبر المنصة جاهزة لاتخاذ قرار استثماري قبل التحقق من البيانات والمنطق التحليلي.
