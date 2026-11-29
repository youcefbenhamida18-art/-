"""Headless Blender / Goo Engine runner.

Two jobs are supported:

``build``   — turn a project into per-shot .blend files (+ depth & lineart passes,
              + FBX/glTF character exports, + Rhubarb mouth cues).
``render``  — render an existing .blend to PNG frames / MP4.

The runner prefers ``$GOO_ENGINE_BIN`` (NPR fork) over ``$BLENDER_BIN`` so the
toon shader gets Goo's extra nodes when available.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .errors import NotAvailable

SLUG = "blender"
BUILD_SCRIPT = Path(__file__).resolve().parent.parent / "blender" / "build_scene.py"


def binary() -> str | None:
    for env in ("GOO_ENGINE_BIN", "BLENDER_BIN"):
        cand = os.environ.get(env)
        if cand and Path(cand).exists():
            return cand
    return shutil.which("blender")


def engine_name() -> str:
    if os.environ.get("GOO_ENGINE_BIN"):
        return "goo_engine"
    return "blender"


def available() -> bool:
    return binary() is not None


def version() -> str | None:
    exe = binary()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30)
        return (out.stdout or "").splitlines()[0] if out.stdout else None
    except Exception:  # noqa: BLE001
        return None


def build(project_path: Path, out_dir: Path, timeout: int = 900) -> dict[str, Any]:
    exe = binary()
    if not exe:
        raise NotAvailable(SLUG, "set $BLENDER_BIN or install blender")
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [exe, "-b", "--factory-startup", "-P", str(BUILD_SCRIPT), "--",
           "--project", str(project_path), "--out", str(out_dir)]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    log = (proc.stdout or "") + (proc.stderr or "")
    (out_dir / "blender_build.log").write_text(log, encoding="utf-8")
    if proc.returncode != 0:
        raise NotAvailable(SLUG, f"Blender exited {proc.returncode}; see blender_build.log")
    manifest_path = out_dir / "blender_manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    return {
        "backend": engine_name(),
        "version": version(),
        "outputs": manifest.get("blend_files", []),
        "manifest": manifest,
        "seconds": round(time.time() - t0, 1),
        "log_tail": log[-1500:],
    }


def render(blend_file: Path, out_dir: Path, *, frames: int | None = None, timeout: int = 3600) -> dict[str, Any]:
    exe = binary()
    if not exe:
        raise NotAvailable(SLUG, "set $BLENDER_BIN or install blender")
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [exe, "-b", str(blend_file), "-o", str(out_dir / "frame_####"), "-F", "PNG", "-a"]
    if frames:
        cmd = [exe, "-b", str(blend_file), "-o", str(out_dir / "frame_####"), "-F", "PNG",
               "-f", str(frames)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    log = (proc.stdout or "") + (proc.stderr or "")
    (out_dir / "blender_render.log").write_text(log, encoding="utf-8")
    if proc.returncode != 0:
        raise NotAvailable(SLUG, f"render failed ({proc.returncode})")
    frames_found = sorted(out_dir.glob("frame_*.png"))
    return {"backend": engine_name(), "frames": len(frames_found), "output_dir": str(out_dir), "log_tail": log[-1200:]}
