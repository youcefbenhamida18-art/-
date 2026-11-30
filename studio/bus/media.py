"""الأدوات الصوتية والبصرية — تُستدعى كما هي، أو يفشل الخط.

piper · rhubarb · whisper · whisper (forced-align) · Real-ESRGAN · video2x · ffmpeg ·
LatentSync · bark · stable-audio
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


class ToolMissing(RuntimeError):
    def __init__(self, key: str, how: str, install: str):
        super().__init__(f"{key} غير جاهزة: {how}\n  التثبيت: {install}")
        self.key, self.how, self.install = key, how, install


def which(cmd: str) -> str | None:
    return shutil.which(cmd)


def need(cmd: str, key: str, install: str) -> str:
    path = which(cmd)
    if not path:
        raise ToolMissing(key, f"`{cmd}` غير موجود في PATH", install)
    return path


def run(cmd: list[str], *, timeout: int | None = None, cwd: Path | None = None,
        input_text: str | None = None) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       cwd=str(cwd) if cwd else None, input=input_text)
    if p.returncode != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} فشل ({p.returncode}):\n{p.stderr[-900:]}")
    return p


# ── piper ────────────────────────────────────────────────────────────────
def piper_model(models_dir: Path, lang: str = "ar") -> Path:
    d = Path(models_dir)
    for pattern in (f"{lang}*.onnx", "*.onnx"):
        hits = sorted(d.glob(pattern))
        if hits:
            return hits[0]
    raise ToolMissing("piper", f"لا نموذج صوتي في {d}",
                      "نزّل ar_JO-kareem-medium.onnx (+ .json) من rhasspy/piper-voices")


def piper_say(text: str, out: Path, *, models_dir=Path("assets/voices"), lang="ar",
              speed: float = 1.0) -> Path:
    exe = need("piper", "piper", "pip install piper-tts")
    model = piper_model(models_dir, lang)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run([exe, "-m", str(model), "-f", str(out), "--length-scale",
                        f"{1.0 / speed:.3f}", "--", text],
                       capture_output=True, text=True)
    if p.returncode != 0:
        # بعض الإصدارات تقرأ من stdin
        p = subprocess.run([exe, "--model", str(model), "--output_file", str(out)],
                           input=text, capture_output=True, text=True)
    if p.returncode != 0 or not out.exists():
        raise RuntimeError(f"piper فشل:\n{p.stderr[-600:]}")
    return out


# ── rhubarb ──────────────────────────────────────────────────────────────
@dataclass
class Cue:
    start: float
    end: float
    value: str


VISEMES = {"A": "closed", "B": "slight", "C": "open", "D": "wide", "E": "round",
           "F": "pucker", "G": "teeth", "H": "tongue", "X": "rest"}


def rhubarb(wav: Path, *, out_json: Path | None = None, dialog: str | None = None) -> list[Cue]:
    exe = which("rhubarb") or which("Rhubarb")
    if not exe:
        raise ToolMissing("rhubarb", "Rhubarb غير مثبّت",
                          "نزّل الإصدار من DanielSWolf/rhubarb-lip-sync (Rhubarb-Lip-Sync-*-Linux.zip)")
    out_json = Path(out_json or Path(wav).with_suffix(".cues.json"))
    cmd = [exe, "-f", "json", "-o", str(out_json), str(wav)]
    if dialog:
        cmd += ["--dialogFile", dialog]
    run(cmd, timeout=900)
    payload = json.loads(out_json.read_text())
    return [Cue(c["start"], c["end"], c["value"]) for c in payload["mouthCues"]]


def cues_to_visemes(cues: list[Cue]) -> list[dict]:
    return [{"t0": c.start, "t1": c.end, "viseme": VISEMES.get(c.value, "rest")} for c in cues]


# ── whisper ──────────────────────────────────────────────────────────────
def whisper(media: Path, *, model="turbo", language="ar", task="transcribe",
            word_timestamps=False) -> dict:
    exe = which("whisper")
    if exe:
        out_dir = Path(media).parent
        cmd = [exe, str(media), "--model", model, "--language", language, "--task", task,
               "--output_dir", str(out_dir), "--output_format", "json",
               "--word_timestamps", "True" if word_timestamps else "False"]
        run(cmd, timeout=7200)
        data = json.loads((out_dir / f"{Path(media).stem}.json").read_text())
        srt = out_dir / f"{Path(media).stem}.srt"
        if not srt.exists():
            run([exe, str(media), "--model", model, "--language", language,
                 "--output_dir", str(out_dir), "--output_format", "srt"], timeout=7200)
        return {"engine": "cli", "segments": data.get("segments", []),
                "json": str(out_dir / f"{Path(media).stem}.json"), "srt": str(srt)}
    try:
        import whisper as w
    except ImportError as exc:
        raise ToolMissing("whisper", "لا CLI ولا مكتبة",
                          "pip install openai-whisper") from exc
    result = w.load_model(model).transcribe(str(media), language=language, task=task,
                                            word_timestamps=word_timestamps)
    return {"engine": "python", "segments": result["segments"], "text": result.get("text", "")}


# ── ffmpeg ───────────────────────────────────────────────────────────────
def ffmpeg(*args: str, timeout: int = 3600) -> None:
    exe = need("ffmpeg", "ffmpeg", "apt-get install ffmpeg")
    run([exe, "-y", "-v", "error", *args], timeout=timeout)


def ffprobe(path: Path) -> dict:
    exe = shutil.which("ffprobe")
    if not exe:
        raise ToolMissing("ffmpeg", "ffprobe غير موجود", "apt-get install ffmpeg")
    out = run([exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
               str(path)])
    return json.loads(out.stdout)


def duration(path: Path) -> float:
    return float(ffprobe(path).get("format", {}).get("duration") or 0)


def concat(clips: list[Path], dest: Path, *, reencode=False) -> Path:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        for c in clips:
            fh.write(f"file '{Path(c).resolve()}'\n")
        listing = fh.name
    codec = ["-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p"] if reencode else ["-c", "copy"]
    ffmpeg("-f", "concat", "-safe", "0", "-i", listing, *codec, str(dest))
    return dest


def mux(video: Path, audio: Path, dest: Path, *, shortest=True) -> Path:
    args = ["-i", str(video), "-i", str(audio), "-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
    if shortest:
        args.append("-shortest")
    ffmpeg(*args, str(dest))
    return dest


def grade_video(src: Path, dest: Path, *, saturation=1.35, contrast=1.06,
                brightness=0.0, gamma=1.0) -> Path:
    """تعديل الألوان بعتبة الجودة — ffmpeg نفسه، بلا تفريع على أدوات أخرى."""
    ffmpeg("-i", str(src), "-vf",
           f"eq=saturation={saturation}:contrast={contrast}:brightness={brightness}:gamma={gamma}",
           "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "copy", str(dest))
    return dest


def add_subtitles(video: Path, srt: Path, dest: Path, *, font="Noto Sans Arabic",
                  size=22, primary="#FFFFFF", outline="#000000") -> Path:
    style = f"FontName={font},FontSize={size},PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Bold=1"
    ffmpeg("-i", str(video), "-vf",
           f"subtitles={srt}:force_style='{style}'", "-c:a", "copy", str(dest))
    return dest


def vertical(src: Path, dest: Path, *, max_seconds=58) -> Path:
    """9:16 للـShorts — قص مركزي ثم تحجيم."""
    ffmpeg("-i", str(src), "-t", str(max_seconds), "-vf",
           "crop=ih*9/16:ih,scale=1080:1920", "-c:v", "libx264", "-crf", "18",
           "-pix_fmt", "yuv420p", "-c:a", "aac", str(dest))
    return dest


# ── Real-ESRGAN ──────────────────────────────────────────────────────────
def upscale_image(src: Path, dest: Path, *, scale=4, model="realesr-animevideov3") -> Path:
    exe = which("realesrgan-ncnn-vulkan")
    if not exe:
        raise ToolMissing("real_esrgan", "لا realesrgan-ncnn-vulkan",
                          "نزّل binaries من xinntao/Real-ESRGAN (releases) أو pip install realesrgan")
    dest.parent.mkdir(parents=True, exist_ok=True)
    run([exe, "-i", str(src), "-o", str(dest), "-s", str(scale), "-n", model], timeout=7200)
    return dest


def upscale_video(src: Path, dest: Path, *, scale=4, fps=24, model="realesr-animevideov3",
                  workdir: Path | None = None) -> Path:
    work = Path(workdir or Path(dest).parent / "_frames")
    work.mkdir(parents=True, exist_ok=True)
    ffmpeg("-i", str(src), str(work / "f_%06d.png"))
    up = work / "up"
    up.mkdir(exist_ok=True)
    for frame in sorted(work.glob("f_*.png")):
        upscale_image(frame, up / frame.name, scale=scale, model=model)
    ffmpeg("-framerate", str(fps), "-i", str(up / "f_%06d.png"), "-c:v", "libx264",
           "-crf", "16", "-pix_fmt", "yuv420p", str(dest), timeout=7200)
    return dest


# ── video2x ──────────────────────────────────────────────────────────────
def video2x(src: Path, dest: Path, *, scale=2) -> Path:
    exe = which("video2x")
    if not exe:
        raise ToolMissing("video2x", "video2x غير مثبّت",
                          "نزّل الإصدار من k4yt3x/video2x (أو pip install video2x)")
    run([exe, "-i", str(src), "-o", str(dest), "-p", "realesrgan", "-s", str(scale)], timeout=7200)
    return dest


# ── LatentSync ───────────────────────────────────────────────────────────
def latentsync(video: Path, audio: Path, dest: Path, *, home: Path | None = None,
               steps=20, guidance=1.5) -> Path:
    home = Path(home or __import__("os").environ.get("LATENTSYNC_HOME", "tools/latentsync"))
    script = home / "scripts" / "inference.py"
    if not script.exists():
        raise ToolMissing("latentsync", f"لا سكربت في {script}",
                          "python -m studio.pull latentsync ثم ثبّت متطلباته (CUDA)")
    run([sys.executable, str(script), "--video_path", str(video), "--audio_path", str(audio),
         "--video_out_path", str(dest), "--inference_steps", str(steps),
         "--guidance_scale", str(guidance)], cwd=home, timeout=7200)
    return dest


# ── bark / stable-audio ──────────────────────────────────────────────────
def bark_sfx(prompt: str, out: Path, *, voice="v2/ar_speaker_0") -> Path:
    try:
        from bark import SAMPLE_RATE, generate_audio, preload_models  # type: ignore
        import numpy as np
        import scipy.io.wavfile as wav
    except ImportError as exc:
        raise ToolMissing("bark", "bark غير مثبّت", "pip install git+https://github.com/suno-ai/bark") from exc
    preload_models()
    audio = generate_audio(prompt, history_prompt=voice)
    out.parent.mkdir(parents=True, exist_ok=True)
    wav.write(str(out), SAMPLE_RATE, (audio * 32767).astype(np.int16))
    return out


def stable_audio(prompt: str, out: Path, *, seconds=15.0,
                 model="stabilityai/stable-audio-open-1.0"):
    """موسيقى خلفية — يحتاج أوزاناً ~5GB وGPU.

    لا يُلفّق صوت بديل: إن لم تكن الحزمة موجودة نرفع ToolMissing صريحاً،
    وإن وُجدت نرفع NotImplementedError لأن التحميل الكامل لم يُبنَ بعد.
    """
    try:
        import importlib.util  # noqa: PLC0415

        if importlib.util.find_spec("stable_audio_tools") is None:
            raise ImportError("stable_audio_tools غير موجود")
    except ImportError as exc:
        raise ToolMissing("stable_audio", "stable-audio-tools غير مثبّت",
                          "pip install stable-audio-tools (يحتاج GPU)") from exc
    raise NotImplementedError(
        "stable_audio: الحزمة موجودة لكن خط الأنابيب الكامل يحتاج أوزاناً — "
        "غير مستخدَم في هذا التشغيل")
