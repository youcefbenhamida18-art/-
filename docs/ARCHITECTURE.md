# بنية الاستوديو — للمطوّر

## خريطة الملفات

```
studio/
├── server.py                  FastAPI: 30+ نقطة نهاية + خدمة الواجهة + /media
├── core/
│   ├── models.py              7 أطقم أسلوب (قيم إضاءة/تصيير حقيقية) + قوالب حركة + نماذج
│   ├── director.py            المخرج: intent → beat sheet → لقطات → prompts
│   └── store.py               تخزين ذرّي لكل مشروع + قفل لكل slug
├── pipeline/
│   ├── npr.py                 المُصيّر المدمج (cel, ink, rim, fog, FX, post)
│   ├── audio.py                TTS (3 خلفيات) + visemes + موسيقى إجرائية
│   ├── edit.py                 ffmpeg: mux/duck، title cards، xfade، تجميع
│   ├── jobs.py                 مزرعة تصيير + مزامنة اللقطات + الحلقة
│   └── blender_jobs.py         تحويل اللقطة إلى manifest لـ Blender (قابل للاختبار)
├── integrations/
│   ├── registry.py             كتالوج الأدوات + probes + مرحلة كل أداة
│   ├── anisora.py              Index-AniSora CLI/HTTP/dry-run
│   ├── blender_runner.py       Blender/Goo build + render
│   ├── comfyui.py              عميل ComfyUI + workflow AnimateDiff
│   ├── lipsync.py              LatentSync/MuseTalk + visemes مدمجة
│   └── kitsu.py                نشر version على Zou
├── blender/
│   ├── build_scene.py          بناء .blend كامل لكل لقطة (يعمل داخل Blender)
│   └── aniforge_addon/         إضافة Blender (لوحة AniForge)
└── web/                        index.html · app.css · app.js (بدون build)
```

## كيف تضيف **مخرجاً** بديلاً (LLM/نموذج محلي)؟

`studio/core/director.plan_episode` هو العقد الوحيد. أي بديل يجب أن يُرجع نفس الشكل:

```python
{
  "logline": str,
  "style": {...,"preset": "<key من STYLE_PRESETS>"},
  "characters": [blank_character(...)],
  "shots": [blank_shot(...)],
  "plan": {"seed", "style", "action", "shot_count", "estimated_runtime_s", "continuity", "checklist"},
}
```
ثم في الـ API: استبدل استدعاء `plan_episode` في `POST /api/projects/{slug}/plan` بالـ adapter
(مثلاً `integrations/llm_planner.py` ترسله إلى Ollama ثم تُمرّر الناتج عبر `plan_episode` كـ hint).

## كيف تضيف **مُصيّراً** جديداً؟

1. أنشئ class فيه `render(progress=None) -> dict` ويُرجع على الأقل
   `{"renderer", "video", "poster", "duration_s", "frames", "fps", "width", "height"}`.
2. سجّله في `studio/pipeline/jobs.render_shot_job` (فرع جديد قبل الـ fallback).
3. أضف وصفه في `studio/web/app.js` داخل `RENDERERS`.

## كيف تضيف **تكاملاً** جديداً؟

```python
# studio/integrations/registry.py
Integration(
    slug="my_tool", name="My Tool", repo="https://github.com/org/repo",
    license="MIT", commercial_ok="yes", kind="model", stage=["ai_video"],
    role="…", install=["git clone …"], env=["MY_TOOL_HOME"],
    probe=probe_repo("MY_TOOL_HOME", "*.py"),
)
```
سيظهر تلقائياً في تبويب «خط الإنتاج» مع حالته الحقيقية عند فحصه.

## الاصطلاحات
- لا شبكة داخل `plan_episode` / `npr.py` / `audio.py` — كلها offline.
- كل مسار إنتاج يبدأ من `project.json` وينتهي داخل `data/projects/<slug>/`.
- أي فشل خارجي يُسجّل في `job.log` ويُطبّق fallback مكتوب، لا استثناء صامت.
- الاختبارات: `pytest -q` (27 اختباراً، أقل من 6 ثوان، بدون GPU).
