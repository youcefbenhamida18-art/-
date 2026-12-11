# إعلان منتج — 30 ثانية · تعليق جزائري · موسيقى مبهجة

خط أنابيب واحد يأخذ **صورة منتج** ويُخرج **فيديو إعلاني 30 ثانية**: مشاهد
مولّدة بـWan 2.2 Image-to-Video على Kaggle T4×2، تعليق بلهجة جزائرية بصوت
بشري، وموسيقى مبهجة مولّدة داخلياً (بلا حقوق).

## المدخل الوحيد المطلوب

```
products/product.jpg     ← صورة المنتج (عمودية أو مربعة، 1024px+ الأفضل)
```

## ماذا يحدث عند الدفع

| # | الخطوة | الملف | ما يُنفَّذ فعلياً |
|---|--------|-------|-------------------|
| 1 | وصف المنتج | `product/describe.py` | Gemini 2.5 Flash vision → JSON (اسم، ميزات، مزاج) |
| 2 | نص الدارجة | `product/voiceoff.py` | 72 كلمة دارجة جزائرية، إيقاع إعلاني |
| 3 | الصوت | `product/voiceoff.py` | Azure `ar-DZ-IsmaelNeural` → ElevenLabs مستنسخ |
| 4 | الرندر | `kaggle/kernel.py` | WanGP headless: `wgp.py --process queue.zip` |
| 5 | المونتاج | `product/edit.py` | 6 لقطات + crossfade + لافتات عربية + مزج صوت |
| 6 | الفحص | `product/verify.py` | 30.000s ±0.15، 1080p30، صوت غير صامت |

## التشغيل

```bash
python -m product.describe --image products/product.jpg --out products/brief.json
python -m product.voiceoff --brief products/brief.json --out outputs/voice.mp3
python -m product.kaggle_push --brief products/brief.json
python -m product.edit --brief products/brief.json --voice outputs/voice.mp3 \
                        --clips kaggle/_push/clips --out outputs/product_ad_30s.mp4
python -m product.verify --file outputs/product_ad_30s.mp4 --seconds 30
```

أو تلقائياً: `.github/workflows/product-ad.yml` (يدوياً من تبويب Actions أو
عند دفع صورة جديدة). معاينة الحالة: `python -m product.status_server`.

## الأسرار المطلوبة

| السر | لماذا | بدونها |
|------|-------|--------|
| `KAGGLE_USERNAME` + `KAGGLE_API_TOKEN` | تشغيل النواة على T4×2 | لا فيديو AI |
| `AZURE_SPEECH_KEY` + `AZURE_SPEECH_REGION` | صوت جزائري أصلي | لا تعليق جزائري |
| `GEMINI_API_KEY` | وصف المنتج ومشاهده | تُكتب المشاهد يدوياً |
| `ELEVENLABS_API_KEY` + `ELEVENLABS_VOICE_ID` | بديل/أفضل للصوت | — |

## الصدق في المخرجات

- `outputs/edit_report.json` يحتوي `mode`: `wan_i2v` أو `still_fallback`.
  الثاني يعني: حركة Ken Burns على صورتك، **لا** فيديو مولّد بالذكاء الاصطناعي.
- `voiceoff.speak()` لا يعيد صوتاً مغربياً ويدّعي أنه جزائري: يفشل بصراحة.
- `verify.py` يرفض تسليم أي ملف لا يطابق 30 ثانية/1080p/صوت مسموع.
