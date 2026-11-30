"""MoneyPrinterTurbo على Kaggle T4 — فيديو طويل (10د) + قصير (2.5د) ونشرهما.

التدفّق:
    preflight   GPU + إنترنت + إصدار بايثون
    clone       المستودع نفسه (MoneyPrinterTurbo) — نستخدم كوده لا كوداً مكتوباً بيدي
    setup       تثبيت requirements + ffmpeg
    script      empire.script يبني النص (طويل وقصير) لسلطان اليوم
    produce     task.start(...) من MoneyPrinterTurbo لكل فيديو (edge-tts + مواد + مونتاج)
    publish     رفع إلى يوتيوب عبر refresh token
    evidence    inventory.json + render_manifest.json

كل سطر يُسجَّل في kernel_trace.json. أي فشل يسمّي الخطوة والسبب.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

IN_KAGGLE = Path("/kaggle").exists()
WORK = Path("/kaggle/working") if IN_KAGGLE else Path("empire_out")
REPO = os.environ.get("EMPIRE_REPO", "https://github.com/youcefbenhamida18-art/-.git")
BRANCH = os.environ.get("EMPIRE_BRANCH", "main")
OUT = WORK / "videos"
TRACE: list[dict] = []
EVIDENCE: list[dict] = []

DAY = os.environ.get("EMPIRE_DAY") or ""          # YYYY-MM-DD (فارغ = اليوم)
INDEX = os.environ.get("EMPIRE_INDEX")            # رقم ثابت في السلسلة (للاختبار)
LONG_ENABLED = os.environ.get("EMPIRE_LONG", "1") == "1"
SHORT_ENABLED = os.environ.get("EMPIRE_SHORT", "1") == "1"
PUBLISH = os.environ.get("EMPIRE_PUBLISH", "1") == "1"
# 720p أفقي: أسرع وأنسب لفيديو تاريخي طويل
ASPECT = os.environ.get("EMPIRE_ASPECT", "16:9")
VOICE = os.environ.get("EMPIRE_VOICE", "ar-EG-SalmaNeural-Female")


# ── السجل ──────────────────────────────────────────────────────────────
def log(step: str, **data) -> None:
    TRACE.append({"step": step, "t": round(time.time(), 1), **data})
    print(f"[trace] {step} {json.dumps(data, ensure_ascii=False)[:300]}", flush=True)
    try:
        WORK.mkdir(parents=True, exist_ok=True)
        (WORK / "kernel_trace.json").write_text(
            json.dumps(TRACE, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def note(tool: str, *, used: bool, detail: str, reason: str = "") -> None:
    EVIDENCE.append({"tool": tool, "used": used, "detail": detail, "reason": reason})
    print(f"[tool] {tool:<22} {'✅' if used else '⬜'} {detail}", flush=True)
    try:
        (WORK / "inventory.json").write_text(
            json.dumps(EVIDENCE, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def sh(cmd, *, check=True, timeout=3600, **kw):
    print("+", " ".join(map(str, cmd))[:220], flush=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1500:]
        log("command_failed", cmd=str(cmd[0]), code=proc.returncode, tail=tail)
        if check:
            raise RuntimeError(f"{cmd[0]} فشل ({proc.returncode}):\n{tail}")
    return proc


def pip(*packages: str, quiet: bool = True) -> bool:
    args = [sys.executable, "-m", "pip", "install"]
    if quiet:
        args.append("-q")
    proc = sh([*args, *packages], check=False, timeout=3600)
    return proc.returncode == 0


class Preflight(RuntimeError):
    pass


def preflight() -> dict:
    problems, gpu = [], None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total",
                              "--format=csv,noheader"], capture_output=True,
                             text=True, timeout=60)
        gpu = out.stdout.strip() or None
        if not gpu:
            problems.append("لا GPU (nvidia-smi فارغ)")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"nvidia-smi غير موجود ({type(exc).__name__})")
    net = False
    try:
        urllib.request.urlopen("https://github.com", timeout=20).read(1)
        net = True
    except Exception as exc:  # noqa: BLE001
        problems.append(f"لا إنترنت (github.com): {type(exc).__name__}")
    # الإنترنت قد يكون مفتوحاً وTTS محجوباً — فحص حقيقي قبل الإنتاج
    tts = False
    try:
        urllib.request.urlopen("https://speech.platform.bing.com", timeout=20).read(1)
        tts = True
    except urllib.error.HTTPError:
        tts = True          # أي ردّ HTTP يعني الوصول متاح
    except Exception as exc:  # noqa: BLE001
        problems.append(f"TTS غير متاح (speech.platform.bing.com): {type(exc).__name__}")
    info = {"gpu": gpu, "internet": net, "tts": tts, "python": sys.version.split()[0],
            "disk_free_gb": round(shutil.disk_usage("/").free / 1e9, 1)}
    log("preflight", **info, problems=problems)
    if problems:
        raise Preflight("النواة لم تُشغَّل بالعتاد المطلوب: " + " · ".join(problems) +
                        "\n→ Kaggle → Settings → Accelerator = GPU T4 ×2 · Internet = On")
    return info


# ── 1. الكود: MoneyPrinterTurbo نفسه ────────────────────────────────────
def fetch_code() -> Path:
    repo = WORK / "repo"
    if (repo / "app" / "services" / "task.py").exists():
        log("code_present", path=str(repo))
        return repo
    sh(["git", "clone", "--depth", "1", "--branch", BRANCH, REPO, str(repo)])
    log("code_cloned", branch=BRANCH, files=sum(1 for _ in repo.rglob("*.py")))
    return repo


def setup_env(repo: Path) -> None:
    if not shutil.which("ffmpeg"):
        sh(["apt-get", "update", "-qq"], check=False, timeout=900)
        sh(["apt-get", "install", "-y", "-qq", "ffmpeg"], check=False, timeout=900)
    ffmpeg = shutil.which("ffmpeg")
    note("ffmpeg", used=bool(ffmpeg), detail=ffmpeg or "غير موجود",
         reason="" if ffmpeg else "apt-get ffmpeg فشل")
    # deps تشغيل MoneyPrinterTurbo الأساسية (بلا streamlit/webui/server)
    ok = pip("-r", str(repo / "requirements.txt"))
    note("moneypitterturbo", used=ok, detail="requirements.txt مثبّتة" if ok
         else "فشل تثبيت التبعيات", reason="" if ok else "pip")
    if not ok:
        raise RuntimeError("تعذّر تثبيت تبعيات MoneyPrinterTurbo")


# ── 2. النص: empire.script ──────────────────────────────────────────────
def build_scripts(repo: Path) -> dict:
    sys.path.insert(0, str(repo))
    from empire import history, script as writer  # noqa: PLC0415

    day = None
    if DAY:
        import datetime as dt  # noqa: PLC0415

        day = dt.date.fromisoformat(DAY)
    index = int(INDEX) if INDEX else None
    state, ruler, number = history.daily(day)
    if index is not None:
        state, ruler = history.DAYS[index % len(history.DAYS)]
        number = index % len(history.DAYS)
    log("ruler", index=number, state=state.arabic, ruler=ruler.arabic,
        reign=ruler.reign, day=str(day or "today"))

    result = {}
    for long_form, target in ((True, writer.LONG_SECONDS), (False, writer.SHORT_SECONDS)):
        if (long_form and not LONG_ENABLED) or (not long_form and not SHORT_ENABLED):
            continue
        sc = writer.build(day, long_form=long_form, index=index)
        sc = writer.expand_to_target(sc, target)
        report = writer.pacing_report(sc)
        log("script_ready", form="long" if long_form else "short",
            words=report["words"], seconds=report["estimated_seconds"],
            too_long=len(report["too_long"]))
        result["long" if long_form else "short"] = {"script": sc, "report": report}
    if not result:
        raise RuntimeError("لم يُطلب أي فيديو (EMPIRE_LONG/SHORT كلاهما 0)")
    return result


# ── 3. الإنتاج: task.start من MoneyPrinterTurbo ─────────────────────────
def stage_cards(sc, count: int = 10) -> list:
    """بطاقات العنوان/الخلفية داخل مجلد المواد الذي يقبله MoneyPrinterTurbo.

    لا مفتاح Pexels لدينا، وبحث المواد يحتاجه. البديل الرسمي:
    video_source="local" + video_materials، والصور تُحرَّك بـimage_motion.
    """
    from app.utils import utils  # noqa: PLC0415
    from empire import cards  # noqa: PLC0415

    local_dir = utils.storage_dir("local_videos", create=True)
    names = cards.stage(Path(local_dir), sc.state_key, sc.ruler,
                        f"{sc.state} · {sc.reign}", count=count)
    log("cards_ready", count=len(names), dir=str(local_dir))
    return names


def produce(repo: Path, key: str, item: dict) -> Path | None:
    from app.models.schema import MaterialInfo, VideoParams  # noqa: PLC0415
    from app.services import task as tm  # noqa: PLC0415

    sc = item["script"]
    title = sc.title
    names = stage_cards(sc, count=6 if key == "long" else 4)
    materials = [MaterialInfo(provider="local", url=n, duration=0) for n in names]
    params = VideoParams(
        video_subject=title,
        video_script=sc.plain(),
        video_terms=None,
        video_aspect=ASPECT,
        video_source="local",
        video_materials=materials,
        image_motion="zoom",
        video_language="ar",
        voice_name=VOICE,
        voice_rate=1.08,                      # إيقاع حماسي أعلى قليلاً
        bgm_volume=0.18,
        subtitle_enabled=True,
        subtitle_position="bottom",
        font_size=64,
        paragraph_number=1,
        video_clip_duration=4,
        video_concat_mode="random",
        match_materials_to_script=True,
    )

    task_id = f"{key}-{int(time.time())}"
    log("produce_start", form=key, task=task_id, words=item["report"]["words"])
    t0 = time.time()
    tm.start(task_id, params, stop_at="video", allow_server_file_input=True)
    elapsed = round(time.time() - t0, 1)

    from app.utils import utils as mpt_utils  # noqa: PLC0415
    tdir = Path(mpt_utils.task_dir(task_id))
    found = sorted(tdir.glob("final-*.mp4")) or sorted(tdir.glob("*.mp4"))

    # الترجمة العربية هي أهم طبقة في فيديو عربي — نتحقق من وجودها فعلاً
    srt = tdir / "subtitle.srt"
    if srt.exists() and srt.stat().st_size > 20:
        note(f"subtitle:{key}", used=True, detail=f"{srt.stat().st_size} bytes")
    else:
        note(f"subtitle:{key}", used=False,
             detail="لا ملف ترجمة في مخرجات المهمة",
             reason="provider=edge يحتاج توقيتات من TTS؛ إن ظهر هذا مع TTS يعمل فالخطأ في voice")
    if not found:
        for base in (repo / "storage", WORK / "storage", Path.home() / ".moneyprinterturbo"):
            if base.exists():
                found += sorted(base.rglob("*.mp4"))
    if not found:
        log("produce_no_output", form=key, seconds=elapsed)
        note(f"video:{key}", used=False, detail="لم يُنتج ملف mp4",
             reason="task.start انتهى بلا فيديو — راجع السجل")
        return None

    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{key}_{sc.ruler.replace(' ', '_')}.mp4"
    shutil.copyfile(found[0], target)
    size = target.stat().st_size / 1e6
    log("produce_done", form=key, seconds=elapsed, mb=round(size, 1), file=target.name)
    note(f"video:{key}", used=True, detail=f"{target.name} · {size:.1f}MB · {elapsed}s")
    return target


# ── 4. النشر: يوتيوب ────────────────────────────────────────────────────
def publish(video: Path, item: dict) -> str:
    sc = item["script"]
    from empire import publish as publisher  # noqa: PLC0415

    description = (
        f"{sc.state} · {sc.ruler} ({sc.reign})\n\n"
        f"{sc.closing}\n\n"
        f"السلسلة اليومية: كل يوم سلطان بالترتيب. الغد: {sc.next_ruler}\n"
        + " ".join(sc.tags)
    )
    res = publisher.upload(video, title=sc.title[:100], description=description,
                          privacy=os.environ.get("EMPIRE_PRIVACY", "public"),
                          tags=[t.lstrip("#") for t in sc.tags])
    log("published", file=video.name, url=res.get("url"))
    note("youtube", used=True, detail=f"{video.name} → {res.get('url')}")
    return res.get("url", "")


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    log("kernel_start", long=LONG_ENABLED, short=SHORT_ENABLED, publish=PUBLISH,
        voice=VOICE, aspect=ASPECT)
    try:
        preflight()
        repo = fetch_code()
        setup_env(repo)
        items = build_scripts(repo)

        produced: dict[str, str] = {}
        for key, item in items.items():
            path = produce(repo, key, item)
            if path:
                produced[key] = str(path)

        published: dict[str, str] = {}
        if PUBLISH:
            for key, path in produced.items():
                try:
                    published[key] = publish(Path(path), items[key])
                except BaseException as exc:  # noqa: BLE001
                    log("publish_failed", form=key, error=f"{type(exc).__name__}: "
                        f"{exc}"[:400])
                    note("youtube", used=False, detail=f"فشل نشر {key}",
                         reason=f"{type(exc).__name__}: {exc}"[:200])
        else:
            note("youtube", used=False, detail="النشر معطّل (EMPIRE_PUBLISH=0)")

        manifest = {
            "day": DAY or "today",
            "ruler": {k: items[k]["script"].ruler for k in items},
            "state": {k: items[k]["script"].state for k in items},
            "pacing": {k: items[k]["report"] for k in items},
            "videos": produced,
            "published": published,
            "tools_used": [e["tool"] for e in EVIDENCE if e["used"]],
            "tools_skipped": [{"tool": e["tool"], "reason": e["reason"]}
                              for e in EVIDENCE if not e["used"]],
        }
        (WORK / "render_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        log("kernel_done", videos=len(produced), published=len(published))
        return 0 if produced else 3
    except BaseException as exc:  # noqa: BLE001
        log("kernel_failed", error=f"{type(exc).__name__}: {exc}"[:1200],
            tb=traceback.format_exc()[-2000:])
        raise


if __name__ == "__main__":
    raise SystemExit(main())
