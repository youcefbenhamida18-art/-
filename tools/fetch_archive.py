"""بناء صور الحلقة: أرشيف حقيقي من Wikimedia + مشاهد مولّدة.

يُشغَّل على GitHub Action (الشبكة متاحة هناك، لا في بيئة التطوير).
هنا الكود الحقيقي: نطلب ملفات Commons بترخيص حر، ونحمّل أكبر نسخة معقولة،
ونسجّل المصدر والترخيص لكل صورة — لأن النشر بلا إثبات ترخيص = خطر قانوني.

التوليد: يُنفَّذ بمزوّد خارجي إن وُجد مفتاحه، وإلا ننتقل لوضع «الأرشيف فقط»
بلا مواربة، ويُسجَّل ذلك في التقرير.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://commons.wikimedia.org/w/api.php"
UA = "EmpireDocs/1.0 (educational; contact via repo)"
LICENSE_OK = ("public domain", "cc0", "cc by", "cc-by", "pd-")


def _get(url: str, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def search(query: str, limit: int = 6) -> list[dict]:
    """يبحث في Commons عن ملفات صورة حرّة."""
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": "6",
        "gsrlimit": str(limit), "prop": "imageinfo",
        "iiprop": "url|extmetadata|size", "iiurlwidth": "2000",
    }
    data = _get(f"{API}?{urllib.parse.urlencode(params)}")
    pages = (data.get("query") or {}).get("pages") or {}
    out = []
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        license_name = (meta.get("LicenseShortName", {}).get("value") or "").lower()
        if not any(ok in license_name for ok in LICENSE_OK):
            continue
        out.append({
            "title": page.get("title", ""),
            "url": info.get("thumburl") or info.get("url"),
            "page": info.get("descriptionurl"),
            "license": meta.get("LicenseShortName", {}).get("value", ""),
            "artist": re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", ""))[:120],
            "width": info.get("width"), "height": info.get("height"),
        })
    return out


def download(url: str, dest: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
        if len(data) < 20_000:          # صورة صغيرة جداً لا تصلح لـ1080p
            return False
        dest.write_bytes(data)
        return True
    except Exception:                    # noqa: BLE001
        return False


def build(book_path: Path, out_dir: Path) -> dict:
    """ينفّذ دفتر الصور: كل shot أرشيفي يُجلب، ويُسجَّل مصدره."""
    book = json.loads(book_path.read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    fetched, failed, skipped = [], [], []

    for shot in book["shots"]:
        if shot["kind"] != "archive":
            skipped.append(shot["id"])
            continue
        dest = out_dir / f"{shot['id']}.jpg"
        if dest.exists() and dest.stat().st_size > 20_000:
            fetched.append({"id": shot["id"], "cached": True})
            continue
        results = search(shot["archive_query"])
        if not results:
            failed.append({"id": shot["id"], "reason": "لا نتائج حرّة"})
            continue
        for cand in results:
            if cand.get("url") and download(cand["url"], dest):
                fetched.append({"id": shot["id"], **cand})
                break
        else:
            failed.append({"id": shot["id"], "reason": "فشل التحميل"})

    report = {"fetched": len(fetched), "failed": failed,
              "generated_needed": skipped, "files": fetched}
    (out_dir / "archive_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("الاستخدام: python tools/fetch_archive.py <image_book.json> <out_dir>")
        raise SystemExit(2)
    result = build(Path(sys.argv[1]), Path(sys.argv[2]))
    print(json.dumps({k: v for k, v in result.items() if k != "files"},
                     ensure_ascii=False, indent=2))
    print(f"نُزّلت {result['fetched']} صورة أرشيفية")
    if os.environ.get("EMPIRE_STRICT") == "1" and result["failed"]:
        raise SystemExit(1)
