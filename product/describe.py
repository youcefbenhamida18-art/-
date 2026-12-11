"""فحص الصورة → وصف المنتج → مشاهد الفيديو.

المنطق:
    1. نرسل صورة المنتج إلى Gemini vision ونطلب وصفاً منظّماً (JSON).
    2. من الوصف نبني 5 مشاهد: كل مشهد = صورة البداية + حركة + نص.
    3. المشاهد تُغذّى لـWan 2.2 I2V (صورة → فيديو) على Kaggle.

لا نخمّن المنتج: إن فشل الوصف نفشل بصراحة ولا نتقدم.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.request
from pathlib import Path

VISION_MODEL = "gemini-2.5-flash"
ENDPOINT = ("https://generativelanguage.googleapis.com/v1beta/models/"
            f"{VISION_MODEL}:generateContent")

PROMPT = """أنت خبير تصوير إعلاني. حلّل صورة المنتج وأعد JSON فقط بهذا الشكل:
{
  "product": "اسم المنتج بالعربية (قصير)",
  "category": "الفئة",
  "colors": ["لون1", "لون2"],
  "material": "المادة إن ظهرت",
  "key_features": ["ميزة1", "ميزة2", "ميزة3"],
  "audience": "من يشتريه",
  "mood": "الشعور الذي يوحي به (مبهج/فخم/عملي...)",
  "scene_ideas": ["مشهد1", "مشهد2", "مشهد3"]
}
لا تكتب أي شيء خارج JSON."""


def _post(data: dict, key: str, timeout: int = 90) -> dict:
    body = json.dumps(data).encode()
    req = urllib.request.Request(
        f"{ENDPOINT}?key={key}", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def describe(image: Path, *, key: str | None = None) -> dict:
    """وصف المنتج من الصورة. يرفع RuntimeError بنص السبب عند الفشل."""
    key = key or os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("GEMINI_API_KEY غير مضبوط — لا نستطيع وصف المنتج")
    if not image.exists():
        raise RuntimeError(f"صورة المنتج غير موجودة: {image}")

    b64 = base64.b64encode(image.read_bytes()).decode()
    mime = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
    payload = {
        "contents": [{"parts": [
            {"text": PROMPT},
            {"inline_data": {"mime_type": mime, "data": b64}},
        ]}],
        "generationConfig": {"responseMimeType": "application/json",
                             "temperature": 0.4},
    }
    data = _post(payload, key)
    text = ""
    for cand in data.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            text += part.get("text", "")
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    try:
        info = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ردّ الرؤية ليس JSON صالحاً: {text[:200]}") from exc
    for field in ("product", "key_features", "mood"):
        if field not in info:
            raise RuntimeError(f"وصف ناقص: لا يوجد {field} — {text[:200]}")
    return info


def shots(info: dict, *, count: int = 6, seconds_each: float = 5.0) -> list[dict]:
    """يبني لقطات الفيديو من الوصف: حركة مختلفة لكل لقطة.

    Wan 2.2 I2V يأخذ صورة + نص حركة. الحركة يجب أن تكون بسيطة وواقعية:
    دوران بطيء، اقتراب، انزلاق ضوئي — لا «انفجار» ولا «شخص يمشي».
    """
    product = info["product"]
    mood = info.get("mood", "مبهج")
    features = info.get("key_features", [])[:3]
    scenes = info.get("scene_ideas", [])[:count]

    motions = [
        f"slow cinematic push-in toward the {product}, soft warm light, "
        f"gentle dust particles in the air, premium commercial look",
        f"slow 360 orbit around the {product}, studio lighting, "
        f"reflective highlights sliding across the surface",
        f"slight tilt-up reveal of the {product}, shallow depth of field, "
        f"background bokeh shifting softly",
        f"slow pan left to right across the {product}, crisp details, "
        f"morning sunlight streaks",
        f"close-up detail shot of the {product} texture, light sweeping "
        f"across, high-end product photography",
        f"final hero shot of the {product}, camera slowly pulling back, "
        f"warm glow, {mood} atmosphere",
    ]
    out = []
    for i, motion in enumerate(motions[:count]):
        out.append({
            "id": f"shot_{i + 1:02d}",
            "prompt": motion,
            "seconds": seconds_each,
            "narration": (features[i] if i < len(features) else
                          f"وهاد {product} هو اللي راح يبدل يومك"),
            "scene_hint": scenes[i] if i < len(scenes) else "",
        })
    return out


def save(info: dict, shots_list: list[dict], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "brief.json"
    path.write_text(json.dumps({"product": info, "shots": shots_list},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    return path
