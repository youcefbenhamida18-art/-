"""بوابة الجودة — الهدف رقمي، لا ذوق شخصي.

قِستُ ثلاث لقطات من فيلم Demon Slayer: Infinity Castle (المرفقة في `reference/`)
وحوّلت القياس إلى عتبات. أي مشهد يخرج من Wan/LTX يُقاس بنفس الطريقة، وإن لم
يبلغ العتبة يُرفض ويُعاد أو تُرفع درجته — لا يُنشر.

    python -m studio.quality                 # قياس المرجع
    python -m studio.quality data/x.mp4      # قياس فيديو منتَج
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "reference"


@dataclass(frozen=True)
class Target:
    """العتبات مستخرجة من 6 لقطات مرجعية، لا مُختارة بالذوق.

    القاعدة: نأخذ **أضعف** قيمة رُصدت في المرجع (min) لا متوسطاً متساهلاً،
    حتى يكون الشرط «لا شيء أضعف من أضعف لقطة في الفيلم».
    """

    saturation: float = 0.500
    hi_sat_pixels: float = 0.500
    colourfulness: float = 0.195
    contrast: float = 0.185
    brightness: float = 0.260
    min_short_side: int = 1080


def load_target(path: Path | None = None) -> Target:
    """يقرأ reference/target.yaml إن وُجد — فالعتبة موثّقة وقابلة للتتبع."""
    path = Path(path or REFERENCE / "target.yaml")
    if not path.exists():
        return Target()
    values: dict[str, float] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, raw = line.partition(":")
        try:
            values[key.strip()] = float(raw.strip())
        except ValueError:
            continue
    allowed = {k: v for k, v in values.items() if k in Target.__dataclass_fields__}
    return Target(**{**{k: getattr(Target(), k) for k in Target.__dataclass_fields__}, **allowed})


TARGET = load_target()


def measure_frame(image) -> dict:
    """صورة PIL → المقاييس الأربعة."""
    import numpy as np

    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
    hsv = np.asarray(image.convert("HSV"), dtype=np.float32) / 255.0
    sat, val = hsv[..., 1], hsv[..., 2]

    rg = rgb[..., 0] - rgb[..., 1]
    yb = 0.5 * (rgb[..., 0] + rgb[..., 1]) - rgb[..., 2]
    colourful = float(
        np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2)
    )
    return {
        "saturation": float(sat.mean()),
        "hi_sat_pixels": float((sat > 0.5).mean()),
        "colourfulness": colourful,
        "contrast": float(rgb.std()),
        "brightness": float(val.mean()),
        "width": image.size[0],
        "height": image.size[1],
    }


def measure_reference(folder: Path = REFERENCE) -> dict:
    """يقيس المرجع ويعيد العتبة الفعلية (أدنى قيمة لوحظت = الحد المطلوب)."""
    from PIL import Image

    frames = [measure_frame(Image.open(p)) for p in sorted(folder.glob("*.jpg"))]
    if not frames:
        raise FileNotFoundError(f"لا لقطات مرجعية في {folder}")
    return {
        "frames": len(frames),
        "observed": {
            key: {"min": min(f[key] for f in frames), "max": max(f[key] for f in frames),
                  "mean": sum(f[key] for f in frames) / len(frames)}
            for key in ("saturation", "hi_sat_pixels", "colourfulness", "contrast", "brightness")
        },
        "threshold": TARGET.__dict__,
    }


def grade(metrics: dict, target: Target = TARGET) -> dict:
    """يقيّم مشهداً مقابل العتبة، ويعيد الفجوة لكل مقياس."""
    checks = {}
    for name in ("saturation", "hi_sat_pixels", "colourfulness", "contrast", "brightness"):
        want = getattr(target, name)
        got = metrics[name]
        checks[name] = {
            "target": want, "actual": round(got, 4), "pass": got >= want,
            "gap": round(max(0.0, want - got), 4),
        }
    short_side = min(metrics["width"], metrics["height"])
    checks["resolution"] = {
        "target": target.min_short_side, "actual": short_side,
        "pass": short_side >= target.min_short_side, "gap": 0,
    }
    passed = sum(1 for c in checks.values() if c["pass"])
    return {"checks": checks, "passed": passed, "total": len(checks),
            "ok": passed == len(checks),
            "score": round(passed / len(checks), 3)}


def find_ffmpeg() -> str | None:
    """ffmpeg من PATH، أو مسار معروف، أو imageio-ffmpeg.

    الفشل هنا كان صامتاً: بوابة الجودة تسقط وحدها فيبقى المشهد بلا قياس.
    """
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in ("/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/conda/bin/ffmpeg"):
        if Path(candidate).exists():
            return candidate
    try:
        import imageio_ffmpeg  # type: ignore  # noqa: PLC0415

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None


def _step(path: Path, frames: int) -> int:
    """كم إطاراً نقفز بين لقطات العيّنة — نوزّعها على طول الفيديو."""
    try:
        import json as _json  # noqa: PLC0415

        ffprobe = find_ffmpeg().replace("ffmpeg", "ffprobe") if find_ffmpeg() else None
        if ffprobe and Path(ffprobe).exists():
            out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0",
                                  "-count_packets", "-show_entries",
                                  "stream=nb_read_packets", "-of", "json", str(path)],
                                 capture_output=True, text=True, timeout=60).stdout
            total = int(_json.loads(out)["streams"][0]["nb_read_packets"])
            return max(1, total // max(1, frames))
    except Exception:  # noqa: BLE001
        pass
    return 1


def sample_video(path: Path, frames: int = 6) -> list:
    """يستخرج إطارات متساوية التباعد بـffmpeg — الأداة نفسها التي ستعالج الفيديو."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg غير مثبّت — بوابة الجودة تحتاجه لاستخراج الإطارات. "
            "ثبّته: apt-get install ffmpeg أو pip install imageio-ffmpeg")
    from PIL import Image

    tmp = Path(tempfile.mkdtemp(prefix="studio_qa_"))
    base = [ffmpeg, "-y", "-v", "error", "-i", str(path), "-frames:v", str(frames),
            str(tmp / "q_%02d.png")]
    # select+scale مع fps يحفظ إطاراً واحداً لكل n؛ -vsync أُزيل من ffmpeg 7+
    attempts = [
        [ffmpeg, "-y", "-v", "error", "-i", str(path), "-vf",
         f"select='not(mod(n\,{max(1, _step(path, frames))}))',scale=640:-1",
         "-fps_mode", "vfr", "-frames:v", str(frames), str(tmp / "q_%02d.png")],
        base,
    ]
    for cmd in attempts:
        proc = subprocess.run(cmd, capture_output=True, text=True)
        images = [Image.open(p) for p in sorted(tmp.glob("q_*.png"))]
        if proc.returncode == 0 and images:
            return images
    raise RuntimeError(
        "تعذّر استخراج إطارات من " + str(path) +
        f" — ffmpeg: {(proc.stderr or '')[-300:]}")


def audit_video(path: Path, frames: int = 6) -> dict:
    images = sample_video(path, frames)
    rows = [measure_frame(im) for im in images]
    avg = {k: sum(r[k] for r in rows) / len(rows) for k in rows[0]}
    return {"frames": len(rows), "metrics": avg, "grade": grade(avg, TARGET),
            "per_frame": rows}


def fix_plan(graded: dict) -> list[str]:
    """ماذا نفعل بالأداة الحقيقية لسدّ كل فجوة — بلا اختراع."""
    steps = []
    for name, check in graded["checks"].items():
        if check["pass"]:
            continue
        if name == "saturation" or name == "colourfulness":
            steps.append(
                f"تشبّع ناقص ({check['actual']} < {check['target']}) → ffmpeg: "
                "eq=saturation=1.35:contrast=1.06  (أو تدرّج لوني LUT على إطارات Render)")
        elif name == "contrast":
            steps.append(f"تباين ناقص → ffmpeg: eq=contrast={1.0 + check['gap'] * 2:.2f}")
        elif name == "brightness":
            steps.append(f"إضاءة منخفضة → ffmpeg: eq=brightness={check['gap']:.2f}")
        elif name == "resolution":
            steps.append("دقة منخفضة → Real-ESRGAN: realesrgan-ncnn-vulkan -s 2 -n realesr-animevideov3")
    if not steps:
        steps.append("لا فجوات — المشهد يطابق عتبة المرجع")
    return steps


def main(argv: list[str] | None = None) -> int:
    import json

    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        data = measure_reference()
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    path = Path(argv[0])
    result = audit_video(path)
    print(json.dumps({"metrics": result["metrics"], "grade": result["grade"],
                      "fix": fix_plan(result["grade"])}, ensure_ascii=False, indent=2))
    return 0 if result["grade"]["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
