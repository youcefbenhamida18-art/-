"""المونتاج: مقاطع Wan + تعليق جزائري + موسيقى → فيديو 30 ثانية بالضبط.

مبادئ الإعلان القصير التي يطبّقها هذا الملف:
    • الحركة أول ثانية — الجمهور يقرّر في 2 ثانية (لذا لا شعار بارز).
    • لا لقطة تبقى أكثر من 5 ثوان؛ الانتقالات 0.4s crossfade.
    • النص العربي يُرسم مسبقاً (Pillow + reshaper) ويُلصق كصورة — لا libass.
    • الموسيقى -14dB تحت الصوت، وتتلاشى قبل النهاية.
    • المدة تُقصّ عند 30.000 ثانية تماماً، والصوت يُمدّ/يُقصّ ليطابقها.

إن لم تصل مقاطع Wan، نصنع حركة Ken Burns على صورة المنتج ونعلن ذلك في
`edit_report.json` بحقل `mode: "still_fallback"` — لا ندّعي فيديو AI.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from . import media, overlay, score

TARGET = 30.0
XFADE = 0.4
W, H = 1920, 1080


def _acopy_voice(voice: Path, out: Path, seconds: float) -> Path:
    """يضبط طول التعليق: يمدّ الصمت إن كان أقصر، ويقصّ إن كان أطول."""
    dur = media.duration(voice)
    if dur > seconds - 0.2:
        media.run(["-i", str(voice), "-t", f"{seconds - 0.2:.3f}",
                   "-c:a", "aac", "-b:a", "192k", str(out)])
    else:
        media.run(["-i", str(voice), "-af",
                   f"apad=whole_dur={seconds:.3f}", "-t", f"{seconds:.3f}",
                   "-c:a", "aac", "-b:a", "192k", str(out)])
    return out


def _normalize_clip(src: Path, dst: Path) -> Path:
    media.run(["-i", str(src),
               "-vf", (f"scale={W}:{H}:force_original_aspect_ratio=increase,"
                       f"crop={W}:{H},setsar=1,fps=30"),
               "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
               "-pix_fmt", "yuv420p", str(dst)])
    return dst


def _ken_burns(image: Path, out: Path, seconds: float) -> Path:
    """حركة كاميرا على صورة ثابتة: تقريب بطيء + انزلاق — بلا AI، بلا كذب."""
    frames = int(seconds * 30)
    media.run(["-loop", "1", "-i", str(image), "-t", f"{seconds:.3f}",
               "-vf", (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,"
                       f"crop={W * 2}:{H * 2},"
                       f"zoompan=z='min(zoom+0.0006,1.18)':x='iw/2-(iw/zoom/2)'"
                       f":y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps=30,"
                       f"setsar=1"),
               "-c:v", "libx264", "-preset", "medium", "-crf", "18",
               "-pix_fmt", "yuv420p", "-an", str(out)])
    return out


def _concat_with_xfade(clips: list[Path], out: Path) -> Path:
    """سلسلة crossfade. المدة النهائية = مجموع المقاطع − (n−1)×0.4s."""
    if len(clips) == 1:
        shutil.copy2(clips[0], out)
        return out
    args: list[str] = []
    for c in clips:
        args += ["-i", str(c)]
    filters, prev = [], "0:v"
    offset = 0.0
    for i in range(1, len(clips)):
        offset += media.duration(clips[i - 1]) - XFADE
        label = f"v{i}"
        filters.append(f"[{prev}][{i}:v]xfade=transition=fade:duration={XFADE}"
                       f":offset={offset:.3f}[{label}]")
        prev = label
    media.run([*args, "-filter_complex", ";".join(filters),
               "-map", f"[{prev}]", "-c:v", "libx264", "-preset", "medium",
               "-crf", "18", "-pix_fmt", "yuv420p", str(out)])
    return out


def _text_banners(brief: dict, work: Path) -> list[tuple[Path, float, float]]:
    """لافتات النص: (ملف، بداية، نهاية). ثلاث لافتات فقط — لا زحام."""
    product = brief.get("product", {}).get("product", "")
    feats = brief.get("product", {}).get("key_features", [])[:2]
    plan: list[tuple[str, float, float]] = []
    if product:
        plan.append((product, 2.4, 5.6))
    if feats:
        plan.append((" · ".join(feats), 9.0, 13.0))
    plan.append(("اطلبو اليوم", 24.4, 29.2))
    out = []
    for i, (text, start, end) in enumerate(plan):
        png = overlay.banner(text, work / f"banner_{i}.png")
        out.append((png, start, end))
    return out


def assemble(*, brief_path: Path, voice: Path, clips_dir: Path, out: Path,
             image: Path | None = None) -> dict:
    if not Path(voice).exists():
        raise RuntimeError(
            f"التعليق غير موجود: {voice} — لا نسلّم إعلاناً بلا نبرة جزائرية")
    brief = json.loads(Path(brief_path).read_text(encoding="utf-8"))
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / "_edit"
    work.mkdir(parents=True, exist_ok=True)

    voice_fixed = _acopy_voice(voice, work / "voice.m4a", TARGET)
    music = score.build(work / "music.wav", seconds=TARGET + 2)

    raw_clips = sorted(p for p in Path(clips_dir).glob("*.mp4")
                       if p.stat().st_size > 0) if Path(clips_dir).exists() else []
    mode = "wan_i2v"
    if raw_clips:
        normed = [_normalize_clip(c, work / f"n{i:02d}.mp4")
                  for i, c in enumerate(raw_clips)]
        base = _concat_with_xfade(normed, work / "base.mp4")
    elif image and Path(image).exists():
        base = _ken_burns(Path(image), work / "base.mp4", TARGET)
        mode = "still_fallback"
    else:
        raise RuntimeError("لا مقاطع فيديو ولا صورة منتج — لا شيء نونتجه")

    # المدة إلى 30 ثانية تماماً: نكرّر/نقصّ حسب الحالة
    base_dur = media.duration(base)
    if base_dur < TARGET - 0.05:
        runs = int(TARGET / base_dur) + 1
        looped = work / "looped.mp4"
        media.run(["-stream_loop", str(runs - 1), "-i", str(base),
                   "-t", f"{TARGET:.3f}", "-c:v", "libx264", "-preset", "medium",
                   "-crf", "18", "-pix_fmt", "yuv420p", str(looped)])
        base = looped

    banners = _text_banners(brief, work)
    args: list[str] = ["-i", str(base), "-i", str(voice_fixed),
                       "-i", str(music)]
    for png, _, _ in banners:
        args += ["-loop", "1", "-i", str(png)]

    filters = [
        f"[0:v]trim=duration={TARGET},setpts=PTS-STARTPTS,fade=t=in:st=0:d=0.4,"
        f"fade=t=out:st={TARGET - 1.0:.2f}:d=1.0[v0]",
    ]
    prev = "v0"
    for i, (_, start, end) in enumerate(banners, start=3):
        filters.append(
            f"[{i}:v]format=rgba,scale={W}:-1,"
            f"fade=t=in:st=0:d=0.3:alpha=1,fade=t=out:st={end - start - 0.3:.2f}"
            f":d=0.3:alpha=1,setpts=PTS-STARTPTS+{start:.2f}/TB[b{i}]")
        filters.append(f"[{prev}][b{i}]overlay=x=0:y={H - 300}:"
                       f"enable='between(t,{start:.2f},{end:.2f})'[v{i}]")
        prev = f"v{i}"

    filters += [
        f"[1:a]aresample=48000,adelay=400|400,apad,atrim=duration={TARGET}"
        f"[voice]",
        f"[2:a]aresample=48000,volume=0.16,afade=t=out:st={TARGET - 1.6:.2f}"
        f":d=1.6,atrim=duration={TARGET}[music]",
        "[voice][music]amix=inputs=2:duration=longest:dropout_transition=0,"
        "alimiter=limit=0.95[a]",
    ]

    media.run([*args, "-filter_complex", ";".join(filters),
               "-map", f"[{prev}]", "-map", "[a]",
               "-t", f"{TARGET:.3f}",
               "-c:v", "libx264", "-preset", "slow", "-crf", "18",
               "-profile:v", "high", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
               "-movflags", "+faststart", str(out)])

    info = {"file": str(out), "seconds": media.duration(out), "mode": mode,
            "clips_used": len(raw_clips),
            "voice_seconds": media.duration(voice_fixed)}
    (out.parent / "edit_report.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brief", default="products/brief.json")
    ap.add_argument("--voice", default="outputs/voice.mp3")
    ap.add_argument("--clips", default="kaggle/_push/clips")
    ap.add_argument("--image", default="products/product.jpg")
    ap.add_argument("--out", default="outputs/product_ad_30s.mp4")
    a = ap.parse_args()
    info = assemble(brief_path=Path(a.brief), voice=Path(a.voice),
                    clips_dir=Path(a.clips), out=Path(a.out),
                    image=Path(a.image))
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
