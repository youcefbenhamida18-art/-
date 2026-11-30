"""ComfyUI — ناقل الرندر. العقد كما يقرأها خادم ComfyUI فعلاً.

قبل الإرسال نتحقق من `/object_info` (العقد المتاحة على الخادم)، وإن نقصت عقدة
نرفض ونسمّي الإضافة المطلوبة — بدل إرسال رسم بياني يرفضه الخادم بصمت.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8188"


def base_url() -> str:
    return os.environ.get("COMFY_URL", DEFAULT_URL).rstrip("/")


def available(timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url()}/system_stats", timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def object_info(timeout: float = 15.0) -> dict:
    with urllib.request.urlopen(f"{base_url()}/object_info", timeout=timeout) as r:
        return json.loads(r.read())


NEGATIVE_ANIME = ("blurry, low quality, watermark, text, signature, extra limbs, "
                  "deformed hands, jpeg artifacts, static frame, still image")


# ---------------------------------------------------------------------------
# Wan 2.1 / 2.2 — T2V
# ---------------------------------------------------------------------------
def wan_t2v(prompt: str, *, width=832, height=480, frames=49, steps=30, seed=42,
            ckpt="wan2.1_t2v_1.3B_fp16.safetensors",
            clip="umt5_xxl_fp8_e4m3fn_scaled.safetensors",
            vae="wan_2.1_vae.safetensors", negative=NEGATIVE_ANIME) -> dict:
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ckpt, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip, "type": "wan"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["2", 0]}},
        "6": {"class_type": "EmptyHunyuanLatentVideo",
              "inputs": {"width": width, "height": height, "length": frames, "batch_size": 1}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["6", 0], "seed": seed, "steps": steps, "cfg": 5.0,
                         "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveAnimatedWEBP",
              "inputs": {"images": ["8", 0], "filename_prefix": "studio/wan", "fps": 16,
                         "lossless": False, "quality": 92, "method": "default"}},
    }


# ---------------------------------------------------------------------------
# AnimateDiff + IP-Adapter — ثبات الشخصية (السبب الحقيقي لوجود IP-Adapter)
# ---------------------------------------------------------------------------
def animatediff_ipadapter(prompt: str, *, character_image: str, frames=16, seed=42,
                          ckpt="toonyou_beta6.safetensors",
                          motion_module="mm_sd15_v3.safetensors",
                          ipadapter="ip-adapter-plus_sd15.safetensors",
                          clip_vision="CLIP-ViT-H-14-laion2B-s32B-b82K.safetensors",
                          width=512, height=512, fps=8, weight=0.75) -> dict:
    """الشخصية تأتي من صورة مرجعية (IP-Adapter) والحركة من AnimateDiff.

    هذا هو المسار الوحيد الذي يعطي «نفس الشخصية في كل مشهد» على T4 بلا تدريب.
    """
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "ADE_AnimateDiffLoaderGen1",
              "inputs": {"model": ["1", 0], "model_name": motion_module,
                         "beta_schedule": "autoselect"}},
        "3": {"class_type": "IPAdapterUnifiedLoader",
              "inputs": {"model": ["2", 0], "preset": "PLUS (high strength)"}},
        "4": {"class_type": "LoadImage", "inputs": {"image": character_image}},
        "5": {"class_type": "IPAdapter",
              "inputs": {"model": ["3", 0], "ipadapter": ["3", 1], "image": ["4", 0],
                         "weight": weight, "start_at": 0.0, "end_at": 1.0}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "7": {"class_type": "CLIPTextEncode",
              "inputs": {"text": NEGATIVE_ANIME, "clip": ["1", 1]}},
        "8": {"class_type": "EmptyLatentImage",
              "inputs": {"width": width, "height": height, "batch_size": frames}},
        "9": {"class_type": "KSampler",
              "inputs": {"model": ["5", 0], "positive": ["6", 0], "negative": ["7", 0],
                         "latent_image": ["8", 0], "seed": seed, "steps": 25, "cfg": 7.5,
                         "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0}},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["1", 2]}},
        "11": {"class_type": "VHS_VideoCombine",
               "inputs": {"images": ["10", 0], "frame_rate": fps, "loop_count": 0,
                          "filename_prefix": "studio/adiff", "format": "video/h264-mp4",
                          "pingpong": False, "save_output": True}},
    }


# ---------------------------------------------------------------------------
# ControlNet — تثبيت الوضعية من صورة مرجعية (خطوط/هيكل)
# ---------------------------------------------------------------------------
def controlnet_pose(prompt: str, *, pose_image: str, ckpt="toonyou_beta6.safetensors",
                    controlnet="control_v11p_sd15_openpose.pth", steps=28, seed=42,
                    width=512, height=768, negative=NEGATIVE_ANIME) -> dict:
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "ControlNetLoader", "inputs": {"control_net_name": controlnet}},
        "3": {"class_type": "LoadImage", "inputs": {"image": pose_image}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
        "6": {"class_type": "EmptyLatentImage",
              "inputs": {"width": width, "height": height, "batch_size": 1}},
        "7": {"class_type": "ControlNetApplyAdvanced",
              "inputs": {"positive": ["4", 0], "negative": ["5", 0], "control_net": ["2", 0],
                         "image": ["3", 0], "strength": 1.0, "start_percent": 0.0,
                         "end_percent": 0.85}},
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["7", 0], "negative": ["7", 1],
                         "latent_image": ["6", 0], "seed": seed, "steps": steps, "cfg": 7.0,
                         "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["1", 2]}},
        "10": {"class_type": "SaveImage",
               "inputs": {"images": ["9", 0], "filename_prefix": "studio/pose"}},
    }


# ---------------------------------------------------------------------------
# LTX-Video — الأسرع على T4، I2V لثبات الشخصية
# ---------------------------------------------------------------------------
def ltx_i2v(prompt: str, image_name: str, *, width=768, height=512, frames=97, steps=30,
            seed=42, ckpt="ltx-video-2b-v0.9.5.safetensors") -> dict:
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": ckpt, "type": "ltxv"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"text": "blurry, jitter, extra limbs", "clip": ["2", 0]}},
        "5": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "6": {"class_type": "LTXVImgToVideo",
              "inputs": {"positive": ["3", 0], "negative": ["4", 0], "vae": ["1", 2],
                         "image": ["5", 0], "width": width, "height": height,
                         "length": frames, "batch_size": 1, "strength": 1.0}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["3", 0], "negative": ["4", 0],
                         "latent_image": ["6", 0], "seed": seed, "steps": steps, "cfg": 3.0,
                         "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveAnimatedWEBP",
              "inputs": {"images": ["8", 0], "filename_prefix": "studio/ltx", "fps": 25,
                         "lossless": False, "quality": 90, "method": "default"}},
    }


GRAPHS = {
    "wan_t2v": wan_t2v,
    "animatediff_ipadapter": animatediff_ipadapter,
    "controlnet_pose": controlnet_pose,
    "ltx_i2v": ltx_i2v,
}

REQUIRED = {
    "wan_t2v": ("UNETLoader", "CLIPLoader", "VAELoader", "CLIPTextEncode", "KSampler",
                "VAEDecode", "SaveAnimatedWEBP"),
    "animatediff_ipadapter": ("ADE_AnimateDiffLoaderGen1", "IPAdapterUnifiedLoader", "IPAdapter",
                              "CheckpointLoaderSimple", "VHS_VideoCombine"),
    "controlnet_pose": ("ControlNetLoader", "ControlNetApplyAdvanced", "SaveImage"),
    "ltx_i2v": ("CheckpointLoaderSimple", "CLIPLoader", "LTXVImgToVideo", "LoadImage",
                "KSampler", "VAEDecode"),
}


def submit(graph: dict, *, wait=True, timeout=3600.0, required=()) -> dict:
    if not available():
        raise ConnectionError(
            f"ComfyUI غير مشغّل على {base_url()} — شغّله: python main.py --listen 0.0.0.0")
    if required:
        info = object_info()
        missing = [n for n in required if n not in info]
        if missing:
            raise LookupError(
                "عقد ناقصة: " + ", ".join(missing) +
                " — ثبّت الإضافة (ComfyUI-AnimateDiff-Evolved / ComfyUI_IPAdapter_plus / "
                "ComfyUI-VideoHelperSuite). لن أستبدلها ببديل مكتوب بيدي.")
    payload = {"prompt": graph, "client_id": uuid.uuid4().hex}
    req = urllib.request.Request(f"{base_url()}/prompt", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        queued = json.loads(r.read())
    result = {"prompt_id": queued.get("prompt_id"), "queued": bool(queued.get("prompt_id")),
              "raw": queued}
    if wait and result["prompt_id"]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            with urllib.request.urlopen(f"{base_url()}/history/{result['prompt_id']}",
                                        timeout=20) as r:
                hist = json.loads(r.read())
            if result["prompt_id"] in hist:
                out = hist[result["prompt_id"]].get("outputs", {})
                result["files"] = [item for node in out.values()
                                   for item in (node.get("gifs") or node.get("images")
                                                or node.get("videos") or [])]
                return result
            time.sleep(2)
        raise TimeoutError(f"prompt {result['prompt_id']} لم ينتهِ في {timeout:.0f}s")
    return result


def download(item: dict) -> bytes:
    q = urllib.parse.urlencode({"filename": item["filename"],
                                "subfolder": item.get("subfolder", ""),
                                "type": item.get("type", "output")})
    with urllib.request.urlopen(f"{base_url()}/view?{q}", timeout=180) as r:
        return r.read()


def save(result: dict, dest: Path) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    saved = []
    for item in result.get("files", []):
        target = dest / item["filename"]
        target.write_bytes(download(item))
        saved.append(target)
    return saved
