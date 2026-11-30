# AniForge Studio

خط إنتاج واحد يربط **39 أداة حقيقية**. لا شيء هنا يعمل مكان أداة: الكود أسلاك،
وإن غابت أداة **يتوقف الخط** ويسمّيها ويقول أمر تثبيتها.

```
فكرة → [crewai · AutoGPT · ViMax] سيناريو
     → [ComfyUI + Wan2.1/2.2 · AnimateDiff+IP-Adapter · ControlNet · LTX] مشاهد على T4
     → [piper] صوت → [rhubarb / LatentSync] شفاه
     → [Real-ESRGAN · video2x · ffmpeg · whisper] دقة وترجمة ودمج
     → [بوابة الجودة] عتبة Demon Slayer — لا يمر شيء دونها
     → [YouTube Data API v3] نشر
     → الكل يُشغَّل من GitHub Actions بزر واحد
```

## 1. الهدف مقيس، لا موصوف

نزّلت لقطات من فيلم **Demon Slayer: Infinity Castle** (`reference/`) وقِستها:

| المقياس | اللقطات الثلاث | العتبة المعتمدة |
|---|---|---|
| التشبّع | 0.535 – 0.662 | **0.50** |
| بكسلات عالية التشبّع | 54.5% – 73.2% | **50%** |
| حيوية اللون (Hasler-Süsstrunk) | 0.342 – 0.490 | **0.34** |
| التباين | 0.295 – 0.345 | **0.27** |
| الإضاءة | 0.579 – 0.684 | **0.48** |
| أقل ضلع | 1080px | **1080px** |

```bash
python -m studio.quality              # يقيس المرجع ويطبع العتبة
python -m studio.quality data/x.mp4   # يقيّم مشهداً ويعيد خطة الإصلاح
```

`_quality_gate()` في المنسّق يمنع **النشر** لأي فيديو دون العتبة، ويقترح الإصلاح
بالأداة الحقيقية (`ffmpeg eq=saturation=…` أو `realesrgan-ncnn-vulkan`).

## 2. الروابط الميتة: 10 روابط → المستودع الحقيقي

كل رابط تحقّقتُ منه بـ`gh api repos/<owner>/<name>`:

| ما أرسلته | الحالة | المستودع الحقيقي |
|---|---|---|
| `OpenMontage/OpenMontage` | 404 | **OpenMontageInc/OpenMontage** · 84k★ · AGPL-3.0 |
| `Toonflow/Toonflow` | 404 | **HBAI-Ltd/Toonflow-app** · 23k★ · MIT |
| `aimangastudio/aimangastudio` | 404 | **morsoli/aimangastudio** · 1.5k★ |
| `slizievsky/video-2-x` | 404 | **k4yt3x/video2x** · 23k★ · AGPL-3.0 |
| `Jandedoup/automatic-subtitles` | 404 | **m1guelpf/auto-subtitle** · 2.3k★ |
| `butterbread/Rhubarb-Lip-Sync` | 404 | **DanielSWolf/rhubarb-lip-sync** · 2.8k★ |
| `OpenTalker/LatentSync` | 404 | **bytedance/LatentSync** · 6.3k★ |
| `camenduru/open-sora-stack` | 404 | **PKU-YuanGroup/Open-Sora-Plan** + **hpcaitech/Open-Sora** |
| `jellyfish-ai/jellyfish` | 404 | لا يوجد مستودع عام — لا بديل مُخترع |
| `github/gh-actions` | ليس مستودعاً | `actions/checkout` |

## 3. المستودع نظيف دائماً — 21 submodule

```bash
python -m studio.pull wan21           # git clone --filter=blob:none --no-checkout
python -m studio.pull wan21 --delete  # يُمحى
python -m studio.pull --status
```

المستودع يحمل **21 مؤشر gitlink** مثبّتة على SHA محدد (`tools.lock.json`)،
بلا أي محتوى. `.gitignore` فيه `tools/*`، لذلك `python -m studio.pull --restore`
يعيد المؤشرات بعد أي `git add -A` (اختبار يحرس ذلك).

## 4. الأسلاك

| ملف | الأداة | السطح الحقيقي |
|---|---|---|
| `studio/bus/comfy.py` | ComfyUI | `POST /prompt` · `/object_info` · `/history/{id}` · `/view` — 4 رسوم: Wan T2V · AnimateDiff+IP-Adapter · ControlNet · LTX I2V |
| `studio/bus/media.py` | piper · rhubarb · whisper · Real-ESRGAN · video2x · ffmpeg · LatentSync · bark | أوامر CLI الحقيقية |
| `studio/publish.py` | google-api-python-client | `videos().insert` — **لا تيليجرام** |
| `studio/cloud.py` | kaggle-api | `kernels_push` · `kernels_status` · `kernels_output` |
| `kaggle/studio_kernel.py` | T4 | ComfyUI الرسمي + إضافاته + Wan2.1-1.3B |
| `studio/quality.py` | ffmpeg + PIL | عتبة المرجع |

## 5. التشغيل اليدوي

`Actions → AniForge Studio → Run workflow`

| المُدخل | القيم |
|---|---|
| `stage` | plan · story · render · audio · lipsync · edit · publish · all |
| `pull_tools` | اسحب أدوات المرحلة ثم احذفها |
| `video` | مسار فيديو جاهز للنشر (لتجاوز الرندر) |
| `privacy` | private · unlisted · public |

الأسرار بالأسماء التي في صفحتك حرفياً: `KAGGLE_USERNAME` · `KAGGLE_API_TOKEN` ·
`YT_CLIENT_ID` · `YT_CLIENT_SECRET` · `YT_REFRESH_TOKEN`.
تُطبع **أسماؤها وأطوالها فقط**، مع تحذير إن كان فيها مسافة أو سطر جديد.

## 6. حالة المصادقة — نتيجة تشغيل حقيقي (وليس تقديراً)

| الخدمة | النتيجة | التفسير |
|---|---|---|
| **YouTube** | ✅ `التوكن صالح — الرفع سيعمل` | بعد محاولة التجديد بلا نطاقات ثم بالنطاق الصريح |
| **Kaggle** | ✖ `introspect_inactive` | Kaggle نفسه (عبر `IntrospectToken`) يقول إن `KAGGLE_API_TOKEN` **غير نشط**: منتهٍ أو مُلغى |

`KGAT_` بطول 37 حرفاً هو الشكل الصحيح — المشكلة ليست الشكل بل صلاحية التوكن.
الحل: kaggle.com/settings/api → **Generate New Token** → ضع القيمة في
`KAGGLE_API_TOKEN` (الاسم كما هو، بلا مسافات).

### ما كان يفشل ولماذا (سجل الأسباب الحقيقية)

| العرض | السبب الحقيقي | الإصلاح |
|---|---|---|
| `Kaggle auth: kaggle غير مثبّتة` | `kaggle` تسقط استيرادها لأنها تستورد `six` بلا إعلانه | تثبيت `six` + فحص استيراد صريح |
| `kaggle رفض التوكن وأنهى العملية (code=1)` | `KaggleApi.authenticate` يطبع مساعدة ثم `sys.exit` بلا سبب HTTP | `IntrospectToken` مباشرة عبر kagglesdk |
| `ModuleNotFoundError: introspect_token_request` | المسار يختلف بين إصدارات kagglesdk | اكتشاف المسار (`oauth_service`) |
| `invalid_scope` في يوتيوب | التوكن لم يُوافق على نطاق `youtube.upload` | محاولة بلا نطاقات، ثم النطاق الصريح + `studio.oauth` |

## 7. ما يلزم لكل مرحلة

| المرحلة | المطلوب |
|---|---|
| render | `KAGGLE_USERNAME` + `KAGGLE_API_TOKEN` (T4 مجاني) أو ComfyUI محلي عبر `COMFY_URL` |
| audio | `pip install piper-tts` + نموذج `ar_*.onnx` في `assets/voices/` |
| lipsync | ثنائي Rhubarb من إصدارات المستودع |
| edit | ffmpeg (يثبّته الـworkflow) |
| publish | أسرار OAuth صالحة + فيديو يبلغ العتبة |

## 8. حدود صريحة

- **لا 14B على T4.** اختبار `test_no_14b_model_in_any_graph` يمنع إدخاله بالخطأ.
  Wan2.1/2.2-**1.3B** أو LTX-2B على T4؛ 14B وHunyuanVideo-13B تحتاج A100/H100.
- **Demon Slayer مستوى استوديو Ufotable** (24–30 إطاراً/ثانية برسم يدوي، إضاءة
  مرسومة، choreography بشري). Wan/AnimateDiff يبلغ **الجمالية واللون والحركة**،
  لا الدقة الحركية لإطار مرسوم بيد. العتبة أعلاه تضمن ألا يخرج شيء باهت.
- `DiffSensei` بلا رخصة، `morsoli/aimangastudio` بلا رخصة → للاستخدام الشخصي.
- ComfyUI GPL-3.0 · OpenMontage AGPL-3.0 · text-generation-webui AGPL-3.0.
- نسخة مرجعية للقطات لأغراض التحليل الفني فقط، لا تُنشر.

## 9. الاختبارات

```bash
.venv/bin/python -m pytest tests/ -q     # 36 اختباراً
```

تحرس: كل مرحلة لها أدوات · الروابط الميتة مصححة · الرسوم البيانية تشير لعقد معلنة ·
IP-Adapter موجود لثبات الشخصية · لا 14B · الأدوات الغائبة تفشل بأمر التثبيت ·
المنسّق يرفض ولا يستبدل · الأسرار لا تُسرَّب · **لا تيليجرام** · بوابة الجودة ترفض الرمادي.
