"""Wan2.2-Animate-2 — the character-animation engine behind Demon-Slayer-class fights.

What it does: one character image + one driving video → the character performs
that video, face, hands and cloth included. This is how the studio turns an acted
fight into an anime fight instead of posing a rig by hand.

* released by Alibaba Tongyi Lab, August 2026, **Apache 2.0**, weights on HF as
  ``Wan-AI/Wan2.2-Animate-2-14B`` (+ ``-Distilled`` and ``-Lite``)
* the older ``Wan2.2-Animate-14B`` (Sept 2025) needs a preprocessed pose/face
  pass; the 2-series feeds the driving video straight into the DiT
* 14B: the Apache-licensed weights really are heavy — the official reference
  setup for 720p is 8×A800, 480p was tested on 2×A800. A **single Kaggle T4
  cannot run the 14B model**; use the hosted API or the Lite/distilled build on
  a big GPU. The studio says so instead of pretending.

Three execution paths, in order:
  1. ``ANIMATE_API`` — a hosted Wan-Animate-2 endpoint (see ``hosted_setup``)
  2. ``LOCAL`` — a local checkout + diffusers (needs a big GPU)
  3. ``plan`` — no GPU: the studio still produces a complete, honest *plan*
     (reference frame, driving clip, prompt, sizes) that can be executed later
     without changing anything upstream.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

SLUG = "wan_animate"
NAME = "Wan2.2-Animate-2 (14B)"
REPO = "https://github.com/Wan-Video/Wan2.2"
WEIGHTS = "Wan-AI/Wan2.2-Animate-2-14B"
LICENCE = "Apache-2.0 (code + weights, commercial use permitted)"

MAX_W, MAX_H = 720, 1280          # reference configuration tops out at 720p
SEGMENT_FRAMES = 77               # official window when long clips are chunked


def api_url() -> str:
    return (os.environ.get("ANIMATE_API") or "").rstrip("/")


def local_home() -> Path | None:
    raw = os.environ.get("WAN_ANIMATE_HOME")
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.exists() else None


def available() -> dict[str, Any]:
    """Which execution path is usable right now — no guessing."""
    if api_url():
        return {"ok": True, "path": "api", "detail": f"hosted endpoint {api_url()}"}
    home = local_home()
    if home:
        script = home / "generate.py"
        torch_ok = _torch_ok()
        if torch_ok.get("cuda"):
            return {"ok": True, "path": "local",
                    "detail": f"{home} · CUDA {torch_ok.get('name')}"}
        return {"ok": False, "path": "local",
                "detail": f"{home} موجود لكن لا يوجد GPU CUDA — النموذج 14B لا يعمل على CPU"}
    return {"ok": False, "path": "plan",
            "detail": "لا ANIMATE_API ولا WAN_ANIMATE_HOME — سيُنتَج مخطط تنفيذ فقط"}


def _torch_ok() -> dict[str, Any]:
    try:
        import torch  # noqa: PLC0415

        if torch.cuda.is_available():
            return {"cuda": True, "name": torch.cuda.get_device_name(0),
                    "vram_gb": round(torch.cuda.get_device_properties(0).total_memory / 1e9, 1)}
        return {"cuda": False, "name": "cpu"}
    except Exception:  # noqa: BLE001
        return {"cuda": False, "name": "no-torch"}


def _fit(width: int, height: int) -> tuple[int, int]:
    """Wan-Animate-2 outputs up to 720p; keep aspect, stay even-sized."""
    scale = min(MAX_W / max(1, width), MAX_H / max(1, height), 1.0)
    w, h = int(width * scale) // 2 * 2, int(height * scale) // 2 * 2
    return max(2, w), max(2, h)


def describe_prompt(character: str, style: str, shot: dict[str, Any]) -> str:
    """The official pipeline wants an appearance/background/viewpoint caption.

    Wan-Animate-2's docs are explicit that the prompt describes the *character
    and the frame*, not the action (the action comes from the driving video).
    """
    cam = shot.get("camera") or {}
    size = {"extreme_wide": "wide establishing view", "wide": "medium-wide view",
            "medium": "medium shot", "close": "close-up", "extreme_close": "tight close-up",
            "over_shoulder": "over-the-shoulder view"}.get(cam.get("shot_size", "medium"), "medium shot")
    return (f"Subject appearance: {character}, cel-shaded anime character, "
            f"{style} visual language, clean ink outlines. "
            f"Background: moonlit stone courtyard, night sky, drifting mist. "
            f"Viewpoint: {size}, cinematic 85mm framing.")


def plan(reference: Path, driving: Path, dest_mp4: Path, *, character: str,
         style: str, shot: dict[str, Any], fps: int = 24) -> dict[str, Any]:
    """Everything needed to run the model, computed without a GPU."""
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(reference) as im:
            w, h = im.size
    except Exception:  # noqa: BLE001
        w, h = 1280, 720
    out_w, out_h = _fit(w, h)
    frames = int(shot.get("frames") or round(float(shot.get("duration_s") or 2.0) * fps))
    segments = max(1, -(-frames // SEGMENT_FRAMES))
    return {
        "engine": SLUG,
        "model": WEIGHTS,
        "licence": LICENCE,
        "reference": str(reference),
        "driving_video": str(driving),
        "prompt": describe_prompt(character, style, shot),
        "width": out_w,
        "height": out_h,
        "fps": fps,
        "frames": frames,
        "segments": segments,
        "segment_frames": SEGMENT_FRAMES,
        "mode": "animation",
        "inference_steps": 40,
        "dest": str(dest_mp4),
        "created": time.time(),
    }


def _run_api(spec: dict[str, Any], timeout: int) -> dict[str, Any]:
    """POST the plan to a hosted Wan-Animate-2 endpoint and collect the video."""
    import urllib.request  # noqa: PLC0415

    payload = json.dumps(spec).encode()
    req = urllib.request.Request(f"{api_url()}/animate", data=payload,
                                headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        doc = json.loads(resp.read())
    if not doc.get("video_url"):
        raise RuntimeError(f"hosted endpoint returned no video_url: {doc}")
    dest = Path(spec["dest"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(doc["video_url"], timeout=timeout) as resp:
        dest.write_bytes(resp.read())
    return {"backend": "wan_animate_api", "output": str(dest), "remote": doc}


def _run_local(spec: dict[str, Any], timeout: int) -> dict[str, Any]:
    """Drive a local Wan2.2 checkout through its own CLI."""
    home = local_home()
    if home is None:
        raise RuntimeError("WAN_ANIMATE_HOME is not set")
    dest = Path(spec["dest"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "python", str(home / "generate.py"),
        "--task", "animate",
        "--model", spec["model"],
        "--reference", spec["reference"],
        "--driving", spec["driving_video"],
        "--prompt", spec["prompt"],
        "--size", f"{spec['width']}*{spec['height']}",
        "--frame_num", str(spec["frames"]),
        "--sample_steps", str(spec["inference_steps"]),
        "--save_file", str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"wan-animate failed: {proc.stderr[-800:]}")
    return {"backend": "wan_animate_local", "output": str(dest)}


def generate(reference: Path, driving: Path, dest_mp4: Path, *, character: str = "the hero",
             style: str = "Demon Slayer", shot: dict[str, Any] | None = None,
             fps: int = 24, timeout: int = 3600) -> dict[str, Any]:
    """Animate ``reference`` from ``driving``. Falls back to a plan, loudly."""
    shot = shot or {}
    spec = plan(reference, driving, dest_mp4, character=character, style=style,
                shot=shot, fps=fps)
    if not Path(driving).exists():
        return {"backend": "plan", "reason": "driving video missing", "plan": spec}
    state = available()
    if state["path"] == "api":
        try:
            out = _run_api(spec, timeout)
            return {**out, "plan": spec}
        except Exception as exc:  # noqa: BLE001
            return {"backend": "plan", "reason": f"api failed: {exc}", "plan": spec}
    if state["path"] == "local":
        try:
            out = _run_local(spec, timeout)
            return {**out, "plan": spec}
        except Exception as exc:  # noqa: BLE001
            return {"backend": "plan", "reason": f"local failed: {exc}", "plan": spec}
    return {"backend": "plan", "reason": state["detail"], "plan": spec}


def hosted_setup() -> dict[str, Any]:
    """What the owner must provide to run the real model — exact, no hand-waving."""
    return {
        "option_1_hosted": {
            "env": ["ANIMATE_API=https://<endpoint>"],
            "what": "أي خدمة تشغّل Wan2.2-Animate-2 وتقبل POST /animate بخطة JSON",
            "note": "مناسب إذا لم يكن عندك GPU؛ التكلفة على الاستدعاء",
        },
        "option_2_kaggle_or_cloud_gpu": {
            "env": ["WAN_ANIMATE_HOME=/path/to/Wan2.2"],
            "hardware": "14B: 8×A800 لـ720p، 2×A800 لـ480p. بطاقة T4 واحدة لا تكفي 14B.",
            "what": "استنسخ Wan2.2، حمّل الأوزان من HF، ثم شغّل generate.py --task animate",
            "note": "النسخة Distilled (10 خطوات) أنسب لميزانية GPU محدودة",
        },
        "option_3_comfyui": {
            "env": ["COMFYUI_URL=http://host:8188"],
            "what": "Wan-Animate-2 له عقد ComfyUI رسمية — استورد قالب animate وشغّله من الاستوديو",
        },
    }
