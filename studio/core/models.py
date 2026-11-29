"""Data model + style presets.

The seven "style" values map directly onto renderer settings that exist in
Blender's EEVEE/Goo Engine pipeline, so a choice made in the UI becomes real
numbers in the generated .blend file (see studio/pipeline/blender_jobs.py).
"""
from __future__ import annotations

import time
from typing import Any

from .store import new_id, now

# ----------------------------------------------------------------------------
# Style presets — "Demon Slayer class" grading. Values are production-plausible,
# not magic numbers: exposure/key/fill ratios, bloom, outline width in px, etc.
# ----------------------------------------------------------------------------
STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "demon_slayer_night": {
        "label": "Demon Slayer — Night Battle (ليل المعركة)",
        "summary": "Teal night air, ember rim light, hard cel shadows, water/flame FX.",
        "palette": ["#0b1d2a", "#123546", "#2a6f7f", "#f0a35e", "#ff5d3a", "#ffe8c9"],
        "key_temp": 7200,
        "rim_color": "#ff6a3d",
        "rim_strength": 6.5,
        "fill_ratio": 0.12,
        "exposure": 0.18,
        "bloom": 0.55,
        "outline_px": 2.4,
        "shadow_softness": 0.12,
        "cel_steps": 3,
        "fog_density": 0.022,
        "fog_color": "#12303a",
        "fx": "flame_water",
        "grade_lut": "teal_ember",
        "grain": 0.06,
        "chromatic_aberration": 0.0016,
    },
    "demon_slayer_infinity": {
        "label": "Infinity Castle — Magenta Miasma (قلعة اللانهاية)",
        "summary": "Violet fog, bioluminescent teal, drifting paper lanterns and petals.",
        "palette": ["#140a1e", "#2a1440", "#7b2d6b", "#b14d8e", "#56f0d6", "#f6e5c8"],
        "key_temp": 6400,
        "rim_color": "#56f0d6",
        "rim_strength": 5.0,
        "fill_ratio": 0.10,
        "exposure": -0.6,
        "bloom": 0.75,
        "outline_px": 2.8,
        "shadow_softness": 0.08,
        "cel_steps": 3,
        "fog_density": 0.035,
        "fog_color": "#2a1440",
        "fx": "petals_embers",
        "grade_lut": "violet_miasma",
        "grain": 0.08,
        "chromatic_aberration": 0.0022,
    },
    "sunset_duel": {
        "label": "Sunset Duel (غروب المعركة)",
        "summary": "Low golden sun, long shadows, dust motes, saturated orange sky.",
        "palette": ["#2a1206", "#6b2f12", "#c85a24", "#f0933c", "#ffd27a", "#fff3dc"],
        "key_temp": 3600,
        "rim_color": "#ffd27a",
        "rim_strength": 4.2,
        "fill_ratio": 0.18,
        "exposure": 0.15,
        "bloom": 0.4,
        "outline_px": 2.0,
        "shadow_softness": 0.20,
        "cel_steps": 3,
        "fog_density": 0.014,
        "fog_color": "#c85a24",
        "fx": "dust_sparks",
        "grade_lut": "golden_dusk",
        "grain": 0.05,
        "chromatic_aberration": 0.0012,
    },
    "wisteria_calm": {
        "label": "Wisteria Calm (هدوء الأشجار)",
        "summary": "Soft violet/blue ambience, gentle contrast — for quiet dialogue beats.",
        "palette": ["#101a2b", "#26324d", "#5b6f9a", "#a48fd0", "#e6c8f0", "#fbf5ff"],
        "key_temp": 5600,
        "rim_color": "#c9b6ff",
        "rim_strength": 2.4,
        "fill_ratio": 0.35,
        "exposure": 0.35,
        "bloom": 0.30,
        "outline_px": 1.8,
        "shadow_softness": 0.45,
        "cel_steps": 4,
        "fog_density": 0.010,
        "fog_color": "#5b6f9a",
        "fx": "petals",
        "grade_lut": "soft_wisteria",
        "grain": 0.03,
        "chromatic_aberration": 0.0008,
    },
    "snow_finale": {
        "label": "Snow Finale (نهاية الثلج)",
        "summary": "Cold cyan, high key snow bounce, breath fog, falling snow particles.",
        "palette": ["#0a1620", "#1d3a4d", "#4c7f96", "#a9d4e0", "#e8f7fb", "#ffffff"],
        "key_temp": 8200,
        "rim_color": "#a9d4e0",
        "rim_strength": 3.2,
        "fill_ratio": 0.40,
        "exposure": 0.55,
        "bloom": 0.35,
        "outline_px": 1.6,
        "shadow_softness": 0.50,
        "cel_steps": 4,
        "fog_density": 0.018,
        "fog_color": "#a9d4e0",
        "fx": "snow",
        "grade_lut": "cold_cyan",
        "grain": 0.04,
        "chromatic_aberration": 0.0010,
    },
    "taisho_neon": {
        "label": "Taisho Neon (طايشو نيون)",
        "summary": "Lantern-warm street with cyan neon bokeh — the classic Taisho vibe.",
        "palette": ["#1a0f0c", "#3d1d16", "#b8442a", "#ff8a3d", "#37d6c9", "#ffe9c2"],
        "key_temp": 3000,
        "rim_color": "#37d6c9",
        "rim_strength": 5.5,
        "fill_ratio": 0.12,
        "exposure": 0.0,
        "bloom": 0.65,
        "outline_px": 2.2,
        "shadow_softness": 0.18,
        "cel_steps": 3,
        "fog_density": 0.028,
        "fog_color": "#3d1d16",
        "fx": "lanterns_bokeh",
        "grade_lut": "amber_cyan",
        "grain": 0.07,
        "chromatic_aberration": 0.0020,
    },
    "shonen_dawn": {
        "label": "Shonen Dawn (فجر الشونين)",
        "summary": "High-key sunrise, speed-line accents, clean halo rim for hero shots.",
        "palette": ["#241a2e", "#4a3357", "#8c6aa8", "#f0a6b8", "#ffd9a0", "#ffffff"],
        "key_temp": 4200,
        "rim_color": "#ffd9a0",
        "rim_strength": 3.8,
        "fill_ratio": 0.30,
        "exposure": 0.45,
        "bloom": 0.50,
        "outline_px": 1.9,
        "shadow_softness": 0.30,
        "cel_steps": 4,
        "fog_density": 0.012,
        "fog_color": "#8c6aa8",
        "fx": "sparks_speedlines",
        "grade_lut": "dawn_halo",
        "grain": 0.04,
        "chromatic_aberration": 0.0014,
    },
}

# Preset camera moves usable by both renderers.
CAMERA_MOVES = {
    "push_in": "دفع بطيء للأمام (Push In)",
    "dolly_back": "سحب للخلف (Dolly Back)",
    "orbit_arc": "دوران نصف دائري (Orbit Arc)",
    "rise_crane": "ارتفاع كرين (Crane Rise)",
    "handheld": "محمول باليد (Handheld Shake)",
    "whip_pan": "بان سريع (Whip Pan)",
    "macro_eyes": "ماكرو على العينين (Macro Eyes)",
    "static": "ثابت (Static)",
}

ACTION_TEMPLATES: dict[str, dict[str, Any]] = {
    "duel": {
        "label": "نزال (Duel)",
        "beats": ["يقف الخصمان في صمت", "خطوة إلى الأمام", "اندفاع مباغت", "تصادم السيوف", "قفزة إلى الخلف", "لحظة تنفس"],
        "motion": 0.9,
        "fx": "impact_frames",
    },
    "flame_breath": {
        "label": "تنفس النار (Flame Breath)",
        "beats": ["شهيق وتجميع الطاقة", "تركز الضوء", "إطلاق", "مشهد المواجهة", "أثر النار", "تعافي"],
        "motion": 1.0,
        "fx": "fire_streak",
    },
    "water_form": {
        "label": "تنفس الماء (Water Form)",
        "beats": ["سحب السيف", "تكوّن الماء", "دوامة", "ضربة قوسية", "رذاذ", "هبوط"],
        "motion": 0.85,
        "fx": "water_spiral",
    },
    "walk_cycle": {
        "label": "مشية هادئة (Walk Cycle)",
        "beats": ["خطوة يسار", "تسليم الوزن", "خطوة يمين", "تسليم الوزن", "متابعة الشعر", "متابعة العباءة"],
        "motion": 0.35,
        "fx": "cloth_follow",
    },
    "dialogue": {
        "label": "حوار درامي (Dialogue)",
        "beats": ["نظرة جانبية", "تكلم الشخصية", "رد الطرف الآخر", "صمت مشحون", "انصراف"],
        "motion": 0.15,
        "fx": "eyeline",
    },
    "reveal": {
        "label": "ظهور بطولي (Hero Reveal)",
        "beats": ["ظل في الضباب", "خطوة", "ظهور الوجه", "رفع السيف", "هالة النهاية"],
        "motion": 0.5,
        "fx": "halo",
    },
}

RIG_PRESETS = ["rigify_humanoid", "mmd_pmx", "vroid_vrm", "custom_fbx", "placeholder_body"]


def blank_character(name: str, role: str = "lead", palette_shift: int = 0) -> dict[str, Any]:
    return {
        "id": new_id("chr"),
        "name": name,
        "role": role,  # lead | rival | mentor | creature | crowd
        "species": "human",
        "model_source": "placeholder_body",
        "model_path": None,
        "rig": "rigify_humanoid",
        "height_m": 1.72,
        "palette_shift": palette_shift,
        "voice": {"engine": "piper", "speaker": "male_hero", "pitch": 0.0, "speed": 1.0},
        "hair": {"style": "long_layer", "color": "#1b1410", "twin_tails": False},
        "eyes": {"iris_color": "#c8341f", "pupil_shape": "slit", "glow": 0.35, "veins": 0.6},
        "outfit": {
            "type": "haori_uniform",
            "primary": "#16202c",
            "secondary": "#e8e2d4",
            "accent": "#c8341f",
            "pattern": "cloud_checker",
        },
        "sword": {"present": True, "nihonto": True, "guard_color": "#c9a227"},
        "fx_affinity": "flame",
        "notes": "",
        "created_at": now(),
    }


def blank_shot(code: str, index: int = 0) -> dict[str, Any]:
    return {
        "id": new_id("sht"),
        "code": code,
        "index": index,
        "title": "",
        "beat": "",
        "prompt": "",
        "negative": "lowres, extra limbs, deformed hands, watermark, text, "
        "morphing face, flicker, color banding",
        "style": "demon_slayer_night",
        "characters": [],
        "camera": {"move": "push_in", "shot_size": "medium", "focal_mm": 85, "height": 1.55},
        "frames": 48,
        "fps": 24,
        "resolution": [1920, 1080],
        "seed": 0,
        "motion": 0.6,
        "dialogue": {"text": "", "speaker": None, "audio_path": None, "language": "ja"},
        "depth_control": True,
        "action": "duel",
        "status": "draft",  # draft|planned|queued|rendered|approved
        "renders": {},
        "job_ids": [],
        "created_at": now(),
    }


def blank_project(slug: str, title: str) -> dict[str, Any]:
    return {
        "slug": slug,
        "title": title,
        "logline": "",
        "style": {
            "preset": "demon_slayer_night",
            "summary": STYLE_PRESETS["demon_slayer_night"]["summary"],
            "palette": list(STYLE_PRESETS["demon_slayer_night"]["palette"]),
            "lut": "teal_ember",
            "grain": 0.06,
            "letterbox": True,
            "minna_tone": 0.15,
        },
        "engine": {
            "renderer": "aniforge_preview",  # aniforge_preview | blender | goo_engine | anisora
            "fps": 24,
            "resolution": [1920, 1080],
            "outline": True,
            "motion_blur": True,
            "bloom": True,
            "blender_bin": "blender",
        },
        "pipeline_targets": ["blender", "goo_engine"],
        "characters": [],
        "shots": [],
        "episode": {"number": 1, "title": "Pilot", "runtime_s": 60},
        "integrations": {},
        "created_at": now(),
        "updated_at": now(),
    }
