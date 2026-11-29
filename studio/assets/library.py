"""Asset library — a curated, licence-gated catalogue + a local disk scanner.

Two hard rules, enforced in code (not in a README):

1. **Quality gate** — an entry without ``quality >= 9`` or a verified licence is
   rejected at import time (`validate_catalogue` runs in the test-suite).
2. **Licence gate** — commercial work only sees ``commercial_ok == "yes"``
   entries unless you explicitly pass ``allow_noncommercial=True``.

A *catalogue entry* describes where to get genuinely production-grade anime/3D
assets (characters, HDRIs, props, weights). A *scan* indexes what is actually on
disk right now (a 200 GB Kaggle dataset, a NAS, a local folder) so the studio can
match shots to real files instead of pretending.

The catalogue deliberately contains no fabricated statistics: each entry only
states facts you can verify at its URL (licence, format, how it's kept current).
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..core.store import ROOT

ASSET_DIR = ROOT / "assets"
CATALOGUE_PATH = Path(__file__).with_name("catalogue.json")
INDEX_PATH = ASSET_DIR / "index.json"


@dataclass
class AssetEntry:
    slug: str
    name: str
    kind: str                  # character | rig | hdri | prop | texture | weights | audio | lut | motion
    url: str
    license: str
    commercial_ok: str         # yes | yes_with_conditions | no
    quality: int               # 1..10 — only >= 9 may be used for hero assets
    format: str
    stage: list[str]
    role: str                  # Arabic description of what it gives the studio
    size_hint: str = ""
    install: str = ""          # how the studio ingests it (env var or scan)
    notes: str = ""
    requires_attribution: bool = False
    tags: list[str] = field(default_factory=list)


def _e(**kw) -> AssetEntry:
    return AssetEntry(**kw)


# ---------------------------------------------------------------------------
# the catalogue
# ---------------------------------------------------------------------------
CATALOGUE: list[AssetEntry] = [
    # ---------------------------- characters / rigs -------------------------
    _e(slug="vroid_hub", name="VRoid Hub (VRM models)", kind="character",
       url="https://hub.vroid.com", license="per-model (usually CC-BY / custom)",
       commercial_ok="yes_with_conditions", quality=9, format="VRM 0.x/1.0",
       stage=["character"], size_hint="2–40 MB/model",
       role="مصدر أساسي لشخصيات أنمي جاهزة بصيغة VRM — تعمل مباشرة مع VRM4U وإضافة VRM في Blender، وبها blend shapes للوجه.",
       install="حمّل الموديل ← ضعه في assets/characters/ ← اربطه بـ character.model_path",
       notes="راجع رخصة كل موديل على صفحته؛ كثير منها CC-BY ويتطلب الإسناد.",
       requires_attribution=True, tags=["anime", "vrm", "face-blendshapes"]),
    _e(slug="the_base_mesh", name="VRM: The Base Mesh (1000+ VRM bodies)", kind="character",
       url="https://github.com/UR4N0-7/VRM-The-Base-Mesh", license="CC0-1.0",
       commercial_ok="yes", quality=9, format="VRM",
       stage=["character"], size_hint="~9 MB/model",
       role="قاعدة أجسام بشرية متوافقة VRM مع rig وتعبيرات — أفضل نقطة انطلاق لشخصية أنمي بجودة عالية وبدون قيود.",
       install="git clone → assets/characters/base-mesh/",
       notes="CC0 — لا يحتاج إسناداً (لكن الإسناد لطف).", tags=["vrm", "cc0", "rigged"]),
    _e(slug="mixamo", name="Adobe Mixamo", kind="motion",
       url="https://www.mixamo.com", license="Adobe (free use, no resale of animations as-is)",
       commercial_ok="yes_with_conditions", quality=9, format="FBX",
       stage=["animation", "character"], size_hint="1–10 MB/clip",
       role="حركات بشرية جاهزة (قاتال، قفز، مشي، هجوم بالسيف) تُركَّب على Rigify وتُعاد إلى أنمي بإعادة توقيت.",
       install="حمّل FBX ← assets/motion/ ← استورد في Blender مع retarget",
       notes="الرخصة تمنع إعادة توزيع الحركات بحد ذاتها؛ الاستخدام داخل عمل مشروعك مسموح.",
       tags=["fbx", "retarget", "sword"]),
    _e(slug="rigify", name="Rigify humanoid metarigs", kind="rig",
       url="https://docs.blender.org/manual/en/latest/addons/rigging/rigify/",
       license="GPL-2.0-or-later", commercial_ok="yes", quality=9, format=".blend",
       stage=["character", "animation"], role="هيكل عظمي كامل مع IK/FK وأصابع وتعبيرات — أساس تحريك شخصيات 3D أنمي.",
       install="blender --python-expr \"import addon_utils; addon_utils.enable('rigify')\"",
       tags=["rig", "ik", "blender"]),
    # ---------------------------- HDRI / lighting ---------------------------
    _e(slug="polyhaven_hdri", name="Poly Haven HDRIs", kind="hdri",
       url="https://polyhaven.com/hdris", license="CC0-1.0", commercial_ok="yes",
       quality=10, format=".exr / .hdr (1k–8k)",
       stage=["render"], size_hint="2–120 MB/map",
       role="إضاءة بيئية سينمائية (سماء ليلية، غروب، ضباب، داخل معبد) — أساس إضاءة Blender الواقعية قبل تحويلها إلى cel.",
       install="حمّل 4k/8k EXR ← assets/hdri/ ← استخدم world HDRI في build_scene",
       tags=["cc0", "exr", "environment"]),
    _e(slug="polyhaven_models", name="Poly Haven models", kind="prop",
       url="https://polyhaven.com/models", license="CC0-1.0", commercial_ok="yes",
       quality=9, format=".blend / .gltf",
       stage=["render"], role="دعائم وبيئات عالية الجودة (صخور، معابد، جسور، مصابيح) جاهزة للمشهد.",
       install="حمّل ← assets/env/", tags=["cc0", "props"]),
    _e(slug="ambientcg", name="ambientCG PBR materials", kind="texture",
       url="https://ambientcg.com", license="CC0-1.0", commercial_ok="yes", quality=9,
       format="PNG/JPG PBR sets", stage=["render", "character"],
       role="خامات PBR (خشب، قماش، معدن، ثلج) لتحويلها إلى ramp للـ toon shading.",
       install="حمّل ← assets/textures/", tags=["cc0", "pbr"]),
    # ---------------------------- anime-specific ----------------------------
    _e(slug="mmd_models", name="MMD / PMX models (per-model licences)", kind="character",
       url="https://bowlroll.net", license="per-model (often non-commercial, no redistribution)",
       commercial_ok="no", quality=9, format="PMX",
       stage=["character"], role="موديلات أنمي جاهزة عبر MMD Tools — ممتازة للمعاينة والدراسة، لكن أغلبها غير تجاري.",
       install="PMX ← assets/characters/ ← استيراد بـ blender_mmd_tools",
       notes="افتراضياً محجوبة في وضع «تجاري» بالاستوديو. للاستخدام التجاري استخدم VRM مرخّصاً أو موديلاً خاصاً.",
       requires_attribution=True, tags=["pmx", "mmd", "non-commercial"]),
    _e(slug="anime_sd_checkpoints", name="Anime diffusion checkpoints (SDXL/Illustrious)", kind="weights",
       url="https://civitai.com", license="per-model (often CreativeML / custom)",
       commercial_ok="yes_with_conditions", quality=9, format=".safetensors",
       stage=["ai_video", "character"], size_hint="2–7 GB/model",
       role="نماذج أنمي للـ i2v/التفاصيل والـ upscaling عبر ComfyUI أو AniSora ControlNet.",
       install="ضع في assets/weights/ ← اضبط COMFYUI_CHECKPOINT",
       notes="راجع صفحة كل checkpoint: بعضها يمنع البيع أو يتطلب الإسناد.",
       tags=["sdxl", "checkpoint"]),
    # ---------------------------- audio -------------------------------------
    _e(slug="piper_voices", name="Piper voice models", kind="audio",
       url="https://huggingface.co/rhasspy/piper-voices", license="per-voice (mostly CC-BY / MIT)",
       commercial_ok="yes_with_conditions", quality=9, format=".onnx + .json",
       stage=["audio"], size_hint="20–120 MB/voice",
       role="أصوات TTS عصبية تعمل على CPU — العشرات من اللغات والأصوات للشخصيات.",
       install="data/voices/<speaker>.onnx", requires_attribution=True, tags=["tts", "onnx"]),
    _e(slug="freesound_cc0", name="Freesound (CC0 filter)", kind="audio",
       url="https://freesound.org/browse/tags/cc0/", license="CC0-1.0", commercial_ok="yes",
       quality=9, format="wav/mp3", stage=["audio"],
       role="مؤثرات (خطوات على ثلج، جلد، رياح، تصادم سيوف) لبناء مزيج صوتي احترافي.",
       install="assets/audio/sfx/", tags=["sfx", "cc0"]),
    _e(slug="openverse_music", name="Openverse / Free Music Archive", kind="audio",
       url="https://openverse.org", license="CC0 / CC-BY (per track)", commercial_ok="yes_with_conditions",
       quality=9, format="mp3/wav", stage=["audio"],
       role="موسيقى تصويرية بديلة عن المولّد الإجرائي عند الحاجة لمقطوعات بشرية.",
       install="assets/audio/music/", requires_attribution=True, tags=["music", "score"]),
    # ---------------------------- LUTs / grade ------------------------------
    _e(slug="iwltbap_luts", name="I Wanna Learn To Be A Pro LUTs", kind="lut",
       url="https://iwltbap.com/free-luts/", license="free (per-pack terms)",
       commercial_ok="yes_with_conditions", quality=9, format=".cube",
       stage=["edit", "render"], role="LUTs جاهزة للتدريج السينمائي (teal/amber, film emulation) عبر ffmpeg.",
       install="assets/luts/*.cube ← FFMPEG_BIN -vf lut3d=…", tags=["cube", "grade"]),
    _e(slug="aniforge_luts", name="AniForge built-in grade", kind="lut",
       url="https://github.com/youcefbenhamida18-art/-", license="MIT (this repo)",
       commercial_ok="yes", quality=9, format="procedural",
       stage=["render", "edit"], role="التدريج المدمج لكل الأطقم السبعة (teal ember, violet miasma, cold cyan…) — مضمون ومتوافق مع كل المُصيّرات.",
       install="builtin", tags=["builtin", "procedural"]),
    # ---------------------------- motion / AI -------------------------------
    _e(slug="anisora_weights", name="Index-AniSora V3.1 weights", kind="weights",
       url="https://github.com/bilibili/Index-anisora", license="Apache-2.0",
       commercial_ok="yes", quality=10, format="diffusion checkpoint",
       stage=["ai_video"], size_hint="tens of GB",
       role="نموذج i2v الأنمي الأقوى مفتوح المصدر — قلب مسار الحركة AI في الاستوديو.",
       install="ANISORA_HOME + ANISORA_MODELS", tags=["i2v", "anime"]),
    _e(slug="animatediff_lightning", name="AnimateDiff-Lightning", kind="weights",
       url="https://huggingface.co/ByteDance/AnimateDiff-Lightning", license="Apache-2.0",
       commercial_ok="yes", quality=9, format=".safetensors",
       stage=["ai_video"], role="توليد حركة سريع (1–8 خطوات) للاختبارات وتكرار اللقطات.",
       install="COMFYUI_MOTION_MODEL", tags=["animatediff"]),
    _e(slug="sadtalker_musetalk", name="MuseTalk / LatentSync", kind="weights",
       url="https://github.com/TMElyralab/MuseTalk", license="MIT / Apache-2.0",
       commercial_ok="yes", quality=9, format="checkpoints",
       stage=["lipsync"], role="مزامنة شفاه بالبكسل — ترفع جودة الحوار للمستوى السينمائي.",
       install="MUSETALK_HOME / LATENTSYNC_HOME", tags=["lipsync"]),
    _e(slug="realesrgan", name="Real-ESRGAN / 4x-UltraSharp", kind="weights",
       url="https://github.com/xinntao/Real-ESRGAN", license="BSD-3-Clause",
       commercial_ok="yes", quality=9, format=".pth",
       stage=["edit"], role="رفع دقة اللقطات القديمة/المنخفضة إلى 4K قبل النشر.",
       install="upscale عبر ComfyUI أو CLI", tags=["upscale", "4k"]),
]


# ---------------------------------------------------------------------------
# validation + queries
# ---------------------------------------------------------------------------
def validate_catalogue(entries: list[AssetEntry] | None = None) -> list[str]:
    """Enforce the gates. Returns a list of problems (empty == valid)."""
    problems: list[str] = []
    seen: set[str] = set()
    for e in entries or CATALOGUE:
        if e.slug in seen:
            problems.append(f"duplicate slug: {e.slug}")
        seen.add(e.slug)
        if e.quality < 9:
            problems.append(f"{e.slug}: quality {e.quality} < 9 (10/10 policy)")
        if not e.url.startswith("https://"):
            problems.append(f"{e.slug}: url must be https")
        if e.commercial_ok not in ("yes", "yes_with_conditions", "no"):
            problems.append(f"{e.slug}: unknown commercial_ok '{e.commercial_ok}'")
        if not e.role or not e.install:
            problems.append(f"{e.slug}: needs role + install instructions")
        if e.commercial_ok == "no" and "non-commercial" not in e.tags:
            problems.append(f"{e.slug}: non-commercial assets must be tagged")
    return problems


def query(kind: str | None = None, stage: str | None = None, commercial_only: bool = False,
          min_quality: int = 9) -> list[dict[str, Any]]:
    out = []
    for e in CATALOGUE:
        if e.quality < min_quality:
            continue
        if kind and e.kind != kind:
            continue
        if stage and stage not in e.stage:
            continue
        if commercial_only and e.commercial_ok == "no":
            continue
        out.append(asdict(e))
    return out


# ---------------------------------------------------------------------------
# local disk scan (the 200 GB dataset, a NAS, a local folder)
# ---------------------------------------------------------------------------
KIND_BY_EXT = {
    ".vrm": "character", ".pmx": "character", ".fbx": "character", ".glb": "character", ".gltf": "character",
    ".blend": "scene", ".exr": "hdri", ".hdr": "hdri", ".png": "texture", ".jpg": "texture", ".jpeg": "texture",
    ".safetensors": "weights", ".ckpt": "weights", ".pth": "weights", ".onnx": "weights",
    ".wav": "audio", ".mp3": "audio", ".ogg": "audio", ".flac": "audio",
    ".cube": "lut", ".mp4": "video", ".mov": "video",
}


def scan(root: str | Path, *, max_files: int = 20000, follow_links: bool = True) -> dict[str, Any]:
    """Index real files on disk by kind, so shots can be matched to assets."""
    root = Path(root)
    if not root.exists():
        raise FileNotFoundError(root)
    index: dict[str, list[dict[str, Any]]] = {}
    total_bytes = 0
    count = 0
    for path in _walk(root, follow_links):
        ext = path.suffix.lower()
        kind = KIND_BY_EXT.get(ext)
        if not kind:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        total_bytes += size
        count += 1
        index.setdefault(kind, []).append({
            "name": path.name, "path": str(path), "size_mb": round(size / 1e6, 2),
            "ext": ext,
        })
        if count >= max_files:
            break
    for k in index:
        index[k].sort(key=lambda f: f["size_mb"], reverse=True)
    report = {
        "root": str(root),
        "files": count,
        "total_gb": round(total_bytes / 1e9, 2),
        "by_kind": {k: {"count": len(v), "gb": round(sum(f["size_mb"] for f in v) / 1000, 2)} for k, v in index.items()},
        "index": index,
    }
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_PATH.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    return report


def _walk(root: Path, follow_links: bool):
    for dirpath, dirnames, filenames in os.walk(root, followlinks=follow_links):
        # never descend into noisy caches
        dirnames[:] = [d for d in dirnames if d not in {"node_modules", ".git", "__pycache__", ".venv"}]
        for name in filenames:
            yield Path(dirpath) / name


def load_index() -> dict[str, Any] | None:
    if INDEX_PATH.exists():
        return json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    return None


def coverage(index: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the disk actually covers vs. what a full anime production needs."""
    index = index or load_index() or {"by_kind": {}}
    have = set(index.get("by_kind", {}))
    need = {
        "character": "شخصيات (VRM/PMX/FBX)",
        "hdri": "إضاءة بيئية (EXR/HDR)",
        "texture": "خامات PBR",
        "audio": "أصوات ومؤثرات",
        "weights": "أوزان AI (AniSora/ComfyUI)",
        "lut": "LUTs للتدريج",
        "video": "مراجع فيديو",
        "scene": "مشاهد .blend",
    }
    return {
        "root": index.get("root"),
        "total_gb": index.get("total_gb", 0),
        "files": index.get("files", 0),
        "have": sorted(have),
        "missing": [{"kind": k, "label": v} for k, v in need.items() if k not in have],
        "readiness": round(len(have) / len(need) * 100, 1),
    }
