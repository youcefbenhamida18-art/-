# مزرعة التصيير الموزّعة

## الفكرة في سطر
العمّال يسحبون المهام من الاستوديو؛ لا أحد يحتاج أن «يدخل» إلى Kaggle.

## دورة الحياة
```
enqueue ──▶ queued ──▶ claimed ──▶ done
                        │
                        └─(انقطاع العامل)─▶ requeued (حتى 3 محاولات) ──▶ error
```
كل رسالة موقّعة بـ`ANIFORGE_FARM_TOKEN`. بدونه تُعطَّل النقاط كلها وتعود 503،
وهذا هو السلوك الافتراضي الآمن.

## نقاط النهاية

| الطريقة | المسار | الغرض |
|---|---|---|
| GET | `/api/farm` | لقطة كاملة: عمّال + مهام + أمر الانضمام |
| POST | `/api/projects/{slug}/farm/enqueue` | إرسال اللقطات غير المصيَّرة |
| POST | `/api/farm/workers/register` | تسجيل عامل |
| POST | `/api/farm/workers/{id}/heartbeat` | «أعطني مهمة» + نبض الحياة |
| GET | `/api/farm/jobs/{id}/payload` | المشروع + اللقطة + الـ prompt (JSON كامل) |
| POST | `/api/farm/jobs/{id}/progress` | تقدّم + رسالة |
| POST | `/api/farm/jobs/{id}/artifacts` | رفع mp4/poster/manifest |
| POST | `/api/farm/jobs/{id}/complete` | إغلاق المهمة وتحديث اللقطة |

## الأمان
- `Authorization: Bearer <ANIFORGE_FARM_TOKEN>` + `hmac.compare_digest` (لا تسريب توقيت).
- الواجهة تعرض **بصمة** السر (SHA-256 أول 10 خانات) للتأكد بدون كشفه.
- الملفات المرفوعة تُحوَّل إلى `Path(name).name` — لا خروج عن مجلد المشروع.

## الأمانة في التقارير
حالة اللقطة بعد اكتمال المهمة تحمل `worker` و`gpu` و`farm_job`. أي لقطة «مصيَّرة»
تعرف بالضبط على أي عتاد صُنعت — لا ادعاء.

## الحدود المعروفة
- المُصيّر NPR المدمج يعتمد على NumPy/بايثون: أسرع على CPU عادي من T4 فعلياً.
  قيمة Kaggle الحقيقية هي **Blender/Goo Engine وAniSora وReal-ESRGAN** (GPU).
- لقطة واحدة = وحدة عمل؛ لا تُقسّم اللقطة عبر عمّال (تجنّب تعقيد بلا فائدة).
- 3 محاولات كحد أقصى ثم `error` — حتى لا تدور المهمة التالفة للأبد.
