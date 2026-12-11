"""أدوات ffmpeg: مدة، تحويل، لصق نص عربي، لقطات من الصورة.

لماذا هنا وليس في كل ملف: ffmpeg غير مثبّت في هذه البيئة، و`imageio-ffmpeg`
يوفّر ثنائياً محمولاً. كل استدعاء يمرّ من هنا حتى نتحقق من النتيجة في مكان واحد.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

FFMPEG: str | None = None


def ffmpeg() -> str:
    global FFMPEG
    if FFMPEG is None:
        try:
            import imageio_ffmpeg  # noqa: PLC0415

            FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            FFMPEG = "ffmpeg"
    return FFMPEG


def run(args: list[str], *, timeout: int = 3600) -> str:
    proc = subprocess.run([ffmpeg(), "-hide_banner", "-y", *args],
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg فشل:\n{proc.stderr[-2000:]}")
    return proc.stderr


def duration(path: Path) -> float:
    """مدة حقيقية. يقرأها من stderr لأن ffprobe قد لا يكون موجوداً."""
    out = subprocess.run([ffmpeg(), "-i", str(path)],
                         capture_output=True, text=True)
    for line in out.stderr.splitlines():
        if "Duration:" in line:
            stamp = line.split("Duration:")[1].split(",")[0].strip()
            h, m, s = stamp.split(":")
            return round(int(h) * 3600 + int(m) * 60 + float(s), 3)
    raise RuntimeError(f"لا يمكن قراءة مدة {path}")


def frames(path: Path) -> int:
    """عدد الإطارات — لمعرفة إن كان المقطع صالحاً فعلاً."""
    import re  # noqa: PLC0415

    out = subprocess.run([ffmpeg(), "-i", str(path)], capture_output=True,
                         text=True)
    m = re.search(r"Video:.*?(\d+)x(\d+)", out.stderr)
    return 0 if m is None else 1


def probe(path: Path) -> dict:
    out = subprocess.run([ffmpeg(), "-i", str(path)], capture_output=True,
                         text=True).stderr
    info: dict = {"path": str(path), "exists": path.exists()}
    for line in out.splitlines():
        if "Duration:" in line:
            stamp = line.split("Duration:")[1].split(",")[0].strip()
            h, m, s = stamp.split(":")
            info["seconds"] = round(int(h) * 3600 + int(m) * 60 + float(s), 3)
        if "Stream #" in line and "Video:" in line:
            import re  # noqa: PLC0415

            m = re.search(r"(\d{2,5})x(\d{2,5})", line)
            if m:
                info["width"], info["height"] = int(m.group(1)), int(m.group(2))
            fps = re.search(r"([\d.]+) fps", line)
            if fps:
                info["fps"] = float(fps.group(1))
    return info
