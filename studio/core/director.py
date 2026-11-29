"""The Director: turns a one-paragraph brief into a shootable episode.

No network, no LLM required — a deterministic intent parser + beat sheet.
Optional LLM planning can be layered on top (see ``integrations.llm_planner``);
this module is the guaranteed-offline floor.

Public API
----------
``plan_episode(brief, ...) -> dict``   full episode (characters + shots)
``prompt_for_shot(project, shot)``     production-ready prompt for AniSora/ComfyUI
"""
from __future__ import annotations

import hashlib
import random
import re
from typing import Any

from .models import ACTION_TEMPLATES, STYLE_PRESETS, blank_character, blank_shot, blank_project

# ---------------------------------------------------------------------------
# Intent parsing — Arabic + English keywords
# ---------------------------------------------------------------------------
STYLE_HINTS: dict[str, tuple[str, ...]] = {
    "demon_slayer_infinity": ("قلعة اللانهاية", "infinity castle", "muzan", "موزان", "قصر", "castle", "دم"),
    "snow_finale": ("ثلج", "snow", "شتاء", "winter", "جليد", "ice", "برد"),
    "sunset_duel": ("غروب", "sunset", "dusk", "شفق", "صحراء", "desert", "رمل"),
    "wisteria_calm": ("زهور", "wisteria", "هادئ", "calm", "غابة", "forest", "بستان"),
    "taisho_neon": ("طايشو", "taisho", "شارع", "street", "مدينة", "city", "مصباح", "lantern", "نيون", "neon"),
    "shonen_dawn": ("فجر", "dawn", "شروق", "sunrise", "بطل", "hero", "شونين", "shonen"),
    "demon_slayer_night": ("ليل", "night", "قمر", "moon", "معركة", "battle", "شيطان", "demon"),
}

ACTION_HINTS: dict[str, tuple[str, ...]] = {
    "flame_breath": ("نار", "flame", "لهب", "fire", "تنفس", "breath", "حريق"),
    "water_form": ("ماء", "water", "سيف", "sword", "موج", "wave", "تدفق"),
    "dialogue": ("حوار", "dialogue", "كلام", "يتكلم", "talk", "يقول", "وداع", "وديعة"),
    "walk_cycle": ("مشي", "walk", "يسير", "طريق", "journey", "رحلة"),
    "reveal": ("ظهور", "reveal", "يكشف", "unmask", "بطولي", "مفاجئ"),
    "duel": ("نزال", "duel", "مواجهة", "fight", "قتال", "معركة", "تصادم"),
}

NAME_RE = re.compile(r"(?:اسمه|اسمها|called|named|بطلنا|البطل)\s*[:\-]?\s*([\u0600-\u06FFA-Z][\u0600-\u06FFa-zA-Z]{2,18})")


def _score(hints: tuple[str, ...], text: str) -> int:
    low = text.lower()
    return sum(1 for h in hints if h.lower() in low)


def detect_style(brief: str) -> str:
    best, best_score = "demon_slayer_night", 0
    for style, hints in STYLE_HINTS.items():
        s = _score(hints, brief)
        if s > best_score:
            best, best_score = style, s
    return best


def detect_action(brief: str) -> str:
    best, best_score = "duel", 0
    for action, hints in ACTION_HINTS.items():
        s = _score(hints, brief)
        if s > best_score:
            best, best_score = action, s
    return best


def detect_character_count(brief: str) -> int:
    low = brief.lower()
    words = {
        1: ("وحيد", "solo", "منفرد", "بمفرده"),
        3: ("ثلاثة", "three", "فريق", "team", "قروي"),
        4: ("أربعة", "اربعة", "four", "عصابة", "squad"),
    }
    for n, hints in sorted(words.items(), reverse=True):
        if any(h in low for h in hints):
            return n
    if any(h in low for h in ("خصم", "rival", "نزال", "duel", "مواجهة", "خصمان", "two")):
        return 2
    return 2


NAME_STOPWORDS = {"اسمه", "اسمها", "البطل", "بطلنا", "called", "named", "the", "hero"}


NAME_LEAD_IN = re.compile(r"(بطلنا|البطل|hero|the protagonist)\s*(اسمه|اسمها|called|named)\s*")


def extract_names(brief: str) -> list[str]:
    """Pull character names out of a brief, ignoring the keyword itself."""
    text = NAME_LEAD_IN.sub(r"\2 ", brief)
    names = NAME_RE.findall(text)
    # also accept "NAME يحمل/يواجه/تنفس" style leading names in Arabic briefs
    seen: list[str] = []
    for n in names:
        n = n.strip()
        if n.lower() in NAME_STOPWORDS or n in NAME_STOPWORDS:
            continue
        if n not in seen:
            seen.append(n)
    return seen[:4]


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------
CAMERA_PHRASES = {
    "push_in": "slow dolly push-in, 85mm equivalent, shallow depth of field",
    "dolly_back": "smooth dolly-out revealing the set, 50mm",
    "orbit_arc": "half-circle orbiting tracking shot, 35mm, parallax",
    "rise_crane": "crane rising from ground level to chest height",
    "handheld": "handheld camera with subtle organic shake",
    "whip_pan": "fast whip pan with motion smear",
    "macro_eyes": "extreme macro on the eyes, iris detail, specular highlights",
    "static": "locked-off tripod shot, composed for 2.39:1",
}

SHOT_SIZE_PHRASES = {
    "extreme_wide": "extreme wide establishing shot",
    "wide": "wide shot, full body",
    "medium": "medium shot, waist up",
    "close": "close-up of the face",
    "extreme_close": "extreme close-up",
    "over_shoulder": "over-the-shoulder framing",
}


def _character_tokens(ch: dict[str, Any]) -> str:
    outfit = ch.get("outfit", {})
    hair = ch.get("hair", {})
    eyes = ch.get("eyes", {})
    parts = [
        f"{ch['name']}",
        f"{ch.get('height_m', 1.7):.2f}m",
        f"hair {hair.get('color', '#111')} {hair.get('style', 'straight')}",
        f"eyes {eyes.get('iris_color', '#a33')} {eyes.get('pupil_shape', 'round')} pupil",
        f"{outfit.get('type', 'uniform')} in {outfit.get('primary', '#111')} "
        f"and {outfit.get('secondary', '#eee')} with {outfit.get('accent', '#c33')} accents, "
        f"{outfit.get('pattern', 'plain')} pattern",
    ]
    if ch.get("sword", {}).get("present"):
        parts.append("katana with brass tsuba")
    if ch.get("fx_affinity"):
        parts.append(f"aura affinity: {ch['fx_affinity']}")
    return ", ".join(parts)


def prompt_for_shot(project: dict[str, Any], shot: dict[str, Any]) -> str:
    """A production prompt in the phrasing Index-AniSora / SDXL-Anime expect."""
    preset = STYLE_PRESETS.get(shot.get("style", ""), STYLE_PRESETS["demon_slayer_night"])
    cast = [c for c in project.get("characters", []) if c["id"] in shot.get("characters", [])]
    cast_txt = "; ".join(_character_tokens(c) for c in cast) or "lone silhouette in the fog"
    cam = shot.get("camera", {})
    lines = [
        "3D anime cinematography in the visual language of Demon Slayer: Kimetsu no Yaiba,",
        "cel-shaded NPR rendering with clean ink outlines and hand-painted backgrounds,",
        f"{SHOT_SIZE_PHRASES.get(cam.get('shot_size', 'medium'), 'medium shot')},",
        f"{CAMERA_PHRASES.get(cam.get('move', 'push_in'), 'slow push-in')},",
        f"cast: {cast_txt}.",
        f"action beat: {shot.get('beat') or shot.get('title') or 'tense standoff'}.",
        f"atmosphere: {preset['summary']}",
        f"palette: {', '.join(preset['palette'])}.",
        f"lighting: key {preset['key_temp']}K, rim {preset['rim_color']} "
        f"at {preset['rim_strength']}x, fill ratio {preset['fill_ratio']},"
        f" volumetric fog {preset['fog_density']}.",
        f"fx: {preset['fx']}, sakuga-style impact frames on the strongest beat.",
        "camera: 35mm anamorphic, subtle chromatic aberration, filmic grain, 2.39:1 composition.",
        f"motion strength: {shot.get('motion', 0.6)}.",
    ]
    if shot.get("dialogue", {}).get("text"):
        lines.append(f"lip-sync line ({shot['dialogue'].get('language', 'ja')}): {shot['dialogue']['text']}")
    return " ".join(lines)


# ---------------------------------------------------------------------------
# Episode planner
# ---------------------------------------------------------------------------
def _rng(seed_text: str) -> random.Random:
    digest = hashlib.sha256(seed_text.encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def plan_episode(
    brief: str,
    *,
    title: str = "AniForge Episode",
    runtime_s: int = 60,
    style: str | None = None,
    action: str | None = None,
    characters: int | None = None,
    fps: int = 24,
    resolution: tuple[int, int] = (1920, 1080),
    seed: int | None = None,
) -> dict[str, Any]:
    brief = (brief or "").strip()
    if not brief:
        raise ValueError("brief must not be empty")

    style = style if style in STYLE_PRESETS else detect_style(brief)
    action = action if action in ACTION_TEMPLATES else detect_action(brief)
    n_char = max(1, min(6, characters or detect_character_count(brief)))
    seed = int(seed if seed is not None else int(hashlib.sha256(brief.encode()).hexdigest()[:8], 16))
    rng = _rng(f"{brief}|{seed}")

    preset = STYLE_PRESETS[style]
    project = blank_project(slug="pending", title=title)
    project["logline"] = brief[:400]
    project["style"].update(
        {
            "preset": style,
            "summary": preset["summary"],
            "palette": list(preset["palette"]),
            "lut": preset["grade_lut"],
            "grain": preset["grain"],
            "seed": seed,
        }
    )
    project["engine"]["fps"] = fps
    project["engine"]["resolution"] = list(resolution)
    project["episode"]["runtime_s"] = runtime_s

    # ---- cast -------------------------------------------------------------
    names = extract_names(brief)
    roles = ["lead", "rival", "mentor", "creature", "crowd", "crowd"]
    archetypes = ["sheath", "ember", "tide", "violet", "frost", "lantern"]
    for i in range(n_char):
        name = names[i] if i < len(names) else f"{archetypes[i % len(archetypes)].title()}"
        ch = blank_character(name, roles[i % len(roles)], palette_shift=i)
        ch["fx_affinity"] = {"lead": preset["fx"].split("_")[0], "rival": "water"}.get(ch["role"], "wind")
        # nudge the palette per character so two leads never read as clones
        shift = (i * 0.17) % 1.0
        ch["outfit"]["accent"] = preset["palette"][(3 + i) % len(preset["palette"])]
        ch["outfit"]["primary"] = preset["palette"][(0 + i) % len(preset["palette"])]
        ch["eyes"]["iris_color"] = preset["palette"][(2 + i) % len(preset["palette"])]
        ch["hair"]["color"] = "#0d0b0a" if shift < 0.5 else "#e8e2d4"
        project["characters"].append(ch)

    # ---- beat sheet -> shots ----------------------------------------------
    tpl = ACTION_TEMPLATES[action]
    beats = list(tpl["beats"])
    avg_shot = 4.0 if action == "dialogue" else 3.0
    n_shots = max(len(beats), min(24, max(3, round(runtime_s / avg_shot))))
    shot_sizes = ["extreme_wide", "wide", "medium", "close", "extreme_close"]
    moves = list(CAMERA_PHRASES.keys())
    focal_by_size = {"extreme_wide": 24, "wide": 35, "medium": 50, "close": 85, "extreme_close": 100}

    for i in range(n_shots):
        beat = beats[i % len(beats)]
        if i % len(beats) == 0 and i:
            beat = rng.choice(beats)
        size = shot_sizes[min(len(shot_sizes) - 1, int(i / max(1, n_shots) * len(shot_sizes)))]
        move = moves[i % len(moves)] if i else "push_in"
        if i == n_shots - 1:
            move = "dolly_back"
        shot = blank_shot(f"SH{i + 1:03d}", i)
        shot.update(
            {
                "title": f"{ACTION_TEMPLATES[action]['label']} — {beat}",
                "beat": beat,
                "style": style,
                "action": action,
                "motion": round(float(tpl["motion"]) * (0.75 + rng.random() * 0.5), 2),
                "frames": int(avg_shot * fps) if action != "dialogue" else int(3.0 * fps),
                "fps": fps,
                "resolution": list(resolution),
                "seed": seed + i * 7919,
                "camera": {
                    "move": move,
                    "shot_size": size,
                    "focal_mm": focal_by_size[size],
                    "height": round(1.2 + rng.random() * 0.8, 2),
                },
                "characters": [c["id"] for c in project["characters"]],
                "status": "planned",
            }
        )
        if action == "dialogue" and i % 2 == 0:
            speaker = project["characters"][i % n_char]
            shot["dialogue"] = {
                "text": _dialogue_line(rng, speaker["name"], brief),
                "speaker": speaker["id"],
                "audio_path": None,
                "language": "ja",
            }
        shot["prompt"] = prompt_for_shot(project, shot)
        project["shots"].append(shot)

    # ---- continuity notes / production plan --------------------------------
    project["plan"] = {
        "seed": seed,
        "style": style,
        "action": action,
        "shot_count": n_shots,
        "estimated_runtime_s": round(sum(s["frames"] for s in project["shots"]) / fps, 2),
        "render_targets": ["blender", "goo_engine"],
        "ai_targets": ["anisora_v3_i2v", "comfyui_controlnet"],
        "continuity": _continuity_notes(project),
        "checklist": [
            "تثبيت Goo Engine وضبط Toon Shader (ANF_Toon)",
            "استيراد الشخصيات VRM/PMX + Rigify وضبط الأوزان",
            "تصدير depth/lineart pass لكل لقطة عبر Blender",
            "توليد i2v عبر AniSora V3 (motion 2.0–4.0) ثم deflicker",
            "توليد الصوت: Piper TTS + LatentSync للشفاه",
            "التجميع والتصحيح اللوني في ffmpeg (LUT + grain)",
        ],
    }
    return project


def _dialogue_line(rng: random.Random, name: str, brief: str) -> str:
    lines = [
        f"{name}: أنا لا أتوقف هنا.",
        f"{name}: هذه المرة لن أهرب.",
        f"{name}: انظر إلى ما بعده... لا شيء سوى القمر.",
        f"{name}: لو كان الأمل سيفاً، لكان هذا السيف أملنا.",
        f"{name}: اسمي لا يهم — المهم أن تذكر هذه الليلة.",
        f"{name}: هناك دائماً من يقف في وجه الظلام.",
    ]
    return rng.choice(lines)


def _continuity_notes(project: dict[str, Any]) -> list[str]:
    notes = []
    for i, shot in enumerate(project["shots"]):
        prev = project["shots"][i - 1] if i else None
        if prev and prev["camera"]["shot_size"] != shot["camera"]["shot_size"]:
            notes.append(f"{prev['code']} → {shot['code']}: تغيير حجم اللقطة، اضبط محور النظر (eyeline).")
    if project["style"]["preset"] in ("snow_finale", "wisteria_calm"):
        notes.append("مشاهد هادئة: حافظ على سرعة كاميرا منخفضة < 0.3 لتجنب الاهتزاز.")
    notes.append("حافظ على اتجاه الضوء الرئيسي ثابتاً في كل اللقطات المتتالية.")
    return notes
