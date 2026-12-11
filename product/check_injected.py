"""بوّابة ما قبل الرندر: هل المهام التي يقودها wanGP هي إعلاننا فعلاً؟

الخلفية: أوّل عيب كلّف كل التشغيلات السابقة. النواة كانت تقرأ `queue.json` من
المستودع، وهذا الملف المحفوظ في git هيكل فارغ (بلا نص بلا صورة)، فكمّل wanGP
الفراغات بمهمته الافتراضية (نص «giant wooly mammoths») ورندرت مهمة ليست
ساعتنا — والـdry-run «نجح» لأن الافتراضي صالح.

هذا السكربت يفتح `kaggle/_push/kernel.py` (ملف النواة الذي سيُرفع) ويفكّ
المهام المحقونة فيه بالـbase64 ويتحقق:
    • عددها = عدد مشاهد الإعلان.
    • كل مهمة لها نص مشهد غير فارغ.
    • كل مهمة لها صورة بداية من المستودع (ساعة المنتج).
    • كل مهمة تعلن `image_prompt_type` يحتوي S (وإلا تحوّلت لنص→فيديو).

يفشل بسطر واضح بالعربية — الفشل هنا أفضل بكثير من ساعة GPU على ماموث.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path


def parse_kernel(path: Path) -> list:
    source = path.read_text(encoding="utf-8")
    marker = 'MANIFEST_B64 = "'
    if marker not in source:
        raise SystemExit(f"لا يوجد {marker.strip()} في {path} — النواة لم تحقن المهام")
    blob = source.split(marker, 1)[1].split('"', 1)[0]
    if blob.startswith("__"):
        raise SystemExit("المهام غير محقونة (رموز __ باقية) — أعد الدفع")
    if "__REPO_BRANCH__" in source:
        raise SystemExit("فرع المستودع غير محقون — النواة ستكلون الفرع الخطأ")
    try:
        return json.loads(base64.b64decode(blob).decode("utf-8"))
    except Exception as exc:                              # noqa: BLE001
        raise SystemExit(f"تعذّر فكّ المهام المحقونة: {exc}") from exc


def check(tasks: list, *, expected: int | None = None) -> list[str]:
    problems: list[str] = []
    if not tasks:
        problems.append("لا مهام محقونة في النواة")
    if expected is not None and len(tasks) != expected:
        problems.append(f"عدد المهام {len(tasks)} ≠ عدد المشاهد {expected}")
    for task in tasks:
        params = task.get("params") or {}
        tid = task.get("id", "?")
        if not str(params.get("prompt") or "").strip():
            problems.append(f"المهمة {tid}: بلا نص مشهد (سيرندر wanGP الافتراضي)")
        if not str(params.get("image_start") or "").startswith("repo:"):
            problems.append(f"المهمة {tid}: بلا صورة بداية")
        if "S" not in str(params.get("image_prompt_type") or ""):
            problems.append(f"المهمة {tid}: image_prompt_type لا يحتوي S")
        if str(params.get("model_type") or "") != "i2v_2_2":
            problems.append(f"المهمة {tid}: نموذج غير متوقع "
                            f"({params.get('model_type')})")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel", default="kaggle/_push/kernel.py")
    ap.add_argument("--brief", default="products/brief.json")
    a = ap.parse_args()

    tasks = parse_kernel(Path(a.kernel))
    brief_path = Path(a.brief)
    expected = None
    if brief_path.exists():
        brief = json.loads(brief_path.read_text(encoding="utf-8"))
        expected = len(brief.get("shots") or [])
    problems = check(tasks, expected=expected)
    if problems:
        for line in problems:
            print(f"::error::{line}")
        raise SystemExit("بوّابة الرندر رفضت المهام — لن نحرق GPU على غير إعلاننا.")
    first = tasks[0]["params"]["prompt"]
    print(f"OK: {len(tasks)} مهمة i2v_2_2، كلها بساعة المنتج.")
    print(f"أول مشهد: {first[:80]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
