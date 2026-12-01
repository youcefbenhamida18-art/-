"""الماكينة اليومية: نص ← Kaggle ← فيديو ← يوتيوب.

    python -m empire.runner --plan              # ماذا سيُنشر اليوم؟
    python -m empire.runner --check             # التوكن والقناة فقط
    python -m empire.runner --script            # طبع السكربتين محلياً
    python -m empire.runner --push --wait       # ادفع إلى Kaggle وانتظر
    python -m empire.runner --init-dataset      # تجهيز أوزان/نصوص على Kaggle

المبدأ: لا شيء يُخترع هنا. النص من empire.script، والإنتاج من
MoneyPrinterTurbo على Kaggle، والنشر من empire.publish.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KERNEL = ROOT / "kaggle" / "empire_kernel.py"
EPISODE_KERNEL = ROOT / "kaggle" / "episode_kernel.py"
SLUG = os.environ.get("EMPIRE_KERNEL_SLUG", "empire-daily")
DATA = ROOT / "data"


def kernel_meta(username: str, slug: str) -> dict:
    """kernel-metadata.json — GPU + إنترنت + السرّ كمتغير بيئة.

    Kaggle لا يمرّر أسرار GitHub تلقائياً؛ نكتبها من متغيرات بيئة الـworkflow
    (وهي لا تُطبع أبداً في السجل).
    """
    import re

    cleaned = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")
    # Kaggle يشتق العنوان من المعرّف ويقارنه؛ أي فارق = 409. نُبقيه مطابقاً.
    title = cleaned.replace("-", " ").capitalize()
    return {
        "id": f"{username}/{cleaned}",
        "title": title,
        "code_file": "empire_kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }


EPISODE_MODE = False


def push(slug: str | None = None) -> dict:
    """يدفع النواة مع موادها ويشغّلها على T4.

    وضعان:
      · عادي   — النواة القديمة تبني النص بنفسها.
      · --episode — نرفع الحلقة المحضّرة (نص/صور/دفتر) ونترك النواة ترندر
        فقط. هذا الوضع هو المعتمد للجودة: النص والصور مرّت من الحماية هنا.
    """
    from empire import kaggle_cloud  # noqa: PLC0415

    slug = kaggle_cloud.slugify(slug or SLUG)
    work = ROOT / "kaggle" / "_push"
    work.mkdir(parents=True, exist_ok=True)
    kernel_src = EPISODE_KERNEL if EPISODE_MODE else KERNEL
    (work / "empire_kernel.py").write_text(kernel_src.read_text(encoding="utf-8"),
                                           encoding="utf-8")
    if EPISODE_MODE:
        number = int(os.environ.get("EMPIRE_EPISODE", "1"))
        series = os.environ.get("EMPIRE_SERIES", "ottoman")
        src = ROOT / "data" / f"{series}_{number:02d}"
        if not src.exists():
            raise RuntimeError(f"لا توجد حلقة محضّرة: {src} — شغّل empire.produce")
        import shutil  # noqa: PLC0415
        dst = work / "episode"
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("*.mp4"))
    if EPISODE_MODE:
        import shutil as _sh  # noqa: PLC0415
        _sh.copyfile(ROOT / "requirements.txt", work / "requirements.txt")
        _sh.copytree(ROOT / "empire", work / "empire",
                     dirs_exist_ok=True,
                     ignore=_sh.ignore_patterns("__pycache__"))
    meta = kernel_meta(kaggle_cloud.username(), slug)
    (work / "kernel-metadata.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8")
    state = kaggle_cloud.push(work)
    print(f"  ↑ Kaggle: {meta['id']} — {state}", flush=True)
    return {"pushed": meta["id"], "state": state}


def plan(day: str | None = None, index: int | None = None) -> dict:
    from empire import history, script as writer  # noqa: PLC0415

    day_value = None
    if day:
        import datetime as dt  # noqa: PLC0415

        day_value = dt.date.fromisoformat(day)
    state, ruler, number = history.daily(day_value)
    if index is not None:
        state, ruler = history.DAYS[index % len(history.DAYS)]
        number = index % len(history.DAYS)
    long_script = writer.expand_to_target(writer.build(day_value, long_form=True,
                                                       index=index), writer.LONG_SECONDS)
    short_script = writer.expand_to_target(writer.build(day_value, long_form=False,
                                                        index=index), writer.SHORT_SECONDS)
    return {
        "index": number,
        "of": len(history.DAYS),
        "state": state.arabic,
        "ruler": ruler.arabic,
        "reign": ruler.reign,
        "next": history.DAYS[(number + 1) % len(history.DAYS)][1].arabic,
        "long": {"title": long_script.title, **_short(writer.pacing_report(long_script))},
        "short": {"title": short_script.title, **_short(writer.pacing_report(short_script))},
        "hook": long_script.hook.splitlines()[0],
    }


def _short(report: dict) -> dict:
    return {"words": report["words"], "seconds": report["estimated_seconds"],
            "hook_seconds": report["hook_seconds"], "too_long": len(report["too_long"])}


def write_scripts(day: str | None = None, index: int | None = None) -> Path:
    """يحفظ السكربتين محلياً — للمراجعة قبل حرق ساعة من T4."""
    from empire import script as writer  # noqa: PLC0415

    DATA.mkdir(exist_ok=True)
    items = {}
    for long_form, name in ((True, "long"), (False, "short")):
        sc = writer.expand_to_target(writer.build(day, long_form=long_form, index=index),
                                     writer.LONG_SECONDS if long_form else writer.SHORT_SECONDS)
        items[name] = {"title": sc.title, "text": sc.text,
                       "report": writer.pacing_report(sc)}
        (DATA / f"script_{name}.txt").write_text(
            f"# {sc.title}\n\n{sc.text}\n", encoding="utf-8")
    (DATA / "scripts.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return DATA / "scripts.json"


def wait(slug: str | None = None, *, minutes: int = 300) -> dict:
    from empire import kaggle_cloud  # noqa: PLC0415

    return kaggle_cloud.wait(f"{kaggle_cloud.username()}/"
                             f"{kaggle_cloud.slugify(slug or SLUG)}",
                             timeout=minutes * 60)


def latest_run_state(slug: str | None = None) -> dict:
    """آخر نسخة من النواة: هل فيها فيديو صالح؟ — لمنع إعادة إنتاج موجود.

    إن كان المخرج موجوداً مسبقاً، لا نحرق ساعة GPU مرة أخرى: نسحب وننشر.
    """
    from empire import kaggle_cloud  # noqa: PLC0415

    kernel = f"{kaggle_cloud.username()}/{kaggle_cloud.slugify(slug or SLUG)}"
    return kaggle_cloud.status(kernel)


def fetch(slug: str | None = None) -> list[str]:
    """يسحب الفيديوهين من ناتج النواة — يمسح القديم أولاً حتى لا ننشر ملفاً بائتاً."""
    from empire import kaggle_cloud  # noqa: PLC0415

    dest = ROOT / "data" / "empire_out"
    kaggle_cloud.clear(dest)
    kernel = f"{kaggle_cloud.username()}/{kaggle_cloud.slugify(slug or SLUG)}"
    kaggle_cloud.fetch(kernel, dest, pattern=r".*\.mp4$")
    found = sorted(p for p in dest.rglob("*.mp4") if p.stat().st_size > 0)
    if not found:
        raise kaggle_cloud.KaggleError(
            f"النواة {kernel} انتهت بلا mp4 — راجع kernel_trace.json في المخرجات")
    return [str(p) for p in found]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="empire.runner")
    parser.add_argument("--plan", action="store_true", help="خطة اليوم فقط")
    parser.add_argument("--check", action="store_true", help="فحص يوتيوب")
    parser.add_argument("--script", action="store_true", help="اكتب السكربتين")
    parser.add_argument("--push", action="store_true", help="ادفع إلى Kaggle")
    parser.add_argument("--wait", action="store_true", help="انتظر النواة")
    parser.add_argument("--fetch", action="store_true", help="اسحب الفيديو")
    parser.add_argument("--day", default="", help="YYYY-MM-DD")
    parser.add_argument("--index", type=int, default=None, help="رقم في السلسلة")
    parser.add_argument("--episode", action="store_true",
                        help="دفع حلقة اليوم الحقيقية (empire.produce) بدل النواة القديمة")
    parser.add_argument("--slug", default=None)
    args = parser.parse_args(argv)
    if not any((args.plan, args.check, args.script, args.push, args.wait,
                args.fetch, args.episode)):
        args.plan = True
    global EPISODE_MODE
    EPISODE_MODE = args.episode

    if args.check:
        from empire import publish  # noqa: PLC0415

        result = publish.check()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not result.get("ok"):
            # إلى stderr: كتابة это في stdout كانت تُفسد ملف JSON ويبدو الفحص غامضاً
            print("::error title=يوتيوب::" + str(result.get("error"))[:500],
                  file=sys.stderr)
            return 3
    if args.plan:
        print(json.dumps(plan(args.day or None, args.index), ensure_ascii=False, indent=2))
    if args.script:
        path = write_scripts(args.day or None, args.index)
        print(f"  كتبت {path}")
        print((DATA / "script_short.txt").read_text(encoding="utf-8")[:1200])
    if args.push:
        push(args.slug)
    if args.wait:
        state = wait(args.slug)
        print(json.dumps(state, ensure_ascii=False, indent=2, default=str))
        if not state.get("ok"):
            print("::error title=Kaggle::" + str(state.get("status"))[:300],
                  file=sys.stderr)
            return 3
    if args.fetch:
        files = fetch(args.slug)
        print(json.dumps(files, ensure_ascii=False, indent=2))
        if not files:
            print("::error title=لا فيديو::النواة انتهت بلا mp4", file=sys.stderr)
            return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
