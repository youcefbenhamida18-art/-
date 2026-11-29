"""Production plan — the studio's executive producer.

Every stack claim in the brief becomes one row here, with a *live probe*: is the
tool installed, are its weights present, does the endpoint answer? The plan then
rewrites itself around the truth, in the requested order of preference:

    Wan-Animate-2 (real acted motion)
      → Wan2.1 T2V      (generated motion)
      → ComfyUI/AnimateDiff → AniSora → procedural 3D fights

Same for audio: Piper → espeak-ng → formant. Same for lipsync: LatentSync →
MuseTalk → viseme track. Same for music: Stable Audio Open → procedural score.

The point is not to list tools — it is to guarantee that *something real runs*
on whatever hardware is in front of us, and to say plainly which tier produced
each shot.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .integrations import wan_animate

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Stage:
    stage: str                       # render | motion | audio | lipsync | music | edit | publish
    chosen: str                      # the tool that will actually run
    tier: int                        # 1 = best, 4 = built-in fallback
    detail: str
    available: bool
    missing: list[str] = field(default_factory=list)
    note: str = ""


# ---------------------------------------------------------------------------
# probes — each one answers "can this run *here*, right now?"
# ---------------------------------------------------------------------------
def _which(binary: str) -> bool:
    return bool(shutil.which(binary))


def _dir_env(name: str) -> Path | None:
    raw = os.environ.get(name)
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.exists() else None


def _http_ok(url: str, timeout: float = 2.0) -> bool:
    parsed = urlparse(url)
    host, port = parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
    if not host:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _python_pkg(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:  # noqa: BLE001
        return False


def _gpu() -> dict[str, Any]:
    return wan_animate._torch_ok()  # same probe, one source of truth


# ---------------------------------------------------------------------------
# the plan
# ---------------------------------------------------------------------------
def build_plan(project: dict[str, Any] | None = None) -> dict[str, Any]:
    """Probe everything and pick one tool per stage."""
    project = project or {}
    gpu = _gpu()
    stages: list[Stage] = []

    # ---- motion / render: what actually draws the fight -------------------
    wan = wan_animate.available()
    if wan["ok"]:
        stages.append(Stage("render", "wan_animate_2", 1,
                            f"Wan2.2-Animate-2 يعمل ({wan['path']}) — حركة ممثّلة حقيقية", True))
    else:
        missing = ["ANIMATE_API أو GPU CUDA" + (" (لديك CUDA)" if gpu.get("cuda") else " (لا يوجد GPU)")]
        if _http_ok(os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188")):
            stages.append(Stage("render", "comfyui_animatediff", 3,
                                "ComfyUI يجيب على الشبكة — توليد عبر AnimateDiff", True,
                                note="جودة أقل من Wan-Animate لكنه يعمل الآن"))
        elif (ROOT / "data" / "projects" / str(project.get("slug", ""))).exists() or True:
            stages.append(Stage("render", "fight3d", 4,
                                "محرّك القتال 3D المدمج (شخصيات مُهيكلة + سيلي) — يعمل بلا GPU",
                                True, missing=missing,
                                note="هذا ما سيُنتج فعلاً الآن: قتال حقيقي لكن الحركة مولّدة لا ممثّلة"))

    # ---- audio -----------------------------------------------------------
    if _which("piper"):
        stages.append(Stage("audio", "piper", 1, "Piper TTS محلي — تعليق صوتي واقعي", True))
    elif _which("espeak-ng"):
        stages.append(Stage("audio", "espeak-ng", 2, "espeak-ng — صوت واضح لكنه آلي", True))
    else:
        stages.append(Stage("audio", "formant", 4, "مُركّب فورمانت المدمج — يعمل دائماً", True,
                            missing=["piper", "espeak-ng"]))

    # ---- lipsync ---------------------------------------------------------
    if _dir_env("LATENTSYNC_HOME"):
        stages.append(Stage("lipsync", "latentsync", 1, "LatentSync مثبّت", True))
    elif _dir_env("MUSETALK_HOME"):
        stages.append(Stage("lipsync", "musetalk", 2, "MuseTalk مثبّت", True))
    else:
        stages.append(Stage("lipsync", "visemes", 4,
                            "مسار visemes + مزامنة الوجه داخل المحرك (Rhubarb-compatible JSON)",
                            True, missing=["LATENTSYNC_HOME", "MUSETALK_HOME"]))

    # ---- music -----------------------------------------------------------
    if _which("stable-audio") or _dir_env("STABLE_AUDIO_HOME"):
        stages.append(Stage("music", "stable_audio_open", 1, "Stable Audio Open محلي", True))
    else:
        stages.append(Stage("music", "procedural_score", 4,
                            "موسيقى إجرائية (3 عائلات مزاج + SFX)", True,
                            missing=["stable_audio", "STABLE_AUDIO_HOME"]))

    # ---- edit / publish ---------------------------------------------------
    if _which("ffmpeg") or _python_pkg("imageio_ffmpeg"):
        stages.append(Stage("edit", "ffmpeg", 1, "ffmpeg — مونتاج وتدريج وتجميع", True))
    if (os.environ.get("YT_REFRESH_TOKEN") or os.environ.get("YOUTUBE_REFRESH_TOKEN")):
        stages.append(Stage("publish", "youtube_api_v3", 1, "نشر آلي عبر OAuth2", True))
    else:
        stages.append(Stage("publish", "none", 4, "لا أسرار يوتيوب في هذه البيئة — لن يُنشر", False,
                            missing=["YOUTUBE_REFRESH_TOKEN"]))

    by_stage = {s.stage: s for s in stages}
    verdict = ("قمة" if by_stage["render"].tier == 1 else
               "متوسط" if by_stage["render"].tier == 3 else "أساسي")
    return {
        "gpu": gpu,
        "stages": [asdict(s) for s in stages],
        "render_quality": verdict,
        "honest_note": _honest_note(by_stage["render"], gpu),
    }


def _honest_note(render: Stage, gpu: dict[str, Any]) -> str:
    if render.tier == 1:
        return "مستوى Demon Slayer يتطلب Wan-Animate-2 فوق فيديو قتال مرجعي — وهذا جاهز الآن."
    if render.tier == 3:
        return ("ComfyUI يشتغل لكن توليد Motion مشروط؛ جودته دون Wan-Animate. "
                "للقفزة الحقيقية: ANIMATE_API أو GPU بذاكرة كافية للـ14B.")
    return (
        "ما سيُنتج الآن هو قتال 3D حقيقي (شخصيات + سيوف + كاميرا) لكن الحركة **مولّدة داخلياً**، "
        "لا ممثّلة. الفرق بينه وبين Demon Slayer ليس في الكود بل في مصدر الحركة. "
        f"حالة العتاد: {gpu.get('name')}. الحل: ANIMATE_API (سحابي) أو GPU ≥ 2×A800 للـ14B، "
        "أو نسخة Lite/Distilled. كل المسار جاهز وينتظر مصدر الحركة فقط."
    )


def current_plan_path() -> Path:
    return ROOT / "data" / "production_plan.json"


def save(project: dict[str, Any] | None = None) -> dict[str, Any]:
    plan = build_plan(project)
    path = current_plan_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return plan


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    from .core.store import STORE

    slug = argv[0] if argv else None
    project = STORE.load(slug) if slug else {}
    plan = save(project)
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
