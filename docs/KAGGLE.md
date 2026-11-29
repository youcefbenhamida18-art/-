# تشغيل Blender على Kaggle — دليل عملي

> الهدف: استخدام وحوش Kaggle المجانية (2×T4، 30 ساعة GPU أسبوعياً) كمزرعة تصيير
> لاستوديو AniForge، مع **قرص أصول 200 جيجابايت** مركّب، وأتمتة كاملة من الطرفية.

## 1. الحقائق التي بُني عليها الدليل (تحقّق منها في 2026-11)

| البند | الحد |
|---|---|
| مساحة **Dataset** واحدة | **200 GB** (و200 GB إجمالي للـ datasets الخاصة) |
| عدد الملفات في أعلى مستوى للـ dataset | 50 ملفاً كحد أقصى |
| مخرجات الجلسة المحفوظة | 20 GB في `/kaggle/working` |
| نظام التشغيل/المساحة المؤقتة | `/kaggle/temp` تُمسح بنهاية الجلسة |
| أقصى مدة جلسة | 12 ساعة (CPU/GPU) · 9 ساعات TPU |
| حصة GPU | 30 ساعة أسبوعياً |
| العتاد | 2× Tesla T4 (16 GB لكل واحدة) · 4 أنوية · ~29 GB RAM |
| الإنترنت | مفعّل افتراضياً · `pip install` مسموح |

**الخلاصة المعمارية:** لا تحاول تشغيل كل شيء داخل Kaggle. اجعل الاستوديو على جهازك
(أو على كوكيل HTTP عام) واجعل Kaggle **عاملاً** (worker) يسحب المهام. هكذا لا تفقد
العمل عندما تُقتل الجلسة.

```
 جهازك (الاستوديو)                     Kaggle (2×T4)
┌──────────────────────┐   pull jobs  ┌────────────────────────┐
│ FastAPI :8000        │◀─────────────│ studio.worker          │
│ /api/farm/*          │              │ Blender 4.2 (مثبّت)     │
│ data/projects/...    │─────────────▶│ /kaggle/input (200 GB) │
└──────────────────────┘  artifacts   └────────────────────────┘
```

## 2. التجهيز لمرة واحدة

### أ. في الاستوديو (جهازك)

```bash
cp .env.example .env
# ولّد سراً قوياً للمزرعة وضعه في .env
python - <<'PY'
import secrets; print("ANIFORGE_FARM_TOKEN=" + secrets.token_urlsafe(32))
PY
```

أعد تشغيل الخادم، ثم افتح تبويب **«المزرعة والنشر»**: ستجد أمر الانضمام جاهزاً.

### ب. على Kaggle

1. أنشئ دفتراً جديداً وأضف إليه **Secrets** (Add-ons ▸ Secrets):
   - `ANIFORGE_HUB` — عنوان استوديومك (مثلاً رابط مستقر أو نفق cloudflared)
   - `ANIFORGE_FARM_TOKEN` — نفس السر السابق
2. اربط ملفات المستودع كـ **Dataset** (أو استخدم `ANIFORGE_REPO_ZIP` برابط zip).
3. شغّل `kaggle_kernel/aniforge_kaggle_worker.py` — أو ارفعه بالأمر:

```bash
pip install kaggle            # مرة واحدة
export KAGGLE_USERNAME=...    # بيانات حسابك
export KAGGLE_KEY=...
python -c "from studio.integrations.kaggle import push_worker; print(push_worker())"
```

الدفتر يقوم بأربعة أشياء بالترتيب: يفحص البيئة والعتاد → يثبّت Blender 4.2 داخل
`/kaggle/working/blender` (يبقى بين الجلسات) → يربط أي dataset مركّب بمكتبة الأصول →
يسجّل نفسه في المزرعة ويبدأ سحب اللقطات.

## 3. قرص الأصول 200 جيجابايت

Kaggle لا يمنحك "قرصاً سحابياً" عاماً؛ يمنحك **datasets** خاصة بحد 200 GB لكل واحد.
لذلك:

```bash
# 1) جهّز مجلد الأصول محلياً (أو على NAS)
#    assets/characters/، assets/hdri/، assets/weights/، ...

# 2) اضغطه إلى ≤50 ملفاً (كل نوع في zip واحد) — الدالة تحترم حد 200 GB
python - <<'PY'
from studio.integrations.kaggle import pack_assets
print(pack_assets("assets", limit_gb=200, max_files=50))
PY

# 3) ارفعه كـ dataset خاص
export KAGGLE_USERNAME=... KAGGLE_KEY=...
python -c "from studio.integrations.kaggle import push_dataset; print(push_dataset())"

# 4) عند تشغيل الدفتر سيظهر تلقائياً في /kaggle/input/aniforge-asset-library
```

ثم افحصه من الواجهة: تبويب **«الأصول»** ← اكتب `/kaggle/input/aniforge-asset-library`
← «فحص قرص الأصول». ستحصل على جرد حقيقي (عدد الملفات، الحجم، التغطية %) — لا أرقام مُختلقة.

### ما الذي يستحق أن يملأ الـ200 جيجا؟

لا تملأها بملفات عشوائية. الترتيب الأذكى الذي يستخدمه مسجّل الأصول:

| الأولوية | النوع | لماذا |
|---|---|---|
| 1 | أوزان AniSora V3.1 + AnimateDiff | أغلى شيء وأثقل شيء، ويمنحك حركة أنمي حقيقية |
| 2 | شخصيات VRM مرخّصة تجارياً | أساس أي مشهد مع تحريك الوجه |
| 3 | HDRIs بدقة 4k/8k (CC0) | 90% من «شعور السينما» يأتي من الإضاءة |
| 4 | خامات PBR (CC0) | تُحوَّل إلى ramp للـ cel shading |
| 5 | LUTs + مؤثرات صوتية + أصوات TTS | جودة المونتاج النهائي |

## 4. تشغيل غير مراقَب (Autopilot)

```bash
# تصيير محلي ثم مونتاج ثم نشر
python scripts/studio_autopilot.py snow-moon-demo --workers 2 --publish

# تصيير على مزرعة Kaggle ثم مونتاج محلي ثم نشر
python scripts/studio_autopilot.py snow-moon-demo --via-farm \
    --farm-url https://my-studio.example.com --publish --privacy unlisted

# كل المشاريع (مناسب لـ cron)
python scripts/studio_autopilot.py --all --skip-render --publish
```

من داخل Kaggle يمكنك جدولة الدفتر نفسه يومياً (Kaggle Scheduler) وسحب المهام تلقائياً.

## 5. تحذيرات صريحة

- **لا ترفع أكثر من عاملين على جهاز بـ2 نواة**؛ التصيير NPR يستهلك المعالج فعلياً.
- الجلسة تُقتل بعد 12 ساعة **حتى لو كان العمل جارياً**: المزرعة تعيد إدراج المهمة
  تلقائياً (`requeued`) — لكن اللقطة تُفقد، لذا قسّم العمل على لقطات صغيرة.
- Kaggle يمنع إنشاء datasets بملفات أكثر من 50 في أعلى مستوى — لذلك نضغط.
- لا تضع `KAGGLE_KEY` أو `YT_REFRESH_TOKEN` في المستودع؛ استخدم Secrets فقط.
- بعض datasets العامة في Kaggle **غير مرخّصة للاستخدام التجاري**؛ مسجّل الأصول
  يمنعها افتراضياً في وضع «تجاري».
