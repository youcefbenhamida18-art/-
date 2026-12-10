"""حارس ضد أوّل عيب كلّفنا كل التشغيلات: رندر مهمة ليست إعلاننا.

ما حدث فعلاً: النواة كانت تقرأ `kaggle/_push/queue.json` من المستودع، وهذا
الملف المحفوظ في git هيكل فارغ (`{"model_type": "i2v_2_2"}` فقط). wanGP
يكمّل الفراغات بقيمه الافتراضية — نص «Several giant wooly mammoths» — فينجح
الـdry-run على مهمة ليست منتجنا، ثم يفشل الرندر لأسباب أخرى فنظنّها خطأ جديداً.

هذه الاختبارات تعمل بلا GPU وبلا شبكة، وتفشل إن عاد الخلل:
    1. ما يُحقن في كود النواة هو بالضبط مهام الإعلان (نص + صورة كل مشهد).
    2. الـbase64 المحقون يُفكّ في النواة إلى نفس القائمة.
    3. مهمة بلا نص أو بلا صورة تُرفض قبل الدفع (لا نحرق GPU).
    4. رمز الحقن لم يبق في الملف (وإلا فشل الوحدة في Kaggle).
"""

from __future__ import annotations

import base64
import json

import pytest

from product import kaggle_push


def _brief(n: int = 3) -> dict:
    return {"product": {"product": "ساعة BESTWIN"},
            "shots": [{"id": f"shot_{i:02d}", "prompt": f"orbit shot {i}"}
                      for i in range(1, n + 1)]}


def _tasks() -> list:
    return kaggle_push.build_queue(_brief(), image_rel="products/product.jpg")


def _injected() -> str:
    return kaggle_push.inject(_tasks(), branch="arena/test")


def test_every_shot_keeps_its_prompt_and_image() -> None:
    source = _injected()
    blob = source.split('MANIFEST_B64 = "')[1].split('"')[0]
    manifest = json.loads(base64.b64decode(blob).decode("utf-8"))
    assert [t["params"]["prompt"] for t in manifest] == [
        "orbit shot 1", "orbit shot 2", "orbit shot 3"]
    assert all(t["params"]["image_start"] == "repo:products/product.jpg"
               for t in manifest)


def test_injection_leaves_no_placeholder() -> None:
    source = _injected()
    assert "__MANIFEST_B64__" not in source
    assert "__REPO_BRANCH__" not in source
    assert "arena/test" in source


def test_task_without_prompt_is_refused() -> None:
    tasks = _tasks()
    tasks[0]["params"]["prompt"] = "  "
    with pytest.raises(RuntimeError, match="prompt"):
        kaggle_push.check_tasks(tasks, "products/product.jpg")


def test_task_without_start_image_is_refused() -> None:
    tasks = _tasks()
    del tasks[1]["params"]["image_start"]
    with pytest.raises(RuntimeError, match="صورة"):
        kaggle_push.check_tasks(tasks, "products/product.jpg")


def test_real_brief_produces_six_valid_tasks() -> None:
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "products/brief.json"
    brief = json.loads(path.read_text(encoding="utf-8"))
    tasks = kaggle_push.build_queue(brief)
    assert len(tasks) == len(brief["shots"])
    kaggle_push.check_tasks(tasks, "products/product.jpg")
