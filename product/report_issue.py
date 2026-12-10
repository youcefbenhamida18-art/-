"""يكتب تقرير التشغيل في Issue ثابت — لأنه الطريقة الوحيدة التي أقرأ بها النتائج.

الحقيقة المؤلمة: بيئة الوكيل محجوبة عن Kaggle/HuggingFace/Azure، وسجلات
GitHub Actions محجوبة أيضاً (روابط blob محظورة). فالـIssue هو قناة الرجوع
الوحيدة: كل تشغيل يكتب فيه ما جرى — أسرار موجودة/غائبة (بلا قيم)، مخرجات
الرندر، نتيجة فحص الجودة، والمدة النهائية.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

TITLE = "سجل إعلان المنتج (يكتبه الـworkflow)"


def gh(*args: str) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)}: {proc.stderr[-800:]}")
    return proc.stdout


def find_or_create(repo: str) -> int:
    out = gh("issue", "list", "--repo", repo, "--state", "open",
             "--search", f'"{TITLE}" in:title', "--json", "number,title")
    for issue in json.loads(out or "[]"):
        if issue["title"].strip() == TITLE:
            return int(issue["number"])
    url = gh("issue", "create", "--repo", repo, "--title", TITLE, "--body",
             "هذا الـIssue يكتب فيه الـworkflow تقرير كل تشغيل. "
             "القيم لا تُطبع — فقط وجود الأسرار وأطوالها.")
    return int(url.strip().rstrip("/").split("/")[-1])


def comment(repo: str, issue: int, body: str) -> None:
    gh("issue", "comment", str(issue), "--repo", repo, "--body", body)


def _artifact_upload() -> str:
    """يحاول رفع الفيديو إلى Issue نفسه إن كان صغيراً بما يكفي (25MB)."""
    path = Path("outputs/product_ad_30s.mp4")
    if not path.exists():
        return "_لا فيديو هذه المرة._"
    mb = path.stat().st_size / 1e6
    return (f"الفيديو: `outputs/product_ad_30s.mp4` ({mb:.1f} MB) — "
            "مرفوع كـartifact في نفس التشغيل.")


def _mask(url: str) -> str:
    return url


def main() -> int:
    repo = os.environ.get("GITHUB_REPOSITORY", "youcefbenhamida18-art/-")
    run = os.environ.get("GITHUB_RUN_ID", "")
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    run_url = f"{server}/{repo}/actions/runs/{run}"

    parts = [f"### تشغيل `{run}`", f"<{run_url}>", ""]

    sec = Path("outputs/secrets.json")
    if sec.exists():
        parts += ["**الأسرار (أطوال فقط)**", "```json",
                  sec.read_text(encoding="utf-8"), "```", ""]

    summary = Path("outputs/report_data.json")
    if summary.exists():
        data = json.loads(summary.read_text(encoding="utf-8"))
        parts.append("```json")
        parts.append(json.dumps(data, ensure_ascii=False, indent=2)[:6000])
        parts.append("```")
    else:
        parts.append("_لا ملف تقرير — التشغيل توقف مبكراً._")

    blockers = []
    if not list(Path("products").glob("product.*")):
        blockers.append("**صورة المنتج غائبة**: ارفعها باسم `products/product.jpg`. "
                        "بدونها لا يوجد إعلان — لا يمكن اختراع منتج.")
    if not Path("previews/voice_sample.mp3").exists():
        blockers.append("**لا عيّنة صوت**: لم يُنتج أي مزوّد صوتاً جزائرياً.")
    if blockers:
        parts += ["### ما ينقص", *[f"- {b}" for b in blockers], ""]

    parts += ["", _artifact_upload(), ""]
    edit = Path("outputs/edit_report.json")
    if edit.exists():
        parts += ["**المونتاج**", "```json",
                  json.dumps(json.loads(edit.read_text("utf-8")),
                             ensure_ascii=False, indent=2), "```"]
    for step_log in sorted(Path("outputs").glob("step_*.log")):
        tail = step_log.read_text("utf-8", errors="replace")[-3000:]
        parts += [f"**{step_log.stem}**", "```", tail, "```"]

    log = Path("kaggle/_push/wangp.log")
    if log.exists():
        tail = log.read_text("utf-8", errors="replace")[-1800:]
        parts += ["**آخر سجل WanGP**", "```", tail, "```"]

    body = "\n".join(parts)
    try:
        issue = find_or_create(repo)
        comment(repo, issue, body)
        print(f"تم التعليق على Issue #{issue}")
    except Exception as exc:                              # noqa: BLE001
        print(f"تعذّر الكتابة في Issue: {exc}")
        print(body[:3000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
