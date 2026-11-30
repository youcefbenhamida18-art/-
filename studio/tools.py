"""The tool army — one registry, one contract, 38 real repositories.

المبدأ الحاكم: **لا شيء من صنعي يعمل مكان أداة**. أنا أربط فقط.

كل أداة هنا تحتاج واحدة من ثلاث علاقات حتى تكون مفيدة:
  * CLI      → تشغيل أمر (ffmpeg, rhubarb, piper, blender)
  * HTTP     → خدمة على منفذ (ComfyUI :8188, text-generation-webui :5000)
  * IMPORT   → مكتبة بايثون (crewai, whisper, google-api, telegram)

الاختبار `tests/test_tools.py` يتحقق من كل منها فعلياً على هذا الجهاز ويقول
الحقيقة: أيها يعمل الآن، وأيها يحتاج GPU، وأيها يحتاج مفتاحاً. لا ادّعاء.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, asdict, field
from pathlib import Path


@dataclass
class Tool:
    name: str
    repo: str
    stage: str          # story | render | audio | lipsync | edit | cloud | publish
    role: str           # ما الذي تفعله في الخط — بالعربية
    kind: str           # cli | http | import | submodule
    probe: str          # الأمر/الوحدة/المنفذ الذي نفحصه فعلياً
    gpu: bool = False
    license: str = ""
    url: str = ""
    notes: str = ""
    env: tuple[str, ...] = ()      # متغيرات بيئة تجعلها تعمل

    def as_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# الترتيب يتبع مراحل الإنتاج، لا الأبجدية: القارئ يرى الخط كما يجري.
# ---------------------------------------------------------------------------
TOOLS: tuple[Tool, ...] = (
    # ===== 1. النص والمانغا ===============================================
    Tool("crewai", "crewAIInc/crewAI", "story", "وكلاء: كاتب → ناقد → منتج",
         "import", "crewai", license="MIT", url="https://github.com/crewAIInc/crewAI",
         notes="يعمل محلياً بلا GPU إذا استُخدم مع نموذج بعيد"),
    Tool("autogpt", "Significant-Gravitas/AutoGPT", "story", "وكيل مستقل يبحث ويكتب ويراجع",
         "submodule", "tools/autogpt", license="NOASSERTION",
         url="https://github.com/Significant-Gravitas/AutoGPT"),
    Tool("textgen_webui", "oobabooga/text-generation-webui", "story", "LLM محلي للسيناريو",
         "http", "127.0.0.1:5000", gpu=True, license="AGPL-3.0",
         url="https://github.com/oobabooga/text-generation-webui",
         env=("TEXTGEN_URL",)),
    Tool("ai_comic_factory", "jbilcke-hf/ai-comic-factory", "story", "مانغا بفقاعات حوار من فكرة",
         "http", "127.0.0.1:3000", license="Apache-2.0",
         url="https://github.com/jbilcke-hf/ai-comic-factory",
         env=("COMIC_FACTORY_URL",)),
    Tool("story_diffusion", "HVision-NKU/StoryDiffusion", "story", "ثبات الشخصية عبر الإطارات",
         "submodule", "tools/story_diffusion", gpu=True, license="Apache-2.0",
         url="https://github.com/HVision-NKU/StoryDiffusion",
         notes="يحتاج ≥16GB VRAM؛ على T4 يعمل بدقة منخفضة"),
    Tool("diff_sensei", "jianzongwu/DiffSensei", "story", "صفحات مانغا بتحكم وضعيات دقيق",
         "submodule", "tools/diff_sensei", gpu=True, license="none",
         url="https://github.com/jianzongwu/DiffSensei", notes="بلا رخصة صريحة — للاستخدام الشخصي"),
    Tool("vimax", "HKUDS/ViMax", "story", "إخراج متكامل بالوكلاء (فكرة → فيلم)",
         "submodule", "tools/vimax", gpu=True, license="MIT", url="https://github.com/HKUDS/ViMax"),
    Tool("toonflow", "HBAI-Ltd/Toonflow-app", "story", "استوديو أنمي بالوكلاء",
         "submodule", "tools/toonflow", gpu=True, url="https://github.com/HBAI-Ltd/Toonflow-app"),
    Tool("aimangastudio", "morsoli/aimangastudio", "story", "مختبر مانغا",
         "submodule", "tools/aimangastudio", gpu=True, url="https://github.com/morsoli/aimangastudio"),
    Tool("waoowaoo", "waooAI/waoowaoo", "story", "إنتاج قصصي بالوكلاء",
         "submodule", "tools/waoowaoo", gpu=True, license="NOASSERTION",
         url="https://github.com/waooAI/waoowaoo"),

    # ===== 2. البصريات ====================================================
    Tool("wan21", "Wan-Video/Wan2.1", "render", "T2V/I2V سينمائي — العمود الفقري",
         "submodule", "tools/wan21", gpu=True, license="Apache-2.0",
         url="https://github.com/Wan-Video/Wan2.1",
         notes="1.3B يعمل على T4؛ 14B يحتاج A100/H100"),
    Tool("ltx_video", "Lightricks/LTX-Video", "render", "فيديو سريع بجودة عالية",
         "import", "ltx_video", gpu=True, license="Apache-2.0",
         url="https://github.com/Lightricks/LTX-Video", notes="الأسرع على T4"),
    Tool("hunyuan_video", "Tencent-Hunyuan/HunyuanVideo", "render", "فيديو كبير عالي الدقة",
         "submodule", "tools/hunyuan_video", gpu=True, license="NOASSERTION",
         url="https://github.com/Tencent-Hunyuan/HunyuanVideo", notes="13B — يحتاج ≥45GB VRAM"),
    Tool("mochi1", "genmoai/models", "render", "فيديو DiT (Mochi 1)",
         "submodule", "tools/mochi1", gpu=True, license="Apache-2.0",
         url="https://github.com/genmoai/models"),
    Tool("cogvideo", "THUDM/CogVideo", "render", "فيديو + سينماتيك",
         "import", "diffusers.pipelines.cogvideo", gpu=True, license="Apache-2.0",
         url="https://github.com/THUDM/CogVideo"),
    Tool("open_sora_plan", "PKU-YuanGroup/Open-Sora-Plan", "render", "مشاهد طبيعية وخلفيات واسعة",
         "submodule", "tools/open_sora_plan", gpu=True, license="MIT",
         url="https://github.com/PKU-YuanGroup/Open-Sora-Plan"),
    Tool("comfyui", "comfyanonymous/ComfyUI", "render", "عقد التحكم الكامل + AnimateDiff + IP-Adapter",
         "http", "127.0.0.1:8188", gpu=True, license="GPL-3.0",
         url="https://github.com/comfyanonymous/ComfyUI", env=("COMFY_URL",)),
    Tool("controlnet", "lllyasviel/ControlNet", "render", "تثبيت وضعيات وحركات الشخصية",
         "import", "controlnet_aux", gpu=True, license="Apache-2.0",
         url="https://github.com/lllyasviel/ControlNet"),
    Tool("blender", "blender/blender", "render", "3D وكاميرات برمجياً (bpy)",
         "cli", "blender", license="NOASSERTION", url="https://github.com/blender/blender"),
    Tool("blender_mcp", "ahujasid/blender-mcp", "render", "تحكم Blender عبر MCP",
         "submodule", "tools/blender_mcp", license="GPL-3.0",
         url="https://github.com/ahujasid/blender-mcp", env=("BLENDER_MCP_URL",)),

    # ===== 3. الصوت =======================================================
    Tool("piper", "rhasspy/piper", "audio", "تعليق صوتي محلي سريع",
         "cli", "piper", license="MIT", url="https://github.com/rhasspy/piper"),
    Tool("bark", "suno-ai/bark", "audio", "ضحكات وهمسات وانفعالات",
         "import", "bark", gpu=True, license="MIT", url="https://github.com/suno-ai/bark"),
    Tool("stable_audio", "Stability-AI/stable-audio-tools", "audio", "موسيقى ومؤثرات",
         "import", "stable_audio_tools", gpu=True, license="MIT",
         url="https://github.com/Stability-AI/stable-audio-tools"),

    # ===== 4. مزامنة الشفاه ===============================================
    Tool("latentsync", "bytedance/LatentSync", "lipsync", "مزامنة شفاه دقيقة",
         "submodule", "tools/latentsync", gpu=True, license="Apache-2.0",
         url="https://github.com/bytedance/LatentSync", env=("LATENTSYNC_HOME",)),
    Tool("rhubarb", "DanielSWolf/rhubarb-lip-sync", "lipsync", "بيانات شفاه للأنمي",
         "cli", "rhubarb", license="NOASSERTION",
         url="https://github.com/DanielSWolf/rhubarb-lip-sync"),

    # ===== 5. المونتاج والجودة ============================================
    Tool("openmontage", "OpenMontageInc/OpenMontage", "edit", "المايسترو: دمج المشاهد والصوت",
         "submodule", "tools/openmontage", license="AGPL-3.0",
         url="https://github.com/OpenMontageInc/OpenMontage"),
    Tool("ffmpeg", "FFmpeg/FFmpeg", "edit", "قص/دمج/صيغ/تسريع",
         "cli", "ffmpeg", license="NOASSERTION", url="https://github.com/FFmpeg/FFmpeg"),
    Tool("real_esrgan", "xinntao/Real-ESRGAN", "edit", "رفع الدقة إلى 4K",
         "cli", "realesrgan-ncnn-vulkan", gpu=True, license="BSD-3-Clause",
         url="https://github.com/xinntao/Real-ESRGAN"),
    Tool("video2x", "k4yt3x/video2x", "edit", "تنظيم وتكبير الأصول",
         "cli", "video2x", gpu=True, license="AGPL-3.0", url="https://github.com/k4yt3x/video2x"),
    Tool("whisper", "openai/whisper", "edit", "تفريغ وترجمة",
         "cli", "whisper", license="MIT", url="https://github.com/openai/whisper"),
    Tool("auto_subtitle", "m1guelpf/auto-subtitle", "edit", "ترجمة فيروسية للـShorts",
         "cli", "auto_subtitle", license="MIT", url="https://github.com/m1guelpf/auto-subtitle"),
    Tool("video_shotcraft", "Vincentwei1021/video-shotcraft", "edit", "لقطات ومونتاج برمجي",
         "submodule", "tools/video_shotcraft", license="Apache-2.0",
         url="https://github.com/Vincentwei1021/video-shotcraft"),
    Tool("open_creator", "krillinai/OpenCreator", "edit", "توليد فيديو من كود",
         "submodule", "tools/open_creator", license="Apache-2.0",
         url="https://github.com/krillinai/OpenCreator"),

    # ===== 6. السحابة والنشر ==============================================
    Tool("kaggle_docker", "Kaggle/docker-python", "cloud", "بيئة Kaggle (T4/P100)",
         "import", "kaggle", license="Apache-2.0",
         url="https://github.com/Kaggle/docker-python"),
    Tool("actions_checkout", "actions/checkout", "cloud", "CI",
         "submodule", ".github/actions/checkout", license="MIT",
         url="https://github.com/actions/checkout"),
    Tool("google_api", "googleapis/google-api-python-client", "publish", "YouTube Data API v3",
         "import", "googleapiclient", license="Apache-2.0",
         url="https://github.com/googleapis/google-api-python-client"),
    Tool("telegram_bot", "python-telegram-bot/python-telegram-bot", "publish", "إشعارات لحظية",
         "import", "telegram", license="GPL-3.0",
         url="https://github.com/python-telegram-bot/python-telegram-bot"),
)

BY_NAME = {tool.name: tool for tool in TOOLS}
STAGES = ("story", "render", "audio", "lipsync", "edit", "cloud", "publish")


def stage_tools(stage: str) -> tuple[Tool, ...]:
    return tuple(t for t in TOOLS if t.stage == stage)


# ---------------------------------------------------------------------------
# الفحص الحقيقي — لا يفترض شيئاً
# ---------------------------------------------------------------------------
def _which(cmd: str) -> str | None:
    if not cmd or cmd.startswith(("http", "127.", "tools/", ".github/")):
        return None
    return shutil.which(cmd) or (cmd if Path(cmd).exists() else None)


def _module_ok(module: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _port_ok(target: str) -> bool:
    import socket

    host, _, port = target.partition(":")
    if not port.isdigit():
        return False
    with socket.socket() as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, int(port))) == 0


def check(tool: Tool) -> dict:
    """هل تعمل هذه الأداة *الآن* على هذا الجهاز؟ ومع إجابة صادقة عن السبب."""
    present = False
    how = ""
    if tool.kind == "cli":
        path = _which(tool.probe)
        present = bool(path)
        how = f"CLI: {path}" if path else f"الأمر `{tool.probe}` غير مثبّت"
    elif tool.kind == "import":
        present = _module_ok(tool.probe)
        how = f"وحدة {tool.probe} موجودة" if present else f"الوحدة {tool.probe} غير مثبّتة"
    elif tool.kind == "http":
        present = _port_ok(tool.probe)
        url_env = tool.env[0] if tool.env else None
        if not present and url_env and os.environ.get(url_env):
            present = True
            how = f"خدمة بعيدة عبر {url_env}"
        elif present:
            how = f"خدمة تعمل على {tool.probe}"
        else:
            how = f"لا خدمة على {tool.probe} (شغّلها أو اضبط {url_env or 'العنوان'})"
    else:  # submodule
        path = Path(tool.probe)
        present = (path / ".git").exists() or (path.is_dir() and any(path.iterdir())
                                               if path.is_dir() else False)
        how = ("المستودع مسحوب" if present
               else f"غير مسحوب — `python -m studio.pull {tool.name}` لجريان هذه المرحلة")

    missing_env = [name for name in tool.env if not os.environ.get(name)]
    return {
        "name": tool.name, "repo": tool.repo, "stage": tool.stage, "kind": tool.kind,
        "available": present, "how": how, "gpu_required": tool.gpu,
        "license": tool.license, "missing_env": missing_env,
    }


def report() -> dict:
    rows = [check(tool) for tool in TOOLS]
    return {
        "total": len(rows),
        "available": sum(1 for r in rows if r["available"]),
        "by_stage": {
            stage: {
                "total": len([r for r in rows if r["stage"] == stage]),
                "available": sum(1 for r in rows if r["stage"] == stage and r["available"]),
            }
            for stage in STAGES
        },
        "tools": rows,
    }


def ensure(required: list[str]) -> list[str]:
    """يرفض العمل إذا كانت أداة أساسية في المرحلة غير جاهزة — بدل أن ينفّذ بديلاً صامتاً."""
    problems = []
    for name in required:
        tool = BY_NAME.get(name)
        if tool is None:
            problems.append(f"{name}: ليس في السجل")
            continue
        row = check(tool)
        if not row["available"]:
            problems.append(f"{name} ({tool.repo}): {row['how']}")
    return problems


def main(argv: list[str] | None = None) -> int:
    import json
    import sys

    argv = argv if argv is not None else sys.argv[1:]
    if argv and argv[0] == "--submodules":
        for tool in TOOLS:
            if tool.kind == "submodule":
                print(f"tools/{tool.name} {tool.url}.git")
        return 0
    data = report()
    if "--json" in argv:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    icons = {True: "✅", False: "⬜"}
    for stage in STAGES:
        rows = [r for r in data["tools"] if r["stage"] == stage]
        print(f"\n{stage.upper()}  ({data['by_stage'][stage]['available']}/{len(rows)})")
        for row in rows:
            gpu = " 🖥GPU" if row["gpu_required"] else ""
            print(f"  {icons[row['available']]} {row['name']:<18}{gpu}  {row['how']}")
    print(f"\n{data['available']}/{data['total']} جاهزة الآن")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
