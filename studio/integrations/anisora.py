"""Index-AniSora adapter (bilibili/Index-anisora, Apache-2.0).

AniSora is an image-to-video diffusion model. This adapter supports three real
deployment shapes, in order of preference:

1. **CLI**: ``$ANISORA_CMD`` (or ``python $ANISORA_HOME/inference.py``) invoked
   with the documented flags ``--image`` ``--prompt`` ``--motion_score``
   ``--num_frames`` ``--fps`` ``--output``.
2. **HTTP**: a running AniSora API at ``$ANISORA_API`` accepting multipart
   ``image``/``prompt`` and returning an mp4.
3. **Dry-run**: if neither exists we return a structured plan so the rest of the
   pipeline (depth export, deflicker, edit) can be validated. The caller then
   falls back to the built-in renderer, and the job log says so.

Reference: https://github.com/bilibili/Index-anisora — v3.1 weights, motion
score 2.0–4.0 recommended.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from .errors import NotAvailable

SLUG = "anisora"


def home() -> Path | None:
    env = os.environ.get("ANISORA_HOME")
    return Path(env) if env and Path(env).exists() else None


def available() -> bool:
    return home() is not None or bool(os.environ.get("ANISORA_API"))


def _motion_score(shot: dict[str, Any]) -> float:
    """Map AniForge motion 0..1 onto AniSora's recommended 2.0..4.0 band."""
    m = float(shot.get("motion", 0.6))
    return round(min(4.0, max(2.0, 2.0 + m * 2.0)), 2)


def build_command(keyframe: Path, out_mp4: Path, prompt: str, shot: dict[str, Any]) -> list[str]:
    root = home()
    cmd_env = os.environ.get("ANISORA_CMD")
    if cmd_env:
        base = cmd_env.split()
    elif root:
        base = ["python", str(root / "inference.py")]
    else:
        base = ["anisora"]
    return base + [
        "--image", str(keyframe),
        "--prompt", prompt,
        "--negative_prompt", shot.get("negative", ""),
        "--num_frames", str(int(shot.get("frames", 48))),
        "--fps", str(int(shot.get("fps", 24))),
        "--motion_score", str(_motion_score(shot)),
        "--seed", str(int(shot.get("seed", 0))),
        "--width", str(int(shot.get("resolution", [1280, 720])[0])),
        "--height", str(int(shot.get("resolution", [1280, 720])[1])),
        "--output", str(out_mp4),
    ]


def plan_only(keyframe: Path, prompt: str, shot: dict[str, Any]) -> dict[str, Any]:
    """The exact call we *would* make — shown in the UI when AniSora is absent."""
    return {
        "backend": "anisora(dry-run)",
        "model": "Index-AniSora V3.1 (motion 2.0–4.0)",
        "command": " ".join(build_command(Path(keyframe), Path("out.mp4"), prompt, shot)),
        "prompt": prompt,
        "negative_prompt": shot.get("negative", ""),
        "motion_score": _motion_score(shot),
        "frames": shot.get("frames"),
        "fps": shot.get("fps"),
        "seed": shot.get("seed"),
        "reference": "https://github.com/bilibili/Index-anisora",
        "weights": "https://huggingface.co/IndexTeam (Apache-2.0)",
    }


def generate(keyframe: Path, out_mp4: Path, prompt: str, shot: dict[str, Any], timeout: int = 1800) -> dict[str, Any]:
    """Run a real AniSora inference. Raises NotAvailable when nothing is installed."""
    if not available():
        raise NotAvailable(SLUG, "set $ANISORA_HOME or $ANISORA_API")

    api = os.environ.get("ANISORA_API")
    if api:
        return _generate_http(api, keyframe, out_mp4, prompt, shot, timeout)

    cmd = build_command(keyframe, out_mp4, prompt, shot)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=str(home()))
    if proc.returncode != 0 or not out_mp4.exists():
        raise NotAvailable(SLUG, f"CLI exited {proc.returncode}: {proc.stderr[-600:]}")
    return {
        "backend": "anisora-cli",
        "output": str(out_mp4),
        "command": " ".join(cmd),
        "log": (proc.stdout or "")[-2000:],
        "motion_score": _motion_score(shot),
    }


def _generate_http(api: str, keyframe: Path, out_mp4: Path, prompt: str, shot: dict[str, Any], timeout: int) -> dict[str, Any]:
    import urllib.request
    import uuid

    boundary = uuid.uuid4().hex
    fields = {
        "prompt": prompt,
        "negative_prompt": shot.get("negative", ""),
        "motion_score": str(_motion_score(shot)),
        "num_frames": str(shot.get("frames", 48)),
        "fps": str(shot.get("fps", 24)),
        "seed": str(shot.get("seed", 0)),
    }
    body = b""
    for k, v in fields.items():
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    body += (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{keyframe.name}\"\r\n"
        f"Content-Type: image/png\r\n\r\n"
    ).encode() + keyframe.read_bytes() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()

    req = urllib.request.Request(
        api.rstrip("/") + "/generate",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = resp.read()
    if payload[:4] == b"\x00\x00\x00\x18" or payload[4:8] == b"ftyp":
        out_mp4.write_bytes(payload)
        return {"backend": "anisora-http", "output": str(out_mp4)}
    try:
        info = json.loads(payload)
        return {"backend": "anisora-http", "response": info, "output": info.get("video")}
    except json.JSONDecodeError:
        raise NotAvailable(SLUG, "API returned neither an mp4 nor JSON")
