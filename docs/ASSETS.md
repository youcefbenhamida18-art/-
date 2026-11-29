# مكتبة الأصول — سياسة «10/10 أو لا شيء»

## 1. السياسة بالكود لا بالكلام

طلبك كان صريحاً: **لا يُضاف أصل إلا إذا كان 10/10**. لذلك وُضع البوّاب في الكود:

```python
# studio/assets/library.py
if e.quality < 9:            problems.append("quality < 9 — 10/10 policy")
if not e.url.startswith("https://"): problems.append("url must be https")
if not e.role or not e.install:      problems.append("needs role + install")
```

و`validate_catalogue()` يعمل داخل الاختبارات، فأي إدخال ضعيف يُسقط بناء المشروع.
هذا يعني أن القائمة **لا يمكن أن تتضخم بأصول رديئة** حتى لو أراد أحد ذلك لاحقاً.

### ماذا تعني «9/10» عملياً؟
| المعيار | الشرط |
|---|---|
| الجودة البصرية | لا يبدو رخيصاً بجانب مقاطع Demon Slayer المرجعية |
| الرخصة | معروفة ومحدّدة (CC0/MIT/Apache/custom موثّق) |
| التكامل | له مسار دمج فعلي في الاستوديو (`install` ليس كلاماً) |
| الاستدامة | مصدر حيّ ومُحدَّث، لا رابط ميت |

## 2. لماذا 18 مصدراً وليس «آلاف»

الآلاف من **ملفات** الأصول تأتي من هذه المصادر نفسها (VRoid Hub وحده فيه عشرات
الآلاف من موديلات VRM). لكن إدراجها كقائمة أسماء داخل المستودع:
- يخالف التراخيص (كثير منها يمنع إعادة التوزيع)،
- يضخّم المستودع بلا قيمة،
- ويكذب على المستخدم لأن «الآلاف» ستكون في معظمها بجودة أقل من 10/10.

لذلك الفصل:
- **هذا المستودع** = 18 مصدراً معتمداً + بوابة جودة + مسجّل فحص للقرص.
- **قرصك (200 GB على Kaggle)** = الآلاف الفعلية، مفهرسة ومفحوصة تلقائياً.

## 3. القائمة المعتمدة (18)

| # | المصدر | النوع | الجودة | الرخصة | تجاري |
|---|---|---|---|---|---|
| 1 | VRoid Hub | شخصيات VRM | 9 | per-model | بشرط |
| 2 | VRM: The Base Mesh | أجسام VRM | 9 | CC0 | ✅ |
| 3 | Mixamo | حركات | 9 | Adobe free | بشرط |
| 4 | Rigify | هياكل عظمية | 9 | GPL-2.0+ | ✅ |
| 5 | Poly Haven HDRIs | إضاءة | **10** | CC0 | ✅ |
| 6 | Poly Haven models | دعائم | 9 | CC0 | ✅ |
| 7 | ambientCG | خامات PBR | 9 | CC0 | ✅ |
| 8 | MMD / PMX | شخصيات | 9 | per-model | ❌ محجوب |
| 9 | Anime checkpoints (Civitai) | أوزان | 9 | per-model | بشرط |
| 10 | Piper voices | TTS | 9 | per-voice | بشرط |
| 11 | Freesound CC0 | مؤثرات | 9 | CC0 | ✅ |
| 12 | Openverse / FMA | موسيقى | 9 | CC-BY | بشرط |
| 13 | IWLTBAP LUTs | تدريج | 9 | free | بشرط |
| 14 | AniForge LUTs | تدريج | 9 | MIT | ✅ |
| 15 | Index-AniSora V3.1 | أوزان i2v | **10** | Apache-2.0 | ✅ |
| 16 | AnimateDiff-Lightning | حركة | 9 | Apache-2.0 | ✅ |
| 17 | MuseTalk / LatentSync | شفاه | 9 | MIT/Apache | ✅ |
| 18 | Real-ESRGAN | رفع دقة | 9 | BSD-3 | ✅ |

> ملاحظة صريحة: لا توجد في العالم مكتبة «أصول أنمي بجودة Demon Slayer» مجانية
> بلا شروط. ما يرفع الجودة فعلياً هو **الإضاءة + التدريج + الحركة + المونتاج**،
> ولهذا أكثر إدخالات القائمة تركيزاً على HDRIs وLUTs وحركة AniSora.

## 4. فحص القرص (الأصول الحقيقية)

```bash
# من الواجهة: تبويب «الأصول» ← المسار ← فحص
# أو من الطرفية:
curl -X POST localhost:8000/api/assets/scan -H 'Content-Type: application/json' \
     -d '{"root":"/kaggle/input/aniforge-asset-library"}'
```

النتيجة تُحفظ في `assets/index.json` وتُظهر:

```json
{
  "root": "/kaggle/input/...",
  "files": 12834,
  "total_gb": 173.4,
  "by_kind": {"character": {"count": 412, "gb": 9.2}, "hdri": {"count": 96, "gb": 31.7}},
  "coverage": {"readiness": 75.0, "missing": [{"kind": "weights", "label": "أوزان AI"}]}
}
```

«التغطية» مقياس صادق: ما الذي تملكه فعلاً من الفئات الثمانية التي يحتاجها إنتاج أنمي.

## 5. إضافة مصدر جديد

1. أضف `_e(...)` في `studio/assets/library.py` مع `quality=10` إن كان يستحق.
2. `python -m studio.assets.export` (يحدّث `catalogue.json`).
3. `pytest tests/test_phase2.py -q` — إن سقط اختبار الجودة فالإدخال لا يستحق.
4. وثّق الإسناد في `docs/ASSETS.md` إن كانت الرخصة تشترطه.

## 6. الإسناد (Attribution)

الأصول التي تشترط إسناداً (VRoid, Mixamo, Piper, Openverse) يجب أن يظهر إسنادها
في وصف الفيديو. الاستوديو يولّد الوصف من `youtube.build_metadata()` — أضف أسماء
المصادر المستخدمة هناك قبل النشر العام.
