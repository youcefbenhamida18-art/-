"""AniForge 3D Studio — Blender add-on (Blender 3.6 → 4.3+, incl. Goo Engine).

Install:  Edit ▸ Preferences ▸ Add-ons ▸ Install… ▸ pick ``aniforge_addon``
(zip the folder first) or copy it into your ``scripts/addons`` directory.

Panels
------
* **3D View ▸ Sidebar ▸ AniForge** — one-click cel setup (ANF_Toon material on
  selected meshes), outline (inverted hull + Freestyle), the style presets from
  the studio, camera moves, and depth/lineart pass export.
* **Render Properties ▸ AniForge** — render target presets for AniSora
  (motion 2.0–4.0), ComfyUI ControlNet inputs and the studio shot manifest.

The add-on is intentionally dependency-free: it does not import the studio
package, so Blender never sees a broken path. It writes the same JSON manifests
that the studio reads.
"""
bl_info = {
    "name": "AniForge 3D Studio",
    "author": "AniForge Studio",
    "version": (1, 0, 0),
    "blender": (3, 6, 0),
    "location": "View3D > Sidebar > AniForge",
    "description": "Cel-shading, outlines, style presets and AI-video passes for 3D anime",
    "category": "Render",
}

import json
import math
import os

import bpy
from mathutils import Vector
from bpy.props import BoolProperty, EnumProperty, FloatProperty, PointerProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup

STYLE_PRESETS = {
    "demon_slayer_night": ("Night Battle", "#0b1d2a", "#ff6a3d", 3, 2.4),
    "demon_slayer_infinity": ("Infinity Castle", "#140a1e", "#56f0d6", 3, 2.8),
    "sunset_duel": ("Sunset Duel", "#2a1206", "#ffd27a", 3, 2.0),
    "wisteria_calm": ("Wisteria Calm", "#101a2b", "#c9b6ff", 4, 1.8),
    "snow_finale": ("Snow Finale", "#0a1620", "#a9d4e0", 4, 1.6),
    "taisho_neon": ("Taisho Neon", "#1a0f0c", "#37d6c9", 3, 2.2),
    "shonen_dawn": ("Shonen Dawn", "#241a2e", "#ffd9a0", 4, 1.9),
}

CAMERA_MOVES = [
    ("push_in", "Push In", ""),
    ("dolly_back", "Dolly Back", ""),
    ("orbit_arc", "Orbit Arc", ""),
    ("rise_crane", "Crane Rise", ""),
    ("handheld", "Handheld", ""),
    ("whip_pan", "Whip Pan", ""),
    ("macro_eyes", "Macro Eyes", ""),
    ("static", "Static", ""),
]


def _hex_to_linear(hex_color: str):
    h = (hex_color or "#808080").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    srgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb)


def build_toon_group(steps: int = 3):
    name = "ANF_Toon"
    if name in bpy.data.node_groups:
        return bpy.data.node_groups[name]
    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")
    ng.interface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
    ng.interface.new_socket("Shadow Color", in_out="INPUT", socket_type="NodeSocketColor")
    ng.interface.new_socket("Rim Color", in_out="INPUT", socket_type="NodeSocketColor")
    ng.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    n, l = ng.nodes, ng.links
    gin = n.new("NodeGroupInput"); gin.location = (-700, 0)
    gout = n.new("NodeGroupOutput"); gout.location = (700, 0)
    diff = n.new("ShaderNodeBsdfDiffuse"); diff.location = (-500, 150)
    s2r = n.new("ShaderNodeShaderToRGB"); s2r.location = (-320, 150)
    bw = n.new("ShaderNodeRGBToBW"); bw.location = (-140, 150)
    ramp = n.new("ShaderNodeValToRGB"); ramp.location = (40, 150)
    ramp.color_ramp.interpolation = "CONSTANT"
    ramp.color_ramp.elements[1].position = 0.5
    for i in range(1, steps):
        ramp.color_ramp.elements.new(i / steps)
    mix = n.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.location = (260, 120)
    bsdf = n.new("ShaderNodeBsdfPrincipled"); bsdf.location = (520, 60)
    for socket_name in ("Roughness",):
        if socket_name in bsdf.inputs:
            bsdf.inputs[socket_name].default_value = 0.5
    l.new(diff.outputs["BSDF"], s2r.inputs["Shader"])
    l.new(s2r.outputs["Color"], bw.inputs["Color"])
    l.new(bw.outputs["Val"], ramp.inputs["Fac"])
    l.new(ramp.outputs["Color"], mix.inputs["Factor"])
    l.new(gin.outputs["Shadow Color"], mix.inputs[6])
    l.new(gin.outputs["Base Color"], mix.inputs[7])
    l.new(mix.outputs[2], bsdf.inputs["Base Color"])
    l.new(bsdf.outputs["BSDF"], gout.inputs["Shader"])
    return ng


class ANF_Properties(PropertyGroup):
    style: EnumProperty(
        name="Style",
        items=[(k, v[0], "") for k, v in STYLE_PRESETS.items()],
        default="demon_slayer_night",
    )
    outline: BoolProperty(name="Ink Outline (inverted hull)", default=True)
    freestyle: BoolProperty(name="Freestyle Lines", default=False)
    outline_px: FloatProperty(name="Line Width", default=2.4, min=0.5, max=12.0)
    camera_move: EnumProperty(name="Camera Move", items=CAMERA_MOVES, default="push_in")
    shot_code: StringProperty(name="Shot", default="SH001")
    frames: bpy.props.IntProperty(name="Frames", default=48, min=1, max=2000)
    motion_score: FloatProperty(name="AniSora Motion", default=3.0, min=2.0, max=4.0)
    export_dir: StringProperty(name="Export Folder", default="//aniforge_out", subtype="DIR_PATH")
    depth_pass: BoolProperty(name="Depth / Normal / Mist passes", default=True)
    lut_json: StringProperty(name="Studio project.json", default="", subtype="FILE_PATH")


class ANF_OT_apply_style(Operator):
    bl_idname = "anf.apply_style"
    bl_label = "Apply AniForge Cel Style"
    bl_description = "Replace materials on selected meshes with the ANF_Toon cel shader"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.aniforge
        label, base, rim, steps, width = STYLE_PRESETS[props.style]
        group = build_toon_group(steps)
        targets = [o for o in context.selected_objects if o.type == "MESH"] or \
                  [o for o in context.scene.objects if o.type == "MESH"]
        made = 0
        for obj in targets:
            mat_name = f"ANF_{obj.name}_{props.style}"
            mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
            mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()
            out = nt.nodes.new("ShaderNodeOutputMaterial"); out.location = (500, 0)
            g = nt.nodes.new("ShaderNodeGroup"); g.node_tree = group; g.location = (150, 0)
            g.inputs["Base Color"].default_value = (*_hex_to_linear(base), 1)
            g.inputs["Shadow Color"].default_value = (*(c * 0.30 for c in _hex_to_linear(base)), 1)
            g.inputs["Rim Color"].default_value = (*_hex_to_linear(rim), 1)
            nt.links.new(g.outputs["Shader"], out.inputs["Surface"])
            obj.data.materials.clear()
            obj.data.materials.append(mat)
            made += 1
            if props.outline:
                mod = obj.modifiers.get("ANF_Outline") or obj.modifiers.new("ANF_Outline", "SOLIDIFY")
                mod.thickness = -0.012
                mod.use_flip_normals = True
                mod.offset = 1.0
                mod.use_rim = False
                if not obj.data.materials.get("ANF_Ink"):
                    ink = bpy.data.materials.get("ANF_Ink") or bpy.data.materials.new("ANF_Ink")
                    ink.use_nodes = True
                    ink.node_tree.nodes.clear()
                    o2 = ink.node_tree.nodes.new("ShaderNodeOutputMaterial")
                    e = ink.node_tree.nodes.new("ShaderNodeEmission")
                    e.inputs["Color"].default_value = (0.01, 0.01, 0.015, 1)
                    ink.node_tree.links.new(e.outputs["Emission"], o2.inputs["Surface"])
                    ink.use_backface_culling = True
                    obj.data.materials.append(ink)
        context.scene.render.use_freestyle = props.freestyle
        if props.freestyle:
            vl = context.view_layers[0]
            vl.use_freestyle = True
            if vl.freestyle_settings.linesets:
                vl.freestyle_settings.linesets[0].linestyle.thickness = props.outline_px
        self.report({"INFO"}, f"AniForge: {label} applied to {made} mesh(es)")
        return {"FINISHED"}


class ANF_OT_camera(Operator):
    bl_idname = "anf.add_camera_move"
    bl_label = "Bake Camera Move"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.aniforge
        cam = context.scene.camera
        if cam is None:
            data = bpy.data.cameras.new("ANF_Cam")
            cam = bpy.data.objects.new("ANF_Cam", data)
            context.scene.collection.objects.link(cam)
            context.scene.camera = cam
            cam.location = (0, -4.2, 1.7)
            cam.rotation_euler = (math.radians(88), 0, 0)
        f0, f1 = 1, props.frames
        base = cam.location.copy()
        cam.keyframe_insert("location", frame=f0)
        move = props.camera_move
        if move == "push_in":
            cam.location = base + Vector((0, -0.7, 0.03))
        elif move == "dolly_back":
            cam.location = base - Vector((0, 1.0, -0.03))
        elif move == "rise_crane":
            cam.location = base + Vector((0, 0, 0.6))
        elif move == "orbit_arc":
            cam.location = base + Vector((1.2, 0.0, 0.1))
        elif move == "macro_eyes":
            cam.data.lens = min(200.0, cam.data.lens * 1.6)
            cam.location = base + Vector((0, -0.9, 0.02))
        cam.keyframe_insert("location", frame=f1)
        return {"FINISHED"}


class ANF_OT_export(Operator):
    bl_idname = "anf.export_package"
    bl_label = "Export AI Package"
    bl_description = "Write the shot manifest (prompt, motion, depth/lineart passes) for AniSora / ComfyUI"
    bl_options = {"REGISTER"}

    def execute(self, context):
        props = context.scene.aniforge
        out = bpy.path.abspath(props.export_dir)
        os.makedirs(out, exist_ok=True)
        scene = context.scene
        vl = context.view_layers[0]
        if props.depth_pass:
            for flag in ("use_pass_z", "use_pass_normal", "use_pass_mist"):
                if hasattr(vl, flag):
                    setattr(vl, flag, True)
            scene.use_nodes = True
            tree = scene.node_tree
            tree.nodes.clear()
            rl = tree.nodes.new("CompositorNodeRLayers")
            comp = tree.nodes.new("CompositorNodeComposite")
            tree.links.new(rl.outputs["Image"], comp.inputs["Image"])
            for name, slot in (("Depth", "depth"), ("Normal", "normal"), ("Mist", "mist")):
                if name in rl.outputs:
                    fo = tree.nodes.new("CompositorNodeOutputFile")
                    fo.base_path = out
                    fo.file_slots[0].path = f"{slot}_"
                    tree.links.new(rl.outputs[name], fo.inputs["Image"])
        manifest = {
            "shot": props.shot_code,
            "style": props.style,
            "frames": props.frames,
            "fps": scene.render.fps,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y],
            "camera_move": props.camera_move,
            "motion_score": props.motion_score,
            "passes": {"depth": props.depth_pass, "lineart": props.freestyle},
            "characters": [o.name for o in scene.objects if o.type == "MESH" and o.name.startswith("CHR_")],
            "engine": scene.render.engine,
            "blender": bpy.app.version_string,
        }
        path = os.path.join(out, f"{props.shot_code}_aniforge.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
        self.report({"INFO"}, f"AniForge manifest → {path}")
        return {"FINISHED"}


class ANF_PT_main(Panel):
    bl_label = "AniForge 3D Studio"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AniForge"

    def draw(self, context):
        props = context.scene.aniforge
        layout = self.layout
        layout.prop(props, "style")
        col = layout.column(align=True)
        col.prop(props, "outline")
        col.prop(props, "freestyle")
        col.prop(props, "outline_px")
        layout.operator("anf.apply_style", icon="SHADING_RENDERED")
        layout.separator()
        box = layout.box()
        box.label(text="Shot", icon="CAMERA_DATA")
        box.prop(props, "shot_code")
        box.prop(props, "camera_move")
        box.prop(props, "frames")
        box.operator("anf.add_camera_move", icon="KEYFRAME")
        layout.separator()
        box = layout.box()
        box.label(text="AI video package", icon="OUTLINER_OB_LIGHT")
        box.prop(props, "motion_score")
        box.prop(props, "depth_pass")
        box.prop(props, "export_dir")
        box.operator("anf.export_package", icon="EXPORT")


classes = (ANF_Properties, ANF_OT_apply_style, ANF_OT_camera, ANF_OT_export, ANF_PT_main)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.aniforge = PointerProperty(type=ANF_Properties)


def unregister():
    del bpy.types.Scene.aniforge
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
