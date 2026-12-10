"""يفحص وجود الأسرار اللازمة ويطبع أطوالها فقط (لا قيماً) في ملخّص التشغيل.

لماذا: بيئة الوكيل لا تستطيع قراءة أسرار المستودع (403 من GitHub)، وسجلات
Actions محجوبة. فهذا الملف هو العيون الوحيدة: يكتب في `$GITHUB_STEP_SUMMARY`
وفي `outputs/secrets.json`، ويفشل بصراحة إذا كان سرّ حرج غائباً.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# (اسم السر، متغير البيئة، هل هو حرج للفيديو)
NEEDED = [
    ("KAGGLE_USERNAME", "KAGGLE_USERNAME", True),
    ("KAGGLE_API_TOKEN", "KAGGLE_KEY", True),
    ("AZURE_SPEECH_KEY", "AZURE_KEY", False),
    ("AZURE_SPEECH_REGION", "AZURE_REGION", False),
    ("ELEVENLABS_API_KEY", "EL_KEY", False),
    ("ELEVENLABS_VOICE_ID", "EL_VOICE", False),
    ("GEMINI_API_KEY", "GEMINI", False),
]


def main() -> int:
    report = {}
    for name, env, critical in NEEDED:
        value = os.environ.get(env, "")
        report[name] = ("موجود (%d حرفاً)" % len(value)) if value else "غائب"
        if critical and not value:
            report[name] = "غائب — حرج"

    has_voice = bool(os.environ.get("AZURE_KEY")) or (
        os.environ.get("EL_KEY") and os.environ.get("EL_VOICE"))
    report["_مزوّد صوت جزائري بلا مفاتيح"] = "edge ar-DZ (يُختبر وقت التشغيل)"
    report["_صوت تسجيل بشري حقيقي"] = "نعم" if has_voice else \
        "لا — سيكون صوتاً عصبياً، لا تسجيلاً بشرياً"

    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    out = Path("outputs")
    out.mkdir(parents=True, exist_ok=True)
    (out / "secrets.json").write_text(text, encoding="utf-8")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### حالة الأسرار (أطوال فقط)\n```json\n" + text + "\n```\n")

    # فيديو بلا صورة منتج = لا شيء. لا نستهلك GPU أبداً قبل وجود الصورة.
    has_image = any(Path("products").glob("product.*")) if Path("products").is_dir() else False
    report["_صورة منتج موجودة"] = "نعم" if has_image else "لا — لا رندر ولا إعلان"
    if not has_image:
        print("::warning::لا صورة منتج في products/product.jpg — لن نستهلك GPU. "
              "الخطوة التي تليها ستشرح ذلك في الـIssue.")

    missing_critical = [n for n, e, c in NEEDED if c and not os.environ.get(e)]
    if missing_critical:
        print(f"::error::أسرار حرجة غائبة: {', '.join(missing_critical)}")
        return 1
    if not has_voice:
        print("::warning::لا مفتاح Azure/ElevenLabs — سنستخدم صوت ar-DZ العصبي "
              "من edge (جزائري اللهجة، غير مسجَّل بشرياً).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
