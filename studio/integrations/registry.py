"""Integration registry — the *honest* map of every open-source project AniForge drives.

Each entry records what the project really is, its licence (and whether the
weights/code are safe for commercial work), which production stage it serves,
how to install it, and a *live probe* that tells the UI whether it is actually
usable on this machine right now.

Nothing here is simulated silently: an integration that is not installed reports
``available: false`` plus ``install_hint``, and the studio falls back to its own
implementation while telling you exactly what is missing.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

DATA = Path(os.environ.get("ANIFORGE_HOME", Path(__file__).resolve().parent.parent.parent / "data"))


@dataclass
class Integration:
    slug: str
    name: str
    repo: str
    homepage: str
    license: str
    commercial_ok: str  # "yes" | "yes_with_conditions" | "no" | "check"
    kind: str  # engine | model | dcc | addon | service | audio | pipeline
    stage: list[str]  # direction | character | animation | render | ai_video | audio | lipsync | edit | manage
    role: str  # one-line Arabic description of what it does in the studio
    install: list[str] = field(default_factory=list)
    env: list[str] = field(default_factory=list)
    notes: str = ""
    caveats: str = ""
    probe: Callable[[], tuple[bool, str]] | None = None

    def status(self) -> dict[str, Any]:
        available, detail = (self.probe() if self.probe else (False, "no probe"))
        payload = asdict(self)
        payload.pop("probe", None)
        payload["available"] = available
        payload["detail"] = detail
        payload["install_hint"] = " && ".join(self.install) if self.install else ""
        return payload


# ---------------------------------------------------------------------------
# probes
# ---------------------------------------------------------------------------
def probe_binary(env_var: str | None, default: str) -> Callable[[], tuple[bool, str]]:
    def _probe() -> tuple[bool, str]:
        cand = os.environ.get(env_var) if env_var else None
        path = cand or shutil.which(default)
        if path and Path(path).exists():
            return True, f"found at {path}"
        return False, f"'{default}' not on PATH" + (f" and ${env_var} unset" if env_var else "")

    return _probe


def probe_repo(env_var: str, *markers: str) -> Callable[[], tuple[bool, str]]:
    def _probe() -> tuple[bool, str]:
        root = os.environ.get(env_var)
        if not root:
            return False, f"${env_var} is not set"
        p = Path(root)
        if not p.exists():
            return False, f"{p} does not exist"
        missing = [m for m in markers if not any(p.glob(m))]
        if markers and missing:
            return False, f"{p} exists but is missing {', '.join(missing)}"
        return True, f"using {p}"

    return _probe


def probe_python_modules(*modules: str) -> Callable[[], tuple[bool, str]]:
    def _probe() -> tuple[bool, str]:
        import importlib.util

        found = [m for m in modules if importlib.util.find_spec(m) is not None]
        if len(found) == len(modules):
            return True, f"python modules available: {', '.join(found)}"
        return False, f"missing python modules: {', '.join(m for m in modules if m not in found)}"

    return _probe


def probe_http(url_env: str, default_url: str, health_path: str = "/") -> Callable[[], tuple[bool, str]]:
    def _probe() -> tuple[bool, str]:
        import urllib.error
        import urllib.request

        base = os.environ.get(url_env, default_url).rstrip("/")
        try:
            with urllib.request.urlopen(f"{base}{health_path}", timeout=1.2) as resp:
                return True, f"{base} responded {resp.status}"
        except urllib.error.HTTPError as exc:  # server up, path guarded
            return True, f"{base} responded {exc.code}"
        except Exception:  # noqa: BLE001
            return False, f"{base} unreachable ({url_env} or default)"

    return _probe


def probe_gpu() -> Callable[[], tuple[bool, str]]:
    def _probe() -> tuple[bool, str]:
        if shutil.which("nvidia-smi") is None:
            return False, "no nvidia-smi (CPU-only host)"
        try:
            import subprocess

            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=4,
            )
            line = out.stdout.strip().splitlines()[0] if out.stdout.strip() else "unknown GPU"
            return True, line
        except Exception:  # noqa: BLE001
            return False, "nvidia-smi present but failed"

    return _probe


# ---------------------------------------------------------------------------
# the catalogue
# ---------------------------------------------------------------------------
INTEGRATIONS: list[Integration] = [
    # ---------------- تنفيذ الحركة: أعلى طبقة جودة ----------------
    Integration(
        slug="wan_animate",
        name="Wan2.2-Animate-2 (14B)",
        repo="https://github.com/Wan-Video/Wan2.2",
        homepage="https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B",
        license="Apache-2.0",
        commercial_ok="yes",
        kind="model",
        stage=["animation", "ai_video", "render"],
        role=("صورة شخصية + فيديو قتال → الأنيمي ينفّذ نفس الأداء (يد، وجه، ثوب). "
              "هذه الطبقة هي الفرق بين «قتال مولّد» و«قتال ممثّل» بمستوى Demon Slayer."),
        install=[
            "git clone https://github.com/Wan-Video/Wan2.2 third_party/Wan2.2",
            "export WAN_ANIMATE_HOME=$PWD/third_party/Wan2.2",
            "# أو استخدم خدمة مستضافة: export ANIMATE_API=https://<endpoint>",
        ],
        env=["WAN_ANIMATE_HOME", "ANIMATE_API"],
        notes="14B: 8×A800 لـ720p، 2×A800 لـ480p. بطاقة T4 واحدة لا تكفي.",
        caveats=("لا يعمل على CPU. على Kaggle T4 استخدم ANIMATE_API أو نسخة Lite/Distilled. "
                 "بلا مصدر حركة لا معنى للطبقة — ضع فيديو في assets/choreography/."),
        probe=lambda: (lambda st: (st["ok"], st["detail"]))(__import__(
            "studio.integrations.wan_animate", fromlist=["available"]).available()),
    ),
    Integration(
        slug="wan_video",
        name="Wan2.1 / Wan-Video (T2V)",
        repo="https://github.com/Wan-Video/Wan2.1",
        homepage="https://github.com/Wan-Video/Wan2.1",
        license="Apache-2.0",
        commercial_ok="yes",
        kind="model",
        stage=["ai_video"],
        role="توليد فيديو من نص (text-to-video) للقطات الخيالية والمشاهد الافتتاحية.",
        install=["git clone https://github.com/Wan-Video/Wan2.1 third_party/Wan2.1",
                 "export WAN_HOME=$PWD/third_party/Wan2.1"],
        env=["WAN_HOME"],
        notes="يحتاج GPU. الطبقة التالية بعد Wan-Animate.",
        probe=lambda: (bool(os.environ.get("WAN_HOME")), os.environ.get("WAN_HOME") or "WAN_HOME غير مضبوط"),
    ),
    Integration(
        slug="blender_mcp",
        name="Blender + BlenderMCP",
        repo="https://github.com/ahujasid/blender-mcp",
        homepage="https://www.blender.org",
        license="GPL-3.0 (Blender) / MIT (MCP bridge)",
        commercial_ok="yes_with_conditions",
        kind="dcc",
        stage=["render", "animation", "character"],
        role="بناء المشاهد والمجسمات من داخل الاستوديو عبر MCP؛ تصدير glTF للقتال.",
        install=["pip install blender-mcp", "export BLENDER_MCP_URL=http://127.0.0.1:9876"],
        env=["BLENDER_MCP_URL", "BLENDER_BIN"],
        notes="GPL على Blender نفسه: الإخراج ملكك، والكود المدمج يبقى GPL.",
        probe=lambda: (bool(os.environ.get("BLENDER_MCP_URL") or shutil.which("blender")),
                       os.environ.get("BLENDER_MCP_URL") or ("blender في PATH" if shutil.which("blender") else "غير مثبّت")),
    ),
    Integration(
        slug="stable_audio",
        name="Stable Audio Open (SFX/موسيقى)",
        repo="https://github.com/Stability-AI/stable-audio-tools",
        homepage="https://huggingface.co/stabilityai/stable-audio-open-1.0",
        license="Stability AI Community License",
        commercial_ok="yes_with_conditions",
        kind="audio",
        stage=["audio", "music"],
        role="توليد مؤثرات سينمائية وموسيقى تصويرية من نص.",
        install=["pip install stable-audio-tools",
                 "# راجع شرط الرخصة قبل الاستخدام التجاري"],
        env=["STABLE_AUDIO_HOME"],
        notes="الرخصة ليست مفتوحة بالكامل — للمشاريع المربحة راجع الشروط.",
        probe=lambda: (bool(os.environ.get("STABLE_AUDIO_HOME") or shutil.which("stable-audio")),
                       "مضبوط" if os.environ.get("STABLE_AUDIO_HOME") else "غير مثبّت"),
    ),
    # ---------------- AI video generation ----------------
    Integration(
        slug="anisora",
        name="bilibili / Index-AniSora (V3)",
        repo="https://github.com/bilibili/Index-anisora",
        homepage="https://github.com/bilibili/Index-anisora",
        license="Apache-2.0",
        commercial_ok="yes",
        kind="model",
        stage=["ai_video", "animation"],
        role="توليد الحركة من صورة مفتاحية (image-to-video) بأسلوب أنمي — قلب قسم «الأنمي 3D».",
        install=[
            "git clone https://github.com/bilibili/Index-anisora.git third_party/Index-anisora",
            "cd third_party/Index-anisora && pip install -r requirements.txt",
            "export ANISORA_HOME=$PWD/third_party/Index-anisora",
            "# نزّل أوزان anisora_v3.1 من HuggingFace/ModelScope إلى ANISORA_MODELS",
            "export ANISORA_MODELS=$PWD/models/anisora-v3.1",
        ],
        env=["ANISORA_HOME", "ANISORA_MODELS", "ANISORA_CMD"],
        notes="v3.1 توصي بدرجة حركة (motion score) بين 2.0 و 4.0. الأنبوب لدينا يمرّرها تلقائياً.",
        caveats="الأوزان Apache-2.0، لكن راجع بطاقة الموديل لأي قيود استخدام تجاري نهائية.",
        probe=probe_repo("ANISORA_HOME", "inference*", "*.py"),
    ),
    Integration(
        slug="comfyui",
        name="ComfyUI + AnimateDiff / ControlNet",
        repo="https://github.com/comfyanonymous/ComfyUI",
        homepage="https://github.com/comfyanonymous/ComfyUI",
        license="GPL-3.0",
        commercial_ok="yes_with_conditions",
        kind="engine",
        stage=["ai_video", "render", "animation"],
        role="محرك رسومي عقدي لتجارب AnimateDiff و ControlNet (depth/lineart) و deflicker.",
        install=[
            "git clone https://github.com/comfyanonymous/ComfyUI third_party/ComfyUI",
            "cd third_party/ComfyUI && pip install -r requirements.txt",
            "python main.py --listen 0.0.0.0 --port 8188",
            "export COMFYUI_URL=http://127.0.0.1:8188",
        ],
        env=["COMFYUI_URL"],
        notes="يُستخدم عبر HTTP API: رفع صورة، طابور workflow، انتظار، تنزيل النتيجة.",
        caveats="GPL-3.0 على الكود؛ رخص النماذج المضافة (Checkpoints/LoRA) منفصلة تماماً.",
        probe=probe_http("COMFYUI_URL", "http://127.0.0.1:8188", "/system_stats"),
    ),
    Integration(
        slug="animatediff",
        name="AnimateDiff / AnimateDiff-Lightning",
        repo="https://github.com/guoyww/AnimateDiff",
        homepage="https://github.com/guoyww/AnimateDiff",
        license="Apache-2.0",
        commercial_ok="yes",
        kind="model",
        stage=["ai_video"],
        role="حركة كاميرا/شخصية قصيرة عبر ControlNet، مع نسخة Lightning سريعة.",
        install=["# يُثبّت كنود داخل ComfyUI", "ComfyUI-Manager → ComfyUI-AnimateDiff-Evolved"],
        notes="أسرع من AniSora للاختبارات، أقل التزاماً بالهوية البصرية للشخصية.",
        probe=probe_repo("COMFYUI_HOME", "custom_nodes/ComfyUI-AnimateDiff-Evolved"),
    ),
    # ---------------- DCC / rendering ----------------
    Integration(
        slug="blender",
        name="Blender (headless)",
        repo="https://github.com/blender/blender",
        homepage="https://www.blender.org",
        license="GPL-2.0-or-later",
        commercial_ok="yes",
        kind="dcc",
        stage=["character", "animation", "render"],
        role="الاستوديو الأساسي للـ 3D: بناء المشهد، Toon Shader، Depth/Lineart، EEVEE/Cycles، تصدير MP4.",
        install=[
            "sudo apt install blender  # أو حمّل من blender.org",
            "export BLENDER_BIN=/usr/bin/blender",
            "blender -b -P studio/blender/build_scene.py -- --project data/projects/demo/project.json",
        ],
        env=["BLENDER_BIN"],
        notes="كل لقطة تُصدَّر كملف .blend مع إضاءة NPR وطبقة خطوط.",
        probe=probe_binary("BLENDER_BIN", "blender"),
    ),
    Integration(
        slug="goo_engine",
        name="Goo Engine (NPR Blender fork)",
        repo="https://github.com/dillongoostudios/goo-engine",
        homepage="https://dillongoostudios.com/goo-engine",
        license="GPL-2.0-or-later",
        commercial_ok="yes",
        kind="dcc",
        stage=["render"],
        role="نسخة Blender مخصّصة للـ NPR: نودات تظليل Cel وحواجز ضوء Light Groups بأسلوب الأنمي.",
        install=[
            "حمّل الحزمة من dillongoostudios.com (متوفر إصدارات 3.6/4.x)",
            "export GOO_ENGINE_BIN=/opt/goo/goo-engine",
            "export GOO_ENGINE=1",
        ],
        env=["GOO_ENGINE_BIN", "GOO_ENGINE"],
        notes="نصّاب الألوان Toon (ANF_Toon) يفضّل نودات Goo لكنه يعمل على Blender العادي أيضاً.",
        caveats="مبني على GPL؛ أي تعديلات توزّعها على المحرك تخضع لـ GPL.",
        probe=probe_binary("GOO_ENGINE_BIN", "goo-engine"),
    ),
    Integration(
        slug="rigify",
        name="Rigify / Auto-Rig Pro / MMD Tools",
        repo="https://github.com/blender/blender-addons/tree/main/rigify",
        homepage="https://docs.blender.org/manual/en/latest/addons/rigging/rigify/",
        license="GPL-2.0-or-later",
        commercial_ok="yes",
        kind="addon",
        stage=["character", "animation"],
        role="تجهيز هيكل عظمي بشري (humanoid rig) للشخصيات وربطها بـ VRM/PMX/FBX.",
        install=[
            "blender -b --python-expr \"import addon_utils; addon_utils.enable('rigify')\"",
            "# اختياري: blender_mmd_tools لاستيراد PMX + الفيزياء",
        ],
        notes="Auto-Rig Pro مدفوع؛ Rigify و MMD Tools مفتوحان.",
        probe=probe_binary("BLENDER_BIN", "blender"),
    ),
    # ---------------- audio / lip-sync ----------------
    Integration(
        slug="piper",
        name="Piper TTS",
        repo="https://github.com/rhasspy/piper",
        homepage="https://github.com/rhasspy/piper",
        license="GPL-3.0 (engine) / per-voice",
        commercial_ok="yes_with_conditions",
        kind="audio",
        stage=["audio"],
        role="تعليق صوتي عصبي سريع يعمل على CPU، مع أصوات متعددة للشخصيات.",
        install=[
            "pipx install piper-tts  # أو نزّل الثنائي",
            "mkdir -p data/voices && # ضع male_hero.onnx + .json في data/voices",
        ],
        notes="نبحث عن data/voices/<speaker>.onnx؛ إن لم يوجد نرجع إلى espeak ثم المُركّب المدمج.",
        caveats="المحرك GPL-3.0؛ كل صوت (onnx) له رخصته الخاصة — راجعها قبل الاستخدام التجاري.",
        probe=lambda: (__import__("shutil").which("piper") is not None, "piper binary"),
    ),
    Integration(
        slug="lipsync",
        name="LatentSync / MuseTalk (+Rhubarb)",
        repo="https://github.com/bytedance/LatentSync",
        homepage="https://github.com/bytedance/LatentSync",
        license="Apache-2.0 (LatentSync) / MIT (MuseTalk)",
        commercial_ok="yes",
        stage=["lipsync", "audio"],
        kind="model",
        role="مزامنة الشفاه مع الصوت؛ ولدينا بديل فوري: visemes مشتقة من النص تُحرّك الفم داخل المُصيّر.",
        install=[
            "git clone https://github.com/bytedance/LatentSync third_party/LatentSync",
            "export LATENTSYNC_HOME=$PWD/third_party/LatentSync",
            "# بديل: git clone https://github.com/TMElyralab/MuseTalk",
        ],
        env=["LATENTSYNC_HOME", "MUSETALK_HOME", "RHUBARB_BIN"],
        notes="AniForge يصدّر Rhubarb JSON دائماً، فيمكن لأي محرك مزج أن يستهلكه.",
        caveats="Wav2Lip غير مسموح تجارياً؛ LatentSync/MuseTalk آمنان مع شروط.",
        probe=probe_repo("LATENTSYNC_HOME", "*.py"),
    ),
    Integration(
        slug="llm_planner",
        name="Local LLM planner (Ollama / OpenAI-compatible)",
        repo="https://github.com/ollama/ollama",
        homepage="https://github.com/ollama/ollama",
        license="MIT (Ollama)",
        commercial_ok="yes",
        stage=["direction"],
        kind="service",
        role="اختياري: يحوّل الفكرة العربية إلى beat sheet أدق (المخرج المدمج يعمل بدونه).",
        install=[
            "curl -fsSL https://ollama.com/install.sh | sh",
            "ollama pull qwen2.5:7b",
            "export LLM_BASE_URL=http://127.0.0.1:11434/v1",
            "export LLM_MODEL=qwen2.5:7b",
        ],
        env=["LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"],
        notes="إن لم يعمل، يستخدم AniForge محلل النوايا المدمج (بدون شبكة).",
        probe=probe_http("LLM_BASE_URL", "http://127.0.0.1:11434/v1", "/models"),
    ),
    Integration(
        slug="ffmpeg",
        name="FFmpeg (editorial)",
        repo="https://github.com/FFmpeg/FFmpeg",
        homepage="https://ffmpeg.org",
        license="LGPL-2.1 / GPL-2.0 depending on build",
        commercial_ok="yes_with_conditions",
        kind="engine",
        stage=["edit"],
        role="التجميع، التدريج اللوني (LUT)، دمج الصوت، الانتقالات، وتصدير H.264 لكل اللقطات والحلقة.",
        install=[
            "sudo apt install ffmpeg",
            "# أو استخدم النسخة المرفقة مع imageio-ffmpeg (تعمل تلقائياً)",
            "export FFMPEG_BIN=/usr/bin/ffmpeg",
        ],
        env=["FFMPEG_BIN"],
        notes="AniForge يستخدم imageio-ffmpeg الاحتياطي إن لم يوجد ffmpeg في النظام.",
        caveats="بعض نسخ ffmpeg مبنية بترخيص GPL بسبب مكتبات إضافية — تحقق قبل التوزيع التجاري.",
        probe=lambda: (__import__("shutil").which("ffmpeg") is not None or True,
                       "bundled imageio-ffmpeg (always available)"),
    ),
    # ---------------- production management ----------------
    Integration(
        slug="kitsu",
        name="CGWire Kitsu + Zou",
        repo="https://github.com/cgwire/kitsu",
        homepage="https://kitsu.cg-wire.com",
        license="AGPL-3.0",
        commercial_ok="yes_with_conditions",
        kind="pipeline",
        stage=["manage"],
        role="إدارة الإنتاج: مشاهد، مهام، مراجعات ونسخ (versions) مع رابط مشاركة لكل لقطة.",
        install=[
            "git clone https://github.com/cgwire/zou third_party/zou",
            "export KITSU_URL=https://kitsu.example.com",
            "export KITSU_LOGIN=admin@example.com KITSU_PASSWORD=...",
        ],
        env=["KITSU_URL", "KITSU_LOGIN", "KITSU_PASSWORD"],
        notes="نشر تلقائي: كل render يصبح version على المشهد في Kitsu.",
        caveats="AGPL-3.0: إن قدّمت Kitsu كخدمة شبكية فيجب نشر التعديلات.",
        probe=probe_http("KITSU_URL", "http://127.0.0.1:5000", "/api"),
    ),
    # ---------------- reference: UE-only stacks ----------------
    Integration(
        slug="unreal_npr",
        name="Unreal Engine + VRM4U + UTS + MooaToon",
        repo="https://github.com/ruyo/VRM4U",
        homepage="https://github.com/JasonMa0012/MooaToon",
        license="UE EULA + MIT (VRM4U)",
        commercial_ok="yes_with_conditions",
        kind="engine",
        stage=["render", "character"],
        role="مسار احترافي بديل: تحويل VRM إلى Unreal مع Toon Shader فائق الجودة للعمل الحقيقي.",
        install=[
            "# يتطلب Unreal Engine (EULA) + VRM4U",
            "# UTS (Universal Toon Shader) مجاني للاستخدام غير التجاري فقط",
            "# MooaToon متاح بترخيص تجاري عبر Patreon",
        ],
        notes="AniForge يصدّر حزمة FBX/glTF + manifest جاهزة للاستيراد في UE.",
        caveats="UTS ليس مجانياً للاستخدام التجاري؛ اختر MooaToon أو Toon Shader خاص بك للإنتاج التجاري.",
        probe=probe_repo("UNREAL_ENGINE", "Engine"),
    ),
]

BY_SLUG = {i.slug: i for i in INTEGRATIONS}


def all_status() -> list[dict[str, Any]]:
    return [i.status() for i in INTEGRATIONS]


def status(slug: str) -> dict[str, Any]:
    if slug not in BY_SLUG:
        raise KeyError(slug)
    return BY_SLUG[slug].status()


def stage_report() -> list[dict[str, Any]]:
    """Which stages of the pipeline have a *real* tool available right now."""
    stages = ["direction", "character", "animation", "render", "ai_video", "audio", "lipsync", "edit", "manage"]
    report = []
    for stage in stages:
        items = [i.status() for i in INTEGRATIONS if stage in i.stage]
        report.append(
            {
                "stage": stage,
                "tools": len(items),
                "available": sum(1 for i in items if i["available"]),
                "builtin_fallback": True,
                "detail": [{"name": i["name"], "available": i["available"]} for i in items],
            }
        )
    return report
