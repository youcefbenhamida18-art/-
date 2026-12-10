"""نواة Kaggle: Wan 2.2 Image-to-Video على T4×2 — تُنتج مقاطع المنتج.

ما تعلّمناه من التشغيل الأول (على الجهاز الحقيقي، لا بالتخمين):
    • Kaggle 2026 يوفر **torch 2.11 + cu130** جاهزاً وT4×2 بـ14.6GB لكل واحدة،
      فلا داعي لإعادة تثبيت torch (كان يستهلك 5–8 دقائق و2.5GB بلا فائدة).
    • WanGP الحالي يثبّت `numpy==2.1.2`؛ تقييد `numpy<2` من وصفات 2025 كان
      يكسره. لا نقيّده.
    • نسخة `main` من المستودع لا تحتوي ملفاتنا، فنكلون **الفرع الصحيح**
      (يُحقن وقت بناء النواة) ونتحقق من وجود queue.json فوراً.

التشغيل: `wgp.py --process queue.zip --dry-run` أولاً للتحقق، ثم التوليد.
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

from kaggle_secrets import UserSecretsClient

WORK = Path("/kaggle/working")
TMP = Path("/kaggle/tmp")
REPO_URL = "https://github.com/youcefbenhamida18-art/-.git"
REPO_BRANCH = "__REPO_BRANCH__"          # يحقنها product/kaggle_push.py
REPO = TMP / "repo"
ATTENTION = os.environ.get("WANGP_ATTENTION", "sdpa")

# نترك هامشاً قبل أن يقتل Kaggle الجلسة (9 ساعات تنفيذ كحد أقصى)
MAX_RUNTIME_S = 8 * 3600


class _Tee:
    """يكتب للشاشة وملف معاً: مخرجات النواة لا تعود إلينا إلا كملفات."""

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
    handle = open(WORK / "kernel.log", "a", buffering=1, encoding="utf-8",
                  errors="replace")
    sys.stdout = _Tee(sys.__stdout__, handle)
    sys.stderr = _Tee(sys.__stderr__, handle)


def sh(cmd: str, *, timeout: int = 3600, check: bool = True) -> str:
    print(f"+ {cmd}", flush=True)
    proc = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                          timeout=timeout)
    out = (proc.stdout or "") + (proc.stderr or "")
    print(out[-4000:], flush=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"فشل ({proc.returncode}): {cmd}\n{out[-2500:]}")
    return out


def report(payload: dict) -> None:
    (WORK / "report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT " + json.dumps(payload, ensure_ascii=False)[:3000], flush=True)


def _has_secret(client, name: str) -> bool:
    try:
        return bool(client.get_secret(name))
    except Exception:                                     # noqa: BLE001
        return False


def gpu_info() -> dict:
    import torch  # noqa: PLC0415

    info = {"torch": torch.__version__, "cuda": torch.cuda.is_available()}
    if info["cuda"]:
        n = torch.cuda.device_count()
        info["count"] = n
        info["names"] = [torch.cuda.get_device_name(i) for i in range(n)]
        info["vram_gb"] = [round(torch.cuda.get_device_properties(i).total_memory
                                 / 2 ** 30, 1) for i in range(n)]
    return info


def get_repo() -> Path:
    """نكلون الفرع الصحيح — وهذا سبب فشل التشغيل الأول."""
    if (REPO / "kaggle" / "_push" / "queue.json").exists():
        return REPO
    shutil.rmtree(REPO, ignore_errors=True)
    sh(f"git clone --depth 1 --branch {REPO_BRANCH} {REPO_URL} {REPO}",
       timeout=1800)
    queue = REPO / "kaggle" / "_push" / "queue.json"
    if not queue.exists():
        listing = sh(f"ls -R {REPO}/kaggle 2>&1 | head -20", check=False)
        raise RuntimeError(
            f"queue.json غير موجود بعد كلون الفرع {REPO_BRANCH}. "
            f"محتوى kaggle/: {listing[:400]}")
    return REPO


def install_wangp() -> Path:
    """يثبّت WanGP على /kaggle/tmp — قرص /kaggle/working صغير جداً."""
    root = TMP / "Wan2GP"
    if (root / "wgp.py").exists():
        print("[wan] موجود مسبقاً", flush=True)
        return root
    sh(f"git clone --depth 1 https://github.com/deepbeepmeep/Wan2GP.git {root}",
       timeout=1800)
    # بلا symlink: وصفات 2025 كانت تربط ckpts بـ/kaggle/tmp لأن /kaggle/working
    # صغير. نحن نثبّت في /kaggle/tmp أصلاً (مساحة أكبر) ونرندر هناك، فالمجلد
    # الحقيقي يعمل — والرابط الرمزي هو سبب FileExistsError الشهير.
    (root / "ckpts").mkdir(parents=True, exist_ok=True)
    # torch موجود في الصورة (2.11+cu130) — لا نعيد تثبيته
    sh(f"cd {root} && python -m pip install -q --no-input -r requirements.txt",
       timeout=3600)
    sh("python -m pip install -q --no-input imageio-ffmpeg", timeout=900)
    return root


def build_queue() -> Path:
    """يضمّن صورة المنتج داخل queue.zip (WanGP يفكّه ويقرأ المسارات)."""
    import zipfile  # noqa: PLC0415

    manifest = json.loads(
        (REPO / "kaggle" / "_push" / "queue.json").read_text("utf-8"))
    zip_path = WORK / "queue.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for task in manifest:
            params = task["params"]
            for key in ("image_start", "image_end", "image_refs"):
                val = params.get(key)
                if isinstance(val, str) and val.startswith("repo:"):
                    src = REPO / val.removeprefix("repo:")
                    if not src.exists():
                        raise RuntimeError(f"الصورة غير موجودة: {src}")
                    arc = f"img_{task['id']}_{key}{src.suffix}"
                    zf.write(src, arcname=arc)
                    params[key] = arc
        zf.writestr("queue.json",
                    json.dumps(manifest, ensure_ascii=False, indent=1))
    print(f"[queue] {zip_path} ({zip_path.stat().st_size // 1024} KB)",
          flush=True)
    return zip_path


def _wangp_base(root: Path, queue: Path, out_dir: Path) -> list[str]:
    return [sys.executable, "wgp.py", "--process", str(queue),
            "--output-dir", str(out_dir), "--attention", ATTENTION,
            "--profile", "4", "--verbose", "2"]


def _run(root: Path, cmd: list[str], *, timeout: int) -> tuple[int, str]:
    env = os.environ.copy()
    env.update({"PYTHONUNBUFFERED": "1", "HF_HOME": str(TMP / "hf"),
                "HF_HUB_DISABLE_TELEMETRY": "1"})
    proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True,
                          text=True, timeout=timeout)
    log = (proc.stdout or "") + "\n" + (proc.stderr or "")
    print(log[-6000:], flush=True)
    return proc.returncode, log


def run_generation(root: Path, queue: Path, out_dir: Path) -> dict:
    # المخرجات على /kaggle/tmp (مساحة أكبر)، ثم ننسخ المقاطع إلى working
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1) تحقق رخيص أولاً: صورة البداية + الإعدادات، بلا صرف GPU
    code, log = _run(root, [*_wangp_base(root, queue, out_dir), "--dry-run"],
                     timeout=1800)
    (WORK / "dryrun.log").write_text(log[-200_000:], encoding="utf-8")
    if code != 0:
        return {"stage": "dry_run_failed", "exit_code": code,
                "videos": [], "tail": log[-2500:]}

    # 2) التوليد الفعلي
    started = time.time()
    code, log = _run(root, _wangp_base(root, queue, out_dir),
                     timeout=MAX_RUNTIME_S)
    (WORK / "wangp.log").write_text(log[-400_000:], encoding="utf-8")
    videos = sorted(str(p) for p in out_dir.rglob("*.mp4"))
    return {"stage": "done" if code == 0 and videos else "generation_failed",
            "exit_code": code, "seconds": round(time.time() - started),
            "videos": videos, "tail": log[-3000:]}


def main() -> int:
    t0 = time.time()
    start_tee()
    result: dict = {"ok": False, "stage": "start", "branch": REPO_BRANCH}
    try:
        TMP.mkdir(parents=True, exist_ok=True)
        try:
            secrets = UserSecretsClient()
            result["secrets"] = {
                n: ("موجود" if _has_secret(secrets, n) else "غائب")
                for n in ("KAGGLE_USERNAME", "AZURE_SPEECH_KEY")}
        except Exception as exc:                          # noqa: BLE001
            result["secrets"] = {"error": f"{type(exc).__name__}: {exc}"[:160]}

        sh("apt-get -qq install -y ffmpeg >/dev/null 2>&1 || true",
           timeout=900, check=False)

        result["gpu"] = gpu_info()
        report({**result, "stage": "gpu"})

        get_repo()
        result["repo_head"] = sh(f"cd {REPO} && git log -1 --format=%h").strip()
        root = install_wangp()
        result["wan_version"] = sh(f"cd {root} && git log -1 --format=%h").strip()
        report({**result, "stage": "installed"})

        queue = build_queue()
        gen = run_generation(root, queue, TMP / "renders")
        result.update(gen)
        result["ok"] = gen.get("stage") == "done"

        picked = WORK / "clips"
        picked.mkdir(exist_ok=True)
        for i, vid in enumerate(gen.get("videos", []), 1):
            shutil.copy2(vid, picked / f"clip_{i:02d}.mp4")
        result["clips"] = sorted(p.name for p in picked.glob("*.mp4"))
        result["elapsed_s"] = round(time.time() - t0)
        report(result)
        return 0 if result["ok"] else 1
    except Exception as exc:                              # noqa: BLE001
        result.update({"ok": False, "stage": "exception",
                       "error": f"{type(exc).__name__}: {exc}",
                       "traceback": traceback.format_exc()[-3000:],
                       "elapsed_s": round(time.time() - t0)})
        report(result)
        return 1
    finally:
        # أبقِ حجماً معقولاً للمخرجات
        for big in (TMP / "hf",):
            shutil.rmtree(big, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
