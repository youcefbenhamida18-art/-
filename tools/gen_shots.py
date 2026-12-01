"""توليد المشاهد: ينفّذ shots نوعها generated من دفتر الصور.

لا يخترع مزوّداً: يستخدم ما يوجد مفتاحه فقط، ويقول أي مزوّد استخدم.
إن لم يوجد أي مفتاح، يُبلّغ بفشل صريح — لا صور بديلة صامتة.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

FIRECRAWL = "https://api.firecrawl.dev/v1/scrape"      # لا يُستخدم — مثال فقط
GEMINI = ("https://generativelanguage.googleapis.com/v1beta/models/"
          "gemini-2.5-flash-image:generateContent")


def gemini_image(prompt: str, dest: Path, *, key: str, timeout: int = 120) -> bool:
    """يولّد صورة 16:9 عبر Gemini image. يعيد النجاح الحقيقي فقط."""
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseModalities": ["IMAGE"]},
    }).encode()
    req = urllib.request.Request(
        f"{GEMINI}?key={key}", data=body,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
        for cand in data.get("candidates", []):
            for part in cand.get("content", {}).get("parts", []):
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    dest.write_bytes(base64.b64decode(inline["data"]))
                    return dest.stat().st_size > 20_000
    except Exception as exc:                      # noqa: BLE001
        print(f"  ⛔ {dest.name}: {type(exc).__name__}: {exc}"[:200])
    return False


def build(book_path: Path, out_dir: Path) -> dict:
    book = json.loads(book_path.read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    made, failed = [], []
    todo = [s for s in book["shots"] if s["kind"] == "generated"]
    if not key:
        (out_dir / "gen_report.json").write_text(json.dumps({
            "provider": None,
            "reason": "GEMINI_API_KEY غير مضبوط — لا توليد مشاهد",
            "needed": [s["id"] for s in todo]}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"⚠️  لا مفتاح توليد. مطلوب {len(todo)} مشهد — لن تُنتج.")
        return {"made": 0, "failed": len(todo), "provider": None}
    for shot in todo:
        dest = out_dir / f"{shot['id']}.jpg"
        if dest.exists() and dest.stat().st_size > 20_000:
            made.append(shot["id"])
            continue
        ok = gemini_image(shot["prompt"], dest, key=key)
        (made if ok else failed).append(shot["id"])
        time.sleep(0.6)                       # احترام حدود المزوّد
    (out_dir / "gen_report.json").write_text(json.dumps(
        {"provider": "gemini-2.5-flash-image", "made": made, "failed": failed},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"وُلّد {len(made)} مشهد، فشل {len(failed)}")
    return {"made": len(made), "failed": len(failed), "provider": "gemini"}


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("الاستخدام: python tools/gen_shots.py <image_book.json> <shots_dir>")
        raise SystemExit(2)
    res = build(Path(sys.argv[1]), Path(sys.argv[2]))
    raise SystemExit(0 if res["failed"] == 0 else 1)
