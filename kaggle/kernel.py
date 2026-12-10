"""نواة Kaggle: Wan 2.2 Image-to-Video على T4×2 — تُنتج مقاطع المنتج.

سبب إعادة الكتابة (بعد تشخيص، لا تخمين):
    • كان الرندر يعمل على **المهمة الافتراضية** في WanGP (نص «giant wooly
      mammoths») لأن النواة كانت تقرأ `kaggle/_push/queue.json` من نسخة
      المستودع، وهذا الملف المحفوظ في git هيكل فارغ بلا نص ولا صورة. WanGP
      يكمّل الفراغات بقيمه الافتراضية، فينجح الـdry-run ويفشل الرندر — خطأ
      أخضر لكنه فارغ.
    الحل: نقرأ `queue.json` الذي رُفع **مع النواة** (مجلد العمل)، ونرفض أي مهمة
    بلا نص أو بلا صورة بداية قبل أن نلمس GPU.
    • Kaggle 2026 يوفر torch 2.11 + cu130 جاهزاً وT4×2 بـ14.6GB لكل واحدة،
      فلا نعيد تثبيت torch.
    • لا symlink لـ`ckpts` (كان يسبب `FileExistsError` في تنزيل Hugging Face).

التشغيل: `wgp.py --process queue.zip --dry-run` أولاً، ثم التوليد الحقيقي.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from kaggle_secrets import UserSecretsClient

WORK = Path("/kaggle/working")
TMP = Path("/kaggle/tmp")
REPO_URL = "https://github.com/youcefbenhamida18-art/-.git"
REPO_BRANCH = "__REPO_BRANCH__"          # يحقنها product/kaggle_push.py
# المهام تُحقن في الكود نفسه (base64) — نُبلّغ عن الخطأ: قراءتها من ملف داخل
# النواة كانت تعتمد على مكان يضعه Kaggle، وقراءتها من المستودع أخذت نسخة git
# القديمة (هيكل فارغ) فصارت كل تشغيلاتنا ترندر المهمة الافتراضية.
MANIFEST_B64 = "__MANIFEST_B64__"
REPO = TMP / "repo"
ATTENTION = os.environ.get("WANGP_ATTENTION", "sdpa")

# سقف زمني للتوليد أقل من حد Kaggle (9 ساعات) وأقل من مهلة مهمة GitHub
# (330 دقيقة): تثبيت wanGP ~20 دقيقة + سحب المخرجات ~10، فيبقى للرندر 3 ساعات.
# مع نهاية الجلسة تُقتل العملية بلا نسخ المقاطع، لذا ننهي بأنفسنا نحتفظ بما أُنتج.
MAX_RUNTIME_S = int(os.environ.get("WANGP_RENDER_MAX_S", 3 * 3600))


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
    """نكلون الفرع الصحيح — نحتاجه لصورة المنتج فقط، لا للمهام."""
    if (REPO / "products" / "product.jpg").exists():
        return REPO
    shutil.rmtree(REPO, ignore_errors=True)
    sh(f"git clone --depth 1 --branch {REPO_BRANCH} {REPO_URL} {REPO}",
       timeout=1800)
    if not (REPO / "products" / "product.jpg").exists():
        listing = sh(f"ls -R {REPO}/products 2>&1 | head -10", check=False)
        raise RuntimeError(
            f"صورة المنتج غير موجودة بعد كلون الفرع {REPO_BRANCH}. "
            f"محتوى products/: {listing[:400]}")
    return REPO


def load_manifest() -> list:
    """المهام محقونة في الكود — لا ملف، لا نسخة مستودع قديمة.

    الخطأ الذي كلّفنا عدّة تشغيلات: كلنا كنا نقرأ `kaggle/_push/queue.json`
    من المستودع، وهو ملف محفوظ في git منذ أول مرة (هيكل بلا نص وبلا صورة).
    """
    raw = MANIFEST_B64
    if len(raw) < 20 or raw.startswith("__"):
        raise RuntimeError("المهام غير محقونة في النواة — أعد الدفع بـ"
                           "product.kaggle_push")
    try:
        manifest = json.loads(base64.b64decode(raw).decode("utf-8"))
    except Exception as exc:                              # noqa: BLE001
        raise RuntimeError(f"تعذّر فكّ المهام المحقونة: {exc}") from exc
    if not isinstance(manifest, list) or not manifest:
        raise RuntimeError("المهام المحقونة ليست قائمة")
    print(f"[queue] {len(manifest)} مهمة محقونة في النواة", flush=True)
    return manifest


def validate_manifest(manifest: list) -> list:
    """بوّابة: كل مهمة يجب أن تحمل نص المشهد وصورة المنتج.

    بدونها يكمل WanGP الفراغات بمهمته الافتراضية (ماموث) ويبدو كل شيء ناجحاً.
    """
    problems = []
    for task in manifest:
        params = task.get("params") or {}
        label = task.get("id", "?")
        if not str(params.get("prompt") or "").strip():
            problems.append(f"المهمة {label}: بلا prompt")
        image = params.get("image_start")
        if not isinstance(image, str) or not image.strip():
            problems.append(f"المهمة {label}: بلا image_start")
        if "S" not in str(params.get("image_prompt_type") or ""):
            problems.append(f"المهمة {label}: image_prompt_type بلا S")
    if problems:
        raise RuntimeError("مهام ناقصة — لن نحرق GPU على الافتراضي:\n"
                           + "\n".join(problems))
    return manifest


def install_wangp() -> Path:
    """يثبّت WanGP على /kaggle/tmp — قرص /kaggle/working صغير جداً."""
    root = TMP / "Wan2GP"
    if (root / "wgp.py").exists():
        print("[wan] موجود مسبقاً", flush=True)
        return root
    sh(f"git clone --depth 1 https://github.com/deepbeepmeep/Wan2GP.git {root}",
       timeout=1800)
    # بلا symlink: وصفات 2025 كانت تربط ckpts بـ/kaggle/tmp لأن /kaggle/working
    # صغير. نحن نثبّت في /kaggle/tmp أصلاً (مساحة أكبر)، والمجلد الحقيقي يعمل —
    # والرابط الرمزي كان يسبب [Errno 17] File exists في تنزيل Hugging Face.
    (root / "ckpts").mkdir(parents=True, exist_ok=True)
    # torch موجود في الصورة (2.11+cu130) — لا نعيد تثبيته
    sh(f"cd {root} && python -m pip install -q --no-input -r requirements.txt",
       timeout=3600)
    sh("python -m pip install -q --no-input imageio-ffmpeg", timeout=900)
    return root


def build_queue(manifest: list) -> Path:
    """يضمّن صورة المنتج داخل queue.zip (WanGP يفكّه ويقرأ المسارات)."""
    import zipfile  # noqa: PLC0415

    manifest = json.loads(json.dumps(manifest))          # نسخة لا نعدّل الأصل
    zip_path = WORK / "queue.zip"
    used = []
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
                    used.append(arc)
                    print(f"[queue] {key} ← {src.name} -> {arc}", flush=True)
        zf.writestr("queue.json",
                    json.dumps(manifest, ensure_ascii=False, indent=1))
    print(f"[queue] {zip_path} ({zip_path.stat().st_size // 1024} KB) — "
          f"{len(manifest)} مهمة، {len(used)} صورة", flush=True)
    return zip_path


def _wangp_base(queue: Path, out_dir: Path) -> list[str]:
    return [sys.executable, "wgp.py", "--process", str(queue),
            "--output-dir", str(out_dir), "--attention", ATTENTION,
            "--profile", "4", "--verbose", "2"]


def _run(root: Path, cmd: list[str], *, timeout: int,
         log_path: Path) -> tuple[int, str]:
    """يشغّل WanGP ويكتب كل مخرجاته إلى ملف (لا في الذاكرة) — ثم نقرأ الذيل.

    السبب: جلسة التوليد قد تبلغ ساعات، وحبس المخرجات في متغيّر يستهلك RAM
    ويُفقد كل شيء إن قُتلت العملية. الملف يبقى على القرص لننسخه للمخرجات.
    """
    env = os.environ.copy()
    env.update({"PYTHONUNBUFFERED": "1", "HF_HOME": str(TMP / "hf"),
                "HF_HUB_DISABLE_TELEMETRY": "1"})
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", encoding="utf-8", errors="replace") as handle:
        proc = subprocess.Popen(cmd, cwd=str(root), env=env, stdout=handle,
                                stderr=subprocess.STDOUT, text=True,
                                start_new_session=True)
        started = time.time()
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            print(f"[wan] تجاوز {timeout}s — ننهي العملية بأنفسنا ونحتفظ "
                  f"بما أُنتج", flush=True)
            os.killpg(proc.pid, 15)
            try:
                code = proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, 9)
                code = proc.wait(timeout=60)
            code = code or 124
    body = log_path.read_text(encoding="utf-8", errors="replace")
    print(f"[wan] {log_path.name}: {code} بعد "
          f"{round(time.time() - started)}s\n{body[-4000:]}", flush=True)
    return code, body


def _harvest(out_dir: Path, picked: Path, *, stop: threading.Event) -> None:
    """ينسخ كل مقطع يظهر أثناء الرندر — قبل انتهاء المهلة أو سقوط الجلسة."""
    seen: set[str] = set()
    picked.mkdir(parents=True, exist_ok=True)
    while not stop.wait(20):
        for vid in sorted(out_dir.rglob("*.mp4")):
            if vid.name in seen or vid.stat().st_size == 0:
                continue
            seen.add(vid.name)
            dst = picked / f"clip_{len(seen):02d}.mp4"
            try:
                shutil.copy2(vid, dst)
                print(f"[clip] {vid.name} → {dst.name}", flush=True)
            except Exception as exc:                      # noqa: BLE001
                print(f"[clip] فشل نسخ {vid}: {exc}", flush=True)


def run_generation(root: Path, queue: Path, out_dir: Path) -> dict:
    # المخرجات على /kaggle/tmp (مساحة أكبر)، ثم ننسخ المقاطع إلى working
    out_dir.mkdir(parents=True, exist_ok=True)
    picked = WORK / "clips"
    picked.mkdir(exist_ok=True)

    # 1) تحقق رخيص أولاً: صورة البداية + الإعدادات، بلا صرف GPU
    code, log = _run(root, [*_wangp_base(queue, out_dir), "--dry-run"],
                     timeout=1800, log_path=WORK / "dryrun.log")
    if code != 0:
        return {"stage": "dry_run_failed", "exit_code": code,
                "videos": [], "tail": log[-2500:]}

    # 2) التوليد الفعلي — والتقاط المقاطع أولاً بأول
    started = time.time()
    stop = threading.Event()
    watcher = threading.Thread(target=_harvest, args=(out_dir, picked),
                               kwargs={"stop": stop}, daemon=True)
    watcher.start()
    try:
        code, log = _run(root, _wangp_base(queue, out_dir),
                         timeout=MAX_RUNTIME_S, log_path=WORK / "wangp.log")
    finally:
        stop.set()
        watcher.join(timeout=60)

    videos = sorted(str(p) for p in picked.glob("*.mp4"))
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

        # المهام أولاً: لا نثبّت شيئاً قبل أن نتأكد أن لدينا إعلاناً حقيقياً
        manifest = validate_manifest(load_manifest())
        result["tasks"] = len(manifest)
        result["prompts"] = [str((t["params"].get("prompt") or ""))[:60]
                             for t in manifest]
        report({**result, "stage": "tasks"})

        root = install_wangp()
        result["wan_version"] = sh(f"cd {root} && git log -1 --format=%h").strip()
        report({**result, "stage": "installed"})

        queue = build_queue(manifest)
        result["render_cap_s"] = MAX_RUNTIME_S
        gen = run_generation(root, queue, TMP / "renders")
        result.update(gen)
        result["ok"] = gen.get("stage") == "done"

        # المقاطع نُسخت أثناء الرندر (run_generation) — هنا نُبلّغ فقط
        clips = sorted((WORK / "clips").glob("*.mp4"))
        result["clips"] = [p.name for p in clips]
        result["clips_mb"] = [round(p.stat().st_size / 2 ** 20, 1) for p in clips]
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
