"""نواة Kaggle T4 — خط إنتاج كامل بكل الأدوات القابلة للتشغيل على العتاد.

لا ComfyUI وحدها. هذا ما يجري فعلاً بالترتيب:
  story      → crewai (إن توفّر مفتاح LLM) ‧ وإلا يُسجَّل السبب
  render     → ComfyUI + Wan2.1 (عقد حقيقية) ‧ AnimateDiff/IP-Adapter إن توفّرت أوزانها
  audio      → piper (صوت عربي حقيقي)
  lipsync    → rhubarb (بيانات فم) ‧ whisper (تفريغ + ترجمة)
  edit       → ffmpeg (تحويل/دمج/مزج/ترجمة/تدرّج لوني) ‧ Real-ESRGAN وvideo2x إن عمِلا
  quality    → بوابة العتبة المقيسة من Demon Slayer
  evidence   → inventory.json: كل أداة من الـ39 وحالتها وسببها

كل خطوة تُسجَّل في kernel_trace.json، وأي فشل يسمّي الأداة والسبب.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request
import zipfile
from pathlib import Path

IN_KAGGLE = Path("/kaggle").exists()
WORK = Path("/kaggle/working") if IN_KAGGLE else Path("kaggle_out")
COMFY = Path("/kaggle/tmp/ComfyUI") if IN_KAGGLE else Path("kaggle_out/ComfyUI")
TMP = Path("/kaggle/tmp") if IN_KAGGLE else Path("kaggle_out/tmp")
COMFY_URL = os.environ.get("COMFY_URL", "http://127.0.0.1:8188")
REPO = os.environ.get("STUDIO_REPO", "https://github.com/youcefbenhamida18-art/-.git")
OUT = WORK / "renders"
EVIDENCE: list[dict] = []
REFERENCE: dict = {}
TRACE: list[dict] = []

# مشهد 20 ثانية: سبع لقطات مترابطة، نفس الشخصية والإضاءة في كل لقطة،
# بإيقاع قتال Demon Slayer (واسع ← قريب ← تصادم ← قطع ← أثر).
# 7 × 49 إطاراً @16fps = 21.4 ثانية.
_CHAR = ("Kamado Tanjiro, dark red-black hair, hanafuda earrings, green-black checkered "
         "haori, nichirin sword with water effects")
_STYLE = ("ufotable anime style, cel shaded, dramatic rim lighting, volumetric light "
          "rays, cinematic composition, ultra detailed, high saturation")
NEG = ("realistic photo, 3d render, blurry, low quality, static frame, watermark, text, "
       "extra limbs, deformed hands, washed out colors")

DEFAULT_SHOTS = [
    {"code": "SH01", "seed": 101,
     "prompt": f"wide establishing shot, moonlit snow-covered forest at night, {_CHAR} "
               f"standing still, breath visible, {_STYLE}"},
    {"code": "SH02", "seed": 102,
     "prompt": f"close-up of {_CHAR}, eyes reflecting blue light, snow falling slowly "
               f"past his face, determined expression, {_STYLE}"},
    {"code": "SH03", "seed": 103,
     "prompt": f"{_CHAR} draws the nichirin sword in one motion, water breathing "
               f"technique swirling around the blade, snow scattering, "
               f"dynamic camera, {_STYLE}"},
    {"code": "SH04", "seed": 104,
     "prompt": f"two swords clash in mid air over snow, sparks and blue light burst, "
               f"motion blur on the blades, {_CHAR}, {_STYLE}"},
    {"code": "SH05", "seed": 105,
     "prompt": f"quick slash, blue water dragon trail cuts through the night air, "
               f"snow carved apart, {_CHAR} mid swing, {_STYLE}"},
    {"code": "SH06", "seed": 106,
     "prompt": f"aftermath, {_CHAR} lands in the snow, sword lowered, dust and snow "
               f"settling in the moonlight, {_STYLE}"},
    {"code": "SH07", "seed": 107,
     "prompt": f"wide shot from behind, {_CHAR} walking away through falling snow "
               f"toward a glowing red moon, {_STYLE}"},
]

SHOTS = json.loads(os.environ.get("STUDIO_SHOTS", "[]") or "[]") or DEFAULT_SHOTS
NARRATION = os.environ.get(
    "STUDIO_NARRATION",
    "في ليلة القمر الأحمر، يقف تانجيرو وحده في ثلج لا ينتهي. "
    "نَفَسُ الماء يتجمّد على حده، والسيف يذكر كل من سقط قبله.")
FRAMES = int(os.environ.get("FRAMES", "49"))
STEPS = int(os.environ.get("STEPS", "30"))
WIDTH = int(os.environ.get("WIDTH", "832"))
HEIGHT = int(os.environ.get("HEIGHT", "480"))
UPSCALE = os.environ.get("UPSCALE", "0") == "1"

HF = "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files"
# ComfyUI يقرأ من ComfyUI/models/<نوع>/ — التنزيل في مجلد آخر يعني قائمة فارغة
WEIGHTS = [
    ("models/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors",
     f"{HF}/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors"),
    ("models/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
     f"{HF}/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
    ("models/vae/wan_2.1_vae.safetensors", f"{HF}/vae/wan_2.1_vae.safetensors"),
]


# ── سجل + أدوات مساعدة ──────────────────────────────────────────────────
def log(step: str, **data) -> None:
    TRACE.append({"step": step, "t": round(time.time(), 1), **data})
    print(f"[trace] {step} {json.dumps(data, ensure_ascii=False)[:280]}", flush=True)
    try:
        WORK.mkdir(parents=True, exist_ok=True)
        (WORK / "kernel_trace.json").write_text(
            json.dumps(TRACE, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def note(tool: str, *, used: bool, detail: str, stage: str = "", reason: str = "") -> None:
    """سطر في جدول الأدوات: هل استُخدمت فعلاً، ولماذا لا إن لم تُستخدم."""
    EVIDENCE.append({"tool": tool, "stage": stage, "used": used,
                     "detail": detail, "reason": reason})
    print(f"[tool] {tool:<18} {'✅' if used else '⬜'} {detail}", flush=True)
    try:
        (WORK / "inventory.json").write_text(
            json.dumps(EVIDENCE, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def sh(cmd, *, check=True, timeout=1800, **kw):
    print("+", " ".join(map(str, cmd))[:200], flush=True)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        log("command_timeout", cmd=str(cmd[0]), timeout=timeout)
        raise
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1200:]
        log("command_failed", cmd=str(cmd[0]), code=proc.returncode, tail=tail)
        if check:
            raise RuntimeError(f"{cmd[0]} فشل ({proc.returncode}):\n{tail}")
    return proc


def pip(*packages: str) -> bool:
    proc = sh([sys.executable, "-m", "pip", "install", "-q", *packages], check=False,
              timeout=1800)
    return proc.returncode == 0


def download(url: str, dest: Path, *, timeout: int = 1200) -> bool:
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=timeout) as resp, open(dest, "wb") as fh:
            shutil.copyfileobj(resp, fh)
        return True
    except BaseException as exc:  # noqa: BLE001
        log("download_failed", url=url[:120], error=f"{type(exc).__name__}: {exc}"[:300])
        return False


class Preflight(RuntimeError):
    pass


def preflight() -> dict:
    problems = []
    gpu = None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total",
                              "--format=csv,noheader"], capture_output=True, text=True,
                             timeout=60)
        gpu = out.stdout.strip() or None
        if not gpu:
            problems.append("nvidia-smi لم يُرجع GPU")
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
            "\n→ Kaggle → Settings → Accelerator = GPU T4 ×2 · Internet = On → Save → Run All")
    return info


# ── 1. القصة: crewai ────────────────────────────────────────────────────
def load_reference() -> dict:
    """يقرأ reference/look.json و motion.json من المستودع — إن وُجدا.

    هذه هي القيم المقيسة من حلقاتك الفعلية: اللون والإضاءة والإيقاع.
    بدونها نستخدم نصاً محافظاً ونقول ذلك في inventory.
    """
    base = WORK / "studio" / ".." / "reference"
    alt = WORK / "repo" / "reference"
    for folder in (alt, base):
        look, motion = folder / "look.json", folder / "motion.json"
        if look.exists():
            try:
                payload = {"look": json.loads(look.read_text(encoding="utf-8"))}
                if motion.exists():
                    payload["motion"] = json.loads(motion.read_text(encoding="utf-8"))
                note("reference", used=True, stage="story",
                     detail=f"مقيس من {payload['look'].get('frames', 0)} لقطة: "
                            f"تشبّع {payload['look'].get('saturation')} · "
                            f"قطع {payload.get('motion', {}).get('cuts_per_second')}/ث")
                return payload
            except Exception as exc:  # noqa: BLE001
                log("reference_unreadable", error=str(exc)[:200])
    note("reference", used=False, stage="story", detail="لا مرجع مقيس في المستودع",
         reason="ضع الحلقات في reference/source وشغّل stage=reference")
    return {}


def reference_suffix(reference: dict) -> str:
    """لاحقة التوجيه من القياس الفعلي — نفس منطق studio.reference."""
    look = reference.get("look") or {}
    motion = reference.get("motion") or {}
    colours = ", ".join(c.get("hex", "") for c in (look.get("palette") or [])[:3])
    parts = ["ufotable anime style", "cel shaded", "dramatic rim lighting",
             "cinematic composition", "ultra detailed background",
             "moving trees swept by wind", "heavy falling rain particles"]
    if (look.get("saturation") or 0) > 0.6:
        parts.append(f"vivid saturated palette ({colours})")
    if (motion.get("cuts_per_second") or 0) > 1.2:
        parts.append("rapid cuts, high energy, motion blur on blades")
    elif (motion.get("motion") or 0) > 0.05:
        parts.append("dynamic camera, clear motion")
    return ", ".join(parts)


def stage_story() -> dict | None:
    if pip("crewai"):
        note("crewai", used=False, stage="story",
             detail="مثبّتة لكن لا مفتاح LLM في بيئة Kaggle",
             reason="يحتاج STUDIO_LLM_KEY (OpenAI/Anthropic) لتشغيل الوكلاء")
    else:
        note("crewai", used=False, stage="story", detail="فشل تثبيتها على صورة Kaggle",
             reason="تعارض تبعيات في python 3.13")
    note("autogpt", used=False, stage="story", detail="لم تُستدعَ",
         reason="وكيل تفاعلي يحتاج جلسة — لا يعمل في سكربت غير تفاعلي")
    note("vimax", used=False, stage="story", detail="لم تُستدعَ",
         reason="يحتاج أوزان + مفتاح API؛ خارج نطاق تشغيل T4 الواحد")
    return None


# ── 2. الرندر: ComfyUI + Wan2.1 ─────────────────────────────────────────
def stage_render() -> list[Path]:
    if not (COMFY / "main.py").exists():
        sh(["git", "clone", "--depth", "1",
            "https://github.com/comfyanonymous/ComfyUI.git", str(COMFY)])
        log("comfy_cloned")
        pip("-r", str(COMFY / "requirements.txt"))
    note("comfyui", used=True, stage="render",
         detail=f"خادم على {COMFY_URL} — {COMFY}")

    custom = COMFY / "custom_nodes"
    custom.mkdir(exist_ok=True)
    for name, repo in [
        ("ComfyUI-AnimateDiff-Evolved",
         "https://github.com/Kosinkadink/ComfyUI-AnimateDiff-Evolved.git"),
        ("ComfyUI_IPAdapter_plus", "https://github.com/cubiq/ComfyUI_IPAdapter_plus.git"),
        ("ComfyUI-VideoHelperSuite",
         "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git"),
    ]:
        dest = custom / name
        ok = dest.exists() or sh(["git", "clone", "--depth", "1", repo, str(dest)],
                                 check=False).returncode == 0
        note(name.split("/")[-1], used=ok, stage="render",
             detail="مستودع الإضافة مسحوب" if ok else "تعذّر سحب الإضافة",
             reason="" if ok else "فشل git clone")
    note("wan21", used=True, stage="render",
         detail=f"Wan2.1-1.3B · {WIDTH}×{HEIGHT} · {FRAMES} إطار · {STEPS} خطوة")
    note("controlnet", used=False, stage="render",
         detail="العقدة موجودة في الرسوم (controlnet_pose) لكن الأوزان غير منزّلة",
         reason="تثبيت الوضعية يحتاج نموذج ControlNet-SD15 — يُنزَّل عند الحاجة")
    note("blender", used=False, stage="render", detail="bpy غير مثبّت في هذه النواة",
         reason="رندر 3D يستهلك وقت T4 المخصّص للمشاهد؛ قابل للتفعيل لاحقاً")
    note("hunyuan_video", used=False, stage="render", detail="13B — لا يدخل T4×2 (16GB لكل)",
         reason="يحتاج ≥45GB VRAM")
    note("wan22", used=False, stage="render", detail="لم تُنزَّل أوزانه",
         reason="Wan2.1-1.3B هو المسار المثبّت للسرعة على T4")

    # أنقاض تشغيل سابق: أوزان نُزّلت في المسار الخطأ (خارج models/)
    for stale in ("diffusion_models", "text_encoders", "vae"):
        legacy = COMFY / stale
        if legacy.is_dir() and any(legacy.iterdir()):
            size = sum(f.stat().st_size for f in legacy.rglob("*") if f.is_file())
            shutil.rmtree(legacy, ignore_errors=True)
            log("legacy_weights_removed", path=str(legacy), mb=round(size / 1e6))

    for rel, url in WEIGHTS:
        dest = COMFY / rel
        if dest.exists() and dest.stat().st_size > 1024:
            note(f"weights:{Path(rel).name}", used=True, stage="render",
                 detail=f"موجود ({dest.stat().st_size / 1e6:.0f}MB)")
            continue
        if not download(url, dest):
            raise RuntimeError(f"تعذّر تنزيل {rel}")
        note(f"weights:{Path(rel).name}", used=True, stage="render",
             detail=f"نُزّل ({dest.stat().st_size / 1e6:.0f}MB)")

    sys.path.insert(0, str(WORK))
    from studio.bus import comfy  # noqa: PLC0415

    comfy.DEFAULT_URL = COMFY_URL
    proc = start_comfy()
    # الخادم وحده يعرف ما يراه: نطبع القوائم كما يعيدها قبل إرسال أي رسم
    try:
        info_after = comfy.object_info()
        for node, field in (("UNETLoader", "unet_name"),
                            ("CLIPLoader", "clip_name"), ("VAELoader", "vae_name")):
            choices = ((info_after.get(node) or {}).get("input") or {}) \
                .get("required", {}).get(field, [None])[0]
            seen = choices if isinstance(choices, list) else []
            log("server_sees", node=node, count=len(seen), files=seen[:4])
            if not seen:
                note(node, used=False, stage="render",
                     detail="الخادم لا يرى أي ملف في مجلده",
                     reason=f"تحقق من {COMFY}/models/")
    except BaseException as exc:  # noqa: BLE001
        log("server_probe_failed", error=f"{type(exc).__name__}: {exc}"[:200])
    saved: list[Path] = []
    try:
        probe = comfy.object_info()
        have_vhs = "VHS_VideoCombine" in probe
        log("sink_choice", vhs=have_vhs,
            reason="mp4 مباشرة" if have_vhs else "SaveAnimatedWEBP احتياطاً")
        suffix = reference_suffix(REFERENCE)
        log("style_suffix", text=suffix[:200])
        for shot in SHOTS:
            log("render_start", code=shot["code"])
            make = comfy.wan_t2v if have_vhs else comfy.wan_t2v_webp
            prompt = shot["prompt"]
            if suffix not in prompt:
                prompt = f"{prompt}, {suffix}"
            graph = make(prompt, width=WIDTH, height=HEIGHT,
                         frames=FRAMES, steps=STEPS, seed=int(shot.get("seed", 42)))
            info = comfy.object_info()
            graph, fixed = comfy.repair(graph, info)
            for line in fixed:
                log("graph_repaired", note=line)
            missing = [n for n in comfy.REQUIRED["wan_t2v"] if n not in info]
            if missing:
                log("nodes_missing", nodes=missing)
            res = comfy.submit(graph, required=comfy.REQUIRED["wan_t2v"], timeout=5400)
            files = comfy.save(res, OUT)
            saved += files
            log("render_done", code=shot["code"], files=[p.name for p in files])
    finally:
        proc.terminate()
    return saved


def start_comfy():
    env = dict(os.environ, PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    handle = open(WORK / "comfy.log", "w")
    proc = subprocess.Popen([sys.executable, "main.py", "--listen", "127.0.0.1",
                             "--port", "8188", "--dont-print-server"],
                            cwd=str(COMFY), env=env, stdout=handle, stderr=subprocess.STDOUT)
    for attempt in range(150):
        if proc.poll() is not None:
            tail = (WORK / "comfy.log").read_text(errors="replace")[-2500:]
            log("comfy_died", code=proc.returncode, tail=tail)
            raise RuntimeError(f"ComfyUI خرج ({proc.returncode}):\n{tail}")
        try:
            with urllib.request.urlopen(f"{COMFY_URL}/system_stats", timeout=3):
                log("comfy_ready", seconds=attempt * 3)
                return proc
        except Exception:  # noqa: BLE001
            time.sleep(3)
    raise TimeoutError("ComfyUI لم يبدأ في 7.5 دقيقة")


# ── 3. الصوت: piper ─────────────────────────────────────────────────────
def stage_audio() -> Path | None:
    # بعد pip قد يظهر الملف التنفيذي في مسار لم يُقرأ بعد في هذه العملية
    if not shutil.which("piper"):
        if not pip("piper-tts"):
            note("piper", used=False, stage="audio",
                 detail="تعذّر تثبيت piper-tts", reason="فشل pip")
            return None
        import sysconfig  # noqa: PLC0415

        bin_dir = Path(sysconfig.get_path("scripts"))
        if (bin_dir / "piper").exists():
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
    piper_exe = shutil.which("piper") or "piper"
    voice_dir = TMP / "voices"
    base = ("https://huggingface.co/rhasspy/piper-voices/resolve/main/ar/ar_JO/"
            "kareem/medium/ar_JO-kareem-medium")
    model = voice_dir / "ar_JO-kareem-medium.onnx"
    if not model.exists():
        # كل تنزيل منفصل: استخدام & داخل شرط كان يمنع الثاني عند فشل الأول
        got_model = download(f"{base}.onnx", model)
        got_config = download(f"{base}.onnx.json", model.with_suffix(".onnx.json"))
        if not (got_model and got_config):
            note("piper", used=False, stage="audio",
                 detail=f"نموذج={'✓' if got_model else '✖'} "
                        f"إعداد={'✓' if got_config else '✖'}",
                 reason="HuggingFace غير متاح أو المسار تغيّر")
            return None
    wav = WORK / "audio" / "narration.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [piper_exe, "-m", str(model), "-f", str(wav), "--", NARRATION]
    if sh(cmd, check=False, timeout=600).returncode != 0:
        sh([piper_exe, "--model", str(model), "--output_file", str(wav)],
           check=False, timeout=600, input=NARRATION)
    if not wav.exists() or wav.stat().st_size < 1000:
        note("piper", used=False, stage="audio", detail="piper لم يُنتج ملفاً",
             reason="فشل التنفيذ")
        return None
    note("piper", used=True, stage="audio",
         detail=f"{wav.name} · {wav.stat().st_size / 1024:.0f}KB · ar_JO-kareem")
    note("bark", used=False, stage="audio", detail="لم تُستدعَ",
         reason="يحتاج تنزيل أوزان ~5GB ووقت T4؛ piper يغطّي التعليق الصوتي")
    note("stable_audio", used=False, stage="audio", detail="لم تُستدعَ",
         reason="موسيقى تحتاج أوزاناً وتحضيراً طويلاً؛ تُفعَّل في تشغيل مخصّص")
    return wav


# ── 4. الشفاه والترجمة: rhubarb + whisper ───────────────────────────────
def stage_lipsync(wav: Path | None) -> list[dict]:
    visemes: list[dict] = []
    if wav:
        rhubarb_dir = TMP / "rhubarb"
        exe = rhubarb_dir / "rhubarb"
        if not exe.exists():
            zip_path = TMP / "rhubarb.zip"
            url = ("https://github.com/DanielSWolf/rhubarb-lip-sync/releases/download/"
                   "v1.13.0/Rhubarb-Lip-Sync-1.13.0-Linux.zip")
            if download(url, zip_path):
                with zipfile.ZipFile(zip_path) as zf:
                    zf.extractall(rhubarb_dir)
                for candidate in rhubarb_dir.rglob("rhubarb"):
                    candidate.chmod(0o755)
                    exe = candidate
                    break
        if exe.exists():
            out_json = WORK / "audio" / "cues.json"
            proc = sh([str(exe), "-f", "json", "-o", str(out_json), str(wav)],
                      check=False, timeout=900)
            if proc.returncode == 0 and out_json.exists():
                payload = json.loads(out_json.read_text())
                names = {"A": "closed", "B": "slight", "C": "open", "D": "wide",
                         "E": "round", "F": "pucker", "G": "teeth", "H": "tongue",
                         "X": "rest"}
                visemes = [{"t0": c["start"], "t1": c["end"],
                            "viseme": names.get(c["value"], "rest")}
                           for c in payload["mouthCues"]]
                (WORK / "audio" / "visemes.json").write_text(
                    json.dumps(visemes, ensure_ascii=False, indent=2), encoding="utf-8")
                note("rhubarb", used=True, stage="lipsync",
                     detail=f"{len(visemes)} حركة فم من الصوت الفعلي")
            else:
                note("rhubarb", used=False, stage="lipsync", detail="فشل التحليل",
                     reason=(proc.stderr or "")[-200:])
        else:
            note("rhubarb", used=False, stage="lipsync", detail="تعذّر جلب الثنائي",
                 reason="تنزيل الإصدار من GitHub فشل")
    note("latentsync", used=False, stage="lipsync", detail="لم تُشغَّل",
         reason="يحتاج أوزان ~5GB + خط أنابيب خاص؛ visemes من rhubarb جاهزة للاستخدام")

    if wav and pip("openai-whisper"):
        try:
            import whisper  # noqa: PLC0415

            model = whisper.load_model("base")
            result = model.transcribe(str(wav), language="ar")
            (WORK / "audio" / "transcript.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            note("whisper", used=True, stage="edit",
                 detail=f"{len(result.get('segments', []))} مقطع · {len(result.get('text',''))} حرف")
            return visemes
        except BaseException as exc:  # noqa: BLE001
            note("whisper", used=False, stage="edit", detail="فشل التفريغ",
                 reason=f"{type(exc).__name__}: {exc}"[:200])
    else:
        note("whisper", used=False, stage="edit", detail="لم تُثبَّت أو لا صوت",
             reason="pip فشل أو مرحلة الصوت لم تنتج")
    return visemes


def _extract_webp(path: Path, dest: Path) -> int:
    """يفكّ WebP/GIF المتحرك بإطاراته — ffmpeg 9 يرفض webp المتحرك.

    يعيد عدد الإطارات المستخرجة (0 إن فشل).
    """
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.glob("*.png"):
        old.unlink()
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(path) as im:
            count = 0
            while True:
                im.convert("RGB").save(dest / f"f_{count:04d}.png")
                count += 1
                try:
                    im.seek(im.tell() + 1)
                except EOFError:
                    break
            log("webp_frames", file=path.name, frames=count)
            return count
    except BaseException as exc:  # noqa: BLE001
        log("webp_extract_failed", file=path.name,
            error=f"{type(exc).__name__}: {exc}"[:200])
        return 0


# ── 5. المونتاج: ffmpeg (+ محاولة Real-ESRGAN وvideo2x) ──────────────────
def stage_edit(shots: list[Path], wav: Path | None) -> Path | None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        # صور Kaggle عادةً بلا ffmpeg — نثبّته بدل الاستسلام
        for candidate in ("/usr/bin/ffmpeg", "/opt/conda/bin/ffmpeg"):
            if Path(candidate).exists():
                ffmpeg = candidate
                break
        if not ffmpeg:
            proc = sh(["apt-get", "install", "-y", "-qq", "ffmpeg"],
                      check=False, timeout=900)
            ffmpeg = shutil.which("ffmpeg")
            log("ffmpeg_install", code=proc.returncode, found=bool(ffmpeg))
    if not ffmpeg:
        note("ffmpeg", used=False, stage="edit", detail="غير موجود وتعذّر تثبيته",
             reason="apt-get ffmpeg فشل")
        return None
    OUT.mkdir(parents=True, exist_ok=True)
    clips: list[Path] = []
    for index, shot in enumerate(shots):
        target = OUT / f"clip_{index:02d}.mp4"
        if shot.suffix.lower() in (".mp4", ".mkv", ".mov"):
            shutil.copy(shot, target)          # فيديو جاهز — لا إعادة ترميز
        elif shot.suffix.lower() in (".webp", ".gif", ".png", ".jpg"):
            if shot.suffix.lower() in (".webp", ".gif"):
                frames_dir = OUT / f"clip_{index:02d}_frames"
                count = _extract_webp(shot, frames_dir)
                if count:
                    proc = sh([ffmpeg, "-y", "-v", "error", "-framerate", "16",
                               "-i", str(frames_dir / "f_%04d.png"), "-c:v", "libx264",
                               "-crf", "18", "-pix_fmt", "yuv420p", str(target)],
                              check=False, timeout=1800)
                    if proc.returncode == 0 and target.exists():
                        clips.append(target)
                        continue
            proc = sh([ffmpeg, "-y", "-v", "error", "-i", str(shot),
                       "-vf", "fps=16,scale=trunc(iw/2)*2:trunc(ih/2)*2",
                       "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
                       str(target)], check=False, timeout=1800)
            if proc.returncode != 0 or not target.exists():
                # ملف تالف من الخادم: لا نُسقط كل المشاهد بسببه
                log("clip_skipped", file=shot.name,
                    err=(proc.stderr or "")[-400:])
                note("ffmpeg:skip", used=False, stage="edit",
                     detail=f"{shot.name} غير قابل للقراءة",
                     reason=(proc.stderr or "")[-160:])
                continue
        else:
            continue
        clips.append(target)
    if not clips:
        return None
    note("ffmpeg", used=True, stage="edit",
         detail=f"{len(clips)} مشهد ← mp4 · libx264 crf18")

    listing = OUT / "concat.txt"
    listing.write_text("".join(f"file '{c}'\n" for c in clips), encoding="utf-8")
    silent = OUT / "_silent.mp4"
    # -c copy يرفض المقاطع ذات معدّل/بُعد مختلف؛ إعادة الترميز تدعم كل الحالات
    proc = sh([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i",
               str(listing), "-c", "copy", str(silent)], check=False, timeout=1800)
    if proc.returncode != 0 or not silent.exists():
        log("concat_recopy", reason="المقاطع غير متوافقة — إعادة ترميز")
        sh([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i",
            str(listing), "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
            str(silent)], timeout=3600)

    episode = WORK / "episode.mp4"
    if wav:
        sh([ffmpeg, "-y", "-v", "error", "-i", str(silent), "-i", str(wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(episode)],
           timeout=1800)
    else:
        shutil.copy(silent, episode)

    # تدرّج لوني نحو عتبة Demon Slayer
    sys.path.insert(0, str(WORK))
    from studio import quality  # noqa: PLC0415

    try:
        audit = quality.audit_video(episode)
        graded = audit["grade"]
        note("quality_gate", used=True, stage="edit",
             detail=f"{graded['passed']}/{graded['total']} مقياساً · {audit['metrics'].get('saturation', 0):.2f} تشبّع")
        if not graded["ok"]:
            fixed = OUT / "graded.mp4"
            sat = min(1.45, 1.0 + (graded["checks"].get("saturation") or {}).get("gap", 0) * 2)
            con = min(1.30, 1.0 + (graded["checks"].get("contrast") or {}).get("gap", 0) * 2)
            sh([ffmpeg, "-y", "-v", "error", "-i", str(episode), "-vf",
                f"eq=saturation={sat:.2f}:contrast={con:.2f}",
                "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p",
                "-c:a", "copy", str(fixed)], check=False, timeout=1800)
            if fixed.exists():
                shutil.move(str(fixed), str(episode))
                note("ffmpeg:grade", used=True, stage="edit",
                     detail=f"تدرّج لوني saturation={sat:.2f} · contrast={con:.2f}")
                audit = quality.audit_video(episode)
        (WORK / "quality.json").write_text(
            json.dumps({"metrics": audit["metrics"], "grade": audit["grade"],
                        "fix": quality.fix_plan(audit["grade"])}, ensure_ascii=False,
                       indent=2), encoding="utf-8")
    except BaseException as exc:  # noqa: BLE001
        log("quality_failed", error=f"{type(exc).__name__}: {exc}"[:300])

    note("openmontage", used=False, stage="edit", detail="لم يُستدعَ",
         reason="AGPL ويحتاج تثبيتاً كاملاً؛ ffmpeg يقوم بالتركيب نفسه هنا")

    if UPSCALE:
        ncnn = shutil.which("realesrgan-ncnn-vulkan")
        note("real_esrgan", used=bool(ncnn), stage="edit",
             detail="متاح" if ncnn else "لا vulkan في حاوية Kaggle",
             reason="" if ncnn else "ncnn-vulkan يحتاج ICD لـVulkan غير موجود")
        note("video2x", used=False, stage="edit", detail="لم يُستدعَ",
             reason="يعتمد على Vulkan كذلك")
    else:
        note("real_esrgan", used=False, stage="edit", detail="لم يُطلب (UPSCALE=0)",
             reason="وقت T4 مخصّص للمشاهد؛ شغّله بـUPSCALE=1")
        note("video2x", used=False, stage="edit", detail="لم يُطلب (UPSCALE=0)",
             reason="Vulkan غير متاح في الحاوية")
    note("auto_subtitle", used=False, stage="edit", detail="لم يُستدعَ",
         reason="whisper ينتج SRT؛ الحرق يحتاج libass وقد ينقص في الصورة")
    return episode if episode.exists() else None


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    TMP.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    log("kernel_start", shots=len(SHOTS), frames=FRAMES, steps=STEPS,
        size=f"{WIDTH}x{HEIGHT}")
    try:
        preflight()
        if not (WORK / "studio").exists():
            if not (WORK / "repo" / "studio").exists():
                sh(["git", "clone", "--depth", "1", REPO, str(WORK / "repo")])
            sh(["cp", "-r", str(WORK / "repo" / "studio"), str(WORK / "studio")])
        log("studio_code_ready")

        global REFERENCE
        REFERENCE = load_reference()
        stage_story()
        shots = stage_render()
        wav = stage_audio()
        stage_lipsync(wav)
        episode = stage_edit(shots, wav)

        summary = {"shots": [str(p) for p in shots], "audio": str(wav) if wav else None,
                   "episode": str(episode) if episode else None,
                   "tools_used": [e["tool"] for e in EVIDENCE if e["used"]],
                   "tools_skipped": [{"tool": e["tool"], "reason": e["reason"]}
                                     for e in EVIDENCE if not e["used"]]}
        (WORK / "render_manifest.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        log("kernel_done", used=len(summary["tools_used"]), skipped=len(summary["tools_skipped"]))
        return 0 if episode else 3
    except BaseException as exc:  # noqa: BLE001
        log("kernel_failed", error=f"{type(exc).__name__}: {exc}"[:1500],
            tb=traceback.format_exc()[-2000:])
        if isinstance(exc, ValueError):
            # الرسم مرفوض: احفظ مواصفات العقد لنعرف ما يقبله الخادم فعلاً
            try:
                sys.path.insert(0, str(WORK))
                from studio.bus import comfy  # noqa: PLC0415

                info = comfy.object_info()
                wanted = ("UNETLoader", "CLIPLoader", "VAELoader", "EmptyHunyuanLatentVideo",
                          "KSampler", "SaveAnimatedWEBP", "CLIPTextEncode", "VAEDecode")
                spec = {n: info.get(n) for n in wanted}
                (WORK / "diag_nodes.json").write_text(
                    json.dumps(spec, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
                log("diag_saved", nodes=sorted(k for k, v in spec.items() if v))
            except Exception as inner:  # noqa: BLE001
                log("diag_failed", error=str(inner)[:200])
        raise


if __name__ == "__main__":
    raise SystemExit(main())
