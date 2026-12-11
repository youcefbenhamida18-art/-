"""يبني نواة Kaggle ويشغّلها، ثم يجلب النتيجة.

لماذا نواة Kaggle وليس مهمة GitHub Actions: Hydra/GPU متاحة هناك فقط 30 ساعة
أسبوعياً مجاناً على T4×2، والرندر الثقيل لا يصلح على runners.

الخطوات:
    1. يقرأ `products/brief.json` (وصف المنتج ومشاهده).
    2. يبني `queue.json` بصيغة WanGP: مهمة I2V لكل مشهد.
    3. يجهّز مجلد نواة (kernel.py + kernel-metadata.json + queue.json).
    4. `kaggle kernels push` → `kaggle kernels status` → `kaggle kernels output`.
    5. يمكن أيضاً تمرير `--local-only` لبناء الملفات دون رفع (اختبار).

كل فشل يرفع استثناءً بنص واضح: لا نجاح صامت.
"""

from __future__ import annotations

import json
import os

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "kaggle" / "_push"

# Wan 2.2 I2V 14B — مناسب لـT4×2 بعد التكميم، وهو ما يدعم اللهجة الحركية
# الواقعية للمنتج (دوران/اقتراب) بلا تشويه.
DEFAULTS = {
    "resolution": "832x480",       # 480p: أسرع، ثم نرفع الدقة في المونتاج
    # 49 إطاراً @16fps ≈ 3 ثوان لكل مقطع. كان 81 إطاراً/30 خطوة = ~5 ثوان،
    # وهو ثقيل جداً على T4 واحدة: ستة مقاطع قد تتجاوز ساعتين. الإعلان قصير
    # اللقطات أصلاً (crossfade 0.4s)، 3 ثوان تكفي للحركة بلا إطالة مملة.
    "video_length": 49,
    "num_inference_steps": 24,
    "guidance_scale": 3.5,
    "guidance2_scale": 3.5,
    "flow_shift": 5.0,
    "guidance_phases": 2,
    "switch_threshold": 900,
}


def build_queue(brief: dict, *, image_rel: str = "products/product.jpg",
                model_type: str = "i2v_2_2", extra: dict | None = None) -> list:
    """يحوّل المشاهد إلى مهام WanGP — كل مهمة صورة + نص حركة."""
    shots = brief.get("shots") or []
    if not shots:
        raise RuntimeError("الملف products/brief.json لا يحتوي مشاهد")
    tasks = []
    for i, shot in enumerate(shots, 1):
        params = {
            "model_type": model_type,
            "prompt": shot["prompt"],
            "negative_prompt": ("blurry, low quality, distorted product, "
                                "morphing, text artifacts, watermark"),
            "image_start": f"repo:{image_rel}",
            "video_length": int(shot.get("frames", DEFAULTS["video_length"])),
            "resolution": shot.get("resolution", DEFAULTS["resolution"]),
            "num_inference_steps": int(shot.get("steps",
                                                DEFAULTS["num_inference_steps"])),
            "guidance_scale": DEFAULTS["guidance_scale"],
            "guidance2_scale": DEFAULTS["guidance2_scale"],
            "guidance_phases": DEFAULTS["guidance_phases"],
            "switch_threshold": DEFAULTS["switch_threshold"],
            "flow_shift": shot.get("flow_shift", DEFAULTS["flow_shift"]),
            "seed": int(shot.get("seed", 10_000 + i)),
            "batch_size": 1,
            "image_mode": 0,
            # "S" = Start Image؛ بلا هذا الحرف يتجاهل WanGP الصورة ويصير t2v
            "image_prompt_type": "S",
            "video_prompt_type": "",
            "output_filename": shot.get("id", f"shot_{i:02d}"),
        }
        if extra:
            params.update(extra)
        tasks.append({"id": i, "params": params, "plugin_data": {}})
    return tasks


def inject(tasks: list, *, branch: str, source: str | None = None) -> str:
    """يحقن المهام داخل كود النواة نفسه — لا ملف منفصل.

    الدرس: النواة كانت تقرأ `queue.json` من المستودع، وهذا الملف القديم هيكل
    فارغ، فكان wanGP يكمل الفراغات بمهمته الافتراضية (ماموث) و«ينجح» الـdry-run
    على مهمة ليست إعلاننا. الآن المهام في الكود: لا مكان لنسخة قديمة.
    """
    import base64  # noqa: PLC0415

    if source is None:
        source = (ROOT / "kaggle" / "kernel.py").read_text(encoding="utf-8")
    blob = base64.b64encode(
        json.dumps(tasks, ensure_ascii=False).encode("utf-8")).decode("ascii")
    return (source.replace("__REPO_BRANCH__", branch)
                  .replace("__MANIFEST_B64__", blob))


def check_tasks(tasks: list, image_rel: str) -> None:
    """لا ندفع مهمة بلا نص أو بلا صورة: تلك مهمة wanGP الافتراضية لا إعلاننا."""
    problems = []
    for task in tasks:
        params = task.get("params") or {}
        if not str(params.get("prompt") or "").strip():
            problems.append(f"المهمة {task.get('id')}: بلا prompt")
        if not str(params.get("image_start") or "").startswith("repo:"):
            problems.append(f"المهمة {task.get('id')}: بلا صورة بداية")
        if "S" not in str(params.get("image_prompt_type") or ""):
            problems.append(f"المهمة {task.get('id')}: image_prompt_type بلا S")
    if problems:
        raise RuntimeError("مهام غير صالحة — لن نحرق GPU:\n" + "\n".join(problems))


def write_kernel(tasks: list, *, username: str, kernel_slug: str,
                 branch: str = "main", image_rel: str = "products/product.jpg",
                 shape: str = "NvidiaTeslaT4", timeout_s: int = 32_400) -> Path:
    WORK.mkdir(parents=True, exist_ok=True)
    check_tasks(tasks, image_rel)
    (WORK / "kernel.py").write_text(inject(tasks, branch=branch),
                                   encoding="utf-8")
    # لا نُبقي queue.json قديماً يجاور النواة: مصدر الالتباس السابق
    stale = WORK / "queue.json"
    if stale.exists():
        stale.unlink()
    name = f"{username}/{kernel_slug}"
    if len(name) > 50:
        raise RuntimeError(f"اسم النواة أطول من 50 محرفاً: {name}")
    meta = {
        "id": name,
        "title": "Product Ad Render",
        "code_file": "kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        # T4×2 هي الافتراضية. P100 تجربة: طابور مختلف عند نفاد T4.
        "machine_shape": shape,
        "enable_internet": True,
        "dataset_sources": [],
        "kernel_sources": [],
        "competition_sources": [],
        "docker_image_pinning_type": "latest",
    }
    (WORK / "kernel-metadata.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8")
    return WORK


def kaggle(*args: str, timeout: int = 900) -> str:
    # فحص مبكر: kaggle CLI يحتاج `six` وإلا يفشل بـModuleNotFoundError غامض
    probe = subprocess.run([sys.executable, "-c", "import kaggle"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        raise RuntimeError(
            "kaggle CLI غير قابل للاستيراد — ثبّت `six`:\n"
            + probe.stderr[-800:])
    cmd = [sys.executable, "-m", "kaggle", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        raise RuntimeError(f"kaggle {' '.join(args)} فشل:\n{out[-2500:]}")
    return out


def push(username: str, kernel_slug: str, tasks: list,
         branch: str = "main",
         image_rel: str = "products/product.jpg",
         shape: str = "NvidiaTeslaT4") -> str:
    write_kernel(tasks, username=username, kernel_slug=kernel_slug,
                 branch=branch, image_rel=image_rel, shape=shape)
    return kaggle("kernels", "push", "-p", str(WORK), timeout=1200)


def status(username: str, kernel_slug: str) -> str:
    return kaggle("kernels", "status", f"{username}/{kernel_slug}")


class KernelQueued(RuntimeError):
    """النواة لم تحصل على GPU: بقيت في الطابور حتى انتهت المهلة.

    حدث فعلاً: انتظرنا 290 دقيقة وكل الحالات `KernelWorkerStatus.QUEUED` — أي
    أن Kaggle لم يمنح الجهاز أصلاً. هذا ليس خطأً في برنامجنا، والانتظار ساعات
    عليه إهدار: نفشل بسرعة وبرسالة صريحة.
    """


def wait(username: str, kernel_slug: str, *, poll: int = 60,
         limit_s: int = 9 * 3600, queue_limit_s: int = 45 * 60) -> str:
    """ينتظر انتهاء النواة. يفصل بين «في الطابور» و«تعمل» — الأول يُفشل سريعاً."""
    started = time.time()
    deadline = started + limit_s
    running_since: float | None = None
    while time.time() < deadline:
        out = status(username, kernel_slug).strip().splitlines()[-1]
        print(out, flush=True)
        low = out.lower()
        if "complete" in low or "error" in low or "cancel" in low:
            return out
        if "running" in low or "started" in low:
            running_since = running_since or time.time()
        elif running_since is None and time.time() - started > queue_limit_s:
            raise KernelQueued(
                f"بقيت النواة في الطابور {round((time.time() - started) / 60)} "
                "دقيقة بلا GPU — الحصة الأسبوعية لـKaggle على الأرجح مستهلكة. "
                "لن ننتظر أكثر: نكمل بلا مقاطع AI ونعلن ذلك.")
        time.sleep(poll)
    raise RuntimeError(f"النواة تجاوزت مهلة الانتظار ({limit_s // 60} دقيقة)")


def fetch(username: str, kernel_slug: str, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    kaggle("kernels", "output", f"{username}/{kernel_slug}", "-p", str(dest))
    return dest


def report_queued(dest: Path, reason: str) -> None:
    """يكتب تقريراً صريحاً: الرندر لم يبدأ لسبب خارج الكود."""
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "report.json").write_text(json.dumps({
        "ok": False, "stage": "kaggle_queue_timeout", "reason": reason,
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    import argparse  # noqa: PLC0415

    ap = argparse.ArgumentParser()
    ap.add_argument("--brief", default="products/brief.json")
    ap.add_argument("--username", default=os.environ.get("KAGGLE_USERNAME", ""))
    ap.add_argument("--slug", default="product-ad-render")
    ap.add_argument("--image", default="products/product.jpg")
    ap.add_argument("--out", default="kaggle/_push")
    ap.add_argument("--wait", action="store_true", help="انتظر النتيجة")
    ap.add_argument("--timeout", type=int, default=9 * 3600)
    ap.add_argument("--branch", default=os.environ.get("GITHUB_HEAD_REF")
                    or os.environ.get("GITHUB_REF_NAME") or "main")
    ap.add_argument("--deadline-minutes", type=int, default=300,
                    help="أقصى انتظار قبل المتابعة بلا فيديو")
    ap.add_argument("--queue-minutes", type=int, default=45,
                    help="كم نصبر والنواة في الطابور بلا GPU")
    ap.add_argument("--shape", default="NvidiaTeslaT4",
                    choices=["NvidiaTeslaT4", "NvidiaTeslaP100"],)
    a = ap.parse_args()

    if not a.username:
        raise SystemExit("KAGGLE_USERNAME غير مضبوط — لا نستطيع رفع النواة")

    brief = json.loads(Path(a.brief).read_text(encoding="utf-8"))
    tasks = build_queue(brief, image_rel=a.image)
    print(f"{len(tasks)} مهمة I2V → {a.username}/{a.slug}", flush=True)

    work = write_kernel(tasks, username=a.username, kernel_slug=a.slug,
                        branch=a.branch, image_rel=a.image, shape=a.shape)

    # بوّابة قبل الرفع: نتحقق من الملف المبني نفسه (لا من الشيفرة المصدرية).
    # بدونها رندرت النواة سابقاً مهمة wanGP الافتراضية (ماموث) لأن ملف المهام
    # في المستودع كان هيكلاً فارغاً.
    from . import check_injected  # noqa: PLC0415

    problems = check_injected.check(check_injected.parse_kernel(
        work / "kernel.py"), expected=len(tasks))
    if problems:
        raise SystemExit("بوّابة الرندر رفضت المهام:\n" + "\n".join(problems))
    print(f"مجلد النواة: {work} (فرع {a.branch})", flush=True)
    print(push(a.username, a.slug, tasks, branch=a.branch,
               image_rel=a.image, shape=a.shape)[-1500:], flush=True)

    if not a.wait:
        return 0

    try:
        state = wait(a.username, a.slug, limit_s=a.deadline_minutes * 60,
                     queue_limit_s=a.queue_minutes * 60)
    except KernelQueued as exc:
        print(f"::error::{exc}", flush=True)
        report_queued(Path(a.out), str(exc))
        return 3
    except RuntimeError as exc:
        print(f"::warning::انتهت مهلة الانتظار ({exc}) — نكمل بلا فيديو AI.",
              flush=True)
        return 2
    print("الحالة النهائية:", state, flush=True)

    # اجلب المخرجات دائماً: حتى النواة الفاشلة تكتب report.json و kernel.log
    dest = Path(a.out)
    try:
        fetch(a.username, a.slug, dest)
    except Exception as exc:                              # noqa: BLE001
        print(f"::warning::تعذّر سحب مخرجات النواة: {exc}", flush=True)

    for name in ("report.json", "kernel.log"):
        for path in dest.rglob(name):
            body = path.read_text("utf-8", errors="replace")
            print(f"===== {name} =====", flush=True)
            print(body[-6000:], flush=True)
            break

    if "complete" not in state.lower():
        print(f"::warning::النواة لم تكتمل: {state}", flush=True)
        return 2

    dest = Path(a.out)
    fetch(a.username, a.slug, dest)
    clips = list(dest.rglob("clip_*.mp4"))
    print(f"مقاطع نزلت: {len(clips)}", flush=True)
    if not clips:
        report = dest / "report.json"
        detail = report.read_text("utf-8")[:2000] if report.exists() else "لا تقرير"
        raise SystemExit(f"لا مقاطع في مخرجات النواة.\n{detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
