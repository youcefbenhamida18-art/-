"""رندر حقيقي على Kaggle T4 — نفس أدوات المستودع، لا محاكاة.

يُدفع هذا الملف كنواة Kaggle عبر API:
    python -m studio.cloud --kaggle-push --project X

ما يحدث هنا:
  1. تثبيت ComfyUI من مستودعه الرسمي (comfyanonymous/ComfyUI)
  2. تنزيل أوزان Wan2.1-**1.3B** (ليست 14B — T4 لا تحمل 14B)
  3. تشغيل ComfyUI على 127.0.0.1:8188
  4. إرسال رسوم T2V عبر studio.bus.comfy (نفس الكود المستخدم محلياً)
  5. كتابة المشاهد في /kaggle/working/renders ليُخرجها Kaggle كأثر
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

WORK = Path("/kaggle/working") if Path("/kaggle").exists() else Path("kaggle_out")
COMFY_DIR = Path("/kaggle/tmp/ComfyUI") if Path("/kaggle").exists() else Path("kaggle_out/ComfyUI")
COMFY_URL = "http://127.0.0.1:8188"

SHOTS = json.loads(os.environ.get("STUDIO_SHOTS", "[]")) or [
    {"code": "SH001", "prompt": "two swordsmen face each other in falling snow, night, anime, cinematic lighting"},
]


def sh(cmd: list[str], **kw) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def install_comfy() -> None:
    if (COMFY_DIR / "main.py").exists():
        return
    COMFY_DIR.parent.mkdir(parents=True, exist_ok=True)
    sh(["git", "clone", "--depth", "1", "https://github.com/comfyanonymous/ComfyUI.git", str(COMFY_DIR)])
    sh([sys.executable, "-m", "pip", "install", "-q", "-r", str(COMFY_DIR / "requirements.txt")])
    # Wan2.1 يحتاج هذه الحزمة الرسمية داخل ComfyUI
    sh([sys.executable, "-m", "pip", "install", "-q", "sentencepiece", "protobuf", "einops"])


def download_weights() -> None:
    models = COMFY_DIR / "models"
    targets = [
        (models / "diffusion_models" / "wan2.1_t2v_1.3B_fp16.safetensors",
         "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/"
         "split_files/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors"),
        (models / "text_encoders" / "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
         "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/"
         "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
        (models / "vae" / "wan_2.1_vae.safetensors",
         "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/"
         "split_files/vae/wan_2.1_vae.safetensors"),
    ]
    for dest, url in targets:
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"↓ {dest.name}", flush=True)
        urllib.request.urlretrieve(url, dest)  # noqa: S310 — رابط رسمي ثابت


def start_comfy() -> subprocess.Popen:
    env = dict(os.environ, PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    proc = subprocess.Popen(
        [sys.executable, "main.py", "--listen", "127.0.0.1", "--port", "8188", "--dont-print-server"],
        cwd=str(COMFY_DIR), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 300
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{COMFY_URL}/system_stats", timeout=3):
                print("ComfyUI جاهز", flush=True)
                return proc
        except Exception:  # noqa: BLE001
            time.sleep(3)
    raise TimeoutError("ComfyUI لم يبدأ في 5 دقائق")


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    install_comfy()
    download_weights()
    proc = start_comfy()
    try:
        sys.path.insert(0, str(WORK))
        from studio.bus import comfy  # نفس الوحدة التي تستخدمها بقية المراحل

        comfy.DEFAULT_URL = COMFY_URL
        results = []
        for shot in SHOTS:
            graph = comfy.wan_t2v_graph(shot["prompt"], frames=int(os.environ.get("FRAMES", 49)),
                                        steps=int(os.environ.get("STEPS", 25)),
                                        seed=int(shot.get("seed", 42)))
            res = comfy.submit(graph, required=comfy.REQUIRED["wan_t2v"], timeout=3600)
            saved = comfy.save_outputs(res, WORK / "renders")
            results.append({"shot": shot["code"], "files": [str(p) for p in saved]})
            print(f"✅ {shot['code']}: {[p.name for p in saved]}", flush=True)
        (WORK / "render_manifest.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if results else 3
    finally:
        proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
