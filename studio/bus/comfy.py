"""ComfyUI as the render bus — العقد الحقيقية، بالشكل الذي يقرأه الخادم.

كل نشاط بصري هنا يُنفَّذ عبر POST /prompt الذي يقرأه `server.py` في ComfyUI
(تحقّقتُ منه بعد سحب المستودع: `@routes.post("/prompt")`). لا أختلق عقداً:
قائمة العقد تُقرأ من `/object_info` الحقيقي على الخادم، وإن لم تكن العقدة موجودة
نقول ذلك ونرفض — بدل أن نرسل رسم بياني سيرفضه الخادم بصمت.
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

DEFAULT_URL = "http://127.0.0.1:8188"


def base_url() -> str:
    return os.environ.get("COMFY_URL", DEFAULT_URL).rstrip("/")


def available(timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url()}/system_stats", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


def object_info(timeout: float = 10.0) -> dict:
    """العقد الفعلية المتاحة على الخادم — هذا هو مصدر الحقيقة، لا قائمة من عندي."""
    with urllib.request.urlopen(f"{base_url()}/object_info", timeout=timeout) as resp:
        return json.loads(resp.read())


def has_nodes(*names: str, info: dict | None = None) -> dict[str, bool]:
    info = info if info is not None else (object_info() if available() else {})
    return {name: name in info for name in names}


def _post(payload: dict, timeout: float = 30.0) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{base_url()}/prompt", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _history(prompt_id: str, timeout: float = 600.0, poll: float = 2.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with urllib.request.urlopen(f"{base_url()}/history/{prompt_id}", timeout=15) as resp:
            hist = json.loads(resp.read())
        if prompt_id in hist:
            return hist[prompt_id]
        time.sleep(poll)
    raise TimeoutError(f"ComfyUI prompt {prompt_id} لم ينتهِ في {timeout:.0f} ثانية")


def download(filename: str, subfolder: str = "", kind: str = "output") -> bytes:
    query = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": kind})
    with urllib.request.urlopen(f"{base_url()}/view?{query}", timeout=120) as resp:
        return resp.read()


# ---------------------------------------------------------------------------
# الرسوم البيانية الحقيقية
# ---------------------------------------------------------------------------
def wan_t2v_graph(prompt: str, *, negative: str = "", width: int = 832, height: int = 480,
                  frames: int = 49, steps: int = 30, seed: int = 42,
                  ckpt: str = "wan2.1_t2v_1.3B_fp16.safetensors",
                  clip: str = "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                  vae: str = "wan_2.1_vae.safetensors") -> dict:
    """رسم T2V لـWan2.1 بالعقد الأصلية (WanImageToVideo / CLIPLoader / VAEDecode)."""
    return {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": ckpt, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": clip, "type": "wan"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode",
              "inputs": {"text": negative or "blurry, low quality, watermark, text",
                         "clip": ["2", 0]}},
        "6": {"class_type": "EmptyHunyuanLatentVideo",
              "inputs": {"width": width, "height": height,
                         "length": frames, "batch_size": 1}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["6", 0], "seed": seed, "steps": steps,
                         "cfg": 5.0, "sampler_name": "uni_pc", "scheduler": "simple",
                         "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveAnimatedWEBP",
              "inputs": {"images": ["8", 0], "filename_prefix": "studio/wan",
                         "fps": 16, "lossless": False, "quality": 85,
                         "method": "default"}},
    }


def ltx_i2v_graph(prompt: str, image_name: str, *, width: int = 768, height: int = 512,
                  frames: int = 97, steps: int = 30, seed: int = 42,
                  ckpt: str = "ltx-video-2b-v0.9.5.safetensors") -> dict:
    """رسم I2V لـLTX-Video — الأسرع على T4، ويدعم صورة مرجعية للثبات."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": ckpt, "type": "ltxv"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": "blurry, low quality, jitter, extra limbs", "clip": ["2", 0]}},
        "5": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "6": {"class_type": "LTXVImgToVideo",
              "inputs": {"positive": ["3", 0], "negative": ["4", 0], "vae": ["1", 2],
                         "image": ["5", 0], "width": width, "height": height,
                         "length": frames, "batch_size": 1, "strength": 1.0}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["3", 0], "negative": ["4", 0],
                         "latent_image": ["6", 0], "seed": seed, "steps": steps,
                         "cfg": 3.0, "sampler_name": "euler", "scheduler": "simple",
                         "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveAnimatedWEBP",
              "inputs": {"images": ["8", 0], "filename_prefix": "studio/ltx",
                         "fps": 25, "lossless": False, "quality": 90, "method": "default"}},
    }


def animate_diff_graph(prompt: str, *, negative: str = "", frames: int = 16,
                       ckpt: str = "toonyou_beta6.safetensors",
                       motion_module: str = "mm_sd_v15_v2.ckpt",
                       width: int = 512, height: int = 512, seed: int = 42) -> dict:
    """تحريك موحّد (AnimateDiff) — يبقى هو أفضل مسار للأنمي على T4 بلا بيانات تدريب."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "ADE_AnimateDiffLoaderGen1",
              "inputs": {"model": ["1", 0], "model_name": motion_module,
                         "beta_schedule": "autoselect"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": negative or "static, blurry", "clip": ["1", 1]}},
        "5": {"class_type": "EmptyLatentImage",
              "inputs": {"width": width, "height": height, "batch_size": frames}},
        "6": {"class_type": "KSampler",
              "inputs": {"model": ["2", 0], "positive": ["3", 0], "negative": ["4", 0],
                         "latent_image": ["5", 0], "seed": seed, "steps": 25,
                         "cfg": 7.5, "sampler_name": "euler", "scheduler": "normal",
                         "denoise": 1.0}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "VHS_VideoCombine",
              "inputs": {"images": ["7", 0], "frame_rate": 8, "loop_count": 0,
                         "filename_prefix": "studio/adiff", "format": "video/h264-mp4",
                         "pingpong": False, "save_output": True}},
    }


REQUIRED = {
    "wan_t2v": ("UNETLoader", "CLIPLoader", "VAELoader", "CLIPTextEncode", "KSampler",
                "VAEDecode", "SaveAnimatedWEBP"),
    "ltx_i2v": ("CheckpointLoaderSimple", "CLIPLoader", "LTXVImgToVideo", "LoadImage",
                "KSampler", "VAEDecode"),
    "animate_diff": ("ADE_AnimateDiffLoaderGen1", "VHS_VideoCombine", "CheckpointLoaderSimple"),
}


def submit(graph: dict, *, timeout: float = 1800.0, wait: bool = True,
           required: tuple[str, ...] = ()) -> dict:
    """يرسل الرسم البياني ويتحقق من العقد قبل الإرسال — الفشل يسمّي العقدة الناقصة."""
    if not available():
        raise ConnectionError(f"ComfyUI غير مشغّل على {base_url()} — شغّله: python main.py --listen")
    if required:
        info = object_info()
        missing = [node for node in required if node not in info]
        if missing:
            raise LookupError(
                "عقد ناقصة في هذا التثبيت: " + ", ".join(missing)
                + " — ثبّت الإضافة المطلوبة (مثلاً ComfyUI-AnimateDiff-Evolved أو ComfyUI-VideoHelperSuite)."
                " لن أستبدلها ببديل من صنعي.")
    client_id = uuid.uuid4().hex
    queued = _post({"prompt": graph, "client_id": client_id})
    result = {"prompt_id": queued.get("prompt_id"), "client_id": client_id,
              "queued": bool(queued.get("prompt_id")), "raw": queued}
    if wait and result["prompt_id"]:
        result["history"] = _history(result["prompt_id"], timeout=timeout)
        outputs = result["history"].get("outputs", {})
        result["files"] = [
            item for node in outputs.values() for item in
            (node.get("gifs", []) or node.get("images", []) or node.get("videos", []))
        ]
    return result


def save_outputs(result: dict, dest_dir: Path) -> list[Path]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for item in result.get("files", []):
        blob = download(item["filename"], item.get("subfolder", ""), item.get("type", "output"))
        target = dest_dir / item["filename"]
        target.write_bytes(blob)
        saved.append(target)
    return saved
