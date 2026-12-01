"""من الحلقة إلى الفيديو: يبني السكربت ودفتر الصور ويشغّل MoneyPrinterTurbo.

هذا الملف يربط كل ما بنيناه في مسار واحد قابل للتنفيذ:
    series → narrator → voiceover → art → guard → task.start

المبدأ: **لا إنتاج قبل اجتياز الحماية**. إن فشل فحص واحد، لا يُشغَّل GPU.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from empire import art, guard, narrator, series_algeria, series_ottoman, voiceover

SERIES = {"ottoman": series_ottoman, "algeria": series_algeria}

ROOT = Path(__file__).resolve().parent.parent
TARGET_SECONDS = 600.0


def prepare(number: int, out_dir: Path | None = None,
            series: str = "ottoman") -> dict:
    """يبني كل ما يسبق الرندر: النص، الصور، الفحص. لا يتصل بشبكة."""
    module = SERIES.get(series, series_ottoman)
    ep = module.BY_NUMBER[number]
    out = out_dir or (ROOT / "data" / f"{series}_{number:02d}")
    out.mkdir(parents=True, exist_ok=True)

    beats, report = narrator.narrate(ep)
    script = voiceover.full_script(ep, beats)
    words = voiceover.spoken_words(script)
    seconds = words / 2.4

    book_path = art.write_book(ep, beats, out, seconds)
    book = json.loads(book_path.read_text())
    verdict = guard.check(ep, beats, script, book, target_seconds=TARGET_SECONDS,
                          spoken_words=words)

    (out / "script.txt").write_text(script, encoding="utf-8")
    (out / "verdict.txt").write_text(verdict.report(), encoding="utf-8")
    shorts = voiceover.segments(ep, beats)
    (out / "shorts.json").write_text(
        json.dumps(shorts, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "episode": ep, "beats": beats, "script": script, "words": words,
        "seconds": seconds, "book_path": book_path, "book": book,
        "verdict": verdict, "report": report, "shorts": shorts, "out_dir": out,
    }


def render(prepared: dict, *, publish: bool = True) -> dict:
    """يشغّل MoneyPrinterTurbo على المادة الجاهزة. يفشل قبل الرندر إن رُفض."""
    if not prepared["verdict"].passed:
        raise RuntimeError("الحماية رفضت الحلقة — لا رندر:\n"
                           + prepared["verdict"].report())

    from app.models.schema import MaterialInfo, VideoParams  # noqa: PLC0415
    from app.services import task as tm  # noqa: PLC0415
    from app.utils import utils  # noqa: PLC0415

    ep = prepared["episode"]
    out = prepared["out_dir"]
    shots_dir = out / "shots"

    # المواد: صور الحلقة إن وُجدت، وإلا البطاقات (لا رندر بلا مادة)
    images = sorted(p for p in shots_dir.glob("*.jpg")) if shots_dir.exists() else []
    if len(images) < 8:
        raise RuntimeError(
            f"صور غير كافية: {len(images)} — شغّل tools/gen_shots.py و"
            " tools/fetch_archive.py أولاً. لا ننتج سلايد شو.")

    local = Path(utils.storage_dir("local_videos", create=True))
    for old in local.glob("ep_*.jpg"):
        old.unlink()
    material_names = []
    for img in images:
        dest = local / f"ep_{img.name}"
        dest.write_bytes(img.read_bytes())
        material_names.append(dest.name)

    params = VideoParams(
        video_subject=ep.title,
        video_script=prepared["script"],
        video_aspect="16:9",
        video_source="local",
        video_materials=[MaterialInfo(provider="local", url=n, duration=0)
                         for n in material_names],
        image_motion="zoom",
        video_language="ar",
        voice_name="ar-EG-SalmaNeural-Female",
        voice_rate=1.06,
        bgm_volume=0.14,
        subtitle_enabled=True,
        subtitle_position="bottom",
        font_size=54,
        video_clip_duration=6,
        match_materials_to_script=False,
    )
    task_id = f"ep{ep.number:02d}-{int(__import__('time').time())}"
    tm.start(task_id, params, stop_at="video", allow_server_file_input=True)

    tdir = Path(utils.task_dir(task_id))
    found = sorted(tdir.glob("final-*.mp4")) or sorted(tdir.glob("*.mp4"))
    if not found:
        raise RuntimeError(f"task.start انتهى بلا mp4 — مجلد المهمة: {tdir}")

    target = out / f"episode_{ep.number:02d}.mp4"
    target.write_bytes(found[0].read_bytes())
    return {"video": str(target), "task": task_id,
            "mb": round(target.stat().st_size / 1e6, 1)}


if __name__ == "__main__":
    number = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    series = sys.argv[2] if len(sys.argv) > 2 else "ottoman"
    prepared = prepare(number, series=series)
    print(prepared["verdict"].report())
    print(f"\nنص: {prepared['words']} كلمة ≈ {prepared['seconds']:.0f}ث")
    print(f"صور: {prepared['book']['counts']} | مقاطع قصيرة: {len(prepared['shorts'])}")
    print(f"المخرجات: {prepared['out_dir']}")
    raise SystemExit(0 if prepared["verdict"].passed else 1)
