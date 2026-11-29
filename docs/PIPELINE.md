# خط الإنتاج بالتفصيل — من الفكرة إلى الحلقة

## المخطط العام

```
                 ┌──────────────────────────────────────────────────────────────┐
   فكرة عربية ──▶│  Director (studio/core/director.py)                          │
                 │  • كشف الأسلوب      • كشف نمط الحركة      • أسماء الشخصيات  │
                 │  • beat sheet        • seed لكل لقطة       • حوار + استمرارية│
                 └───────────────┬──────────────────────────────┬───────────────┘
                                 │ project.json                 │ prompt_for_shot()
        ┌────────────────────────▼───────────────┐   ┌──────────▼───────────────┐
        │ Cast                                 │   │ AI video                 │
        │ VRM/PMX/FBX أو placeholder + Rigify  │   │ Index-AniSora V3.1 (I2V) │
        │ ألوان، عيون إجرائية، صوت، عنصر       │   │ ComfyUI AnimateDiff      │
        └────────────────────────┬───────────────┘   └──────────┬───────────────┘
                                 ▼                              │
        ┌──────────────────────────────────────────────┐        │
        │ Render                                       │        │
        │ aniforge_preview (NPR)  ── or ──  Blender /  │        │
        │ Goo Engine: ANF_Toon + Freestyle + passes    │        │
        └────────────────┬─────────────────────────────┘        │
                         │ frames + keyframe poster             │
                         ▼                                      ▼
        ┌───────────────────────────────┐        ┌───────────────────────────────┐
        │ Audio                         │        │ AI video pass (optional)      │
        │ Piper → espeak-ng → formant   │        │ depth/lineart control images  │
        │ visemes (Rhubarb JSON)        │        │ + motion score 2.0–4.0        │
        └──────────────┬────────────────┘        └──────────────┬────────────────┘
                       │                                        │
                       ▼                                        ▼
        ┌──────────────────────────────────────────────────────────────────────┐
        │ Lip-sync: visemes (مدمج)  |  LatentSync / MuseTalk (بكسل)            │
        └──────────────────────────────┬───────────────────────────────────────┘
                                       ▼
        ┌──────────────────────────────────────────────────────────────────────┐
        │ Editorial (ffmpeg): mux + duck + title cards + xfade + score          │
        │ → episodes/<slug>.mp4                                                 │
        └──────────────────────────────┬───────────────────────────────────────┘
                                       ▼
        ┌──────────────────────────────────────────────────────────────────────┐
        │ Publish: Kitsu version (اختياري) · تنزيل MP4 · contact sheet          │
        └──────────────────────────────────────────────────────────────────────┘
```

## 1) Director — كيف يقرأ الفكرة؟

- **الأسلوب:** مطابقة كلمات مفتاحية (ليل/قمر/قلعة/ثلج/غروب/زهور/طايشو/فجر) مع أطقم الإضاءة السبعة.
- **نمط الحركة:** نزال، تنفس النار/الماء، مشية، حوار، ظهور بطولي.
- **الشخصيات:** استخراج الأسماء (`اسمه/اسمها/called/named`) أو أسماء رمزية (Sheath, Ember…)، مع
  دور ومظهر وعنصر وصوت لكل شخصية.
- **اللقطات:** طول اللقطة ≈ 3s (حوار 4s)، ونوزّع أحجام اللقطات على منحنى (extreme wide → close)
  ونختار حركة كاميرا مختلفة لكل لقطة + آخر لقطة dolly-back.
- **الحوار:** يُحقن في لقطات الحوار مع المتحدث المحدد.
- **الاستمرارية:** ملاحظات تلقائية عند تغيير حجم اللقطة وثبات اتجاه الضوء.

كل شيء **deterministic** بمفتاح seed، لذا يمكن إعادة إنتاج نفس الحلقة حرفياً.

## 2) Render — كيف يعمل محرك الـ NPR المدمج؟

1. **لوحة خلفية (plate)** واحدة لكل لقطة: تدرّج سماء، قمر + هالة، سحاب، جبال/قلعة، ضباب أفقي،
   بامبو/صنوبر/زهور، أرض بشريط تظليل — تُبنى مرة وتُخزّن (سرعة ×3).
2. **الممثلون**: تشريح أمامي (رأس 1/7.5)، شعر بأنماط مختلفة، هيوري مع نقش، أوبي، كاتانا، عيون
   إجرائية (قزحية/بؤبؤ شقّي/توهج)، ظل Cel مقنّع بقناة alpha، rim light خلفي، وغسيل مفتاحي.
3. **FX**: جزيئات (ثلج/زهور/شرر)، دانتيل إطارات التأثير، خطوط سرعة، لسان نار متدرج.
4. **الكاميرا**: لوحة عالمية أكبر 18% تُقصّ وتُكبّر حسب الحركة (dolly/orbit/crane/handheld/whip/macro).
5. **Post**: bloom (screen blend)، منحنى S، تشبّع، chromatic aberration، vignette، grain متحرك، letterbox.

المخرجات لكل لقطة: `shot.mp4` + `poster.png` + `frames/` + `voice.wav` + `mouth_cues.json` + `score.wav` + `shot_final.mp4`.

## 3) Blender — ماذا يحدث داخل `build_scene.py`؟

| المرحلة | التفاصيل |
|---|---|
| الشيدر | Node Group `ANF_Toon`: Diffuse → Shader-to-RGB → RGB-to-BW → ColorRamp ثابت (2–4 شرائط) → Mix (shadow/base) + Fresnel للـ rim. |
| العيون | Voronoi + Noise + Gradient Spherical + بؤبؤ دائري/شقّي + Coat عالي — مشتق من شيدر `blender_script.py` الأصلي. |
| الجسم | رأس/رقبة/جذع/هيوري/أوبي/أذرع/أرجل/حذاء/عباءة مخروطية/شعر/عيون/كاتانا ثم Join. |
| الهيكل | أرماتور بأسماء Rigify (hips/spine/chest/neck/head/shoulder/upper_arm/forearm/thigh/shin .L/.R) + modifier. |
| الحركة | تنفّس + ضربة/مشية بحسب `action` و`motion`. |
| البيئة | خلفية world متدرجة + ضباب حجمي + أرض + عناصر + قمر مُضيء. |
| الإضاءة | Key/Area بحرارة الأسلوب + Rim/Spot بلون وقوة الأسلوب + Fill بنسبة `fill_ratio`. |
| الكاميرا | عدسة fmm من اللقطة، DOF على الشخصية، keyframes من حركة الكاميرا. |
| Render | EEVEE Next، Samples، Filmic، Passes: Z/Normal/Mist + OutputFile، Freestyle بعرض `outline_px`. |
| التصدير | `.blend` لكل لقطة + FBX/glTF لكل شخصية + `blender_manifest.json`. |

التشغيل:
```bash
blender -b -P studio/blender/build_scene.py -- --project data/projects/<slug> --out <dir>
```

## 4) AniSora — الشكل الدقيق للاستدعاء

```bash
python $ANISORA_HOME/inference.py \
  --image keyframe.png --prompt "<prompt_for_shot>" --negative_prompt "<negative>" \
  --num_frames 48 --fps 24 --motion_score 3.2 --seed 12345 \
  --width 1280 --height 720 --output ai_shot.mp4
```
`motion_score = 2.0 + 2.0 × motion` (موصى به: 2.0–4.0 حسب وثائق الإصدار V3.1).
إن وُجد `$ANISORA_API` نستخدم `/generate` بصيغة multipart بدلاً من CLI.

## 5) الصوت ومزامنة الشفاه

- `voice_for_text` يجرّب: Piper (إن وُجد `data/voices/<speaker>.onnx`) → espeak-ng → **المُركّب المدمج**
  (glottal pulse + 5 formants + plate reverb).
- `visemes_from_text` يبني جدول A–H كل 1/12 ثانية تقريباً؛ يصدّر Rhubarb JSON ويُستهلك في المتصفح
  (لتشغيل الفم لاحقاً) وفي Blender (shape keys).
- `LatentSync/MuseTalk` عند تثبيتهما يأخذان الفيديو + الصوت ويُعيدان فيديو مُزامَن بالبكسل.

## 6) Editorial
`mux_shot` (voice + score مع sidechain ducking) → `assemble` (title card عربي → xfade 0.22s → score للسلسلة).

## 7) الأداء المعروف
| الخطوة | CPU رباعي النوى | ملاحظة |
|---|---|---|
| إطار NPR @1280×720 | ~0.5s | `ANIFORGE_RENDER_WORKERS` × processes |
| لقطة 48 إطاراً | ~25s | 8 لقطات ≈ 3–4 دقائق بـ5 عمليات |
| مونتاج الحلقة | ~10–20s | ffmpeg |
| Blender (EEVEE) | دقائق/لقطة | حسب الأصول والجهاز |
