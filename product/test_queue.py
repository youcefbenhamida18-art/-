"""حارس: أي مفتاح settings لا يعرفه WanGP = مهمة تُرفض بصمت بعد ساعة انتظار.

هذا الاختبار يعمل بلا GPU وبلا شبكة: يقارن ما نبنيه بقائمة مفاتيح مستخرجة
من WanGP نفسه (`kaggle/wangp_settings_keys.json`).
"""

from __future__ import annotations

import json
from pathlib import Path

from product import kaggle_push

KEYS = set(json.loads(
    (Path(__file__).resolve().parent.parent
     / "kaggle/wangp_settings_keys.json").read_text(encoding="utf-8"))["keys"])

ALLOWED_UNKNOWN = {"output_filename"}   # يقبلها WanGP من التصدير لا من _settings.json


def _brief() -> dict:
    return {"product": {"product": "منتج"},
            "shots": [{"id": "shot_01", "prompt": "slow push-in"}]}


def test_every_key_is_known() -> None:
    tasks = kaggle_push.build_queue(_brief(), image_rel="products/product.jpg")
    unknown = set(tasks[0]["params"]) - KEYS - ALLOWED_UNKNOWN
    assert not unknown, f"مفاتيح لا يعرفها WanGP: {sorted(unknown)}"


def test_image_is_used_as_start_frame() -> None:
    task = kaggle_push.build_queue(_brief())[0]["params"]
    # بلا "S" يتجاهل WanGP الصورة ويحوّل المهمة إلى نص→فيديو
    assert "S" in task["image_prompt_type"]
    assert task["image_start"].startswith("repo:")


def test_queue_is_json_serialisable() -> None:
    tasks = kaggle_push.build_queue(_brief())
    json.dumps(tasks)
