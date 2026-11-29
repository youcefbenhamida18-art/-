# المعمارية — المرحلة الثانية

## الطبقات الخمس

```
┌─────────────────────────────────────────────────────────────┐
│ 1. الواجهة        studio/web (بدون build)                    │
│    تبويبات: الاستوديو · اللقطات · الشخصيات · خط الإنتاج      │
│             · المونتاج · الأصول · المزرعة والنشر · المحرك     │
├─────────────────────────────────────────────────────────────┤
│ 2. الـ API        studio/server.py (FastAPI)                 │
│    /api/projects · /api/farm · /api/assets · /api/youtube    │
│    /api/kaggle · /api/demo-vid · /media                      │
├─────────────────────────────────────────────────────────────┤
│ 3. التنسيق        studio/core (director, store, models)      │
│                   studio/pipeline (npr, audio, edit, jobs)   │
├─────────────────────────────────────────────────────────────┤
│ 4. التكامل        studio/integrations                        │
│    anisora · comfyui · blender_runner · lipsync · kitsu       │
│    youtube · kaggle · demo_vid_mcp                            │
├─────────────────────────────────────────────────────────────┤
│ 5. التنفيذ        studio/farm (hub) + studio/worker          │
│    Kaggle (2×T4) · GPU box · أي آلة فيها بايثون              │
└─────────────────────────────────────────────────────────────┘
```

## قرارات معمارية وسببها

| القرار | البديل المرفوض | السبب |
|---|---|---|
| العمّال **يسحبون** المهام | الاستوديو يدفع للعامل | جلسة Kaggle بلا IP عامة، تُقتل متى شئت |
| JSON-RPC خام لـ MCP | SDK `mcp` | يعمل على بايثون Kaggle العاري بلا تثبيت |
| catalogue في **الكود** لا JSON | ملف JSON حر | يُختبر في CI، فلا تمرّ أصول ضعيفة |
| refresh token فقط | تخزين access token | access ينتهي كل ساعة؛ refresh لا |
| resumable upload | رفع بسيط | حلقة 200+ MB على شبكة متقلبة |
| `edit.assemble` مشترك | مونتاج داخل autopilot | مصدر حقيقي واحد للسلوك |
| الحلقة تُجمَّع **محلياً** بعد المزرعة | تجميع على Kaggle | 20 GB حد مخرجات + الجلسة تُقتل |

## تدفق كامل (من الفكرة إلى YouTube)

```
brief ─▶ director.plan_episode ─▶ project.json (لقطات + كاميرا + إضاءة + حوار)
      ─▶ /api/projects/{slug}/farm/enqueue
      ─▶ worker.heartbeat → payload (project + shot + prompt)
      ─▶ render_shot_job (npr | blender | anisora | comfyui)
      ─▶ upload artifacts (shot_final.mp4, poster.png)
      ─▶ complete → shot.renders.preview + worker/gpu
      ─▶ edit.assemble (title → xfade → outro)
      ─▶ youtube.upload (resumable + thumbnail)
      ─▶ project.publishing.youtube[0].url
```

## الحالة على القرص

```
data/projects/<slug>/project.json          المصدر الوحيد للحقيقة
data/projects/<slug>/renders/SH001/…       مخرجات كل لقطة
data/projects/<slug>/renders/episode.mp4   الحلقة النهائية
farm/state.json                            عمّال + مهام (قابل للحذف)
assets/index.json                          فهرس فحص القرص
```

لا شيء منها في Git: `.gitignore` يستثني `data/`, `farm/`, `assets/index.json`.
