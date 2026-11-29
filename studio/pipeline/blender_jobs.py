"""Translate an AniForge shot into a Blender job manifest.

The manifest is consumed by ``studio/blender/build_scene.py`` (run inside
Blender). Keeping the translation here means we can unit-test it without a
Blender install, and the UI can show exactly what Blender will receive.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..core.director import prompt_for_shot
from ..core.models import STYLE_PRESETS

# Renderer settings that actually exist in Blender 4.x / Goo Engine
MOVES = {
    "push_in": ("dolly", 0.18),
    "dolly_back": ("dolly", -0.18),
    "orbit_arc": ("orbit", 26.0),
    "rise_crane": ("crane", 0.35),
    "handheld": ("handheld", 0.012),
    "whip_pan": ("pan", 34.0),
    "macro_eyes": ("dolly", 0.42),
    "static": ("static", 0.0),
}


def build_blender_job_manifest(project: dict[str, Any], shot: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    preset = STYLE_PRESETS.get(shot.get("style") or project["style"]["preset"], STYLE_PRESETS["demon_slayer_night"])
    move, amount = MOVES.get(shot.get("camera", {}).get("move", "push_in"), ("dolly", 0.18))
    manifest = {
        "project": project["slug"],
        "title": project["title"],
        "shot": shot["code"],
        "blend_file": str(Path(out_dir) / f"{shot['code']}.blend"),
        "frames_dir": str(Path(out_dir) / "blender_frames"),
        "render": {
            "engine": "BLENDER_EEVEE_NEXT",
            "resolution": shot.get("resolution", [1920, 1080]),
            "fps": shot.get("fps", 24),
            "frame_start": 1,
            "frame_end": int(shot.get("frames", 48)),
            "film_transparent": False,
            "samples": 64,
        },
        "style": {
            "preset": preset["label"],
            "palette": preset["palette"],
            "key_temp": preset["key_temp"],
            "rim_color": preset["rim_color"],
            "rim_strength": preset["rim_strength"],
            "fill_ratio": preset["fill_ratio"],
            "exposure": preset["exposure"],
            "bloom": preset["bloom"],
            "outline_px": preset["outline_px"],
            "cel_steps": preset["cel_steps"],
            "fog_density": preset["fog_density"],
            "fog_color": preset["fog_color"],
            "fx": preset["fx"],
            "grade_lut": preset["grade_lut"],
        },
        "camera": {
            "lens_mm": shot.get("camera", {}).get("focal_mm", 85),
            "height_m": shot.get("camera", {}).get("height", 1.55),
            "move": move,
            "amount": amount,
            "move_label": shot.get("camera", {}).get("move"),
        },
        "characters": [
            {
                "name": c["name"],
                "role": c["role"],
                "height_m": c.get("height_m", 1.72),
                "rig": c.get("rig", "rigify_humanoid"),
                "model": c.get("model_path") or c.get("model_source", "placeholder_body"),
                "hair": c.get("hair"),
                "eyes": c.get("eyes"),
                "outfit": c.get("outfit"),
                "sword": c.get("sword"),
                "fx": c.get("fx_affinity"),
            }
            for c in project.get("characters", [])
            if c["id"] in shot.get("characters", [])
        ],
        "passes": {
            "depth": True,
            "lineart": True,
            "normal": True,
            "mist": True,
            "cryptomatte": False,
        },
        "ai": {
            "prompt": prompt_for_shot(project, shot),
            "negative": shot.get("negative", ""),
            "motion_score": round(2.0 + 2.0 * float(shot.get("motion", 0.6)), 2),
            "seed": shot.get("seed"),
        },
        "audio": {
            "dialogue": shot.get("dialogue", {}).get("text", ""),
            "mouth_cues": str(Path(out_dir) / "mouth_cues.json"),
        },
    }
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "blender_job.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
