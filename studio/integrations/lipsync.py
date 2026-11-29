"""Lip-sync adapters: LatentSync (Apache-2.0) and MuseTalk (MIT) — plus the
always-available viseme path that AniForge ships.

``viseme_timeline`` is what the preview renderer and the Blender exporter use.
``run_latentsync`` / ``run_musetalk`` do a real pixel-space pass when installed.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .errors import NotAvailable


def _home(env: str) -> Path | None:
    root = os.environ.get(env)
    return Path(root) if root and Path(root).exists() else None


def available() -> dict[str, bool]:
    return {
        "latentsync": _home("LATENTSYNC_HOME") is not None,
        "musetalk": _home("MUSETALK_HOME") is not None,
        "rhubarb": shutil.which("rhubarb") is not None,
        "visemes_builtin": True,
    }


def run_latentsync(video: Path, audio: Path, dest: Path, timeout: int = 1800) -> dict[str, Any]:
    home = _home("LATENTSYNC_HOME")
    if not home:
        raise NotAvailable("lipsync", "set $LATENTSYNC_HOME")
    cmd = ["python", "-m", "scripts.inference", "--unet_config_path", "configs/unet/stage2.yaml",
           "--video_path", str(video), "--audio_path", str(audio), "--video_out_path", str(dest)]
    proc = subprocess.run(cmd, cwd=str(home), capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0 or not dest.exists():
        raise NotAvailable("lipsync", f"LatentSync failed: {proc.stderr[-400:]}")
    return {"backend": "latentsync", "output": str(dest)}


def run_musetalk(video: Path, audio: Path, dest: Path, timeout: int = 1800) -> dict[str, Any]:
    home = _home("MUSETALK_HOME")
    if not home:
        raise NotAvailable("lipsync", "set $MUSETALK_HOME")
    cmd = ["python", "-m", "scripts.realtime_inference", "--video_path", str(video),
           "--audio_path", str(audio), "--output_path", str(dest)]
    proc = subprocess.run(cmd, cwd=str(home), capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0 or not dest.exists():
        raise NotAvailable("lipsync", f"MuseTalk failed: {proc.stderr[-400:]}")
    return {"backend": "musetalk", "output": str(dest)}


def viseme_timeline(text: str, *, speaker: str = "male_hero", speed: float = 1.0, seed: int = 0) -> dict[str, Any]:
    """Built-in path: text → visemes (no GPU, no network)."""
    from ..pipeline.audio import synthesize_voice, visemes_from_text

    visemes = visemes_from_text(text, wpm=150 * speed)
    return {
        "backend": "builtin-visemes",
        "visemes": visemes,
        "duration_s": round(visemes[-1]["end"], 3) if visemes else 0.0,
        "recommended_external": "latentsync" if _home("LATENTSYNC_HOME") else "musetalk",
    }
