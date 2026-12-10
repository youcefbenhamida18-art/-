"""نواة Kaggle: تُشغّل Wan 2.2 I2V على T4×2 وتُخرج مقاطع الفيديو.

كيف تُشغَّل: `kaggle/kaggle_push.py` يبني مجلد نواة فيه هذا الملف باسم
`kernel.py` + `kernel-metadata.json` + `queue.zip` (المهام مع صورة المنتج
مضمّنة) ثم `kaggle kernels push`. Kaggle يكلون المستودع ويرفع outputs.

لماذا headless وليس Gradio: واجهة Gradio تحتاج إنساناً ينقر، وروابط
`--share` تموت بانتهاء الجلسة. WanGP يوفّر `wgp.py --process queue.zip`
الذي ينفّذ نفس المهام بلا واجهة ويطبع تقدّماً نصياً — هذا ما نقرأه في السجل.

الحصص: جلسة Kaggle بحد أقصى 12 ساعة (9 ساعات تنفيذ + 20 دقيقة إعداد).
هذا السكربت يقيس الوقت بنفسه ويتوقف بأمان قبل النهاية، ويكتب تقريراً.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

from kaggle_secrets import UserSecretsClient  # متاح داخل نوى Kaggle فقط

WORK = Path("/kaggle/working")
TMP = Path("/kaggle/tmp")
# المستودع يُكلون داخل النواة نفسها (النواة سكربت واحد، لا مجلد مرافق).
REPO_URL = "https://github.com/youcefbenhamida18-art/-.git"
REPO = TMP / "repo"

# حصّتنا: نترك هامشاً للأمان قبل أن يقتل Kaggle الجلسة.
MAX_RUNTIME_S = 9 * 3600 - 900


class _Tee:
    """يكتب كل سطر إلى الشاشة وإلى ملف — Kaggle لا يعيد stdout مع المخرجات،
    فبلا هذا لا نعرف أين مات التثبيت."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for st in self.streams:
            try:
                st.write(text)
                st.flush()
            except Exception:                             # noqa: BLE001
                pass
        return len(text)

    def flush(self):
        for st in self.streams:
            try:
                st.flush()
            except Exception:                             # noqa: BLE001
                pass

    def __getattr__(self, name):
        return getattr(self.streams[0], name)


def start_tee() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    f = open(WORK / "kernel.log", "a", buffering=1, encoding="utf-8",
             errors="replace")
    sys.stdout = _Tee(sys.__stdout__, f)
    sys.stderr = _Tee(sys.__stderr__, f)


def sh(cmd: str, *, timeout: int = 3600, check: bool = True,
       cwd: Path | None = None) -> str:
    print(f"+ {cmd}", flush=True)
    proc = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                          timeout=timeout, cwd=str(cwd) if cwd else None)
    out = (proc.stdout or "") + (proc.stderr or "")
    print(out[-6000:], flush=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"فشل ({proc.returncode}): {cmd}\n{out[-3000:]}")
    return out


def report(payload: dict) -> None:
    """كل ما يحتاجه المستودع ليعرف ما جرى — يُرفع مع outputs النواة."""
    (WORK / "report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT " + json.dumps(payload, ensure_ascii=False)[:4000], flush=True)


def _has_secret(client, name: str) -> bool:
    try:
        return bool(client.get_secret(name))
    except Exception:                                     # noqa: BLE001
        return False


def gpu_info() -> dict:
    import torch  # noqa: PLC0415

    info = {"torch": torch.__version__, "cuda": torch.cuda.is_available(),
            "count": torch.cuda.device_count()}
    if info["cuda"]:
        info["names"] = [torch.cuda.get_device_name(i)
                         for i in range(info["count"])]
        info["vram_gb"] = [round(torch.cuda.get_device_properties(i).total_memory
                                 / 2 ** 30, 1) for i in range(info["count"])]
        info["bf16"] = torch.cuda.is_bf16_supported()
    return info


def install_wangp() -> Path:
    """يثبّت WanGP على /kaggle/tmp (قرص /kaggle/working صغير جداً)."""
    root = TMP / "Wan2GP"
    if (root / "wgp.py").exists():
        print("[wan] موجود مسبقاً", flush=True)
        return root
    sh(f"git clone --depth 1 https://github.com/deepbeepmeep/Wan2GP.git {root}",
       timeout=1800)
    # حصّة صغيرة خارج /kaggle/tmp — الأوزان الثقيلة والأرشيفات تذهب هناك
    (root / "ckpts").mkdir(exist_ok=True)
    sh(f"rm -rf {root}/ckpts && ln -s {TMP}/ckpts {root}/ckpts")

    # نفس وصفة WanGP-Kaggle (T4×2): torch 2.6 + cu126، triton<3.3، numpy<2
    sh("pip install -q --no-input torch==2.6.0 torchvision==0.21.0 "
       "torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu126",
       timeout=3600)
    sh("pip install -q --no-input 'triton<3.3' 'numpy<2' "
       "sageattention==1.0.6 || true", timeout=3600, check=False)
    sh(f"cd {root} && pip install -q --no-input -r requirements.txt", timeout=3600)
    # الترقيات يجب ألا تُرجع numpy 2 أو torch آخر
    sh("pip install -q --no-input 'numpy<2' 'triton<3.3'", timeout=1800)
    return root


def patch_local_dir(root: Path) -> None:
    """إصلاح FileExistsError الشهير على Kaggle: ckpts رابط رمزي، فيجب realpath."""
    target = root / "mmgp" / "download.py"
    if not target.exists():
        print("[patch] download.py غير موجود — لا شيء لنصلحه", flush=True)
        return
    src = target.read_text(encoding="utf-8")
    if "os.path.realpath" in src:
        print("[patch] مطبَّق مسبقاً", flush=True)
        return
    for old in ("local_dir = targetRoot",
                "local_dir=targetRoot"):
        if old in src:
            src = src.replace(old, old.replace("targetRoot",
                                               "os.path.realpath(targetRoot)"))
            target.write_text(src, encoding="utf-8")
            print(f"[patch] {old} → realpath", flush=True)
            return
    print("[patch] لم أجد النمط — أتجاهل", flush=True)


def build_queue(root: Path) -> Path:
    """يبني queue.zip من queue.json الذي كتبه المستودع. الصور تُضمَّن."""
    import zipfile  # noqa: PLC0415

    manifest = json.loads((REPO / "kaggle" / "queue.json").read_text("utf-8"))
    assets = {}
    for task in manifest:
        params = task["params"]
        for key in ("image_start", "image_end", "image_refs"):
            val = params.get(key)
            if not isinstance(val, str) or not val:
                continue
            if val.startswith("repo:"):
                rel = val.removeprefix("repo:")
                assets[val] = REPO / rel
    zip_path = WORK / "queue.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for task in manifest:
            params = task["params"]
            for key in ("image_start", "image_end", "image_refs"):
                val = params.get(key)
                if isinstance(val, str) and val in assets:
                    arc = f"task{task['id']}_{key}{assets[val].suffix}"
                    zf.write(assets[val], arcname=arc)
                    params[key] = arc
        zf.writestr("queue.json", json.dumps(manifest, ensure_ascii=False,
                                            indent=1))
    return zip_path


def run_generation(root: Path, queue: Path, out_dir: Path) -> dict:
    """يشغّل WanGP headless. يعيد ما نجح وما فشل."""
    out_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "PYTHONUNBUFFERED": "1",
        "HF_HOME": str(TMP / "hf"),
        "HF_HUB_ENABLE_HF_TRANSFER": "0",
        "WANGP_ATTENTION": os.environ.get("WANGP_ATTENTION", "sage"),
    })
    cmd = [
        sys.executable, "wgp.py",
        "--process", str(queue),
        "--output-dir", str(out_dir),
        "--attention", env["WANGP_ATTENTION"],
        "--profile", "4",
        "--quantize-transformer", "True",
        "--verbose", "2",
    ]
    started = time.time()
    proc = subprocess.run(cmd, cwd=str(root), env=env,
                          capture_output=True, text=True,
                          timeout=MAX_RUNTIME_S)
    log = (proc.stdout or "") + "\n" + (proc.stderr or "")
    (WORK / "wangp.log").write_text(log[-400_000:], encoding="utf-8")
    print(log[-8000:], flush=True)
    videos = sorted(str(p) for p in out_dir.rglob("*.mp4"))
    return {"exit_code": proc.returncode, "seconds": round(time.time() - started),
            "videos": videos, "tail": log[-2500:]}


def main() -> int:
    t0 = time.time()
    start_tee()
    result: dict = {"ok": False, "stage": "start"}
    try:
        TMP.mkdir(parents=True, exist_ok=True)
        sh("apt-get -qq update && apt-get -qq install -y ffmpeg libgl1-mesa-glx "
           "libglib2.0-0 >/dev/null 2>&1 || true", timeout=1200, check=False)
        sh("pip install -q --no-input imageio-ffmpeg", timeout=900)

        # استنساخ المستودع: منه يأتي queue.json وصورة المنتج
        if not (REPO / "kaggle" / "queue.json").exists():
            sh(f"git clone --depth 1 {REPO_URL} {REPO}", timeout=1800)
        result["repo_head"] = sh(f"cd {REPO} && git log -1 --format=%h",
                                 check=False).strip()[:12]

        try:
            secrets = UserSecretsClient()
            names = ["KAGGLE_USERNAME", "KAGGLE_API_TOKEN", "AZURE_SPEECH_KEY",
                     "AZURE_SPEECH_REGION", "GEMINI_API_KEY"]
            result["secrets"] = {
                n: (f"موجود ({len(secrets.get_secret(n))} حرفاً)"
                    if _has_secret(secrets, n) else "غائب") for n in names}
        except Exception as exc:                          # noqa: BLE001
            result["secrets"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}

        result["gpu"] = gpu_info()
        report({**result, "stage": "gpu"})

        root = install_wangp()
        patch_local_dir(root)
        result["wan_version"] = sh(f"cd {root} && git log -1 --format=%h",
                                   check=False).strip()[:12]

        queue = build_queue(root)
        result["stage"] = "generating"
        report({**result})

        gen = run_generation(root, queue, WORK / "renders")
        result["generation"] = gen
        result["ok"] = len(gen["videos"]) > 0 and gen["exit_code"] == 0
        result["stage"] = "done" if result["ok"] else "generation_failed"

        # اجمع المقاطع في مكان ثابت يعرفه المستودع عند سحب outputs النواة
        picked = WORK / "clips"
        picked.mkdir(exist_ok=True)
        for i, vid in enumerate(gen["videos"], 1):
            shutil.copy2(vid, picked / f"clip_{i:02d}.mp4")
        result["clips"] = sorted(p.name for p in picked.glob("*.mp4"))
        result["elapsed_s"] = round(time.time() - t0)
        report(result)
        return 0 if result["ok"] else 1
    except Exception as exc:                              # noqa: BLE001
        result.update({"ok": False, "stage": "exception",
                       "error": f"{type(exc).__name__}: {exc}",
                       "traceback": traceback.format_exc()[-4000:],
                       "elapsed_s": round(time.time() - t0)})
        report(result)
        return 1


if __name__ == "__main__":
    sys.exit(main())
