"""Fight shot builder — turns a project `shot` into a rendered 3D fight frame set.

This is the bridge between the studio's data model and the 3D renderer:

* picks the two fighters (from the project's cast, or the bundled rigged models),
* chooses the choreography for each side from the shot's action beat,
* drives the fight camera from the shot's authored camera (size → distance,
  move → dolly/orbit/shake),
* writes PNG frames + an mp4 exactly like the NPR path, so editing, grading,
  music and publishing work unchanged.
"""
from __future__ import annotations

import json
import os
import zlib
import subprocess
import time
from pathlib import Path
from typing import Any

import numpy as np

from ..core.store import ROOT
from .enhance import EnhanceSettings
from .scene3d import Fighter, FightRenderer, SceneConfig

# assets live beside the repo, not under the data dir
REPO_ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(os.environ.get("ANIFORGE_CHARACTERS", REPO_ROOT / "assets" / "characters"))

# which bundled rig plays which beat (all MIT, three.js examples)
RIGS = {
    "hero": "Soldier.glb",        # armoured swordsman (MIT)
    "rival": "Xbot.glb",          # lean android (MIT)
    "ally": "Michelle.glb",       # second silhouette + different palette (MIT)
    "anime": "Aoi.vrm",           # VRoid anime heroine (MToon) — تُستخدم إن وُجدت
}

BEAT_TO_MOVES = {
    "duel": ("slash_combo", "block_hit"),
    "flame_breath": ("slash_combo", "dodge_counter"),
    "water_form": ("lunge_thrust", "block_hit"),
    "reveal": ("idle_guard", "idle_guard"),
    "walk_cycle": ("idle_guard", "idle_guard"),
    "dialogue": ("idle_guard", "idle_guard"),
}

CAMERA_BY_MOVE = {
    "push_in": dict(dolly=1.9, orbit=14.0, handheld=0.03),
    "dolly_back": dict(dolly=-0.5, orbit=10.0, handheld=0.035),
    "orbit_arc": dict(dolly=0.6, orbit=42.0, handheld=0.028),
    "rise_crane": dict(dolly=1.0, orbit=20.0, handheld=0.02),
    "handheld": dict(dolly=1.2, orbit=26.0, handheld=0.055),
    "static": dict(dolly=0.15, orbit=4.0, handheld=0.012),
    # حركات المخرج الأخرى: أي حركة غير معروفة يجب أن تبقى كاميرا معقولة
    "whip_pan": dict(dolly=0.5, orbit=34.0, handheld=0.07),
    "tracking": dict(dolly=0.8, orbit=12.0, handheld=0.05),
    "crane_down": dict(dolly=1.2, orbit=8.0, handheld=0.02),
}

SIZE_DIST = {"extreme_wide": 7.4, "wide": 5.6, "medium": 4.4,
             "over_shoulder": 2.9, "close": 2.3, "extreme_close": 1.8}


def pick_rigs(shot: dict[str, Any], project: dict[str, Any]) -> tuple[str, str]:
    """Two *different* rigs, assigned deterministically.

    البطل دائماً Soldier المدرّع (سلويت قوي وقامة واضحة)، والخصم Xbot أو Michelle
    حسب المشروع. `hash()` في بايثون يتغيّر بين العمليات، فاستخدمناه مرة فأعطت
    كل عملية إعادة إخراج شخصيتين مختلفتين — هنا crc32 لضمان ثبات الإخراج.
    """
    idx = zlib.crc32(str(project.get("slug", "")).encode())
    first = RIGS["hero"]
    # الأنمي في مواجهة المدرّع: تناقض بصري حقيقي (ناعم/مرسوم مقابل ثقيل/معدني)
    if _anime_available():
        second = RIGS["anime"]
    else:
        second = [RIGS["rival"], RIGS["ally"]][idx % 2]
    return first, second


def _anime_available() -> bool:
    return (ASSETS / RIGS["anime"]).exists()


def _palette_for(rig: str) -> tuple[tuple[float, float, float], ...]:
    """لوحة لونية لكل دور: البطل داكن، الخصم عاجي، الحليف فضي-بارد."""
    if rig == RIGS["hero"]:
        return (0.90, 0.94, 1.00)
    if rig == RIGS["anime"]:
        return (0.80, 0.74, 0.96)     # بنفسجي بارد يفرّقها عن فولاذ البطل
    if rig == RIGS["rival"]:
        return (0.78, 0.82, 0.92)
    return (0.86, 0.72, 0.52)     # الحليف: نحاسي دافئ، يفرّقه عن البطل فوراً


# مسافة الكاميرا + تباعد المقاتلَين لكل حجم لقطة. التباعد مهم: بلقطة قريبة
# يقف المقاتلان على مسافة سيف، وبلقطة واسعة يتوزّعان على عرض الكادر.
SHOT_TABLE = {
    "extreme_wide": dict(dist=9.2, spread=2.05, height=1.14, advance=0.95),
    "wide":         dict(dist=7.0, spread=1.70, height=1.16, advance=0.80),
    "medium":       dict(dist=5.5, spread=1.35, height=1.18, advance=0.70),
    "over_shoulder": dict(dist=4.2, spread=1.10, height=1.24, advance=0.55),
    "close":        dict(dist=8.0, spread=1.10, height=1.30, advance=0.45, aim=1.30, fov=26.0),
    "extreme_close": dict(dist=9.0, spread=1.00, height=1.32, advance=0.38, aim=1.32, fov=22.0),
}

# تنويع الإخراج: لكل لقطة مزيج حركات واتجاه كاميرا وموضع قمر مختلف، وإلا بدت
# الحلقة كلها لقطة واحدة مكررة. الفهرسة ثابتة (crc32) فالنتيجة قابلة للتكرار.
VARIANTS = (
    dict(moves=("slash_combo", "block_hit"), orbit_sign=1.0, moon=(0.80, 0.14)),
    dict(moves=("lunge_thrust", "dodge_counter"), orbit_sign=-1.0, moon=(0.18, 0.20)),
    dict(moves=("slash_combo", "dodge_counter"), orbit_sign=1.0, moon=(0.62, 0.09)),
    dict(moves=("lunge_thrust", "block_hit"), orbit_sign=-1.0, moon=(0.34, 0.13)),
)

RIVAL_PALETTE = (0.86, 0.90, 1.00)


def build(scene: dict[str, Any], project: dict[str, Any], shot: dict[str, Any],
          out_dir: Path, *, frames: int | None = None, width: int = 1280,
          height: int = 720, fps: int | None = None, seed: int | None = None,
          progress=None) -> dict[str, Any]:
    cam = shot.get("camera") or {}
    size = cam.get("shot_size", "medium")
    move = cam.get("move", "push_in")
    cam_cfg = CAMERA_BY_MOVE.get(move, CAMERA_BY_MOVE["push_in"])
    table = SHOT_TABLE.get(size, SHOT_TABLE["medium"])
    action = shot.get("action", "duel")
    seq = int(shot.get("index", 0))
    variant = VARIANTS[seq % len(VARIANTS)]
    hero_move, rival_move = (variant["moves"] if action in ("duel", "flame_breath", "water_form")
                             else BEAT_TO_MOVES.get(action, ("slash_combo", "block_hit")))
    duel = action in ("duel", "flame_breath", "water_form")

    first, second = pick_rigs(shot, project)
    # اندفاع البطل عند لحظة الضربة يعطي القتال سبباً للقطع بين الشخصيتين
    # التقدّم يُحسب لينتهي القتال بمسافة سيف؛ advance ثابت لا يضمن التقارب
    advance = max(0.0, table["spread"] - 0.95)
    hero_lunge = (0.62, 0.42, 0.055) if duel else None
    rival_lunge = (0.30, 0.26, 0.06) if duel else None

    cfg = SceneConfig(
        width=width, height=height,
        fps=fps or int(shot.get("fps") or project.get("engine", {}).get("fps", 24)),
        frames=frames or int(shot.get("frames") or 48),
        seed=seed if seed is not None else int(shot.get("seed") or 7),
        camera_dist=table["dist"],
        aim_y=table.get("aim", 1.24),
        fov=table.get("fov", 38.0),
        moon_x=variant["moon"][0], moon_y=variant["moon"][1],
        hit_stop_frames=2.2 if duel else 0.0,
        camera_height=table["height"],
        dolly=cam_cfg["dolly"], orbit=cam_cfg["orbit"] * variant["orbit_sign"],
        handheld=cam_cfg["handheld"],
        enhance=EnhanceSettings.from_config(
            (project.get("engine", {}).get("enhance") or {"preset": "cinematic_anime"})),
    )
    fighters = [
        Fighter(ASSETS / first, name="hero", position=(-table["spread"], 0.0, 0.0), yaw=90,
                move=hero_move, move_offset=0.0, decimate_grid=0.02,
                advance=advance, lunge=hero_lunge),
        Fighter(ASSETS / second, name="rival", position=(table["spread"], 0.0, 0.0), yaw=-90,
                move=rival_move, move_offset=0.42, decimate_grid=0.02,
                # عاج/فولاذ مقابل البطل الداكن: سلويت مختلف ولوحة لون مختلفة
                tint=(0.86, 0.92, 1.06), recolor_to=_palette_for(second),
                sword_glow=0.35, advance=advance * 0.45, lunge=rival_lunge),
    ]
    renderer = FightRenderer(cfg, fighters)
    out_dir = Path(out_dir)
    frames_dir = out_dir / "fight_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    best_impact, best_frame = -1.0, None
    for i in range(cfg.frames):
        frame = renderer.render_frame(i)
        frame.save(frames_dir / f"{i:05d}.png")
        # البوستر يُختار من لحظة الضربة لا من منتصف اللقطة
        p = i / max(1, cfg.frames - 1)
        imp = renderer._impact_strength(p)
        if imp > best_impact:
            best_impact, best_frame = imp, frame
        if progress is not None and (i % 4 == 0 or i == cfg.frames - 1):
            progress((i + 1) / cfg.frames, f"fight3d {i + 1}/{cfg.frames}")

    import imageio_ffmpeg

    ff = os.environ.get("FFMPEG_BIN") or imageio_ffmpeg.get_ffmpeg_exe()
    video = out_dir / "shot_3d.mp4"
    subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(cfg.fps),
                    "-i", str(frames_dir / "%05d.png"), "-c:v", "libx264", "-preset", "medium",
                    "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(video)],
                   check=True)
    poster = out_dir / "poster.png"
    if best_frame is not None:
        best_frame.save(poster)
    info = {
        "renderer": "fight3d",
        "frames": cfg.frames, "fps": cfg.fps,
        "width": width, "height": height,
        "duration_s": round(cfg.frames / cfg.fps, 3),
        "seconds": round(time.time() - t0, 1),
        "video": str(video), "poster": str(poster),
        "rigs": [first, second], "moves": [hero_move, rival_move],
        "camera": {"size": size, "move": move, **cam_cfg, "orbit_signed": cam_cfg["orbit"] * variant["orbit_sign"],
                   "moon": variant["moon"]},
        "choreography": {"advance": advance, "hero_lunge": hero_lunge,
                         "rival_lunge": rival_lunge, "spread": table["spread"]},
        "impact_strength": round(best_impact, 3),
    }
    (out_dir / "fight_meta.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return info
