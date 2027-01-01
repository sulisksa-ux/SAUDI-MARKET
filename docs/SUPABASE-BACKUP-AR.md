# النسخ الاحتياطي المشفر إلى Supabase

## التصميم
- PostgreSQL المحلي داخل Docker هو قاعدة التشغيل الأساسية.
- Supabase Storage وجهة لنسخ احتياطية مشفرة فقط، وليس قاعدة تشغيل بديلة.
- ينشئ السكربت PostgreSQL custom dump بواسطة \`pg_dump\` من الحاوية \`saudi_market_db\`.
- يشفر الملف محلياً باستخدام AES-256-GCM قبل حفظه أو إرساله.
- يرفع الملف المشفر إلى Bucket خاص في Supabase Storage عبر HTTPS.
- لا يرسل مفتاح التشفير إلى Supabase ولا يغيّر قاعدة البيانات المحلية.
- لا يحذف نسخاً قديمة تلقائياً.

## إعداد Supabase مرة واحدة
1. أنشئ مشروعاً جديداً في Supabase.
2. افتح Storage وأنشئ Bucket باسم \`saudi-market-backups\` واجعله **Private**.
3. لا تنشئ سياسات قراءة عامة للـ bucket.
4. من إعدادات المشروع انسخ Project URL ومفتاح الخدمة (service_role). احتفظ بمفتاح الخدمة محلياً فقط؛ لا تضعه في GitHub ولا ترسله في المحادثات.
5. يفضل إنشاء مستخدم/مفتاح مخصص محدود الصلاحيات إذا كان إعداد سياسات Storage يسمح بذلك. السكربت الحالي يستخدم مفتاح service role لرفع الملفات إلى bucket الخاص.

## الإعداد على Windows
1. تأكد من أن قاعدة البيانات تعمل:
   \`\`\`powershell
   docker compose ps
   \`\`\`
2. أنشئ مفتاح تشفير عشوائياً بطول 32 بايت، ثم حوّله إلى Base64:
   \`\`\`powershell
   python -c "import secrets,base64; print(base64.b64encode(secrets.token_bytes(32)).decode())"
   \`\`\`
3. أضف القيم التالية إلى ملف \`.env\` المحلي فقط:
   \`\`\`dotenv
   SUPABASE_URL=https://YOUR_PROJECT_REF.supabase.co
   SUPABASE_SERVICE_ROLE_KEY=YOUR_SERVICE_ROLE_KEY
   SUPABASE_BACKUP_BUCKET=saudi-market-backups
   BACKUP_ENCRYPTION_KEY=PASTE_BASE64_KEY_HERE
   BACKUP_DB_CONTAINER=saudi_market_db
   \`\`\`
4. احتفظ بنسخة منفصلة وآمنة من \`BACKUP_ENCRYPTION_KEY\`. فقدان المفتاح يعني تعذر فك تشفير النسخ الاحتياطية.
5. شغّل:
   \`\`\`powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\run-supabase-backup.ps1
   \`\`\`
6. تحقق من ظهور ملف مشفر في مجلد \`backups\` ومن ظهوره داخل الـ bucket الخاص.

## الاستعادة
- لا تستعد نسخة فوق قاعدة الإنتاج مباشرة دون اختبار.
- حمّل ملف \`.dump.enc\` من الـ bucket الخاص إلى جهاز موثوق.
- فك التشفير باستخدام المفتاح الأصلي وAES-GCM، ثم اختبر الملف على قاعدة PostgreSQL مؤقتة باستخدام \`pg_restore --list\` قبل أي استعادة فعلية.
- لا تستخدم \`docker compose down -v\` ولا تحذف Volume \`saudi_market_db_data\`.
- احتفظ بنسخة احتياطية منفصلة قبل أي عملية استعادة أو ترقية.

## ملاحظات الأمان والتشغيل
- السكربت لا يقرأ أو يطبع محتويات \`.env\` ولا يرفع ملف البيئة.
- الملف المحلي الناتج مشفر أيضاً؛ لا يمكن استعادته دون مفتاح التشفير.
- لا يفعّل هذا التغيير أي اتصال من واجهة الويب إلى Supabase، ولا ينقل بيانات المستخدمين تلقائياً.
- لم يُختبر الرفع إلى مشروعك بعد لأن بيانات مشروع Supabase غير متوفرة بعد.
