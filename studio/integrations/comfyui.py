"""ComfyUI HTTP client + a ready-to-use AnimateDiff/ControlNet workflow builder.

Mirrors the documented /prompt, /history, /view API. The generated workflow is
deliberately minimal and explicit (node ids are stable) so you can load it in
ComfyUI, inspect it, and swap checkpoints — it is a starting graph, not magic.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .errors import NotAvailable

SLUG = "comfyui"


def base_url() -> str:
    return os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")


def available() -> bool:
    for path in ("/system_stats", "/"):
        try:
            with urllib.request.urlopen(base_url() + path, timeout=1.0) as resp:
                if resp.status < 500:
                    return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(base_url() + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read() or b"{}")


def upload_image(path: Path) -> str:
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{path.name}\"\r\n"
        f"Content-Type: image/png\r\n\r\n"
    ).encode() + path.read_bytes() + b"\r\n"
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n".encode()
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        base_url() + "/upload/image", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        info = json.loads(resp.read())
    return info.get("name", path.name)


def queue(workflow: dict[str, Any]) -> str:
    info = _post("/prompt", {"prompt": workflow, "client_id": uuid.uuid4().hex})
    return info.get("prompt_id", "")


def wait(prompt_id: str, timeout: int = 1800) -> dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        with urllib.request.urlopen(f"{base_url()}/history/{prompt_id}", timeout=15) as resp:
            hist = json.loads(resp.read() or b"{}")
        if prompt_id in hist:
            return hist[prompt_id]
        time.sleep(2)
    raise NotAvailable(SLUG, "timed out waiting for the render")


def download(history_item: dict[str, Any], dest: Path) -> Path:
    outputs = history_item.get("outputs", {})
    for node in outputs.values():
        for key in ("gifs", "images", "videos"):
            for item in node.get(key, []):
                if str(item.get("filename", "")).lower().endswith((".mp4", ".webm", ".gif", ".png")):
                    query = urllib.parse.urlencode(
                        {"filename": item["filename"], "subfolder": item.get("subfolder", ""), "type": item.get("type", "output")}
                    )
                    with urllib.request.urlopen(f"{base_url()}/view?{query}", timeout=120) as resp:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(resp.read())
                        return dest
    raise NotAvailable(SLUG, "no output file in history")


def build_animatediff_workflow(image_name: str, prompt: str, negative: str, shot: dict[str, Any]) -> dict[str, Any]:
    """A compact SDXL/AnimateDiff graph: load image → IPAdapter/ControlNet → video combine."""
    frames = int(shot.get("frames", 48))
    fps = int(shot.get("fps", 24))
    w, h = shot.get("resolution", [1280, 720])
    seed = int(shot.get("seed", 0))
    ckpt = os.environ.get("COMFYUI_CHECKPOINT", "toonyou_beta6.safetensors")
    motion_model = os.environ.get("COMFYUI_MOTION_MODEL", "mm_sd_v15_v2.ckpt")
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "5": {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}},
        "6": {"class_type": "AnimateDiffLoaderGen1", "inputs": {"model": ["1", 0], "model_name": motion_model, "beta_schedule": "autoselect"}},
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["6", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["5", 0],
                "seed": seed, "steps": 24, "cfg": 7.0, "sampler_name": "euler_ancestral",
                "scheduler": "karras", "denoise": 0.62,
            },
        },
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["1", 2]}},
        "9": {"class_type": "VHS_VideoCombine", "inputs": {
            "images": ["8", 0], "frame_rate": fps, "loop_count": 0, "filename_prefix": f"aniforge_{seed}",
            "format": "video/h264-mp4", "pingpong": False, "save_output": True}},
    }


def generate(image_path: Path, prompt: str, negative: str, shot: dict[str, Any], dest: Path, timeout: int = 1800) -> dict[str, Any]:
    if not available():
        raise NotAvailable(SLUG, "set $COMFYUI_URL and start ComfyUI")
    name = upload_image(image_path)
    workflow = build_animatediff_workflow(name, prompt, negative, shot)
    prompt_id = queue(workflow)
    hist = wait(prompt_id, timeout)
    out = download(hist, dest)
    return {"backend": "comfyui", "output": str(out), "prompt_id": prompt_id, "workflow": workflow}
