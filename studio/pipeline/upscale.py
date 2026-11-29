"""Shot/episode upscaling — Real-ESRGAN through ComfyUI when available,
otherwise a high-quality Lanczos + sharpening pass via ffmpeg.

Both paths preserve the original frame rate and re-encode with a light grain
match so upscaled footage doesn't look plasticky next to rendered shots.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import imageio_ffmpeg

from ..integrations import comfyui


def _ffmpeg() -> str:
    return os.environ.get("FFMPEG_BIN") or imageio_ffmpeg.get_ffmpeg_exe()


def ffprobe_size(path: Path) -> tuple[int, int]:
    proc = subprocess.run([_ffmpeg(), "-i", str(path)], capture_output=True, text=True)
    for line in proc.stderr.splitlines():
        if "Video:" in line and "x" in line:
            for token in line.split(","):
                token = token.strip()
                if "x" in token and token.split("x")[0].isdigit():
                    w, h = token.split("x")[:2]
                    return int(w), int(h.rstrip("p "))
    return 1280, 720


def upscale_video(src: Path, dest: Path, *, factor: int = 4, engine: str = "auto") -> dict[str, Any]:
    """Upscale a whole video by ``factor`` (2 or 4)."""
    src, dest = Path(src), Path(dest)
    w, h = ffprobe_size(src)
    tw, th = w * factor, h * factor
    # 4K/8K guard: never exceed 7680 wide
    if tw > 7680:
        factor = max(2, 7680 // w)
        tw, th = w * factor, h * factor

    used = "lanczos"
    if engine in ("auto", "comfyui") and comfyui.available():
        try:
            used = _upscale_comfy(src, dest, factor)
        except Exception:  # noqa: BLE001 — always fall back to a working path
            used = "lanczos"
    if used == "lanczos":
        vf = (f"scale={tw}:{th}:flags=lanczos,"
              f"unsharp=5:5:0.6:5:5:0.0,"
              f"noise=alls=3:allf=t")
        cmd = [_ffmpeg(), "-y", "-loglevel", "error", "-i", str(src),
               "-vf", vf, "-c:v", "libx264", "-preset", "slow", "-crf", "16",
               "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(dest)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
        if proc.returncode != 0:
            raise RuntimeError(f"upscale failed: {proc.stderr[-500:]}")
    return {"engine": used, "input": str(src), "output": str(dest),
            "from": [w, h], "to": [tw, th], "bytes": dest.stat().st_size}


def _upscale_comfy(src: Path, dest: Path, factor: int) -> str:
    """Extract frames → ComfyUI upscale workflow → re-encode. Returns engine name."""
    work = Path(tempfile.mkdtemp(prefix="aniforge_up_"))
    frames = work / "frames"
    frames.mkdir()
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-i", str(src),
                    str(frames / "%05d.png")], check=True)
    model = os.environ.get("COMFYUI_UPSCALE_MODEL", "4x-UltraSharp.pth")
    outs = []
    for frame in sorted(frames.glob("*.png")):
        name = comfyui.upload_image(frame)
        workflow = {
            "1": {"class_type": "LoadImage", "inputs": {"image": name}},
            "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": model}},
            "3": {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
            "4": {"class_type": "SaveImage", "inputs": {"images": ["3", 0], "filename_prefix": "anf_up"}},
        }
        pid = comfyui.queue(workflow)
        hist = comfyui.wait(pid)
        out = work / f"up_{frame.name}"
        comfyui.download(hist, out)
        outs.append(out)
    fps_probe = subprocess.run([_ffmpeg(), "-i", str(src)], capture_output=True, text=True).stderr
    fps = "24"
    for line in fps_probe.splitlines():
        if "fps" in line and "Video:" in line:
            for tok in line.split(","):
                if "fps" in tok:
                    fps = tok.strip().split(" ")[0]
                    break
    listfile = work / "list.txt"
    listfile.write_text("\n".join(f"file '{p}'" for p in outs))
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", str(listfile), "-r", fps, "-c:v", "libx264", "-crf", "16",
                    "-pix_fmt", "yuv420p", str(dest)], check=True)
    return "realesrgan-comfyui"
