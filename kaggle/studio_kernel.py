"""نواة Kaggle T4 — الرندر الحقيقي. ليست محاكاة.

1. تثبيت ComfyUI الرسمي + إضافاته (AnimateDiff / IP-Adapter / VideoHelperSuite)
2. تنزيل أوزان Wan2.1-1.3B (T4 = 16GB، لا تحمل 14B)
3. تشغيل ComfyUI على 127.0.0.1:8188
4. إرسال نفس الرسوم البيانية من studio/bus/comfy.py — كود واحد محلياً وسحابياً
5. كتابة المشاهد + بوابة الجودة في /kaggle/working
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

IN_KAGGLE = Path("/kaggle").exists()
WORK = Path("/kaggle/working") if IN_KAGGLE else Path("kaggle_out")
COMFY = Path("/kaggle/tmp/ComfyUI") if IN_KAGGLE else Path("kaggle_out/ComfyUI")
COMFY_URL = os.environ.get("COMFY_URL", "http://127.0.0.1:8188")

SHOTS = json.loads(os.environ.get("STUDIO_SHOTS", "[]")) or [
    {"code": "SH001", "prompt": "two swordsmen face off in falling snow at night, anime, "
                                "dramatic rim lighting, dynamic camera, high detail"},
]
FRAMES = int(os.environ.get("FRAMES", "49"))
STEPS = int(os.environ.get("STEPS", "25"))
WIDTH = int(os.environ.get("WIDTH", "832"))
HEIGHT = int(os.environ.get("HEIGHT", "480"))

HF = "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files"
WEIGHTS = [
    (COMFY / "models/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
     f"{HF}/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors"),
    (COMFY / "models/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
     f"{HF}/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
    (COMFY / "models/vae/wan_2.1_vae.safetensors", f"{HF}/vae/wan_2.1_vae.safetensors"),
]


def sh(cmd, **kw):
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, check=True, **kw)


def install() -> None:
    if not (COMFY / "main.py").exists():
        COMFY.parent.mkdir(parents=True, exist_ok=True)
        sh(["git", "clone", "--depth", "1",
            "https://github.com/comfyanonymous/ComfyUI.git", str(COMFY)])
        sh([sys.executable, "-m", "pip", "install", "-q", "-r", str(COMFY / "requirements.txt")])
    custom = COMFY / "custom_nodes"
    custom.mkdir(exist_ok=True)
    for name, repo in [
        ("ComfyUI-Manager", "https://github.com/ltdrdata/ComfyUI-Manager.git"),
        ("ComfyUI-AnimateDiff-Evolved", "https://github.com/Kosinkadink/ComfyUI-AnimateDiff-Evolved.git"),
        ("ComfyUI_IPAdapter_plus", "https://github.com/cubiq/ComfyUI_IPAdapter_plus.git"),
        ("ComfyUI-VideoHelperSuite", "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git"),
    ]:
        dest = custom / name
        if not dest.exists():
            try:
                sh(["git", "clone", "--depth", "1", repo, str(dest)])
            except subprocess.CalledProcessError as exc:
                print(f"  ⚠ {name}: {exc}", flush=True)
    sh([sys.executable, "-m", "pip", "install", "-q", "sentencepiece", "protobuf", "einops",
        "opencv-python-headless"])


def weights() -> None:
    for dest, url in WEIGHTS:
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"↓ {dest.name}", flush=True)
        urllib.request.urlretrieve(url, dest)  # noqa: S310


def start():
    env = dict(os.environ, PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    proc = subprocess.Popen([sys.executable, "main.py", "--listen", "127.0.0.1",
                             "--port", "8188", "--dont-print-server"],
                            cwd=str(COMFY), env=env,
                            stdout=open(WORK / "comfy.log", "w"), stderr=subprocess.STDOUT)
    for _ in range(120):
        try:
            with urllib.request.urlopen(f"{COMFY_URL}/system_stats", timeout=3):
                print("ComfyUI جاهز", flush=True)
                return proc
        except Exception:  # noqa: BLE001
            time.sleep(3)
    raise TimeoutError("ComfyUI لم يبدأ في 6 دقائق")


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    install()
    weights()
    # نستعمل كود المستودع نفسه: نستنسخه في working
    if not (WORK / "studio").exists():
        sh(["git", "clone", "--depth", "1", os.environ.get("STUDIO_REPO",
            "https://github.com/youcefbenhamida18-art/-.git"), str(WORK / "repo")])
        sh(["cp", "-r", str(WORK / "repo" / "studio"), str(WORK / "studio")])
    sys.path.insert(0, str(WORK))
    from studio.bus import comfy  # نفس الوحدة المستخدمة محلياً
    from studio import quality

    comfy.DEFAULT_URL = COMFY_URL
    proc = start()
    results = []
    try:
        for shot in SHOTS:
            graph = comfy.wan_t2v(shot["prompt"], width=WIDTH, height=HEIGHT,
                                  frames=FRAMES, steps=STEPS, seed=int(shot.get("seed", 42)))
            out = comfy.submit(graph, required=comfy.REQUIRED["wan_t2v"], timeout=3600)
            saved = comfy.save(out, WORK / "renders")
            row = {"code": shot["code"], "files": [str(p) for p in saved]}
            try:
                audit = quality.audit_video(saved[0]) if saved else None
                row["quality"] = audit["grade"] if audit else None
                row["fix"] = quality.fix_plan(audit["grade"]) if audit else []
            except Exception as exc:  # noqa: BLE001
                row["quality_error"] = str(exc)
            results.append(row)
            print(f"✅ {shot['code']}: {[p.name for p in saved]}", flush=True)
        (WORK / "render_manifest.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if results else 3
    finally:
        proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
