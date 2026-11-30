"""روابط الأدوات الحقيقية: piper · rhubarb · whisper · Real-ESRGAN · ffmpeg · latentsync.

كل دالة هنا تستدعي **الأداة نفسها**. لا بديل مكتوب بيدي:
إن لم تكن الأداة مثبّتة، تُرفع `ToolMissing` بالسبب والأمر الذي يثبّتها.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class ToolMissing(RuntimeError):
    def __init__(self, tool: str, how: str, install: str) -> None:
        super().__init__(f"{tool} غير جاهزة: {how}\n  التثبيت: {install}")
        self.tool = tool
        self.how = how
        self.install = install


def _require(cmd: str, tool: str, install: str) -> str:
    path = shutil.which(cmd)
    if not path:
        raise ToolMissing(tool, f"الأمر `{cmd}` غير موجود في PATH", install)
    return path


def run(cmd: list[str], *, timeout: int | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          cwd=str(cwd) if cwd else None)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} فشل ({proc.returncode}): {proc.stderr[-800:]}")
    return proc


# ---------------------------------------------------------------------------
# piper — تعليق صوتي محلي. يقرأ نصاً من stdin ويكتب WAV.
# ---------------------------------------------------------------------------
def piper_voice(models_dir: Path, language: str = "ar") -> Path:
    models_dir = Path(models_dir)
    for candidate in sorted(models_dir.glob(f"{language}*.onnx")) or sorted(models_dir.glob("*.onnx")):
        return candidate
    raise ToolMissing("piper", f"لا يوجد نموذج صوتي في {models_dir}",
                      f"نزّل نموذجاً من rhasspy/piper-voices إلى {models_dir} (مثلاً ar_JO-kareem-medium.onnx)")


def piper_say(text: str, out_wav: Path, *, models_dir: Path = Path("assets/voices"),
              language: str = "ar", length_scale: float = 1.0) -> Path:
    """ينطق النص بصوت piper الحقيقي. length_scale < 1 أسرع، > 1 أبطأ (للدراما)."""
    exe = _require("piper", "piper", "pip install piper-tts  (أو ثبّت من rhasspy/piper)")
    model = piper_voice(models_dir, language)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([exe, "--model", str(model), "--output_file", str(out_wav),
                           "--length-scale", str(length_scale)],
                          input=text, capture_output=True, text=True)
    if proc.returncode != 0 or not out_wav.exists():
        raise RuntimeError(f"piper فشل: {proc.stderr[-500:]}")
    return out_wav


# ---------------------------------------------------------------------------
# rhubarb — بيانات حركة الشفاه (Preston Blair) لشخصيات الأنمي
# ---------------------------------------------------------------------------
@dataclass
class Cue:
    start: float
    end: float
    value: str          # A..H, X


def rhubarb_cues(wav: Path, *, out_json: Path | None = None,
                 dialog_text: str | None = None) -> list[Cue]:
    exe = _require("rhubarb", "rhubarb", "نزّل Rhubarb Lip Sync من DanielSWolf/rhubarb-lip-sync")
    out_json = Path(out_json) if out_json else Path(wav).with_suffix(".cues.json")
    cmd = [exe, "--export", "json", str(wav), "-o", str(out_json)]
    if dialog_text:
        cmd[2:2] = ["--dialogFile", dialog_text]
    run(cmd)
    payload = json.loads(Path(out_json).read_text())
    return [Cue(c["start"], c["end"], c["value"])
            for c in payload.get("mouthCues", [])]


def rhubarb_to_visemes(cues: list[Cue]) -> list[dict]:
    """يحوّل الرموز إلى أسماء أوضاع يمكن لمحرك الأنمي تطبيقها على الفم."""
    names = {"A": "closed", "B": "slight", "C": "open", "D": "wide", "E": "round",
             "F": "pucker", "G": "teeth", "H": "tongue", "X": "rest"}
    return [{"t0": c.start, "t1": c.end, "viseme": names.get(c.value, "rest"),
             "raw": c.value} for c in cues]


# ---------------------------------------------------------------------------
# whisper — الترجمة/التوقيت
# ---------------------------------------------------------------------------
def whisper_transcribe(media: Path, *, model: str = "turbo", language: str | None = None,
                       srt: bool = True, engine: str = "auto") -> dict:
    """يفضّل CLI الرسمي، ثم مكتبة python. يعيد segments + مسار SRT."""
    out_dir = Path(media).parent
    if engine in ("auto", "cli") and shutil.which("whisper"):
        cmd = ["whisper", str(media), "--model", model, "--output_dir", str(out_dir),
               "--output_format", "srt" if srt else "json"]
        if language:
            cmd += ["--language", language]
        run(cmd, timeout=3600)
        srt_path = out_dir / f"{Path(media).stem}.srt"
        return {"engine": "cli", "srt": str(srt_path) if srt_path.exists() else None,
                "segments": _srt_segments(srt_path) if srt and srt_path.exists() else []}
    try:
        import whisper as _w  # type: ignore
    except ImportError as exc:
        raise ToolMissing("whisper", "لا CLI ولا مكتبة python",
                          "pip install openai-whisper  (أو pip install -U openai-whisper)") from exc
    model_obj = _w.load_model(model)
    result = model_obj.transcribe(str(media), language=language)
    srt_path = out_dir / f"{Path(media).stem}.srt"
    if srt:
        srt_path.write_text(_to_srt(result["segments"]), encoding="utf-8")
    return {"engine": "python", "srt": str(srt_path) if srt else None,
            "segments": result["segments"], "text": result.get("text", "")}


def _to_srt(segments: list[dict]) -> str:
    def stamp(t: float) -> str:
        h, rem = divmod(max(t, 0), 3600)
        m, s = divmod(rem, 60)
        return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int((s % 1) * 1000):03d}"

    return "\n".join(
        f"{i}\n{stamp(seg['start'])} --> {stamp(seg['end'])}\n{seg['text'].strip()}\n"
        for i, seg in enumerate(segments, 1)
    )


def _srt_segments(path: Path) -> list[dict]:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.splitlines()
        if len(lines) >= 3 and "-->" in lines[1]:
            a, b = lines[1].split("-->")
            out.append({"start": _secs(a), "end": _secs(b), "text": "\n".join(lines[2:])})
    return out


def _secs(stamp: str) -> float:
    stamp = stamp.strip().replace(",", ".")
    h, m, s = stamp.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


# ---------------------------------------------------------------------------
# Real-ESRGAN — رفع الدقة (ncnn-vulkan يعمل على GPU بلا CUDA، أو pytorch)
# ---------------------------------------------------------------------------
def upscale(src: Path, dest: Path, *, scale: int = 4, model: str = "realesr-animevideov3",
            tile: int = 0) -> Path:
    """يستخدم realesrgan-ncnn-vulkan إن وُجد (سريع)، وإلا inference_realesrgan.py."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    ncnn = shutil.which("realesrgan-ncnn-vulkan")
    if ncnn:
        cmd = [ncnn, "-i", str(src), "-o", str(dest), "-s", str(scale), "-n", model]
        if tile:
            cmd += ["-t", str(tile)]
        run(cmd, timeout=7200)
        return dest
    raise ToolMissing("real_esrgan",
                      "لا realesrgan-ncnn-vulkan في PATH",
                      "نزّل binaries من xinntao/Real-ESRGAN (releases) أو pip install realesrgan")


def upscale_video(src: Path, dest: Path, *, scale: int = 4, fps: int = 24,
                  model: str = "realesr-animevideov3", workdir: Path | None = None) -> Path:
    """إطار-بإطار ثم إعادة التركيب بـffmpeg — هذا هو المسار الوحيد لدقة فيديو حقيقية."""
    ffmpeg = _require("ffmpeg", "ffmpeg", "apt-get install ffmpeg")
    workdir = Path(workdir or Path(dest).parent / "_frames")
    workdir.mkdir(parents=True, exist_ok=True)
    run([ffmpeg, "-y", "-i", str(src), str(workdir / "f_%06d.png")], timeout=3600)
    up_dir = workdir / "up"
    up_dir.mkdir(exist_ok=True)
    for frame in sorted(workdir.glob("f_*.png")):
        upscale(frame, up_dir / frame.name, scale=scale, model=model)
    run([ffmpeg, "-y", "-framerate", str(fps), "-i", str(up_dir / "f_%06d.png"),
         "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(dest)], timeout=7200)
    return dest


# ---------------------------------------------------------------------------
# ffmpeg — القص والدمج والتسريع
# ---------------------------------------------------------------------------
def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def concat(clips: list[Path], dest: Path, *, workdir: Path | None = None) -> Path:
    ffmpeg = _require("ffmpeg", "ffmpeg", "apt-get install ffmpeg")
    workdir = Path(workdir or Path(dest).parent)
    listing = workdir / "concat.txt"
    listing.write_text("".join(f"file '{Path(c).resolve()}'\n" for c in clips), encoding="utf-8")
    run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-c", "copy", str(dest)], timeout=3600)
    return dest


def mux_audio(video: Path, audio: Path, dest: Path, *, shortest: bool = True) -> Path:
    ffmpeg = _require("ffmpeg", "ffmpeg", "apt-get install ffmpeg")
    cmd = [ffmpeg, "-y", "-i", str(video), "-i", str(audio),
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
    if shortest:
        cmd.append("-shortest")
    run(cmd + [str(dest)], timeout=3600)
    return dest


def probe_duration(path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise ToolMissing("ffmpeg", "ffprobe غير موجود", "apt-get install ffmpeg")
    out = run([ffprobe, "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nk=1:nw=1", str(path)])
    return float(out.stdout.strip() or 0)


# ---------------------------------------------------------------------------
# LatentSync — مزامنة شفاه (GPU). يستدعي سكربت المستودع الرسمي.
# ---------------------------------------------------------------------------
def latentsync(video: Path, audio: Path, dest: Path, *, home: Path | None = None,
               steps: int = 20, guidance: float = 1.5) -> Path:
    home = Path(home or os.environ.get("LATENTSYNC_HOME", "tools/latentsync"))
    script = home / "scripts" / "inference.py"
    if not script.exists():
        raise ToolMissing("latentsync", f"سكربت الاستدلال غير موجود في {script}",
                          "python -m studio.pull latentsync  ثم ثبّت متطلباته (تحتاج CUDA)")
    import sys

    run([sys.executable, str(script), "--video_path", str(video), "--audio_path", str(audio),
         "--video_out_path", str(dest), "--inference_steps", str(steps),
         "--guidance_scale", str(guidance)], cwd=home, timeout=7200)
    return dest
