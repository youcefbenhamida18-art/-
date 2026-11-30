"""سجل الأدوات — 39 مستودعاً حقيقياً، واحد لكل سطر من خطة المالك.

كل رابط تحقّق منه `gh api repos/<owner>/<name>` قبل كتابته هنا.
الروابط الميتة في رسالة المالك (10 روابط) استُبدلت بالمستودع الحقيقي المقصود،
والسجل يحفظ الرابط الأصلي في `dead_link` حتى تعرف من أين جاء التصحيح.
"""

from __future__ import annotations

import os
import shutil
import socket
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "tools"


@dataclass
class Tool:
    key: str
    repo: str
    stage: str            # story | render | audio | lipsync | edit | publish
    role: str             # دوره في الخط، بالعربية
    kind: str             # submodule | cli | import | http
    probe: str = ""       # ما نفحصه فعلياً: أمر CLI / وحدة / منفذ
    gpu: bool = False
    license: str = ""
    dead_link: str = ""   # الرابط المكسور الذي أرسله المالك (إن وُجد)
    note: str = ""
    env: tuple[str, ...] = field(default_factory=tuple)

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}"


TOOLS: tuple[Tool, ...] = (
    # ── 1. القصة والمانغا ────────────────────────────────────────────────
    Tool("ai_comic_factory", "jbilcke-hf/ai-comic-factory", "story",
         "صفحات مانغا بفقاعات حوار من فكرة واحدة", "submodule", gpu=True, license="Apache-2.0"),
    Tool("story_diffusion", "HVision-NKU/StoryDiffusion", "story",
         "ثبات الشخصية والملابس عبر الإطارات", "submodule", gpu=True, license="Apache-2.0"),
    Tool("diff_sensei", "jianzongwu/DiffSensei", "story",
         "صفحات مانغا حقيقية بتحكم دقيق بالوضعيات", "submodule", gpu=True, license="none",
         note="بلا رخصة صريحة — للاستخدام الشخصي"),
    Tool("textgen_webui", "oobabooga/text-generation-webui", "story",
         "LLM محلي للسيناريو والحوار", "http", "127.0.0.1:5000", gpu=True, license="AGPL-3.0",
         env=("TEXTGEN_URL",)),
    Tool("autogpt", "Significant-Gravitas/AutoGPT", "story",
         "وكيل مستقل يبحث عن الترند ويكتب ويراجع", "submodule", license="NOASSERTION"),
    Tool("crewai", "crewAIInc/crewAI", "story",
         "وكلاء متعددون: كاتب → ناقد → منتج", "import", "crewai", license="MIT"),
    Tool("vimax", "HKUDS/ViMax", "story",
         "إخراج متكامل بالوكلاء (فكرة → فيلم)", "submodule", gpu=True, license="MIT"),
    Tool("toonflow", "HBAI-Ltd/Toonflow-app", "story",
         "استوديو أنمي بالوكلاء", "submodule", gpu=True, license="MIT",
         dead_link="Toonflow/Toonflow"),
    Tool("aimangastudio", "morsoli/aimangastudio", "story",
         "مختبر مانغا", "submodule", gpu=True, license="none",
         dead_link="aimangastudio/aimangastudio"),
    Tool("waoowaoo", "waooAI/waoowaoo", "story",
         "إنتاج قصصي بالوكلاء", "submodule", gpu=True, license="NOASSERTION"),

    # ── 2. البصريات ─────────────────────────────────────────────────────
    Tool("wan21", "Wan-Video/Wan2.1", "render",
         "T2V/I2V سينمائي — العمود الفقري", "submodule", gpu=True, license="Apache-2.0",
         note="1.3B على T4؛ 14B على A100/H100"),
    Tool("wan22", "Wan-Video/Wan2.2", "render",
         "الجيل الثاني: MoE أخف وأدق", "submodule", gpu=True, license="Apache-2.0"),
    Tool("ltx_video", "Lightricks/LTX-Video", "render",
         "فيديو سريع عالي الجودة (الأسرع على T4)", "submodule", gpu=True, license="Apache-2.0"),
    Tool("hunyuan_video", "Tencent-Hunyuan/HunyuanVideo", "render",
         "فيديو 13B عالي الدقة", "submodule", gpu=True, license="NOASSERTION",
         note="≥45GB VRAM — لا يعمل على T4"),
    Tool("mochi1", "genmoai/models", "render",
         "فيديو DiT (Mochi 1)", "submodule", gpu=True, license="Apache-2.0"),
    Tool("cogvideo", "THUDM/CogVideo", "render",
         "فيديو + سينماتيك", "import", "diffusers", gpu=True, license="Apache-2.0"),
    Tool("open_sora_plan", "PKU-YuanGroup/Open-Sora-Plan", "render",
         "خلفيات ومشاهد طبيعية واسعة", "submodule", gpu=True, license="MIT",
         dead_link="camenduru/open-sora-stack"),
    Tool("open_sora", "hpcaitech/Open-Sora", "render",
         "Open-Sora الرسمي — مشاهد سينمائية", "submodule", gpu=True, license="Apache-2.0"),
    Tool("comfyui", "comfyanonymous/ComfyUI", "render",
         "عقد التحكم الكامل + AnimateDiff + IP-Adapter", "http", "127.0.0.1:8188",
         gpu=True, license="GPL-3.0", env=("COMFY_URL",)),
    Tool("controlnet", "lllyasviel/ControlNet", "render",
         "تثبيت وضعيات وحركات الشخصية", "import", "controlnet_aux", gpu=True,
         license="Apache-2.0"),
    Tool("blender", "blender/blender", "render",
         "3D وكاميرات برمجياً (bpy)", "cli", "blender", license="GPL-2.0"),
    Tool("blender_mcp", "ahujasid/blender-mcp", "render",
         "تحكم Blender عبر MCP", "submodule", license="GPL-3.0", env=("BLENDER_MCP_URL",)),

    # ── 3. الصوت ───────────────────────────────────────────────────────
    Tool("piper", "rhasspy/piper", "audio",
         "تعليق صوتي محلي سريع", "cli", "piper", license="MIT"),
    Tool("bark", "suno-ai/bark", "audio",
         "ضحكات وهمسات وانفعالات", "import", "bark", gpu=True, license="MIT"),
    Tool("stable_audio", "Stability-AI/stable-audio-tools", "audio",
         "موسيقى ومؤثرات", "import", "stable_audio_tools", gpu=True, license="MIT"),

    # ── 4. مزامنة الشفاه ───────────────────────────────────────────────
    Tool("latentsync", "bytedance/LatentSync", "lipsync",
         "مزامنة شفاه دقيقة بالذكاء", "submodule", gpu=True, license="Apache-2.0",
         dead_link="OpenTalker/LatentSync", env=("LATENTSYNC_HOME",)),
    Tool("rhubarb", "DanielSWolf/rhubarb-lip-sync", "lipsync",
         "بيانات حركة الفم (Preston Blair)", "cli", "rhubarb", license="NOASSERTION",
         dead_link="butterbread/Rhubarb-Lip-Sync"),

    # ── 5. المونتاج والجودة ────────────────────────────────────────────
    Tool("openmontage", "OpenMontageInc/OpenMontage", "edit",
         "المايسترو: دمج المشاهد والصوت والموسيقى", "submodule", license="AGPL-3.0",
         dead_link="OpenMontage/OpenMontage"),
    Tool("ffmpeg", "FFmpeg/FFmpeg", "edit",
         "قص/دمج/صيغ/تسريع", "cli", "ffmpeg", license="LGPL-2.1+"),
    Tool("real_esrgan", "xinntao/Real-ESRGAN", "edit",
         "رفع الدقة إلى 4K", "cli", "realesrgan-ncnn-vulkan", gpu=True, license="BSD-3-Clause"),
    Tool("video2x", "k4yt3x/video2x", "edit",
         "تنظيم وتكبير الأصول", "cli", "video2x", gpu=True, license="AGPL-3.0",
         dead_link="slizievsky/video-2-x"),
    Tool("whisper", "openai/whisper", "edit",
         "تفريغ وترجمة", "cli", "whisper", license="MIT"),
    Tool("auto_subtitle", "m1guelpf/auto-subtitle", "edit",
         "ترجمة تلقائية فيروسية للـShorts", "cli", "auto_subtitle", license="MIT",
         dead_link="Jandedoup/automatic-subtitles"),
    Tool("video_shotcraft", "Vincentwei1021/video-shotcraft", "edit",
         "لقطات ومونتاج برمجي", "submodule", license="Apache-2.0"),
    Tool("open_creator", "krillinai/OpenCreator", "edit",
         "توليد فيديو من كود", "submodule", license="Apache-2.0"),

    # ── 6. السحابة والنشر ──────────────────────────────────────────────
    Tool("kaggle_docker", "Kaggle/docker-python", "publish",
         "بيئة Kaggle (T4/P100)", "import", "kaggle", license="Apache-2.0"),
    Tool("actions_checkout", "actions/checkout", "publish",
         "CI", "submodule", license="MIT"),
    Tool("google_api", "googleapis/google-api-python-client", "publish",
         "YouTube Data API v3", "import", "googleapiclient", license="Apache-2.0"),
    Tool("telegram_bot", "python-telegram-bot/python-telegram-bot", "publish",
         "بوت تيليجرام (مُعطَّل بأمر المالك)", "import", "telegram", license="GPL-3.0",
         note="المالك أمر بعدم إرسال النتائج لتليجرام — المكتبة مثبّتة لكن مُعطَّلة"),
)

BY_KEY = {t.key: t for t in TOOLS}
STAGES = ("story", "render", "audio", "lipsync", "edit", "publish")
SUBMODULES = tuple(t for t in TOOLS if t.kind == "submodule")


def stage_tools(stage: str) -> tuple[Tool, ...]:
    return tuple(t for t in TOOLS if t.stage == stage)


# ---------------------------------------------------------------------------
# فحص حقيقي — لا افتراض
# ---------------------------------------------------------------------------
def _cli(cmd: str) -> str | None:
    return shutil.which(cmd)


def _module(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _port(target: str) -> bool:
    host, _, port = target.partition(":")
    if not port.isdigit():
        return False
    with socket.socket() as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, int(port))) == 0


def check(tool: Tool) -> dict:
    present, how = False, ""
    if tool.kind == "cli":
        path = _cli(tool.probe)
        present = bool(path)
        how = f"CLI: {path}" if path else f"`{tool.probe}` غير مثبّت"
    elif tool.kind == "import":
        present = _module(tool.probe)
        how = (f"وحدة {tool.probe} موجودة" if present
               else f"الوحدة {tool.probe} غير مثبّتة")
    elif tool.kind == "http":
        present = _port(tool.probe)
        env = tool.env[0] if tool.env else None
        if not present and env and os.environ.get(env):
            present, how = True, f"خدمة بعيدة عبر {env}"
        elif present:
            how = f"خدمة على {tool.probe}"
        else:
            how = f"لا خدمة على {tool.probe}" + (f" (أو اضبط {env})" if env else "")
    else:
        path = TOOLS_DIR / tool.key
        present = path.is_dir() and any(path.iterdir())
        how = ("مسحوب" if present else f"غير مسحوب — `python -m studio.pull {tool.key}`")

    missing_env = [e for e in tool.env if not os.environ.get(e)]
    return {"key": tool.key, "repo": tool.repo, "stage": tool.stage, "kind": tool.kind,
            "role": tool.role, "available": present, "how": how,
            "gpu_required": tool.gpu, "license": tool.license,
            "missing_env": missing_env, "note": tool.note}


def report() -> dict:
    rows = [check(t) for t in TOOLS]
    return {
        "total": len(rows),
        "available": sum(r["available"] for r in rows),
        "by_stage": {s: {"total": len([r for r in rows if r["stage"] == s]),
                         "available": sum(1 for r in rows if r["stage"] == s and r["available"])}
                     for s in STAGES},
        "tools": rows,
    }


def ensure(keys: list[str]) -> list[str]:
    """يرفض العمل إذا نقصت أداة — لا بديل صامت (أمر المالك)."""
    problems = []
    for key in keys:
        tool = BY_KEY.get(key)
        if tool is None:
            problems.append(f"{key}: ليس في السجل")
            continue
        row = check(tool)
        if not row["available"]:
            problems.append(f"{tool.key} ({tool.repo}) — {row['how']}")
    return problems


def main(argv: list[str] | None = None) -> int:
    import json
    import sys

    data = report()
    if "--json" in (argv or sys.argv[1:]):
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    for stage in STAGES:
        rows = [r for r in data["tools"] if r["stage"] == stage]
        ready = sum(r["available"] for r in rows)
        print(f"\n{stage.upper():8} {ready}/{len(rows)}")
        for r in rows:
            mark = "✅" if r["available"] else "⬜"
            gpu = " 🖥" if r["gpu_required"] else "  "
            print(f"  {mark}{gpu} {r['key']:<18} {r['how']}")
    print(f"\n{data['available']}/{data['total']} جاهزة الآن")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
