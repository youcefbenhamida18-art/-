"""نواة الحلقة: ترندر ما حُضِّر مسبقاً — لا تبني نصاً ولا تختار صورة.

رسالة هذه النواة: كل قرار جودة (النص، الصور، الترتيب، الفحص) اتُّخذ في
GitHub Action حيث يمكن مراجعته. هنا نفعل شيئاً واحداً: نحوّل نصاً جاهزاً
وصوراً جاهزة إلى فيديو عبر MoneyPrinterTurbo، ثم ننشره.

المدخلات (من مجلد `episode/` المرفوع):
    script.txt      النص النهائي مع وسوم [pause: Ns]
    image_book.json دفتر الصور والخط الزمني
    shots/*.jpg     الصور (أرشيف حر + مشاهد مولّدة)

المخرجات (/kaggle/working):
    episode_NN.mp4 · shorts/*.mp4 · render_manifest.json · kernel_trace.json
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

WORK = Path("/kaggle/working") if Path("/kaggle").exists() else Path("episode_out")
HERE = Path(__file__).resolve().parent
EPDIR = HERE / "episode"
NUMBER = int(os.environ.get("EMPIRE_EPISODE", "1"))
PUBLISH = os.environ.get("EMPIRE_PUBLISH", "0") == "1"
PRIVACY = os.environ.get("EMPIRE_PRIVACY", "public")
TRACE: list[dict] = []


def log(step: str, **data) -> None:
    TRACE.append({"step": step, "t": round(time.time(), 1), **data})
    print(f"[trace] {step} {json.dumps(data, ensure_ascii=False)[:400]}", flush=True)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "kernel_trace.json").write_text(
        json.dumps(TRACE, ensure_ascii=False, indent=2), encoding="utf-8")


def fail(msg: str) -> None:
    log("fatal", error=msg)
    raise SystemExit(msg)


def preflight() -> None:
    problems = []
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=60)
        if not out.stdout.strip():
            problems.append("لا GPU")
    except Exception as exc:                                  # noqa: BLE001
        problems.append(f"nvidia-smi: {type(exc).__name__}")
    import urllib.request
    try:
        urllib.request.urlopen("https://speech.platform.bing.com", timeout=20).read(1)
    except urllib.error.HTTPError:
        pass
    except Exception as exc:                                  # noqa: BLE001
        problems.append(f"TTS محجوب: {type(exc).__name__}")
    log("preflight", problems=problems)
    if problems:
        fail("العتاد/الشبكة غير جاهزة: " + " · ".join(problems))


def install() -> None:
    """يثبّت تبعيات MoneyPrinterTurbo — لا يستنسخ المستودع، الملفات هنا."""
    if not shutil.which("ffmpeg"):
        subprocess.run(["apt-get", "update", "-qq"], check=False, timeout=900)
        subprocess.run(["apt-get", "install", "-y", "-qq", "ffmpeg"],
                       check=False, timeout=900)
    req = HERE / "requirements.txt"
    if req.exists():
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(req)],
                       check=False, timeout=1800)
    log("install", ffmpeg=bool(shutil.which("ffmpeg")))


def render_long() -> Path:
    from app.models.schema import MaterialInfo, VideoParams
    from app.services import task as tm
    from app.utils import utils

    script = (EPDIR / "script.txt").read_text(encoding="utf-8")
    shots = sorted((EPDIR / "shots").glob("*.jpg"))
    if len(shots) < 20:
        fail(f"صور غير كافية ({len(shots)}) — لن ننتج سلايد شو")

    local = Path(utils.storage_dir("local_videos", create=True))
    names = []
    for img in shots:
        dst = local / f"ep_{img.name}"
        shutil.copyfile(img, dst)
        names.append(dst.name)

    book = json.loads((EPDIR / "image_book.json").read_text(encoding="utf-8"))
    params = VideoParams(
        video_subject=book.get("title", f"حلقة {NUMBER}"),
        video_script=script,
        video_aspect="16:9",
        video_source="local",
        video_materials=[MaterialInfo(provider="local", url=n, duration=0) for n in names],
        image_motion="zoom",
        video_language="ar",
        voice_name=os.environ.get("EMPIRE_VOICE", "ar-EG-SalmaNeural-Female"),
        voice_rate=1.06,
        bgm_volume=0.14,
        subtitle_enabled=True,
        subtitle_position="bottom",
        font_size=54,
        video_clip_duration=6,
        match_materials_to_script=False,
    )
    task_id = f"ep{NUMBER:02d}-{int(time.time())}"
    log("render_start", task=task_id, shots=len(names), script_words=len(script.split()))
    tm.start(task_id, params, stop_at="video", allow_server_file_input=True)

    tdir = Path(utils.task_dir(task_id))
    out = sorted(tdir.glob("final-*.mp4")) or sorted(tdir.glob("*.mp4"))
    if not out:
        fail(f"لا mp4 في {tdir}")
    srt = tdir / "subtitle.srt"
    log("render_done", file=out[0].name, mb=round(out[0].stat().st_size / 1e6, 1),
        subtitle=bool(srt.exists() and srt.stat().st_size > 20))
    target = WORK / f"episode_{NUMBER:02d}.mp4"
    shutil.copyfile(out[0], target)
    return target


def render_shorts(long_video: Path) -> list[Path]:
    """يقتطع المقاطع القصيرة من الحلقة الطويلة نفسها — لا إنتاج ثانٍ.

    لماذا: المقطع القصير يجب أن يطابق الحلقة في الصوت والصورة تماماً، وأي
    إنتاج منفصل يضاعف الوقت ويُفسد الاتساق. نقطع من الحلقة الجاهزة.
    """
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    shorts = json.loads((EPDIR / "shorts.json").read_text(encoding="utf-8"))
    outdir = WORK / "shorts"
    outdir.mkdir(parents=True, exist_ok=True)
    made = []
    total_words = sum(len(s["text"].split()) for s in shorts) or 1
    duration = float(os.environ.get("EMPIRE_LONG_SECONDS", "600"))
    cursor = 0.0
    for i, seg in enumerate(shorts):
        share = len(seg["text"].split()) / total_words
        seg_dur = max(25.0, min(55.0, duration * share))
        start = min(cursor, max(0.0, duration - seg_dur - 2))
        target = outdir / f"short_{i + 1:02d}.mp4"
        subprocess.run([
            ff, "-y", "-ss", f"{start:.1f}", "-i", str(long_video), "-t", f"{seg_dur:.1f}",
            "-vf", "crop=ih*9/16:ih,scale=1080:1920", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k",
            str(target)], check=False, capture_output=True, timeout=600)
        if target.exists() and target.stat().st_size > 100_000:
            made.append(target)
        cursor += seg_dur
    log("shorts_done", count=len(made), of=len(shorts))
    return made


def publish_all(videos: list[Path]) -> dict:
    sys.path.insert(0, str(HERE))
    from empire import publish as publisher

    book = json.loads((EPDIR / "image_book.json").read_text(encoding="utf-8"))
    title = book.get("title", f"حلقة {NUMBER}")
    urls = {}
    for path in videos:
        is_short = "shorts" in str(path)
        try:
            res = publisher.upload(
                path,
                title=(f"{title} #shorts" if is_short else title)[:100],
                description=(f"{title}\n\nحلقة يومية من سلسلة سلاطين بني عثمان.\n"
                             "#تاريخ #عثمانيون #وثائقي"),
                privacy=PRIVACY,
                tags=["تاريخ", "العثمانيون", "وثائقي", "سلاطين"])
            urls[path.name] = res.get("url", "")
            log("published", file=path.name, url=urls[path.name])
        except Exception as exc:                              # noqa: BLE001
            log("publish_failed", file=path.name,
                error=f"{type(exc).__name__}: {exc}"[:400])
    return urls


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    log("start", episode=NUMBER, publish=PUBLISH, cwd=str(HERE))
    if not (EPDIR / "script.txt").exists():
        fail(f"لا مجلد حلقة في {EPDIR}")
    try:
        preflight()
        install()
        long_video = render_long()
        shorts = render_shorts(long_video)
        urls = publish_all([long_video] + shorts) if PUBLISH else {}

        manifest = {
            "episode": NUMBER,
            "long": {"file": long_video.name,
                     "mb": round(long_video.stat().st_size / 1e6, 1)},
            "shorts": [s.name for s in shorts],
            "published": urls,
            "trace_steps": [t["step"] for t in TRACE],
        }
        (WORK / "render_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        log("done", videos=1 + len(shorts), published=len(urls))
        return 0
    except SystemExit:
        raise
    except BaseException as exc:                              # noqa: BLE001
        log("crash", error=f"{type(exc).__name__}: {exc}"[:800],
            tb=traceback.format_exc()[-1500:])
        raise


if __name__ == "__main__":
    raise SystemExit(main())
