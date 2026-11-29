# AniForge 3D Studio — استوديو أنمي ثلاثي الأبعاد متكامل

> **هدف المشروع:** استوديو واحد يعمل على جهازك (أو GPU سحابي) يحوّل فكرة مكتوبة بالعربية إلى
> حلقة أنمي 3D بمستوى إخراجي طموح (مرجع الجودة: *Demon Slayer / Kimetsu no Yaiba*):
> إخراج → شخصيات → تحريك → تصيير NPR → فيديو AI → صوت ومزامنة شفاه → مونتاج وتصدير.

هذا المستودع ليس «واجهة تجريبية»: **يعمل فعلياً من أول أمر** بدون GPU وبدون أي أداة خارجية،
ثم **يترقّى تلقائياً** إلى Blender / Goo Engine / Index-AniSora / ComfyUI / LatentSync / Piper / Kitsu
بمجرد تثبيتها — لأن كل تكامل له *مُتحقِّق حقيقي* (probe) و*بديل مدمج* يشتغل دائماً.

**ماذا يوجد جاهزاً الآن؟** ← [`docs/TRUTH.md`](docs/TRUTH.md) (حدود النسخة بصدق) ·
[`docs/PIPELINE.md`](docs/PIPELINE.md) (خط الإنتاج بالتفصيل) ·
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (للمطوّر)

<video src="docs/demo/episode.mp4" controls width="720"></video>

![storyboard](docs/demo/storyboard.png)

> أعلى: حلقة تجريبية 20 ثانية (8 لقطات) أنتجها `scripts/render_farm.py` بالكامل داخل هذا المستودع:
> إخراج → شخصيات → تصيير NPR → حوار (صوت Formant + visemes) → موسيقى → مونتاج بانتقالات.
> لا GPU، ولا أداة خارجية.

---

## 1) التشغيل في 3 أوامر

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m studio.server          # → http://localhost:8000
.venv/bin/python scripts/demo_episode.py   # حلقة تجريبية كاملة (اختياري)
```

يفتح الاستوديو على `0.0.0.0:8000` (يعمل داخل المعاينة السحابية أيضاً)، والبيانات كلها في `data/projects/<slug>/`.

```bash
pytest -q        # 27 اختباراً: المُخرج، التخزين، كل أسلوب بصري، الصوت، الحزمة، الـ API
```

---

## 2) ماذا يوجد داخل الاستوديو؟

| الطبقة | الملف | الوظيفة |
|---|---|---|
| **المخرج** | `studio/core/director.py` | يقرأ الفكرة العربية/الإنجليزية ويستخرج: الأسلوب، الشخصيات وأسماءها، بيت درامي لكل لقطة (beat sheet)، حجم اللقطة، حركة الكاميرا، الـ seed، الحوار، ملاحظات الاستمرارية، قائمة تنفيذ. بدون شبكة، deterministic. |
| **البيانات** | `studio/core/models.py` · `store.py` | 7 أطقم ألوان/إضاءة إنتاجية (Night Battle, Infinity Castle, Sunset Duel, Wisteria, Snow, Taisho Neon, Shonen Dawn) + مشروع/لقطة/شخصية + تخزين ذرّي على القرص. |
| **مُصيّر القتال 3D** | `studio/pipeline/{gltf,raster,meshopt,fight,scene3d,fight_shot}.py` | قتال حقيقي بشخصيات مُهيكلة: قارئ GLB بلا أي اعتماديات، هيكل عظمي كامل (Mixamo)، سيوف مبنية هندسياً في يد الشخصية، سماء مرسومة بنجوم وقمر وضباب، أرضية حجرية بمنسّج إجرائي، ظلال cel-banded بلوحة أنمي، حبر `ink_outline`، كاميرا قتال (دولي/أوربت/رجفة عند الضربة)، وحركة جذرية تُقرّب المقاتلَين. ~2.3s/إطار 960×540 على CPU. |
| **مُصيّر المعاينة** | `studio/pipeline/npr.py` | محرك NPR حقيقي مكتوب من الصفر: cel-shading، خطوط حبر، rim light، ضباب حجمي، جزيئات (ثلج/زهور/شرر)، إطارات تأثير (impact frames)، تدرّج لوني، grain، chromatic aberration، letterbox 2.39:1. ~0.5s/إطار على CPU. |
| **محرك المهام** | `studio/pipeline/jobs.py` | مزرعة تصيير: لقطة = (صوت → تصيير → تمريرة AI → مزج) مع تقدّم حي وسجل وأخطاء صريحة و fallback موثّق. |
| **المونتاج** | `studio/pipeline/edit.py` | ffmpeg: مزج الصوت مع ducking، تكوين بطاقات عناوين عربية، انتقالات xfade، تجميع الحلقة + موسيقى. |
| **الصوت** | `studio/pipeline/audio.py` | 3 خلفيات TTS (Piper → espeak-ng → **مُركّب formant مدمج**)، visemes متوافقة مع Rhubarb، وموسيقى تصويرية إجرائية (taiko + drone + stingers). |
| **Blender** | `studio/blender/build_scene.py` | يبني **ملف .blend لكل لقطة**: Node Group باسم `ANF_Toon` (Shader-to-RGB + ramp متدرّج)، جسم متناسب + هيوري + كاتانا + عيون إجرائية (قزحية/عروق/بؤبؤ شقّي)، هيكل Rigify، كاميرا مُفتَّحة لكل حركة، إضاءة مفتاح/rim/fill بمعدلات الأسلوب، ضباب، Freestyle، و passes: beauty/depth/normal/mist/lineart + تصدير FBX/glTF. |
| **إضافة Blender** | `studio/blender/aniforge_addon/` | لوحة داخل Blender: تطبيق Cel Style بنقرة، outline، حركات كاميرا، تصدير حزمة AI (prompt + motion score + passes). |
| **الواجهة** | `studio/web/` | استوديو عربي RTL: شاشة مخرج، لوحة لقطات، طاقم شخصيات، خط إنتاج، مونتاج، محرك، ومؤشر مهام حي. |

---

## 3) المشاريع مفتوحة المصدر التي دُمجت (وحالة كل واحد)

كلها مسجّلة في `studio/integrations/registry.py` مع: الرابط، الرخصة، صلاحية الاستخدام التجاري،
خطوات التثبيت، متغيّرات البيئة، **وفحص حقيقي** يحدد إن كانت مثبّتة الآن أم لا (بدون تظاهر).

| الأداة | الرخصة | الدور في الاستوديو | كيف تُفعّل |
|---|---|---|---|
| **[bilibili/Index-AniSora](https://github.com/bilibili/Index-anisora)** V3.1 | Apache-2.0 | توليد حركة image-to-video بأسلوب أنمي (motion 2.0–4.0) | `ANISORA_HOME` أو `ANISORA_API` أو `ANISORA_CMD` |
| **[Blender](https://www.blender.org)** headless | GPL | بناء المشهد والتصيير + passes للتحكم | `BLENDER_BIN` |
| **[Goo Engine](https://github.com/dillongoostudios/goo-engine)** | GPL | NPR fork: نودات Cel و Light Groups | `GOO_ENGINE_BIN` |
| **[ComfyUI](https://github.com/comfyanonymous/ComfyUI)** + AnimateDiff | GPL | بديل/مُسرّع: workflow جاهز يُرسل عبر HTTP | `COMFYUI_URL` |
| **[Rigify](https://docs.blender.org/manual/en/latest/addons/rigging/rigify/)** / MMD Tools | GPL | هيكل عظمي بشري وتوافق VRM/PMX | مدمج مع Blender |
| **[Piper](https://github.com/rhasspy/piper)** TTS | GPL / لكل صوت | تعليق صوتي عصبي على CPU | `data/voices/<speaker>.onnx` |
| **[LatentSync](https://github.com/bytedance/LatentSync)** / [MuseTalk](https://github.com/TMElyralab/MuseTalk) | Apache-2.0 / MIT | مزامنة الشفاه بالبكسل | `LATENTSYNC_HOME` / `MUSETALK_HOME` |
| **[Rhubarb](https://github.com/DanielSWolf/rhubarb-lip-sync)** format | MIT | مسار visemes موحّد للفم | تصدير JSON تلقائي |
| **[CGWire Kitsu/Zou](https://github.com/cgwire/kitsu)** | AGPL | إدارة إنتاج ونشر versions | `KITSU_URL/LOGIN/PASSWORD` |
| **[Ollama](https://github.com/ollama/ollama)** (اختياري) | MIT | تخطيط أدق للفكرة عبر LLM محلي | `LLM_BASE_URL` |
| **[VRM4U](https://github.com/ruyo/VRM4U)** + MooaToon (مسار UE) | MIT / UE EULA | مسار احترافي بديل داخل Unreal | تصدير FBX/glTF جاهز |

> ⚠️ **ملاحظات ترخيص مهمة للاستخدام التجاري:** UTS (Universal Toon Shader) مجاني لغير التجاري فقط،
> وWav2Lip غير مسموح تجارياً، ونموذج XTTS v2 بترخيص CPML غير تجاري. الاستوديو يفضّل LatentSync/MuseTalk
> و Piper/StyleTTS2/Kokoro بدلاً منها، ويعرض الترخيص بجانب كل أداة في واجهة «خط الإنتاج».

---

## 4) المسارات الخمسة للتصيير

اختر من تبويب **المحرك**:

| Renderer | ينتج ماذا | يحتاج |
|---|---|---|
| `fight3d` | قتال 3D حقيقي: شخصيتان مُهيكلتان + سيوف + سماء + كاميرا سينمائية، فوقه حبر وcel — MP4 1280×720 مع صوت | لا شيء (CPU) |
| `aniforge_preview` | MP4 كامل بجودة NPR 1280×720 مع صوت وموسيقى | لا شيء (CPU) |
| `blender` | `.blend` لكل لقطة → صور/فيديو عبر Blender CLI + all passes | Blender |
| `goo_engine` | نفس المسار بمحرك Goo (Cel + Light Groups) | Goo Engine |
| `anisora` | إطار مفتاحي → AniSora I2V → MP4 | GPU + أوزان V3.1 |
| `comfyui` | إطار مفتاحي → workflow AnimateDiff/ControlNet | ComfyUI |

إن نقصت أداة، يسجّل سجل المهمة السبب **وينتقل تلقائياً** إلى `aniforge_preview` — لا يفشل المشروع.

---

## 5) الأوامر المفيدة

```bash
# حزمة Blender لكل لقطة (manifest + أمر التشغيل)
curl -X POST localhost:8000/api/projects/snow-moon-demo/shots/<shot_id>/blender-package

# تشغيل Blender يدوياً على مشروع كامل
blender -b -P studio/blender/build_scene.py -- \
  --project data/projects/snow-moon-demo --out data/projects/snow-moon-demo/blender

# توليد صوت شخصية + visemes
curl -X POST localhost:8000/api/projects/snow-moon-demo/shots/<shot_id>/voice

# واجهة الأكواد التفاعلية
open http://localhost:8000/api/docs
```

متغيّرات البيئة الرئيسية: `ANIFORGE_HOME` (مجلد البيانات) · `PORT`/`HOST` · `FFMPEG_BIN` ·
`BLENDER_BIN` · `GOO_ENGINE_BIN` · `ANISORA_HOME` · `ANISORA_API` · `COMFYUI_URL` ·
`LATENTSYNC_HOME` · `KITSU_URL`.

---

## 6) Kaggle / سحابة GPU — مزرعة تصيير حقيقية

Blender يعمل الآن **على Kaggle** كمزرعة سحب مهام، مع قرص أصول 200 GB مركّب:

```bash
# 1) في الاستوديو: ولّد سراً للمزرعة
python -c "import secrets; print('ANIFORGE_FARM_TOKEN=' + secrets.token_urlsafe(32))" >> .env
python -m studio.server &            # تبويب «المزرعة والنشر» يعرض أمر الانضمام

# 2) من جهازك: ارفع دفتر Kaggle
export KAGGLE_USERNAME=... KAGGLE_KEY=...
python -c "from studio.integrations.kaggle import push_worker; print(push_worker())"

# 3) داخل Kaggle: أضف Secrets ثم شغّل aniforge_kaggle_worker.py
#    (يثبّت Blender 4.2 · يربط dataset الأصول · ينضم للمزرعة)

# 4) طرفية واحدة تنهي الحلقة وتنشرها
python scripts/studio_autopilot.py snow-moon-demo --via-farm --publish --privacy unlisted
```

انظر **[docs/KAGGLE.md](docs/KAGGLE.md)** (الحدود الفعلية: 200 GB/dataset، 20 GB مخرجات،
12 ساعة جلسة، 2×T4، 30 ساعة GPU أسبوعياً) و **[docs/FARM.md](docs/FARM.md)**.

أوزان AniSora (Apache-2.0) من HuggingFace/ModelScope، ثم `export ANISORA_HOME=…`.

### النشر التلقائي على يوتيوب
```bash
python -m studio.integrations.youtube --auth      # رابط الموافقة (youtube.upload)
python -m studio.integrations.youtube --code=...  # يطبع YT_REFRESH_TOKEN
python scripts/studio_autopilot.py snow-moon-demo --skip-render --publish
```
رفع Resumable يستأنف من موضع الانقطاع (308 + Range) · مصغّرة تلقائية · جدولة premiere
عبر `publish_at`. التفاصيل: **[docs/PUBLISHING.md](docs/PUBLISHING.md)**.

### مكتبة الأصول (سياسة 10/10)
18 مصدراً معتمداً فقط، وبوابة جودة في الكود ترفض أي إدخال < 9/10 أو بلا رخصة.
الآلاف الفعلية تأتي من فحص قرصك (200 GB): تبويب «الأصول» ← مسار المجلد ← فحص.
التفاصيل والجدول الكامل: **[docs/ASSETS.md](docs/ASSETS.md)**.

### الإعلان التلقائي (demo-vid-mcp)
`uvx mcpb install sandraschi/demo-vid-mcp` ثم تبويب «المزرعة والنشر» ← «توليد الإعلان».
الاستوديو يولّد سكربت الإعلان من واجهته نفسها ويستهلك `demo_vid_generate`.
انظر **[docs/DEMO_VID_MCP.md](docs/DEMO_VID_MCP.md)**.

---

## 7) الإنتاج الحقيقي (المرحلة 3)

```bash
# حلقة كاملة: 8 لقطات × 3 ثوان → تحسين سينمائي → تدريج → 1440p → تقرير QA
python scripts/produce_episode.py snow-moon-demo --shot-seconds 3.0 --workers 2 --upscale 2

# على Kaggle T4 (بعد وضع KAGGLE_USERNAME/KAGGLE_KEY في .env)
python scripts/kaggle_go.py --check
python scripts/produce_episode.py snow-moon-demo --via kaggle
```

**النتيجة الحالية:** 28.07 ثانية · 2560×1440 · **85.7%** في تقرير QA الموضوعي
(7 فحوص: المدة، النصوع، الحرق، الظلال، التباين، التشبّع، الدقة) — التفاصيل في
**[docs/PRODUCTION.md](docs/PRODUCTION.md)**.

ما رفع الجودة في هذه المرحلة:
- **طبقة تحسين كاملة** (`studio/pipeline/enhance.py`): حبر بخطوط كنتور، هالة خارجية فقط،
  فلير أفقي، هالة حمراء، حبيبات مرجّحة، انحراف لوني، فصل ألوان teal/amber.
- **إصلاح اللهب**: تدرّج حراري برتقالي→ذهبي + soft-knee بدل بقعة بيضاء محروقة.
- **تدريج الماستر**: gamma 1.16 لإنقاذ مشاهد الليل (كانت 66% من البكسلات مفقودة).
- **QA آلي**: لا ادعاء — أرقام وورقة تواصل تُخزَّن مع كل تشغيل.

---

## 8) ما هو حقيقي وما هو حدود النسخة الحالية (بصدق)

**حقيقي ومُختبر:** التخطيط الإخراجي، المُصيّر NPR بالكامل، الصوت (3 خلفيات) والـ visemes،
الموسيقى الإجرائية، المزج والتجميع، بناء حزم/ملفات Blender، الرجستري والـ API والواجهة — كلها تعمل الآن.

**يحتاج تثبيتاً خارجياً:** AniSora و ComfyUI و Goo وLatentSync وKitsu — الاستوديو يجهّز الأوامر
والمدخلات ويتحقق من وجودها، ولا يدّعي نتائجها إن لم تكن مثبتة.

**المرحلة الثانية (مضافة):** مزرعة تصيير موزّعة موثّقة الاختبار (سحب مهام + إعادة إدراج تلقائية عند
انقطاع العامل + رفع مخرجات + أمان رمز)، تكامل Kaggle (دفتر/دفعة أصول 200 GB بحد 50 ملفاً)،
نشر يوتيوب بـrefresh token (resumable + مصغّرة + premiere)، مكتبة أصول ببوابة 10/10، وbridge
demo-vid-mcp — 47 اختباراً تمر.

**حدود موضوعية:** إخراج بمستوى Demon Slayer في الإنتاج الحقيقي = فريق + ميزانية (Ufotable تستخدم
3D للإضاءة والخلفيات ثم ترسم فوقها). هذا الاستوديو يوفّر *خط الإنتاج الرقمي الكامل* ويجعل كل خطوة
قابلة للتحكم والتبديل بأدوات احترافية — والجودة النهائية تعتمد على الأصول (VRM/MetaHuman) والأوزان
التي تُثبّتها. لا توجد أداة واحدة في العالم تنتج حلقة كاملة بهذه الجودة بضغطة زر.

---

## 9) بنية المستودع

```
studio/            الاستوديو الكامل (Python + FastAPI + ويب بدون build)
  core/            المخرج + النماذج + التخزين
  pipeline/        npr (المُصيّر) · scene3d/fight3d · gltf · raster · audio · edit · jobs · blender_jobs
  integrations/    anisora · blender_runner · comfyui · lipsync · kitsu · registry
                   youtube · kaggle · demo_vid_mcp
  blender/         build_scene.py · aniforge_addon/
  web/             index.html · app.css · app.js
  farm/            hub.py (بروتوكول المزرعة) · worker.py (العامل)
  assets/          library.py (بوابة 10/10) · catalogue.json · export.py
scripts/           demo_episode.py · render_farm.py · studio_autopilot.py
tests/             47 اختباراً
blender_script.py  سكربت العيون الأصلي (بقي كما هو — أُعيد استخدام شيدره داخل الاستوديو)
kaggle_kernel/     aniforge_kaggle_worker.py (Blender + 200GB + farm) + kernel/dataset metadata
```


## لقطة قتال 3D حقيقية (المرحلة 4)

`docs/demo/episode_3d.mp4` — الحلقة كاملة بمحرّك `fight3d`: شخصيتان مُهيكلتان (Soldier
ضد Michelle) بسيوف، أرضية حجرية، سماء مرسومة بقمر ونجوم، كاميرا قتال، وحبر أنمي فوق
الـ 3D. البوستر: `docs/demo/fight3d_poster.png`. الأصول تُجلب بـ `make characters`.

