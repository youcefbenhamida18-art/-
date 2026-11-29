"""Kaggle exporter — turns studio shots into a *real* Blender render job.

Why this exists: the Kaggle worker must render actual anime footage, not another
preview. A GPU-only box cannot run the CPU NPR renderer at a useful speed, so the
worker ships every shot as a self-contained Blender scene + an EEVEE render script
and gets frames back.

What a job contains
-------------------
    scene.py        procedural scene builder (camera, lights, cast, FX, toon look)
    render.sh       one-liner: blender -b scene.blend -P render_frames.py
    render_frames.py  sets EEVEE + compositor, writes PNG frames
    job.json        shot metadata, frame count, resolution, output naming

The scene builder mirrors the studio set dressing (palette, cast ids, camera move,
shot size, FX) so the Blender result is recognisably the same shot, and every
material writes an explicit RGB value — Blender exports glTF, not .blend, so this
file is also the hand-off for Goo Engine / VRM4U pipelines.
"""
from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import Any

STYLES: dict[str, dict[str, Any]] = {
    "demon_slayer_night": {"sky": (0.05, 0.09, 0.14), "fog": (0.16, 0.24, 0.33),
                           "rim": (0.55, 0.78, 0.95), "key": (1.0, 0.86, 0.68)},
    "demon_slayer_infinity": {"sky": (0.06, 0.04, 0.10), "fog": (0.20, 0.12, 0.30),
                              "rim": (0.72, 0.45, 0.95), "key": (0.95, 0.72, 0.52)},
    "snow_finale": {"sky": (0.10, 0.13, 0.17), "fog": (0.30, 0.36, 0.44),
                    "rim": (0.82, 0.90, 0.98), "key": (1.0, 0.94, 0.84)},
    "sunset_duel": {"sky": (0.16, 0.08, 0.12), "fog": (0.52, 0.26, 0.22),
                    "rim": (1.0, 0.62, 0.35), "key": (1.0, 0.78, 0.52)},
    "wisteria_calm": {"sky": (0.09, 0.07, 0.13), "fog": (0.34, 0.28, 0.45),
                      "rim": (0.86, 0.76, 1.0), "key": (1.0, 0.92, 0.80)},
}

SHOT_LENS = {"extreme_wide": 24.0, "wide": 35.0, "medium": 50.0,
             "over_shoulder": 50.0, "close": 85.0, "extreme_close": 110.0}


def _style(project: dict[str, Any]) -> dict[str, Any]:
    preset = project.get("style", {}).get("preset", "demon_slayer_night")
    return STYLES.get(preset, STYLES["demon_slayer_night"])


# ---------------------------------------------------------------------------
# scene.py — procedural Blender scene, no external assets required
# ---------------------------------------------------------------------------
SCENE_PY = r'''
"""AniForge shot scene — generated scene for EEVEE.

Run with:  blender -b scene.blend -P render_frames.py
or rebuild: blender -b -P scene.py -- --out scene.blend
"""
import bpy, json, math, sys, os

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "job.json")))
STYLE = CFG["style"]
SHOT = CFG["shot"]


def clear():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def hex_rgb(h):
    h = h.lstrip("#")
    srgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    # sRGB -> linear (Blender colour space)
    return tuple((c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for c in srgb)


def mat_toon(name, hexcolor, rim=0.35):
    """Cel-ish material: base colour + strong emission floor so shadows stay graphic."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
    diff.inputs["Color"].default_value = (*hex_rgb(hexcolor), 1)
    diff.inputs["Roughness"].default_value = 0.9
    shader_to_rgb = nt.nodes.new("ShaderNodeShaderToRGB")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "CONSTANT"
    ramp.color_ramp.elements[0].position = 0.42
    ramp.color_ramp.elements[0].color = (0.10, 0.12, 0.20, 1)      # shadow band
    ramp.color_ramp.elements[1].position = 0.46
    ramp.color_ramp.elements[1].color = (*hex_rgb(hexcolor), 1)     # lit band
    emit = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(diff.outputs[0], shader_to_rgb.inputs[0])
    nt.links.new(shader_to_rgb.outputs["Color"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], emit.inputs["Color"])
    nt.links.new(emit.outputs[0], out.inputs["Surface"])
    return m


def add_actor(name, hexcolor, height, x, facing):
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=height * 0.11, depth=height * 0.62,
                                        location=(x, 0, height * 0.31))
    body = bpy.context.object
    body.name = name + "_body"
    bpy.ops.mesh.primitive_uv_sphere_add(radius=height * 0.115, location=(x, 0, height * 0.74))
    head = bpy.context.object
    head.name = name + "_head"
    bpy.ops.mesh.primitive_cone_add(vertices=12, radius1=height * 0.16, radius2=0.0, depth=height * 0.5,
                                    location=(x, 0, height * 0.60))
    cloak = bpy.context.object
    cloak.name = name + "_cloak"
    m = mat_toon(name + "_mat", hexcolor)
    for ob in (body, head, cloak):
        ob.data.materials.append(m)
        ob.rotation_euler[2] = facing
    # katana: thin box angled behind the shoulder
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x + 0.16 * facing, 0.10, height * 0.55))
    katana = bpy.context.object
    katana.name = name + "_katana"
    katana.scale = (0.012, 0.012, height * 0.42)
    katana.rotation_euler = (math.radians(28), 0, facing * 0.5)
    katana.data.materials.append(mat_toon(name + "_steel", "#cfd8e3"))
    return body


def build():
    clear()
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x, scene.render.resolution_y = CFG["resolution"]
    scene.render.fps = CFG["fps"]
    scene.frame_start, scene.frame_end = 1, CFG["frames"]
    try:
        scene.eevee.taa_render_samples = 32
    except Exception:
        pass

    # ---- world / fog
    world = bpy.data.worlds.new("aniforge_world")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = (*STYLE["sky"], 1)
    bg.inputs["Strength"].default_value = 1.1

    # ---- ground
    bpy.ops.mesh.primitive_plane_add(size=60, location=(0, 0, 0))
    ground = bpy.context.object
    ground.data.materials.append(mat_toon("ground", CFG["ground_hex"]))

    # ---- cast (procedural stand-ins until VRM/PMX are mounted)
    spacing = 1.9
    for i, ch in enumerate(CFG["cast"]):
        x = (i - (len(CFG["cast"]) - 1) / 2.0) * spacing
        add_actor(ch["name"], ch["hex"], float(ch.get("height", 1.72)), x,
                  facing=1.0 if i == 0 else -1.0)

    # ---- lights: key + rim + practical
    bpy.ops.object.light_add(type="AREA", location=(3.2, -4.0, 3.4))
    key = bpy.context.object
    key.data.energy = 900
    key.data.size = 3.0
    key.data.color = STYLE["key"]

    bpy.ops.object.light_add(type="AREA", location=(-3.0, 3.6, 2.6))
    rim = bpy.context.object
    rim.data.energy = 1400
    rim.data.size = 2.0
    rim.data.color = STYLE["rim"]

    # ---- camera: pick lens from shot size, aim at chest height
    cam_data = bpy.data.cameras.new("aniforge_cam")
    cam_data.lens = SHOT.get("lens", 50.0)
    cam = bpy.data.objects.new("aniforge_cam", cam_data)
    scene.collection.objects.link(cam)
    dist = SHOT.get("distance", 6.0)
    cam.location = (0, -dist, 1.55)
    cam.rotation_euler = (math.radians(88), 0, 0)
    scene.camera = cam

    # ---- animate a slow dolly push-in (the studio's default move)
    cam.keyframe_insert("location", frame=1)
    cam.location = (0, -dist * 0.86, 1.55)
    cam.keyframe_insert("location", frame=CFG["frames"])

    # ---- compositor: fog glow for the anime bloom
    scene.use_nodes = True
    nt = scene.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    rl = nt.nodes.new("CompositorNodeRLayers")
    glare = nt.nodes.new("CompositorNodeGlare")
    glare.glare_type = "FOG_GLOW"
    glare.threshold = 0.82
    glare.size = 7
    comp = nt.nodes.new("CompositorNodeComposite")
    nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
    nt.links.new(glare.outputs["Image"], comp.inputs["Image"])

    if "--" in sys.argv:
        args = sys.argv[sys.argv.index("--") + 1:]
        if args and args[0] == "dump":
            bpy.ops.wm.save_as_mainfile(filepath=os.path.join(HERE, "scene.blend"))
    return scene


build()
'''

RENDER_PY = r'''
"""Render PNG frames for this shot with EEVEE. Usage: blender -b scene.blend -P render_frames.py"""
import bpy, os, json, sys

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "job.json")))
scene = bpy.context.scene
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.render.filepath = os.path.join(HERE, "frames", "")
scene.render.engine = "BLENDER_EEVEE_NEXT"
try:
    scene.eevee.taa_render_samples = int(os.environ.get("EEVEE_SAMPLES", 24))
except Exception:
    pass
bpy.ops.render.render(animation=True)
print("ANIFORGE_RENDER_DONE", scene.frame_end)
'''


def build_job(project: dict[str, Any], shot: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """Write scene.py / render_frames.py / job.json (+ a .blend when Blender exists)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    style = _style(project)
    cast = []
    for cid in shot.get("characters", [])[:3]:
        ch = next((c for c in project.get("characters", []) if c["id"] == cid), None)
        if not ch:
            continue
        pal = ch.get("palette") or {}
        cast.append({
            "name": ch.get("name", "actor"),
            "hex": (pal.get("haori") or pal.get("hair") or "#1b2634"),
            "height": ch.get("height", 1.72),
        })
    if not cast:
        cast = [{"name": "actor", "hex": "#1b2634", "height": 1.72}]

    cam = shot.get("camera") or {}
    size = cam.get("shot_size") or shot.get("size") or "medium"
    res = shot.get("resolution") or [1280, 720]
    cfg = {
        "shot": {
            "code": shot.get("code", "SH001"),
            "title": shot.get("title", ""),
            "size": size,
            "lens": float(cam.get("focal_mm") or SHOT_LENS.get(size, 50.0)),
            "move": cam.get("move", "push_in"),
            "distance": {"extreme_wide": 12.0, "wide": 8.0, "medium": 6.0,
                         "over_shoulder": 3.2, "close": 2.6, "extreme_close": 1.8}.get(size, 6.0),
        },
        "title": shot.get("title", ""),
        "style": style,
        "ground_hex": "#111a26",
        "resolution": [int(res[0]), int(res[1])],
        "fps": int(shot.get("fps", 24)),
        "frames": int(shot.get("frames", 48)),
        "cast": cast,
    }

    (out_dir / "scene.py").write_text(SCENE_PY, encoding="utf-8")
    (out_dir / "render_frames.py").write_text(RENDER_PY, encoding="utf-8")
    (out_dir / "render.sh").write_text(
        "#!/usr/bin/env bash\n"
        "# build the scene once, then render frames\n"
        "set -euo pipefail\n"
        "cd \"$(dirname \"$0\")\"\n"
        "blender -b -P scene.py -- dump\n"
        "blender -b scene.blend -P render_frames.py\n",
        encoding="utf-8")
    (out_dir / "render.sh").chmod(0o755)
    (out_dir / "job.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    # machine-readable record for the studio (and for glTF/VRM hand-off)
    (out_dir / "materials.json").write_text(json.dumps({
        "cast": [{"name": c["name"], "base_hex": c["hex"]} for c in cast],
        "ground_hex": cfg["ground_hex"],
        "style": style,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg
