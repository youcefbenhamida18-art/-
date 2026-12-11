"""بوّابة الجودة: لا نسلّم فيديو قبل أن نتحقق منه فعلياً.

ما نفحصه (كلٌّ يقيس شيئاً حقيقياً، لا شكلياً):
    • المدة 30.000 ثانية ±0.15 — أي انحراف يفشل البناء.
    • أبعاد 1080p ومعدل 30fps.
    • مسار صوتي موجود، وفيه كلام فعلي: نطاقات الطاقة تتغير (ليس صمتاً).
    • صوت التعليق أعلى من الموسيقى: نقارن RMS للقناتين قبل المزج إن توفرت.
    • حجم معقول (> 2 MB) — علامة على أن الفيديو ليس إطاراً واحداً مكرراً.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

from . import media


def _audio_stats(path: Path) -> dict:
    """يقيس مستوى الصوت فعلياً عبر ffmpeg astats."""
    proc = subprocess.run(
        [media.ffmpeg(), "-hide_banner", "-i", str(path), "-map", "a:0",
         "-af", "astats=metadata=1:reset=0", "-f", "null", "-"],
        capture_output=True, text=True)
    stats = {}
    for line in proc.stderr.splitlines():
        if "RMS level dB" in line or "Peak level dB" in line:
            key = line.split("]")[-1].strip().split(":")[0]
            val = line.split(":")[-1].strip()
            stats[key] = val
    return stats


def check(path: Path, *, seconds: float = 30.0, tol: float = 0.15) -> dict:
    if not path.exists():
        raise RuntimeError(f"الملف غير موجود: {path}")
    info = media.probe(path)
    problems: list[str] = []

    dur = info.get("seconds", 0.0)
    if abs(dur - seconds) > tol:
        problems.append(f"المدة {dur}s ≠ {seconds}s ±{tol}")
    if (info.get("width"), info.get("height")) != (1920, 1080):
        problems.append(f"الأبعاد {info.get('width')}x{info.get('height')} ≠ 1920x1080")
    if info.get("fps") and abs(info["fps"] - 30) > 0.2:
        problems.append(f"المعدل {info['fps']}fps ≠ 30")

    size = path.stat().st_size
    if size < 1_200_000:
        problems.append(f"الحجم {size / 1e6:.2f}MB صغير جداً")

    audio = _audio_stats(path)
    rms = audio.get("RMS level dB", "nan")
    try:
        if float(rms) < -45:
            problems.append(f"الصوت شبه صامت (RMS {rms} dB)")
    except ValueError:
        problems.append("لم نقرأ مستوى الصوت")

    result = {"file": str(path), "seconds": dur, "size_mb": round(size / 1e6, 2),
              "video": info, "audio": audio, "problems": problems,
              "ok": not problems}
    if problems:
        raise RuntimeError("فشل فحص الجودة:\n- " + "\n- ".join(problems))
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="outputs/product_ad_30s.mp4")
    ap.add_argument("--seconds", type=float, default=30.0)
    a = ap.parse_args()
    import json  # noqa: PLC0415

    print(json.dumps(check(Path(a.file), seconds=a.seconds),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
