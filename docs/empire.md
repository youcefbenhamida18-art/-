# السلاطين — سلسلة يومية

فيديو كل يوم عن **سلطان بالترتيب** من دولة إسلامية، بنبرة حماسية، يبدأ
بافتتاحية تصدم في أوّل ثانية.

| المكوّن | الملف | الدور |
|---|---|---|
| السلسلة | `empire/history.py` | 46 سلطاناً في 3 دول: العثمانية 31 · السلجوقية 8 · الأيوبية 7 |
| النص | `empire/script.py` | سكربت عربي: افتتاحية ≤12ث، تفسير لكل إنجاز بحسب نوعه، حكم تاريخي |
| المادة | `empire/lore.py` | 20 فصلاً عن الدول (جيش، قانون، بحر، اقتصاد، خصوم، إرث) تُختار بزمن السلطان |
| البطاقات | `empire/cards.py` | 1920×1080، عربية مشكّلة بـkhatt، ذهب متدرّج |
| Kaggle | `empire/kaggle_cloud.py` · `kaggle/empire_kernel.py` | دفع/انتظار/سحب + إنتاج على T4 |
| النشر | `empire/publish.py` | رفع يوتيوب بـrefresh token، قابل للاستئناف |
| اليومي | `.github/workflows/empire.yml` | 06:00 UTC = 07:00 الجزائر |

## الطول — وعد يُسلَّم
`WORDS_PER_SECOND = 2.4`. الهدف الطويل 600ث، والقصير 150ث.
الاختبارات تتحقق أن **كل يوم من الأيام الـ46** يقع داخل نافذة يوتيوب:

```
long  min/med/max: 552 / 556 / 566 ثانية   (9.2–9.4 دقيقة)
short min/med/max: 138 / 146 / 153 ثانية
```

## التشغيل اليدوي
```bash
python -m empire.runner --plan                 # أي سلطان اليوم؟
python -m empire.runner --script --index 0     # اكتب النص للمراجعة
python -m empire.runner --push --wait --fetch  # إنتاج على Kaggle وسحب
```

## الأسرار (أسماؤها ثابتة)
`KAGGLE_USERNAME` · `KAGGLE_API_TOKEN` · `YT_CLIENT_ID` · `YT_CLIENT_SECRET` · `YT_REFRESH_TOKEN`

### إعادة تفويض يوتيوب (مرة واحدة عند تغيير الصلاحيات)
```bash
export YT_CLIENT_ID=... YT_CLIENT_SECRET=... SCOPE=upload
python tools/yt_authorize.py
```
ثم ضع الناتج في `YT_REFRESH_TOKEN`.

## ما لا تفعله الأداة
- **لا** تعيد الإنتاج إذا كان المخرج موجوداً — `latest_run_state()` تفحص قبل الدفع.
- **لا** تنتظر بلا نهاية: `wait()` يفشل فوراً على `error`/`cancelled`.
- **لا** تخترع مواد: لا مفتاح Pexels، فالبطاقات تُرسم محلياً.
