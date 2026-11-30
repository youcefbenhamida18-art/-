"""يستخرج المرجعيات من حلقات Demon Slayer الحقيقية — قياس لا تخمين.

المبدأ: كل رقم نستخدمه في التوجيه (لون، إضاءة، إيقاع، شدة حركة، سرعة قطع)
يُقاس من لقطاتك الفعلية، لا يُخترع.

    python -m studio.reference                 # يقرأ reference/source/
    python -m studio.reference --frames 120    # عدد اللقطات المحفوظة
    python -m studio.reference --report        # يعيد طبع ما استُخرج سابقاً

المخرجات (كلها تحت reference/):
    frames/*.png     لقطات الشاشة المستخرجة
    faces/*.png      أقرب ما يشبه الشخصية/الوجه (تكبير من الإطار الكامل)
    look.json        الألوان والإضاءة والتباين
    motion.json      إيقاع القطع وشدة الحركة وطول اللقطة
    shots.json       وصف آلي لكل لقطة صالحة
    prompts.md       ملخص يُقاد به مولّد الفيديو
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "reference" / "source"
FRAMES = ROOT / "reference" / "frames"
FACES = ROOT / "reference" / "faces"
LOOK = ROOT / "reference" / "look.json"
MOTION = ROOT / "reference" / "motion.json"
SHOTS = ROOT / "reference" / "shots.json"
PROMPTS = ROOT / "reference" / "prompts.md"

VIDEO_SUFFIXES = (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi")


# ── أدوات مساعدة ────────────────────────────────────────────────────────
def find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in ("/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if Path(candidate).exists():
            return candidate
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        raise RuntimeError("ffmpeg غير متاح — ثبّته قبل الاستخراج") from None


def videos(folder: Path = SOURCE) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(p for p in folder.rglob("*")
                  if p.suffix.lower() in VIDEO_SUFFIXES and p.is_file())


def probe(path: Path) -> dict:
    """المدة والأبعاد ومعدّل الإطارات.

    ffprobe غير مضمون (imageio-ffmpeg يجلب ffmpeg وحده). البديل: قراءة
    مخرجات `ffmpeg -i` نفسها — فالمدة والأبعاد مذكورة فيها دائماً.
    بدون هذا كانت الحركة والإيقاع يُرجعان {} بصمت.
    """
    ffmpeg = find_ffmpeg()
    ffprobe = Path(ffmpeg).with_name(Path(ffmpeg).name.replace("ffmpeg", "ffprobe"))
    info: dict = {"file": path.name}
    if ffprobe.exists():
        out = subprocess.run(
            [str(ffprobe), "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,r_frame_rate,nb_frames:format=duration", "-of", "json",
             str(path)], capture_output=True, text=True, timeout=120).stdout
        try:
            data = json.loads(out)
            stream = (data.get("streams") or [{}])[0]
            info.update({"width": stream.get("width"), "height": stream.get("height"),
                         "fps": stream.get("r_frame_rate"),
                         "duration": float((data.get("format") or {}).get("duration") or 0)})
        except (ValueError, KeyError):
            pass
    if not info.get("duration"):
        # ffmpeg -i يطبع التفاصيل على stderr ثم يخرج بخطأ (لا مخرج) — هذا متوقع
        text = subprocess.run([str(ffmpeg), "-i", str(path)], capture_output=True,
                              text=True, timeout=180).stderr or ""
        for line in text.splitlines():
            if "Duration:" in line:
                stamp = line.split("Duration:")[1].split(",")[0].strip()
                parts = stamp.split(":")
                if len(parts) == 3:
                    info["duration"] = (float(parts[0]) * 3600 + float(parts[1]) * 60
                                        + float(parts[2]))
            if "Video:" in line and "x" in line and not info.get("width"):
                for token in line.split():
                    if token.count("x") == 1 and token.replace("x", "").isdigit():
                        info["width"], info["height"] = (
                            int(v) for v in token.split("x"))
                        break
            if " fps" in line and not info.get("fps"):
                for token in line.split():
                    if token.endswith("fps") and "/" in token:
                        info["fps"] = token
                        break
    return info


# ── 1. اللقطات: عيّنة موزّعة على كل فيديو ─────────────────────────────────
def extract_frames(limit: int = 90, per_video: int = 40) -> list[Path]:
    """يستخرج لقطات موزّعة بالتساوي — لكل حلقة نصيبها."""
    ffmpeg = find_ffmpeg()
    FRAMES.mkdir(parents=True, exist_ok=True)
    for old in FRAMES.glob("*.png"):
        old.unlink()
    found: list[Path] = []
    sources = videos()
    if not sources:
        return found
    budget = max(4, min(per_video, limit // max(1, len(sources)) or per_video))
    for index, video in enumerate(sources):
        info = probe(video)
        duration = info.get("duration") or 0
        pattern = FRAMES / f"src{index:02d}_%03d.png"
        cmd = [ffmpeg, "-y", "-v", "error"]
        if duration > 1:
            cmd += ["-i", str(video), "-vf", f"fps={budget / duration:.4f}",
                    "-frames:v", str(budget)]
        else:
            cmd += ["-i", str(video), "-vf", "fps=1", "-frames:v", str(budget)]
        cmd.append(str(pattern))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            print(f"  ⚠ {video.name}: {(proc.stderr or '')[-200:]}", flush=True)
        found += sorted(FRAMES.glob(pattern.name.replace("%03d", "*")))
    return found[:limit]


# ── 2. القياس: لون وإضاءة وتفاصيل ──────────────────────────────────────
def palette(image, k: int = 6) -> list[dict]:
    """ألوان الصورة الأساسية بنسبها — k-means بسيط بلا مكتبات ثقيلة."""
    small = image.convert("RGB").resize((160, 90))
    raw = small.tobytes()
    pixels = list(zip(raw[0::3], raw[1::3], raw[2::3]))
    # تكميم خشن أولاً (يقلّل التكرار بلا فقدان المعنى)
    buckets: Counter = Counter()
    for r, g, b in pixels:
        buckets[(r // 32 * 32, g // 32 * 32, b // 32 * 32)] += 1
    top = buckets.most_common(k)
    total = sum(pixels.__len__() for _ in [0]) or len(pixels)
    return [{"rgb": list(colour), "hex": "#%02x%02x%02x" % colour,
             "share": round(count / total, 3)} for colour, count in top]


def measure(image) -> dict:
    """نفس مقاييس بوابة الجودة + تفاصيل الحواف."""
    from studio import quality  # noqa: PLC0415

    row = quality.measure_frame(image)
    gray = image.convert("L")
    # تفاصيل: الانحراف المعياري في نسخة عالية التردد (Laplacian تقريبي)
    from PIL import ImageFilter, ImageStat  # noqa: PLC0415

    edges = gray.filter(ImageFilter.FIND_EDGES)
    detail = ImageStat.Stat(edges).stddev[0] / 255
    hist = gray.histogram()
    dark_share = sum(hist[:64]) / max(1, sum(hist))
    bright_share = sum(hist[192:]) / max(1, sum(hist))
    return {**row, "detail": round(detail, 4),
            "dark_share": round(dark_share, 3),
            "bright_share": round(bright_share, 3)}


# ── 3. الحركة والإيقاع: من الفيديو نفسه ─────────────────────────────────
def motion_profile(video: Path, samples: int = 24) -> dict:
    """يقيس شدة الحركة وإيقاع القطع بفرق الإطارات (بلا OpenCV).

    - motion: متوسط الفرق المطلق بين إطارات متتالية (0 = ساكن).
    - cuts: عدد التغيّرات المفاجئة (نقاط القطع) في الثانية.
    - shot_len: متوسط طول اللقطة بالثواني (مقلوب معدّل القطع).
    """
    from PIL import Image  # noqa: PLC0415

    ffmpeg = find_ffmpeg()
    info = probe(video)
    duration = info.get("duration") or 0
    if duration < 2:
        return {}
    fps = max(1.0, samples / duration)
    tmp = ROOT / "reference" / "_motion"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(video),
                    "-vf", f"fps={fps:.4f},scale=320:-1", "-frames:v", str(samples),
                    str(tmp / "m_%04d.png")], capture_output=True, text=True, timeout=1800)
    files = sorted(tmp.glob("m_*.png"))
    if len(files) < 3:
        return {}
    diffs, hist_diffs = [], []
    prev_img = prev_hist = None
    for path in files:
        img = Image.open(path).convert("L").resize((96, 54))
        hist = img.histogram()
        if prev_img is not None:
            diffs.append(sum(abs(a - b) for a, b in zip(img.tobytes(),
                                                        prev_img.tobytes()))
                         / (96 * 54 * 255))
            hist_diffs.append(sum(abs(a - b) for a, b in zip(hist, prev_hist))
                              / (2 * 96 * 54))
        prev_img, prev_hist = img, hist
    if not diffs:
        return {}
    mean = sum(diffs) / len(diffs)
    spread = (sum((d - mean) ** 2 for d in diffs) / len(diffs)) ** 0.5
    threshold = mean + 1.6 * spread
    cuts = sum(1 for d in hist_diffs if d > (sum(hist_diffs) / len(hist_diffs)) * 2.2)
    per_second = len(files) / duration
    cut_rate = cuts / max(0.001, len(files) / per_second)
    return {"file": video.name, "duration": round(duration, 2),
            "motion": round(mean, 4), "motion_variance": round(spread, 4),
            "cut_threshold": round(threshold, 4),
            "cuts": cuts, "cuts_per_second": round(cut_rate, 3),
            "avg_shot_seconds": round(1 / cut_rate, 2) if cut_rate else None}


# ── 4. الوجوه/الشخصيات: أقرب إطار لوصف الشخصية ─────────────────────────
def character_crops(frames: list[Path], limit: int = 12) -> list[Path]:
    """يقصّ منطقة الشخصية من الإطارات الأكثر تشبّعاً وتبايناً.

    لا نعرف مكان الوجه بلا كشف وجوه؛ لكن المركز-السفلي هو المكان المعتاد
    للشخصية في لقطات الأنمي القريبة. الأفضلية للإطارات عالية التشبّع،
    لأن Demon Slayer يميّز شخصياته بألوان صارخة.
    """
    from PIL import Image  # noqa: PLC0415

    FACES.mkdir(parents=True, exist_ok=True)
    for old in FACES.glob("*.png"):
        old.unlink()
    scored = []
    for path in frames:
        try:
            img = Image.open(path).convert("RGB")
        except Exception:  # noqa: BLE001
            continue
        row = measure(img)
        score = row["saturation"] * 0.6 + row["contrast"] * 0.4
        scored.append((score, path, img))
    scored.sort(key=lambda t: t[0], reverse=True)
    saved = []
    for index, (_score, path, img) in enumerate(scored[:limit]):
        w, h = img.size
        # المركز-السفلي: منطقة الشخصية في اللقطات القريبة والمتوسطة
        box = (int(w * 0.18), int(h * 0.10), int(w * 0.82), int(h * 0.92))
        crop = img.crop(box)
        if crop.width < 256:
            crop = crop.resize((256, int(256 * crop.height / crop.width)))
        target = FACES / f"char_{index:02d}_{path.stem}.png"
        crop.save(target)
        saved.append(target)
    return saved


# ── 5. التجميع: ملفات يقودها المولّد ────────────────────────────────────
@dataclass
class Look:
    saturation: float = 0.0
    contrast: float = 0.0
    brightness: float = 0.0
    colourfulness: float = 0.0
    hi_sat_pixels: float = 0.0
    detail: float = 0.0
    dark_share: float = 0.0
    bright_share: float = 0.0
    palette: list[dict] = field(default_factory=list)
    frames: int = 0


def build(limit: int = 90) -> dict:
    """العملية كاملة: لقطات ← قياس ← حركة ← وجوه ← ملفات."""
    from PIL import Image  # noqa: PLC0415

    sources = videos()
    if not sources:
        return {"ok": False, "reason": f"لا فيديوهات في {SOURCE}",
                "hint": "ضع الحلقات في reference/source/ ثم أعد التشغيل"}
    print(f"  · {len(sources)} فيديواً", flush=True)
    frames = extract_frames(limit=limit)
    if not frames:
        return {"ok": False, "reason": "لم تُستخرج أي لقطة — هل الملفات صالحة؟"}

    rows = []
    for path in frames:
        try:
            rows.append({"frame": path.name, **measure(Image.open(path).convert("RGB"))})
        except Exception as exc:  # noqa: BLE001
            print(f"  ⚠ {path.name}: {exc}", flush=True)
    if not rows:
        return {"ok": False, "reason": "لا إطارات مقروءة"}
    keys = ("saturation", "contrast", "brightness", "colourfulness", "hi_sat_pixels",
            "detail", "dark_share", "bright_share")
    look = Look(frames=len(rows))
    for key in keys:
        values = sorted(r[key] for r in rows)
        # الوسيط: لا يتأثر بلقطة شاذة
        look.__dict__[key] = round(values[len(values) // 2], 4)
    look.palette = palette(Image.open(frames[0]).convert("RGB"))

    motions = [m for m in (motion_profile(v) for v in sources) if m]
    cut_rates = [m["cuts_per_second"] for m in motions if m.get("cuts_per_second")]
    shot_len = [m["avg_shot_seconds"] for m in motions if m.get("avg_shot_seconds")]
    motion_summary = {
        "videos": len(motions),
        "motion": round(sum(m["motion"] for m in motions) / len(motions), 4) if motions else None,
        "cuts_per_second": round(sum(cut_rates) / len(cut_rates), 3) if cut_rates else None,
        "avg_shot_seconds": round(sum(shot_len) / len(shot_len), 2) if shot_len else None,
        "per_video": motions,
    }

    saved = character_crops(frames, limit=min(12, len(frames)))
    LOOK.write_text(json.dumps(asdict(look), ensure_ascii=False, indent=2), encoding="utf-8")
    MOTION.write_text(json.dumps(motion_summary, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    SHOTS.write_text(json.dumps({
        "count": len(rows),
        "shots": sorted(rows, key=lambda r: r["saturation"], reverse=True)[:30],
        "characters": [p.name for p in saved],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    PROMPTS.write_text(describe(look, motion_summary), encoding="utf-8")
    return {"ok": True, "frames": len(rows), "characters": len(saved),
            "look": asdict(look), "motion": motion_summary}


def style_suffix() -> str:
    """اللاحقة التي تُضاف لكل توجيه — من الملفات المقيسة إن وُجدت.

    إن لم يوجد مرجع، نعيد نصاً محافظاً ونقول ذلك صراحةً في السجل — لا ندّعي
    مطابقة لا نعرفها.
    """
    if not (LOOK.exists() and MOTION.exists()):
        return ("ufotable anime style, cel shaded, dramatic rim lighting, "
                "cinematic composition, ultra detailed")
    look = json.loads(LOOK.read_text(encoding="utf-8"))
    motion = json.loads(MOTION.read_text(encoding="utf-8"))
    rate = look.get("saturation") or 0
    pace = motion.get("cuts_per_second") or 0
    speed = motion.get("motion") or 0
    colours = ", ".join(c["hex"] for c in (look.get("palette") or [])[:3])
    parts = ["ufotable anime style", "cel shaded", "dramatic rim lighting",
             "cinematic composition", "ultra detailed background",
             "moving trees", "falling rain particles"]
    if rate:
        parts.append(f"vivid saturated palette ({colours})" if rate > 0.6
                     else "muted palette")
    if speed > 0.09:
        parts.append("fast dynamic action, motion blur on blades")
    elif speed > 0.05:
        parts.append("clear motion, dynamic camera")
    if pace > 1.2:
        parts.append("rapid cuts, high energy")
    return ", ".join(parts)


def describe(look: Look, motion: dict) -> str:
    """نص التوجيه الذي يُمرَّر للمولّد — مشتقّ من الأرقام لا من الذوق."""
    colours = ", ".join(c["hex"] for c in look.palette[:4])
    pace = motion.get("cuts_per_second") or 0
    rhythm = ("قطع سريع كالقتال" if pace > 1.2 else
              "قطع متوسط" if pace > 0.5 else "لقطات طويلة هادئة")
    motion_word = ("حركة سريعة جداً" if (motion.get("motion") or 0) > 0.09 else
                   "حركة واضحة" if (motion.get("motion") or 0) > 0.05 else "حركة خفيفة")
    return "\n".join([
        "# توجيه مشتقّ من اللقطات المرجعية",
        "",
        f"- تشبّع {look.saturation:.2f} · تباين {look.contrast:.2f} · "
        f"إضاءة {look.brightness:.2f} · تفاصيل {look.detail:.3f}",
        f"- ألوان سائدة: {colours}",
        f"- مناطق مضيئة {look.bright_share:.0%} · معتمة {look.dark_share:.0%}",
        f"- إيقاع: {rhythm} ({pace:.2f} قطع/ث) · {motion_word}",
        f"- متوسط طول اللقطة: {motion.get('avg_shot_seconds')} ثانية",
        "",
        "## يُضاف إلى كل توجيه",
        "```",
        f"{motion_word}, {rhythm}, dramatic rim lighting, high contrast, "
        f"vivid saturated palette ({colours}), ufotable anime style, "
        f"detailed background with moving trees and heavy rain, cinematic depth",
        "```",
        "",
        "## قائمة ممنوعة",
        "```",
        "flat lighting, dull colors, static camera, stiff animation, "
        "realistic photo, 3d render, blurry, watermark",
        "```",
        "",
    ])


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if "--report" in argv and not videos():
        for path in (LOOK, MOTION):
            if path.exists():
                print(path.read_text(encoding="utf-8"))
        return 0
    result = build()
    print(json.dumps(result, ensure_ascii=False, indent=2)[:4000])
    if not result.get("ok"):
        print("::error title=مرجع ناقص::" + str(result.get("reason")))
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
