# AniForge Studio — خط إنتاج مبني على أدوات حقيقية

لا شيء هنا من صنعي يعمل مكان أداة. المستودع **أسلاك**: يفحص كل أداة، يربطها،
وإن غابت **يرفض العمل** ويقول ما ينقص والأمر الذي يثبّتها. لا بديل صامت.

```
فكرة → [crewai/AutoGPT/ViMax] → سيناريو
     → [ComfyUI + Wan2.1 / LTX-Video / AnimateDiff] → مشاهد على GPU
     → [piper] صوت  → [rhubarb / LatentSync] شفاه
     → [Real-ESRGAN] دقة  → [whisper] ترجمة  → [ffmpeg/OpenMontage] دمج
     → [YouTube Data API v3] نشر  → [telegram] إشعار
     → الكل مُشغَّل يدوياً من GitHub Actions
```

## حالة الأدوات الآن (قياس فعلي، لا تقدير)

```bash
python -m studio.tools          # يفحص كل أداة على هذا الجهاز
python -m studio.orchestrator --plan
```

النتيجة المحلية المتوقعة: `0/6` مراحل. **هذا صحيح وليس عطلاً** — لا GPU هنا،
ولا ComfyUI، ولا piper. الفحص يقول الحقيقة بدل أن ينتج فيديو وهمياً.

## الطريقة التي أمر بها المالك: اسحب → استخدم → احذف

المستودع يحمل **17 مؤشر submodule** فقط (كتلة git واحدة لكل أداة، بلا محتوى):

```bash
python -m studio.pull wan21          # سحب (depth 1)
python -m studio.pull wan21 --delete # حذف بعد العمل
python -m studio.pull --status       # ما المسحوب الآن؟
python -m studio.pull --all render   # كل أدوات مرحلة
```

`studio/pull.py` يستخدم `git clone --depth 1` من نفس المستودع الرسمي، و`drop()`
يمسح المحتوى. `with_tool()` يحذف حتى لو حدث استثناء. المستودع يبقى نظيفاً دائماً.

> لماذا gitlink يدوي وليس `git submodule add`؟ لأن `git submodule add` يستدعي
> `git submodule add` على مستودع فيه ملفات غير مُلتزَمة، والأهم: نريد المؤشر
> **بلا نسخ محتوى**. المؤشر مثبّت على SHA محدد لكل أداة (`.gitmodules` + gitlinks)،
> فسحب أي أداة يعطي نفس الإصدار الذي اختُبر معه الربط.

## الأسلاك — ملف لكل أداة/عائلة

| ملف | الأداة | السطح الحقيقي المستخدم |
|---|---|---|
| `studio/bus/comfy.py` | ComfyUI + Wan2.1 + LTX + AnimateDiff | `POST /prompt`، `/object_info`، `/history/{id}`، `/view` |
| `studio/bus/media.py` | piper, rhubarb, whisper, Real-ESRGAN, ffmpeg, LatentSync | أوامر CLI الحقيقية + مكتبة `openai-whisper` |
| `studio/publish.py` | google-api-python-client, python-telegram-bot | `videos().insert`، `thumbnails().set`، `Bot.send_message` |
| `studio/tools.py` | السجل: 37 مستودعاً + فحص حقيقي | CLI / وحدة بايثون / منفذ TCP / submodule |
| `studio/orchestrator.py` | المايسترو | يرفض المرحلة إن نقصت أدواتها |

## التشغيل اليدوي من GitHub Actions

`Actions → AniForge Studio — تشغيل يدوي → Run workflow`

| المُدخل | المعنى |
|---|---|
| `stage` | `plan` / `story` / `render` / `audio` / `lipsync` / `edit` / `publish` / `all` |
| `pull_tools` | سحب أدوات المرحلة ثم حذفها داخل الجاري |
| `project` | اسم المشروع |
| `privacy` | private / unlisted / public |

الـworkflow يطبع حالة كل أداة، ثم خطة المراحل، ثم ينفّذ، ثم يرفع `data/` كأرتيفاكت،
ثم يرسل إشعار تيليجرام. **الأسرار تُطبع أسماءها وأطوالها فقط — لا قيم أبداً.**

## ماذا يحتاج ليعمل فعلاً

| المرحلة | المطلوب |
|---|---|
| render | ComfyUI على GPU (Kaggle T4) + أوزان Wan2.1-1.3B؛ `COMFY_URL` أو `--listen` |
| audio | `pip install piper-tts` + نموذج صوت عربي في `assets/voices/` |
| lipsync | ثنائي Rhubarb من الإصدارات |
| edit | `apt-get install ffmpeg` (يُثبّته الـworkflow تلقائياً) |
| publish | أسرار OAuth صالحة: **عميل جديد + توكن جديد معاً** (انظر أدناه) |
| إشعار | `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` |

### أسرار يوتيوب — ما تعلّمناه من تشغيل حقيقي

آخر تشغيل فعلي أعاد `deleted_client (401)`: العميل الذي صدر منه التوكن محذوف.
الحل: عميل OAuth جديد (Desktop) + `python -m studio.integrations... --auth` + استبدال
الثلاثة **معاً**. التوكن القديم لا يعمل مع عميل جديد، ووضع Testing يُنهي التوكن بعد 7 أيام.

## حدود صريحة

- **Wan2.1-14B / HunyuanVideo (13B) / Mochi-1** لا تعمل على T4 واحدة. المسار الواقعي:
  Wan2.1-**1.3B** أو LTX-Video على T4، و14B على A100/H100 أو خدمة مستضافة.
- `DiffSensei` بلا رخصة صريحة → للاستخدام الشخصي فقط.
- `ComfyUI` GPL-3.0، `OpenMontage` AGPL-3.0، `text-generation-webui` AGPL-3.0،
  `python-telegram-bot` GPL-3.0 → التوزيع يخضع لشروطها.
- 6 من الروابط التي أرسلت للمالك كانت 404؛ استُبدلت بالمستودعات الحقيقية
  (`OpenMontageInc/OpenMontage`، `HBAI-Ltd/Toonflow-app`، `morsoli/aimangastudio`،
  `k4yt3x/video2x`، `m1guelpf/auto-subtitle`، `DanielSWolf/rhubarb-lip-sync`).

## الاختبارات

```bash
.venv/bin/python -m pytest tests/ -q     # 22 اختبار ربط
```

تتحقق من: كل مرحلة لها أدوات، الرسوم البيانية لـComfyUI تشير لعقد مُعلنة فقط،
الأدوات الغائبة تفشل بأمر التثبيت، المنسّق يرفض ولا يستبدل، الأسرار لا تُسرَّب.
