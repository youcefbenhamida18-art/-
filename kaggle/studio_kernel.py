"""نواة Kaggle T4 — الرندر الحقيقي، مع تشخيص ذاتي يشرح كل فشل.

كل خطوة تُطبع قبلها، وتُسجَّل في `kernel_trace.json`. إن انهارت النواة — كما
حدث حقاً بعد 41 ثانية — يُعرف أي خطوة بالتحديد، بلا تخمين.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import traceback
import urllib.request
from pathlib import Path

IN_KAGGLE = Path("/kaggle").exists()
WORK = Path("/kaggle/working") if IN_KAGGLE else Path("kaggle_out")
COMFY = Path("/kaggle/tmp/ComfyUI") if IN_KAGGLE else Path("kaggle_out/ComfyUI")
COMFY_URL = os.environ.get("COMFY_URL", "http://127.0.0.1:8188")
REPO = os.environ.get("STUDIO_REPO", "https://github.com/youcefbenhamida18-art/-.git")

TRACE: list[dict] = []


def log(step: str, **data) -> None:
    row = {"step": step, "t": round(time.time() % 10000, 1), **data}
    TRACE.append(row)
    print(f"[trace] {step} {json.dumps(data, ensure_ascii=False)[:300]}", flush=True)
    try:
        WORK.mkdir(parents=True, exist_ok=True)
        (WORK / "kernel_trace.json").write_text(
            json.dumps(TRACE, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def sh(cmd, *, check=True, **kw):
    print("+", " ".join(map(str, cmd)), flush=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1500:]
        log("command_failed", cmd=str(cmd[0]), code=proc.returncode, tail=tail)
        if check:
            raise RuntimeError(f"{cmd[0]} فشل ({proc.returncode}):\n{tail}")
    return proc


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
    ("diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
     f"{HF}/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors"),
    ("text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
     f"{HF}/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
    ("vae/wan_2.1_vae.safetensors", f"{HF}/vae/wan_2.1_vae.safetensors"),
]


class Preflight(RuntimeError):
    """فشل ما قبل التشغيل: النواة نفسها لا تصلح للعمل."""


def preflight() -> dict:
    """يحسم فوراً: GPU موجود؟ الإنترنت يعمل؟ إن لا، لا معنى لأي خطوة تالية.

    الفشل الحقيقي: Kaggle شغّل النواة بـ«مسرع: لا أحد» وبلا شبكة، فسقط
    `git clone` بعد 38 ثانية برسالة شبكة لا تشرح أن المشكلة في الإعدادات.
    """
    problems = []
    gpu = None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total",
                              "--format=csv,noheader"], capture_output=True, text=True,
                             timeout=60)
        gpu = out.stdout.strip() or None
        if not gpu:
            problems.append("nvidia-smi لم يُرجع أي GPU")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"nvidia-smi غير موجود ({type(exc).__name__})")
    net = False
    try:
        urllib.request.urlopen("https://github.com", timeout=20).read(1)
        net = True
    except Exception as exc:  # noqa: BLE001
        problems.append(f"الشبكة محجوبة (github.com): {type(exc).__name__}")
    info = {"gpu": gpu, "internet": net, "problems": problems}
    log("preflight", **info)
    if problems:
        raise Preflight(
            "النواة لم تُشغَّل بالعتاد المطلوب: " + " · ".join(problems) +
            "\n→ على Kaggle: Settings (يمين) → Accelerator = GPU T4 ×2، و Internet = On،"
            " ثم Save ‏ثم Run All. ملف kernel-metadata.json وحده لا يكفي.")
    return info


def environment() -> None:
    """أول ما يجب أن يُعرف: هل نرى GPU؟ هل يوجد إنترنت؟ هل الأدوات موجودة؟"""
    info = {"cwd": os.getcwd(), "python": sys.version.split()[0],
            "in_kaggle": IN_KAGGLE, "gpu": None, "git": None, "disk": None}
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total",
                              "--format=csv,noheader"], capture_output=True, text=True,
                             timeout=60)
        info["gpu"] = out.stdout.strip() or None
        info["gpu_error"] = out.stderr.strip()[:300] or None
    except Exception as exc:  # noqa: BLE001
        info["gpu_error"] = f"{type(exc).__name__}: {exc}"
    try:
        info["git"] = subprocess.run(["git", "--version"], capture_output=True,
                                     text=True, timeout=30).stdout.strip()
    except Exception as exc:  # noqa: BLE001
        info["git"] = f"missing: {exc}"
    try:
        info["disk"] = subprocess.run(["df", "-h", "/kaggle"], capture_output=True,
                                      text=True, timeout=30).stdout.strip()[-200:]
    except Exception:  # noqa: BLE001
        pass
    try:
        import torch  # noqa: F401
        info["torch"] = True
    except Exception:  # noqa: BLE001
        info["torch"] = False
    log("environment", **info)


def install() -> None:
    if not (COMFY / "main.py").exists():
        COMFY.parent.mkdir(parents=True, exist_ok=True)
        sh(["git", "clone", "--depth", "1",
            "https://github.com/comfyanonymous/ComfyUI.git", str(COMFY)])
        log("comfy_cloned", path=str(COMFY))
        sh([sys.executable, "-m", "pip", "install", "-q", "-r", str(COMFY / "requirements.txt")])
        log("comfy_requirements_installed")
    custom = COMFY / "custom_nodes"
    custom.mkdir(exist_ok=True)
    for name, repo in [
        ("ComfyUI-AnimateDiff-Evolved", "https://github.com/Kosinkadink/ComfyUI-AnimateDiff-Evolved.git"),
        ("ComfyUI_IPAdapter_plus", "https://github.com/cubiq/ComfyUI_IPAdapter_plus.git"),
        ("ComfyUI-VideoHelperSuite", "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git"),
    ]:
        dest = custom / name
        if not dest.exists():
            proc = sh(["git", "clone", "--depth", "1", repo, str(dest)], check=False)
            log("custom_node", name=name, ok=proc.returncode == 0)
    sh([sys.executable, "-m", "pip", "install", "-q", "sentencepiece", "protobuf",
        "einops", "opencv-python-headless"], check=False)
    log("extras_installed")


def weights() -> None:
    for rel, url in WEIGHTS:
        dest = COMFY / rel
        if dest.exists() and dest.stat().st_size > 1024:
            log("weight_present", file=rel, mb=round(dest.stat().st_size / 1e6, 1))
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            log("weight_download_start", file=rel)
            urllib.request.urlretrieve(url, dest)  # noqa: S310
            log("weight_download_ok", file=rel, mb=round(dest.stat().st_size / 1e6, 1))
        except BaseException as exc:  # noqa: BLE001
            log("weight_download_failed", file=rel, error=f"{type(exc).__name__}: {exc}"[:400])
            raise


def start_comfy():
    env = dict(os.environ, PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    log_file = open(WORK / "comfy.log", "w")
    proc = subprocess.Popen([sys.executable, "main.py", "--listen", "127.0.0.1",
                             "--port", "8188", "--dont-print-server"],
                            cwd=str(COMFY), env=env, stdout=log_file, stderr=subprocess.STDOUT)
    for attempt in range(120):
        if proc.poll() is not None:
            tail = (WORK / "comfy.log").read_text(errors="replace")[-2000:]
            log("comfy_died", code=proc.returncode, tail=tail)
            raise RuntimeError(f"ComfyUI خرج برمز {proc.returncode}:\n{tail}")
        try:
            with urllib.request.urlopen(f"{COMFY_URL}/system_stats", timeout=3):
                log("comfy_ready", seconds=attempt * 3)
                return proc
        except Exception:  # noqa: BLE001
            time.sleep(3)
    tail = (WORK / "comfy.log").read_text(errors="replace")[-2000:]
    log("comfy_timeout", tail=tail)
    raise TimeoutError("ComfyUI لم يبدأ في 6 دقائق")


def studio_code() -> None:
    """نستخدم كود المستودع نفسه (رسوم ComfyUI + بوابة الجودة) لا نسخة منه."""
    target = WORK / "studio"
    if target.exists():
        log("studio_code_present")
        return
    src = WORK / "repo" / "studio"
    if not src.exists():
        sh(["git", "clone", "--depth", "1", REPO, str(WORK / "repo")])
        log("repo_cloned")
    sh(["cp", "-r", str(src), str(target)])
    log("studio_code_copied", files=len(list(target.rglob("*.py"))))


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    log("kernel_start", shots=len(SHOTS), frames=FRAMES, steps=STEPS)
    try:
        preflight()          # لا معنى لتثبيت أو تنزيل بلا GPU وشبكة
        environment()
        install()
        studio_code()
        weights()
        sys.path.insert(0, str(WORK))
        from studio.bus import comfy  # noqa: PLC0415
        from studio import quality  # noqa: PLC0415

        comfy.DEFAULT_URL = COMFY_URL
        proc = start_comfy()
        results = []
        try:
            for shot in SHOTS:
                log("render_start", code=shot["code"])
                graph = comfy.wan_t2v(shot["prompt"], width=WIDTH, height=HEIGHT,
                                      frames=FRAMES, steps=STEPS, seed=int(shot.get("seed", 42)))
                out = comfy.submit(graph, required=comfy.REQUIRED["wan_t2v"], timeout=5400)
                saved = comfy.save(out, WORK / "renders")
                log("render_done", code=shot["code"], files=[p.name for p in saved])
                row = {"code": shot["code"], "files": [str(p) for p in saved]}
                if saved:
                    try:
                        audit = quality.audit_video(saved[0])
                        row["quality"] = audit["grade"]
                        row["fix"] = quality.fix_plan(audit["grade"])
                        log("quality", code=shot["code"],
                            passed=audit["grade"]["passed"], total=audit["grade"]["total"])
                    except Exception as exc:  # noqa: BLE001
                        row["quality_error"] = f"{type(exc).__name__}: {exc}"
                results.append(row)
            (WORK / "render_manifest.json").write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            log("kernel_done", shots=len(results))
            return 0 if results else 3
        finally:
            proc.terminate()
    except BaseException as exc:  # noqa: BLE001
        log("kernel_failed", error=f"{type(exc).__name__}: {exc}"[:800],
            tb=traceback.format_exc()[-2500:])
        raise


if __name__ == "__main__":
    raise SystemExit(main())
