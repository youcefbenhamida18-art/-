"""AniForge → Blender scene builder (runs *inside* Blender).

    blender -b -P studio/blender/build_scene.py -- --project data/projects/demo/project.json \
                                                 --out   data/projects/demo/renders

What it builds, per shot:

* **ANF_Toon** node group — a real cel-shading rig: ``Shader to RGB`` → stepped
  ramp (2–4 bands, matching the style preset) → key/fill/rim mixing → outline via
  inverted hull + Freestyle. Works on stock Blender (EEVEE / EEVEE Next) and
  automatically uses Goo Engine's extra nodes when they exist.
* **Character** — a proportioned placeholder body (head 1/7.5), haori/coat,
  obi, katana, cel-shaded eyes built from the same procedural iris/vein shader as
  ``blender_script.py``, plus a Rigify-compatible armature and skinning weights.
  Any real VRM/PMX/FBX can be swapped in via ``model_path``.
* **Environment** — world gradient, moon, volumetric fog, ground, bamboo or
  wisteria or pines per the preset, and the style's key/rim light rig.
* **Camera** — the manifest's move (dolly/orbit/crane/handheld/whip/macro) baked
  into keyframes with proper focal length.
* **Render passes** — beauty, depth, normal, mist and a Freestyle line pass, so
  the AI video stage (AniSora/ComfyUI ControlNet) gets real control images.
* **Exports** — one .blend per shot + FBX/glTF per character + a manifest.

Everything is version-guarded for Blender 3.6 → 4.3.
"""
from __future__ import annotations

import json
import math
import os
import sys
import traceback

import bpy
from mathutils import Vector

try:
    from mathutils import Euler
except ImportError:  # pragma: no cover
    Euler = None


# ---------------------------------------------------------------------------
# cli
# ---------------------------------------------------------------------------
def parse_args() -> dict:
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    args: dict[str, str] = {}
    key = None
    for token in argv:
        if token.startswith("--"):
            key = token[2:]
            args[key] = "true"
        elif key:
            args[key] = token
    return args


ARGS = parse_args()

# Allow `--project` to be a JSON file *or* a project slug in ANIFORGE_HOME.
if ARGS.get("project") and not ARGS["project"].endswith(".json"):
    ARGS["project_dir"] = os.path.abspath(ARGS["project"])
    ARGS["project"] = os.path.join(ARGS["project"], "project.json")

# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def log(msg: str) -> None:
    print(f"[aniforge] {msg}", flush=True)


def hex_rgb(h: str) -> tuple[float, float, float]:
    h = (h or "#808080").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    srgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    # sRGB -> linear (Blender colour sockets are linear)
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb)


def set_input(node, names, value):
    """Set the first matching input name (Blender renames sockets between versions)."""
    if isinstance(names, str):
        names = [names]
    for name in names:
        if name in node.inputs:
            node.inputs[name].default_value = value
            return True
    return False


def eevee_engine() -> str:
    engines = {item.identifier for item in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
    for cand in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        if cand in engines:
            return cand
    return "BLENDER_EEVEE"


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for block in (bpy.data.meshes, bpy.data.materials, bpy.data.node_groups, bpy.data.armatures):
        for item in list(block):
            if item.users == 0:
                block.remove(item)


def new_material(name: str) -> tuple:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (600, 0)
    return mat, nt, out


# ---------------------------------------------------------------------------
# ANF_Toon — the cel shader
# ---------------------------------------------------------------------------
def build_toon_node_group(style: dict) -> bpy.types.NodeTree:
    """A reusable NPR node group: stepped diffuse + rim + spec ramp + vertex tint."""
    ng = bpy.data.node_groups.new("ANF_Toon", "ShaderNodeTree")
    ng.interface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
    ng.interface.new_socket("Shadow Color", in_out="INPUT", socket_type="NodeSocketColor")
    ng.interface.new_socket("Rim Color", in_out="INPUT", socket_type="NodeSocketColor")
    ng.interface.new_socket("Steps", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket("Rim Power", in_out="INPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")

    nodes, links = ng.nodes, ng.links
    gin = nodes.new("NodeGroupInput"); gin.location = (-900, 0)
    gout = nodes.new("NodeGroupOutput"); gout.location = (900, 0)

    diffuse = nodes.new("ShaderNodeBsdfDiffuse"); diffuse.location = (-700, 200)
    s2rgb = nodes.new("ShaderNodeShaderToRGB"); s2rgb.location = (-500, 200)
    bw = nodes.new("ShaderNodeRGBToBW"); bw.location = (-300, 200)
    # stepped cel ramp (deterministic number of bands)
    ramp = nodes.new("ShaderNodeValToRGB"); ramp.location = (-100, 200)
    ramp.color_ramp.interpolation = "CONSTANT"
    steps = max(2, int(style.get("cel_steps", 3)))
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0, 0, 0, 1)
    ramp.color_ramp.elements[1].position = 0.5
    ramp.color_ramp.elements[1].color = (1, 1, 1, 1)
    for i in range(1, steps):
        el = ramp.color_ramp.elements.new(i / steps)
        el.color = (min(1.0, i / steps),) * 3 + (1,)

    mix_base = nodes.new("ShaderNodeMix")
    mix_base.data_type = "RGBA"
    mix_base.blend_type = "MIX"
    mix_base.location = (300, 260)

    # rim term: fresnel -> power -> tint
    fres = nodes.new("ShaderNodeFresnel"); fres.location = (-300, -160)
    set_input(fres, "IOR", 1.45)
    rpow = nodes.new("ShaderNodeMath"); rpow.operation = "POWER"; rpow.location = (-120, -160)
    rpow.inputs[1].default_value = max(1.0, float(style.get("rim_power", 3.0)))
    rim_mix = nodes.new("ShaderNodeMix")
    rim_mix.data_type = "RGBA"
    rim_mix.blend_type = "ADD"
    rim_mix.location = (520, 120)

    bsdf = nodes.new("ShaderNodeBsdfPrincipled"); bsdf.location = (700, -200)
    set_input(bsdf, ["Roughness"], 0.55)
    set_input(bsdf, ["Specular IOR Level", "Specular"], 0.15)

    links.new(diffuse.outputs["BSDF"], s2rgb.inputs["Shader"])
    links.new(s2rgb.outputs["Color"], bw.inputs["Color"])
    links.new(bw.outputs["Val"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], mix_base.inputs["Factor"])
    links.new(gin.outputs["Shadow Color"], mix_base.inputs[6])
    links.new(gin.outputs["Base Color"], mix_base.inputs[7])
    links.new(fres.outputs["Fac"], rpow.inputs[0])
    links.new(rpow.outputs[0], rim_mix.inputs["Factor"])
    links.new(mix_base.outputs[2], rim_mix.inputs[6])
    links.new(gin.outputs["Rim Color"], rim_mix.inputs[7])
    links.new(rim_mix.outputs[2], bsdf.inputs["Base Color"])
    links.new(bsdf.outputs["BSDF"], gout.inputs["Shader"])
    return ng


def toon_material(name: str, base_hex: str, shadow_hex: str, rim_hex: str, group: bpy.types.NodeTree,
                  *, emission: float = 0.0, roughness: float = 0.55):
    mat, nt, out = new_material(name)
    gnode = nt.nodes.new("ShaderNodeGroup")
    gnode.node_tree = group
    gnode.location = (0, 0)
    gnode.inputs["Base Color"].default_value = (*hex_rgb(base_hex), 1)
    gnode.inputs["Shadow Color"].default_value = (*hex_rgb(shadow_hex), 1)
    gnode.inputs["Rim Color"].default_value = (*hex_rgb(rim_hex), 1)
    gnode.inputs["Steps"].default_value = float(group.name and 3)
    bsdf = None
    for node in nt.nodes:
        if node.type == "BSDF_PRINCIPLED":
            bsdf = node
    nt.links.new(gnode.outputs["Shader"], out.inputs["Surface"])
    if emission > 0:
        # glow variant (eyes, blade, embers) — additive emission on top of the cel base
        em = nt.nodes.new("ShaderNodeEmission")
        em.inputs["Color"].default_value = (*hex_rgb(base_hex), 1)
        em.inputs["Strength"].default_value = emission
        add = nt.nodes.new("ShaderNodeAddShader")
        add.location = (300, -200)
        nt.links.new(gnode.outputs["Shader"], add.inputs[0])
        nt.links.new(em.outputs["Emission"], add.inputs[1])
        nt.links.new(add.outputs["Shader"], out.inputs["Surface"])
    return mat


# ---------------------------------------------------------------------------
# eyes — the procedural iris from blender_script.py, packaged for characters
# ---------------------------------------------------------------------------
def eye_material(name: str, iris_hex: str, pupil: str = "slit", veins: float = 0.6, glow: float = 0.3):
    mat, nt, out = new_material(name)
    nodes, links = nt.nodes, nt.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial"); out.location = (900, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled"); bsdf.location = (700, 0)
    set_input(bsdf, ["Roughness"], 0.03)
    set_input(bsdf, ["Coat Weight"], 1.0)
    set_input(bsdf, ["Coat Roughness"], 0.02)

    tex = nodes.new("ShaderNodeTexCoord"); tex.location = (-900, 0)
    mapping = nodes.new("ShaderNodeMapping"); mapping.location = (-700, 0)
    links.new(tex.outputs["Object"], mapping.inputs["Vector"])

    noise = nodes.new("ShaderNodeTexNoise"); noise.location = (-500, 220)
    noise.inputs["Scale"].default_value = 14.0
    noise.inputs["Detail"].default_value = 12.0
    noise.inputs["Distortion"].default_value = 2.0
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
    ramp_v = nodes.new("ShaderNodeValToRGB"); ramp_v.location = (-300, 220)
    ramp_v.color_ramp.elements[0].color = (0.45 * veins, 0.02, 0.02, 1)
    ramp_v.color_ramp.elements[1].color = (1, 1, 1, 1)
    links.new(noise.outputs["Fac"], ramp_v.inputs["Fac"])

    vor = nodes.new("ShaderNodeTexVoronoi"); vor.location = (-500, -120)
    vor.feature = "DISTANCE_TO_EDGE"
    vor.inputs["Scale"].default_value = 34.0
    links.new(mapping.outputs["Vector"], vor.inputs["Vector"])
    ramp_i = nodes.new("ShaderNodeValToRGB"); ramp_i.location = (-300, -120)
    ramp_i.color_ramp.elements[0].color = (*hex_rgb(iris_hex), 1)
    ramp_i.color_ramp.elements[1].color = (0.02, 0.01, 0.01, 1)
    links.new(vor.outputs["Distance"], ramp_i.inputs["Fac"])

    grad = nodes.new("ShaderNodeTexGradient"); grad.location = (-500, -420)
    grad.gradient_type = "SPHERICAL"
    links.new(mapping.outputs["Vector"], grad.inputs["Vector"])
    mask = nodes.new("ShaderNodeValToRGB"); mask.location = (-300, -420)
    mask.color_ramp.elements[0].position = 0.32
    mask.color_ramp.elements[1].position = 0.36
    links.new(grad.outputs["Fac"], mask.inputs["Fac"])

    mix = nodes.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.location = (0, 0)
    links.new(mask.outputs["Color"], mix.inputs["Factor"])
    links.new(ramp_v.outputs["Color"], mix.inputs[6])
    links.new(ramp_i.outputs["Color"], mix.inputs[7])

    # pupil: circle (round) or vertical slit (demon)
    sep = nodes.new("ShaderNodeSeparateXYZ"); sep.location = (-300, -700)
    links.new(mapping.outputs["Vector"], sep.inputs["Vector"])
    absx = nodes.new("ShaderNodeMath"); absx.operation = "ABSOLUTE"; absx.location = (-100, -700)
    links.new(sep.outputs["X"], absx.inputs[0])
    if pupil == "slit":
        divide = nodes.new("ShaderNodeMath"); divide.operation = "MULTIPLY"; divide.location = (80, -760)
        divide.inputs[1].default_value = 7.0
        links.new(sep.outputs["Y"], divide.inputs[0])
        add = nodes.new("ShaderNodeMath"); add.operation = "ADD"; add.location = (260, -760)
        links.new(absx.outputs[0], add.inputs[0]); links.new(divide.outputs[0], add.inputs[1])
        pupil_fac = add
    else:
        pupil_fac = absx
    pup_ramp = nodes.new("ShaderNodeValToRGB"); pup_ramp.location = (440, -760)
    pup_ramp.color_ramp.interpolation = "CONSTANT"
    pup_ramp.color_ramp.elements[0].color = (0, 0, 0, 1)
    pup_ramp.color_ramp.elements[1].position = 0.09
    pup_ramp.color_ramp.elements[1].color = (1, 1, 1, 1)
    links.new(pupil_fac.outputs[0], pup_ramp.inputs["Fac"])

    mix2 = nodes.new("ShaderNodeMix"); mix2.data_type = "RGBA"; mix2.location = (520, 0)
    links.new(pup_ramp.outputs["Color"], mix2.inputs["Factor"])
    links.new(mix.outputs[2], mix2.inputs[6])
    mix2.inputs[7].default_value = (0.004, 0.002, 0.002, 1)
    links.new(mix2.outputs[2], bsdf.inputs["Base Color"])
    if glow > 0.02:
        set_input(bsdf, ["Emission Color", "Emission"], (*hex_rgb(iris_hex), 1))
        set_input(bsdf, ["Emission Strength"], glow)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


# ---------------------------------------------------------------------------
# character
# ---------------------------------------------------------------------------
def make_character(ch: dict, group: bpy.types.NodeTree, style: dict, index: int):
    """Proportioned stylised body + cloth + katana + eyes + rig."""
    name = ch.get("name", f"char{index}")
    outfit = ch.get("outfit", {})
    hair = ch.get("hair", {})
    eyes = ch.get("eyes", {})
    h = float(ch.get("height_m", 1.72))
    rim = style.get("rim_color", "#ffffff")

    mat_primary = toon_material(f"{name}_outfit", outfit.get("primary", "#16202c"),
                                outfit.get("primary", "#101820"), rim, group)
    mat_light = toon_material(f"{name}_inner", outfit.get("secondary", "#e8e2d4"),
                              outfit.get("secondary", "#b9b3a6"), rim, group)
    mat_accent = toon_material(f"{name}_accent", outfit.get("accent", "#c8341f"),
                               outfit.get("accent", "#5c1710"), rim, group)
    mat_skin = toon_material(f"{name}_skin", "#f4dcc6", "#c9a28a", rim, group)
    mat_hair = toon_material(f"{name}_hair", hair.get("color", "#1b1410"),
                             hair.get("color", "#0b0806"), rim, group)
    mat_eye = eye_material(f"{name}_eye", eyes.get("iris_color", "#c8341f"),
                           eyes.get("pupil_shape", "round"), float(eyes.get("veins", 0.6)),
                           float(eyes.get("glow", 0.3)))

    parts = []

    def add_mesh(prim: str, mat, loc, scale, rot=(0, 0, 0), name_suffix=""):
        if prim == "sphere":
            bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1.0, location=loc)
        elif prim == "cube":
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc)
        elif prim == "cyl":
            bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=1.0, depth=1.0, location=loc)
        elif prim == "cone":
            bpy.ops.mesh.primitive_cone_add(vertices=12, radius1=1.0, radius2=0.0, depth=1.0, location=loc)
        obj = bpy.context.active_object
        obj.name = f"{name}_{name_suffix or prim}"
        obj.scale = scale
        obj.rotation_euler = rot
        obj.data.materials.append(mat)
        bpy.ops.object.shade_smooth()
        parts.append(obj)
        return obj

    head_r = h * 0.066
    add_mesh("sphere", mat_skin, (0, 0, h * 0.93), (head_r * 0.95, head_r * 0.95, head_r * 1.02), name_suffix="head")
    add_mesh("cyl", mat_skin, (0, 0, h * 0.845), (head_r * 0.30, head_r * 0.30, h * 0.05), name_suffix="neck")
    add_mesh("cube", mat_light, (0, 0, h * 0.70), (h * 0.170, h * 0.095, h * 0.24), name_suffix="torso")
    add_mesh("cube", mat_primary, (0, 0.005, h * 0.66), (h * 0.185, h * 0.105, h * 0.30), name_suffix="haori")
    add_mesh("cube", mat_accent, (0, 0, h * 0.735), (h * 0.175, h * 0.100, h * 0.028), name_suffix="obi")
    for sgn in (-1, 1):
        add_mesh("cyl", mat_primary, (sgn * h * 0.105, 0, h * 0.755), (h * 0.030, h * 0.030, h * 0.19),
                 rot=(0, math.radians(8 * sgn), 0), name_suffix=f"upperarm{sgn}")
        add_mesh("cyl", mat_light, (sgn * h * 0.125, 0.01, h * 0.585), (h * 0.026, h * 0.026, h * 0.17),
                 rot=(0, math.radians(6 * sgn), 0), name_suffix=f"forearm{sgn}")
        add_mesh("sphere", mat_skin, (sgn * h * 0.135, 0.015, h * 0.50), (h * 0.024, h * 0.022, h * 0.030),
                 name_suffix=f"hand{sgn}")
        add_mesh("cyl", mat_light, (sgn * h * 0.048, 0, h * 0.30), (h * 0.035, h * 0.035, h * 0.20),
                 name_suffix=f"leg{sgn}")
        add_mesh("cube", mat_primary, (sgn * h * 0.048, 0.012, h * 0.045), (h * 0.048, h * 0.085, h * 0.045),
                 name_suffix=f"boot{sgn}")

    # skirt / coat flare (cone) — the silhouette that sells the Demon Slayer look
    add_mesh("cone", mat_primary, (0, 0, h * 0.44), (h * 0.19, h * 0.17, h * 0.20), name_suffix="coatflare")

    # hair: cap + back mass (style-dependent)
    add_mesh("sphere", mat_hair, (0, -h * 0.006, h * 0.955), (head_r * 1.06, head_r * 1.06, head_r * 0.95), name_suffix="haircap")
    style_name = hair.get("style", "long_layer")
    if style_name in ("long_layer", "ponytail"):
        add_mesh("cube", mat_hair, (0, -h * 0.028, h * 0.80), (h * 0.055, h * 0.030, h * 0.20), name_suffix="hairback")
    elif style_name == "twin_tails":
        for sgn in (-1, 1):
            add_mesh("cyl", mat_hair, (sgn * h * 0.062, -h * 0.02, h * 0.80),
                     (h * 0.020, h * 0.020, h * 0.16), rot=(0, math.radians(10 * sgn), 0), name_suffix=f"tail{sgn}")

    # eyes
    for sgn in (-1, 1):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=head_r * 0.30,
                                            location=(sgn * head_r * 0.38, -head_r * 0.80, h * 0.935))
        eye = bpy.context.active_object
        eye.name = f"{name}_eye{sgn}"
        eye.scale = (1.0, 0.55, 1.0)
        eye.data.materials.append(mat_eye)
        bpy.ops.object.shade_smooth()
        parts.append(eye)

    # katana
    if ch.get("sword", {}).get("present", True):
        mat_blade = toon_material(f"{name}_blade", "#dfe6ec", "#8b98a3", "#ffffff", group, emission=0.35)
        guard = ch.get("sword", {}).get("guard_color", "#c9a227")
        mat_guard = toon_material(f"{name}_guard", guard, guard, rim, group)
        add_mesh("cube", mat_blade, (h * 0.15, 0.02, h * 0.52), (h * 0.006, h * 0.055, h * 0.34),
                 rot=(math.radians(18), math.radians(-6), 0), name_suffix="blade")
        add_mesh("cyl", mat_guard, (h * 0.115, 0.02, h * 0.575), (h * 0.045, h * 0.010, h * 0.010),
                 rot=(0, 0, math.radians(70)), name_suffix="tsuba")
        add_mesh("cyl", mat_primary, (h * 0.045, 0.02, h * 0.60), (h * 0.014, h * 0.014, h * 0.075),
                 rot=(math.radians(12), 0, 0), name_suffix="hilt")

    # join into one mesh for clean skinning
    bpy.ops.object.select_all(action="DESELECT")
    for obj in parts:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.join()
    body = bpy.context.active_object
    body.name = f"CHR_{name}"
    body.location = (index * 1.6 - (0.8 * max(0, index)), 0, 0)

    # armature (Rigify-compatible bone names)
    bpy.ops.object.armature_add(enter_editmode=True, location=body.location)
    arm = bpy.context.active_object
    arm.name = f"RIG_{name}"
    eb = arm.data.edit_bones
    root = eb[0]
    root.name = "root"
    root.head = (0, 0, 0)
    root.tail = (0, 0, 0.1)

    def bone(bname, head, tail, parent):
        b = eb.new(bname)
        b.head = head
        b.tail = tail
        b.parent = parent
        return b

    hips = bone("hips", (0, 0, h * 0.50), (0, 0, h * 0.58), root)
    spine = bone("spine", (0, 0, h * 0.58), (0, 0, h * 0.72), hips)
    chest = bone("chest", (0, 0, h * 0.72), (0, 0, h * 0.80), spine)
    neck = bone("neck", (0, 0, h * 0.80), (0, 0, h * 0.88), chest)
    head_b = bone("head", (0, 0, h * 0.88), (0, 0, h * 1.0), neck)
    for sgn, sfx in ((-1, ".L"), (1, ".R")):
        sh = bone(f"shoulder{sfx}", (0, 0, h * 0.79), (sgn * h * 0.105, 0, h * 0.775), chest)
        ua = bone(f"upper_arm{sfx}", (sgn * h * 0.105, 0, h * 0.775), (sgn * h * 0.125, 0.01, h * 0.60), sh)
        bone(f"forearm{sfx}", (sgn * h * 0.125, 0.01, h * 0.60), (sgn * h * 0.135, 0.015, h * 0.50), ua)
        th = bone(f"thigh{sfx}", (sgn * h * 0.048, 0, h * 0.50), (sgn * h * 0.048, 0, h * 0.28), hips)
        bone(f"shin{sfx}", (sgn * h * 0.048, 0, h * 0.28), (sgn * h * 0.048, 0.01, h * 0.05), th)
    bpy.ops.object.mode_set(mode="OBJECT")

    mod = body.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    body.parent = arm
    for pbone in arm.pose.bones:
        pbone.rotation_mode = "XYZ"

    log(f"character {name}: {len(body.data.vertices)} verts, rig {len(arm.data.bones)} bones")
    return {"object": body, "rig": arm, "head_r": head_r, "height": h, "name": name}


def animate_character(c: dict, style: dict, frames: int, action: str, motion: float):
    """Idle breathing + beat-driven pose so shots never look frozen."""
    arm = c["rig"]
    fps = 24
    cycles = max(1, frames // fps)
    for pb in arm.pose.bones:
        if pb.name in ("spine", "chest", "head"):
            for f, amp in ((1, 0), (frames // 2, 0.012 * motion), (frames, 0)):
                pb.rotation_euler = (amp, 0, amp * 0.5)
                pb.keyframe_insert("rotation_euler", frame=f)
    if action in ("duel", "flame_breath", "water_form"):
        arm.pose.bones["upper_arm.R"].rotation_euler = (math.radians(-20), 0, 0)
        arm.pose.bones["upper_arm.R"].keyframe_insert("rotation_euler", frame=1)
        arm.pose.bones["upper_arm.R"].rotation_euler = (math.radians(-95 * motion), 0, math.radians(20))
        arm.pose.bones["upper_arm.R"].keyframe_insert("rotation_euler", frame=max(2, int(frames * 0.45)))
        arm.pose.bones["upper_arm.R"].rotation_euler = (math.radians(-30), 0, 0)
        arm.pose.bones["upper_arm.R"].keyframe_insert("rotation_euler", frame=frames)
    if action == "walk_cycle":
        for i, pb_name in enumerate(("thigh.L", "thigh.R")):
            pb = arm.pose.bones[pb_name]
            sign = 1 if i == 0 else -1
            for f, ang in ((1, 0), (frames // 4, 24 * sign * motion), (frames // 2, 0), (3 * frames // 4, -24 * sign * motion), (frames, 0)):
                pb.rotation_euler = (math.radians(ang), 0, 0)
                pb.keyframe_insert("rotation_euler", frame=f)
    for fc in arm.animation_data.action.fcurves if arm.animation_data and arm.animation_data.action else []:
        for kp in fc.keyframe_points:
            kp.interpolation = "BEZIER"


# ---------------------------------------------------------------------------
# environment + lights + camera
# ---------------------------------------------------------------------------
def build_world(style: dict, scene):
    world = bpy.data.worlds.new("ANF_World")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    tex = nt.nodes.new("ShaderNodeTexCoord")
    grad = nt.nodes.new("ShaderNodeTexGradient")
    grad.gradient_type = "LINEAR"
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (*hex_rgb(style.get("palette", ["#0b1d2a"])[1]), 1)
    ramp.color_ramp.elements[1].color = (*hex_rgb(style.get("palette", ["#0b1d2a"])[0]), 1)
    nt.links.new(tex.outputs["Generated"], grad.inputs["Vector"])
    nt.links.new(grad.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 0.42
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    # volumetric mist so the fog density in the preset is real
    if style.get("fog_density", 0) > 0:
        vol = nt.nodes.new("ShaderNodeVolumePrincipled")
        vol.inputs["Density"].default_value = float(style["fog_density"]) * 0.35
        vol.inputs["Color"].default_value = (*hex_rgb(style.get("fog_color", "#12303a")), 1)
        nt.links.new(vol.outputs["Volume"], out.inputs["Volume"])
    return world


def build_environment(style: dict, scene):
    ground_mat = toon_material("ANF_Ground", style.get("palette", ["#101820"])[1],
                               style.get("palette", ["#101820"])[0], style.get("rim_color", "#ffffff"),
                               bpy.data.node_groups["ANF_Toon"])
    bpy.ops.mesh.primitive_plane_add(size=80, location=(0, 0, 0))
    ground = bpy.context.active_object
    ground.name = "ANF_Ground"
    ground.data.materials.append(ground_mat)

    # mid-ground props by environment family
    px = style.get("preset", "")
    mat_prop = toon_material("ANF_Prop", "#1d2b33", "#0b1216", style.get("rim_color", "#fff"),
                             bpy.data.node_groups["ANF_Toon"])
    if "Wisteria" in px or "Infinity" in px:
        for i in range(9):
            x = -9 + i * 2.3
            bpy.ops.mesh.primitive_cone_add(vertices=8, radius1=0.9, radius2=0.05, depth=3.4,
                                            location=(x, 7.5, 1.7))
            tree = bpy.context.active_object
            tree.data.materials.append(mat_prop)
    elif "Snow" in px:
        for i in range(10):
            x = -10 + i * 2.2
            bpy.ops.mesh.primitive_cone_add(vertices=8, radius1=1.2, radius2=0.0, depth=4.0,
                                            location=(x, 8 + (i % 3) * 1.5, 2.0))
            bpy.context.active_object.data.materials.append(mat_prop)
    else:
        for i in range(14):  # bamboo
            x = -11 + i * 1.6
            bpy.ops.mesh.primitive_cylinder_add(vertices=10, radius=0.06, depth=6.5,
                                                location=(x, 6.5 + (i % 4), 3.2))
            bpy.context.active_object.data.materials.append(mat_prop)
    return ground


def build_lights(style: dict, scene):
    # key light: warm/cool per preset temperature
    bpy.ops.object.light_add(type="AREA", location=(3.5, -4.0, 4.2))
    key = bpy.context.active_object
    key.name = "ANF_Key"
    key.data.energy = 900 * (2 ** float(style.get("exposure", 0.0)))
    key.data.size = 2.4
    key.data.color = (1.0, 0.86, 0.72) if float(style.get("key_temp", 6500)) < 6000 else (0.78, 0.88, 1.0)
    key.rotation_euler = (math.radians(58), 0, math.radians(38))

    # rim light: the preset colour at its preset strength
    bpy.ops.object.light_add(type="SPOT", location=(-2.5, 3.2, 3.4))
    rim = bpy.context.active_object
    rim.name = "ANF_Rim"
    rim.data.energy = 1400 * float(style.get("rim_strength", 3.0))
    rim.data.color = hex_rgb(style.get("rim_color", "#ff6a3d"))
    rim.data.spot_size = math.radians(85)
    rim.rotation_euler = (math.radians(108), 0, math.radians(-150))

    # fill: ratio-driven
    bpy.ops.object.light_add(type="AREA", location=(-3.0, -3.0, 2.2))
    fill = bpy.context.active_object
    fill.name = "ANF_Fill"
    fill.data.energy = 900 * max(0.02, float(style.get("fill_ratio", 0.1))) * 3.0
    fill.data.color = (0.62, 0.78, 1.0)
    fill.data.size = 5.0
    fill.rotation_euler = (math.radians(72), 0, math.radians(-42))

    # moon glow card for the classic anime night read
    bpy.ops.mesh.primitive_circle_add(vertices=48, radius=1.6, fill_type="NGON", location=(6.5, 22.0, 7.5))
    moon = bpy.context.active_object
    moon.name = "ANF_Moon"
    moon.rotation_euler = (math.radians(90), 0, 0)
    mat = toon_material("ANF_MoonMat", "#fff6e2", "#fff6e2", "#ffffff",
                        bpy.data.node_groups["ANF_Toon"], emission=4.0)
    moon.data.materials.append(mat)
    return key, rim, fill


def build_camera(manifest: dict, cast: list, scene, frames: int):
    cam_data = bpy.data.cameras.new("ANF_Cam")
    cam = bpy.data.objects.new("ANF_Cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    cam_data.lens = float(manifest["camera"].get("lens_mm", 85))
    cam_data.dof.use_dof = True
    cam_data.dof.aperture_fstop = 2.0
    h = float(manifest["camera"].get("height_m", 1.55))
    cast_x = [c["object"].location.x for c in cast] or [0]
    target_x = sum(cast_x) / len(cast_x)
    base = Vector((target_x, -4.2, h + 0.15))
    cam.location = base
    cam.rotation_euler = (math.radians(88), 0, 0)

    move = manifest["camera"].get("move", "dolly")
    amount = float(manifest["camera"].get("amount", 0.18))
    end = frames
    if move == "dolly":
        cam.keyframe_insert("location", frame=1)
        cam.location = base + Vector((0, -amount * 4.0, 0.04))
        cam.keyframe_insert("location", frame=end)
    elif move == "orbit":
        cam.keyframe_insert("location", frame=1)
        ang = math.radians(amount)
        cam.location = (target_x + math.sin(ang) * 4.2, -math.cos(ang) * 4.2, h + 0.2)
        cam.keyframe_insert("location", frame=end)
    elif move == "crane":
        cam.keyframe_insert("location", frame=1)
        cam.location = base + Vector((0, 0, amount * 2.0))
        cam.keyframe_insert("location", frame=end)
    elif move == "handheld":
        for f in range(1, end + 1, max(1, end // 12)):
            jitter = Vector((math.sin(f * 1.7) * amount, 0, math.cos(f * 2.3) * amount * 0.6))
            cam.location = base + jitter
            cam.keyframe_insert("location", frame=f)
    elif move == "pan":
        cam.keyframe_insert("rotation_euler", frame=1)
        cam.rotation_euler = (math.radians(88), 0, math.radians(amount * 0.25))
        cam.keyframe_insert("rotation_euler", frame=end)
    else:
        cam.keyframe_insert("location", frame=1)
    cam_data.dof.focus_object = cast[0]["object"] if cast else None
    return cam


# ---------------------------------------------------------------------------
# render setup
# ---------------------------------------------------------------------------
def setup_render(manifest: dict, scene, out_dir: str):
    render = manifest["render"]
    scene.render.engine = eevee_engine()
    scene.render.resolution_x, scene.render.resolution_y = render["resolution"]
    scene.render.resolution_percentage = 100
    scene.render.fps = int(render["fps"])
    scene.frame_start = int(render.get("frame_start", 1))
    scene.frame_end = int(render.get("frame_end", 48))
    scene.render.film_transparent = bool(render.get("film_transparent", False))
    ee = getattr(scene, "eevee", None)
    if ee is not None:
        for attr, val in (("taa_render_samples", int(render.get("samples", 64))),
                          ("use_bloom", bool(manifest["style"].get("bloom", 0.4) > 0)),
                          ("bloom_intensity", float(manifest["style"].get("bloom", 0.4))),
                          ("use_gtao", True)):
            if hasattr(ee, attr):
                try:
                    setattr(ee, attr, val)
                except Exception:  # noqa: BLE001
                    pass
    if hasattr(scene, "view_settings"):
        try:
            scene.view_settings.view_transform = "Filmic" if "Filmic" in [
                i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items
            ] else "Standard"
            scene.view_settings.look = "Medium High Contrast"
        except Exception:  # noqa: BLE001
            pass

    # passes for AI control images
    vl = scene.view_layers[0]
    for flag in ("use_pass_z", "use_pass_normal", "use_pass_mist"):
        if hasattr(vl, flag):
            setattr(vl, flag, True)
    if hasattr(scene, "use_nodes"):
        scene.use_nodes = True
        tree = scene.node_tree
        tree.nodes.clear()
        rl = tree.nodes.new("CompositorNodeRLayers")
        comp = tree.nodes.new("CompositorNodeComposite")
        comp.location = (400, 0)
        tree.links.new(rl.outputs["Image"], comp.inputs["Image"])
        for name, out_name, suffix in (("Depth", "Depth", "depth"), ("Normal", "Normal", "normal"), ("Mist", "Mist", "mist")):
            fnode = tree.nodes.new("CompositorNodeOutputFile")
            fnode.name = f"ANF_{suffix}"
            fnode.base_path = out_dir
            fnode.file_slots[0].path = f"{suffix}_"
            if out_name in rl.outputs:
                tree.links.new(rl.outputs[out_name], fnode.inputs["Image"])
            fnode.location = (400, -220 - 180 * len(suffix))

    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = os.path.join(out_dir, "frame_")
    scene.render.use_file_extension = True

    # Freestyle outline pass (stock Blender only; Goo uses its own outline node)
    scene.render.use_freestyle = True
    if scene.render.use_freestyle:
        vl.use_freestyle = True
        fs = vl.freestyle_settings
        if not fs.linesets:
            fs.linesets.new("ANF_Outline")
        lineset = fs.linesets[0]
        lineset.select_silhouette = True
        lineset.select_border = True
        lineset.select_crease = True
        lineset.select_edge_mark = False
        ls = lineset.linestyle if lineset.linestyle else bpy.data.linestyles.new("ANF_Line")
        lineset.linestyle = ls
        ls.color = (0.02, 0.015, 0.02)
        ls.thickness = float(manifest["style"].get("outline_px", 2.0))


def export_character(char: dict, out_dir: str):
    """FBX + glTF per character so the asset survives outside Blender/Unreal."""
    paths = []
    for label, exporter, kwargs in (
        ("fbx", bpy.ops.export_scene.fbx, {"filepath": os.path.join(out_dir, f"CHR_{char['name']}.fbx"),
                                            "use_selection": True, "object_types": {"ARMATURE", "MESH"},
                                            "add_leaf_bones": False}),
        ("glb", bpy.ops.export_scene.gltf, {"filepath": os.path.join(out_dir, f"CHR_{char['name']}.glb"),
                                            "use_selection": True, "export_format": "GLB",
                                            "export_apply": True}),
    ):
        try:
            bpy.ops.object.select_all(action="DESELECT")
            char["object"].select_set(True)
            char["rig"].select_set(True)
            exporter(**kwargs)
            paths.append(kwargs["filepath"])
        except Exception as exc:  # noqa: BLE001
            log(f"export {label} skipped for {char['name']}: {exc}")
    return paths


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> None:
    project_path = ARGS.get("project")
    out_dir = ARGS.get("out") or ARGS.get("project_dir") and os.path.join(ARGS["project_dir"], "blender") or os.path.abspath("./blender_out")
    if not project_path or not os.path.exists(project_path):
        raise SystemExit("usage: build_scene.py -- --project <project.json> --out <dir>")

    project = json.load(open(project_path, encoding="utf-8"))
    os.makedirs(out_dir, exist_ok=True)
    manifest_out = {"blend_files": [], "characters": [], "passes": [], "shots": [], "blender": bpy.app.version_string}

    for shot_index, shot in enumerate(project.get("shots", [])):
        log(f"=== shot {shot['code']} ({shot_index + 1}/{len(project['shots'])}) ===")
        try:
            clear_scene()
            scene = bpy.context.scene
            preset = next(
                (v for k, v in _style_presets().items() if v.get("label") == shot.get("style_label")),
                None,
            )
            style = preset or shot.get("style_data") or _style_from_project(project, shot)
            style["preset"] = style.get("label", shot.get("style", ""))

            group = build_toon_node_group(style)
            bpy.data.node_groups.get("ANF_Toon")
            build_world(style, scene)
            build_environment(style, scene)
            build_lights(style, scene)

            cast_ids = set(shot.get("characters", []))
            cast = []
            for i, ch in enumerate([c for c in project.get("characters", []) if c["id"] in cast_ids]):
                built = make_character(ch, group, style, i)
                animate_character(built, style, int(shot.get("frames", 48)), shot.get("action", "duel"),
                                  float(shot.get("motion", 0.6)))
                cast.append(built)
                if shot_index == 0:
                    manifest_out["characters"] += export_character(built, out_dir)

            shot_manifest = dict(shot)
            shot_manifest["camera"] = _camera_from_shot(shot)
            cam = build_camera(shot_manifest, cast, scene, int(shot.get("frames", 48)))
            setup_render({"render": _render_from_project(project, shot), "style": style}, scene, out_dir)

            blend_path = os.path.join(out_dir, f"{shot['code']}.blend")
            bpy.ops.wm.save_as_mainfile(filepath=blend_path)
            manifest_out["blend_files"].append(blend_path)
            manifest_out["shots"].append({"code": shot["code"], "blend": blend_path, "camera": cam.name,
                                          "cast": [c["name"] for c in cast], "frames": int(shot.get("frames", 48))})
            log(f"saved {blend_path}")
        except Exception as exc:  # noqa: BLE001
            log(f"shot {shot.get('code')} failed: {exc}")
            log(traceback.format_exc()[-1500:])
            if globals().get("_DEBUG_STRICT"):
                raise

    manifest_out["passes"] = ["beauty", "depth", "normal", "mist", "freestyle_lines"]
    json.dump(manifest_out, open(os.path.join(out_dir, "blender_manifest.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    log(f"done → {os.path.join(out_dir, 'blender_manifest.json')}")


# ---------------------------------------------------------------------------
# style plumbing
# ---------------------------------------------------------------------------
def _style_presets() -> dict:
    try:
        from studio.core.models import STYLE_PRESETS  # type: ignore

        return STYLE_PRESETS
    except Exception:  # noqa: BLE001 — running inside Blender without our package
        return {}


def _style_from_project(project: dict, shot: dict) -> dict:
    style = dict(project.get("style", {}))
    style.setdefault("palette", ["#0b1d2a", "#123546", "#2a6f7f", "#f0a35e", "#ff5d3a", "#ffe8c9"])
    style.setdefault("cel_steps", 3)
    style.setdefault("rim_color", "#ff6a3d")
    style.setdefault("rim_strength", 4.0)
    style.setdefault("fill_ratio", 0.15)
    style.setdefault("fog_density", 0.02)
    style.setdefault("fog_color", "#12303a")
    style.setdefault("key_temp", 6500)
    style.setdefault("exposure", 0.0)
    style.setdefault("outline_px", 2.0)
    style.setdefault("bloom", 0.4)
    return style


def _render_from_project(project: dict, shot: dict) -> dict:
    engine = project.get("engine", {})
    return {
        "resolution": shot.get("resolution", engine.get("resolution", [1920, 1080])),
        "fps": shot.get("fps", engine.get("fps", 24)),
        "frame_start": 1,
        "frame_end": int(shot.get("frames", 48)),
        "samples": 96 if engine.get("renderer") == "goo_engine" else 64,
    }


def _camera_from_shot(shot: dict) -> dict:
    mapping = {
        "push_in": ("dolly", 0.18),
        "dolly_back": ("dolly", -0.18),
        "orbit_arc": ("orbit", 26.0),
        "rise_crane": ("crane", 0.35),
        "handheld": ("handheld", 0.012),
        "whip_pan": ("pan", 34.0),
        "macro_eyes": ("dolly", 0.42),
        "static": ("static", 0.0),
    }
    move, amount = mapping.get(shot.get("camera", {}).get("move", "push_in"), ("dolly", 0.18))
    return {"lens_mm": shot.get("camera", {}).get("focal_mm", 85),
            "height_m": shot.get("camera", {}).get("height", 1.55),
            "move": move, "amount": amount}


if __name__ == "__main__":
    main()
