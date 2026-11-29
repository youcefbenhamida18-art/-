# دمج `sandraschi/demo-vid-mcp`

## ما يفعله
يسجّل جولة حقيقية في واجهة ويب (Playwright)، يعلّق عليها بصوت TTS، يضيف موسيقى
ومؤثرات وانتقالات عبر FFmpeg، ويُخرج MP4 + WebVTT/SRT + poster.

## لماذا يهمّنا
الاستوديو ينتج الحلقة، لكن **الإعلان** شيء آخر. demo-vid-mcp يصنع فيديو ترويجي
من واجهة الاستوديو نفسها، تلقائياً، مع تعليق صوتي عربي.

## التثبيت
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uvx mcpb install sandraschi/demo-vid-mcp     # يثبّت في ~/.mcpb
# اختياري: شغّل الخادم كـ SSE
# DEMO_VID_MCP_URL=http://127.0.0.1:11134/mcp
```

## الاستخدام
```bash
# سكربت الإعلان المولّد من مشروعك
curl 'localhost:8000/api/projects/snow-moon-demo/trailer/script?base_url=http://localhost:8000'

# توليد الإعلان
curl -X POST localhost:8000/api/projects/snow-moon-demo/trailer \
  -H 'Content-Type: application/json' \
  -d '{"base_url":"http://localhost:8000","resolution":"1080p","music_enabled":true}'
```

## الأدوات المستخدمة
| الأداة | الدور عندنا |
|---|---|
| `demo_vid_list_pages` | استكشاف صفحات الاستوديو قبل الكتابة |
| `demo_vid_script_draft` | مسودة سكربت (اختياري — نولّد واحداً أدق) |
| `demo_vid_script_validate` | فحص السكربت قبل التصيير |
| `demo_vid_generate` | التصيير النهائي |
| `demo_vid_list` | أرشيف الإعلانات |

## ملاحظات
- النقل: JSON-RPC 2.0 فوق stdio (بدون SDK) أو HTTP/SSE.
- `DEMO_VID_MCP_CMD` يتيح لك تحديد أمر تشغيل مخصص.
- بعض خوادم `sandraschi` المرتبطة (speech-mcp, vfx-mcp, songgeneration-mcp, sfx-mcp)
  يتطلبها demo-vid-mcp للتشغيل الكامل؛ بدونها يعمل بوضع مخفّض.
- التحقق (`script_validate`) **استشاري** فقط: فشله لا يمنع التصيير.
