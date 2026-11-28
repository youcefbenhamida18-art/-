import bpy
import math
import random
import time

# ==========================================
# 1. العشوائية (يتغير كل مرة)
# ==========================================
random.seed(int(time.time()))
environments = ['farm', 'market', 'forest']
encounters = ['demon', 'animal', 'human']

chosen_env = random.choice(environments)
chosen_encounter = random.choice(encounters)

print(f"--- Generating Scene: {chosen_env} vs {chosen_encounter} ---")

# ==========================================
# 2. الإعدادات
# ==========================================
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'BLENDER_EEVEE'
scene.eevee.taa_render_samples = 128 # جودة عالية جداً
scene.render.resolution_x = 1920
scene.render.resolution_y = 1080
scene.render.fps = 24
scene.frame_end = 240 # 10 ثواني

# ==========================================
# 3. البيئة الخلفية
# ==========================================
bpy.ops.mesh.primitive_plane_add(size=100)
world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (0.02, 0.02, 0.05, 1) # ليل مظلم لإبراز العيون
bg.inputs[1].default_value = 1.0

# أشكال بسيطة في الخلفية (تأثير ضبابي)
if chosen_env == 'forest':
    for i in range(15):
        bpy.ops.mesh.primitive_cone_add(radius1=1, depth=6, location=(random.uniform(-10,10), random.uniform(5,15), 3))
elif chosen_env == 'market':
    for i in range(10):
        bpy.ops.mesh.primitive_cube_add(size=2, location=(random.uniform(-10,10), random.uniform(5,15), 1))
else:
    for i in range(10):
        bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=4, location=(random.uniform(-10,10), random.uniform(5,15), 2))

# ==========================================
# 4. شيدر العين الأسطوري (Demon Slayer Style)
# ==========================================
def create_god_tier_eye(name, location, iris_color):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=128, ring_count=128, radius=0.5, location=location)
    eyeball = bpy.context.active_object
    eyeball.name = name
    
    mat = bpy.data.materials.new(name=f"{name}_Mat")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    
    out = nodes.new('ShaderNodeOutputMaterial')
    bsdf = nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.inputs['Roughness'].default_value = 0.05 # لامع جداً (زجاجي)
    bsdf.inputs['Coat Weight'].default_value = 1.0
    links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
    
    tex = nodes.new('ShaderNodeTexCoord')
    mapping = nodes.new('ShaderNodeMapping')
    links.new(tex.outputs['Object'], mapping.inputs['Vector'])
    
    # 1. بياض العين مع عروق دموية
    noise_veins = nodes.new('ShaderNodeTexNoise')
    noise_veins.inputs['Scale'].default_value = 12.0
    noise_veins.inputs['Detail'].default_value = 15.0
    noise_veins.inputs['Distortion'].default_value = 2.0
    links.new(mapping.outputs['Vector'], noise_veins.inputs['Vector'])
    
    ramp_veins = nodes.new('ShaderNodeValToRGB')
    ramp_veins.color_ramp.elements[0].color = (0.6, 0.0, 0.0, 1) # أحمر دموي
    ramp_veins.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1) # أبيض
    links.new(noise_veins.outputs['Fac'], ramp_veins.inputs['Fac'])
    
    # 2. القزحية (Iris) - ألياف معقدة
    voronoi = nodes.new('ShaderNodeTexVoronoi')
    voronoi.feature = 'DISTANCE_TO_EDGE'
    voronoi.inputs['Scale'].default_value = 30.0
    links.new(mapping.outputs['Vector'], voronoi.inputs['Vector'])
    
    ramp_iris = nodes.new('ShaderNodeValToRGB')
    ramp_iris.color_ramp.elements[0].color = iris_color
    ramp_iris.color_ramp.elements[1].color = (0.0, 0.0, 0.0, 1)
    links.new(voronoi.outputs['Distance'], ramp_iris.inputs['Fac'])
    
    # 3. قناع دائري لعزل القزحية عن البياض
    grad = nodes.new('ShaderNodeTexGradient')
    grad.gradient_type = 'SPHERICAL'
    links.new(mapping.outputs['Vector'], grad.inputs['Vector'])
    
    ramp_mask = nodes.new('ShaderNodeValToRGB')
    ramp_mask.color_ramp.elements[0].position = 0.3
    ramp_mask.color_ramp.elements[1].position = 0.35
    links.new(grad.outputs['Fac'], ramp_mask.inputs['Fac'])
    
    # دمج العروق مع القزحية
    mix = nodes.new('ShaderNodeMixRGB')
    links.new(ramp_mask.outputs['Color'], mix.inputs['Fac'])
    links.new(ramp_veins.outputs['Color'], mix.inputs['Color1'])
    links.new(ramp_iris.outputs['Color'], mix.inputs['Color2'])
    
    # 4. البؤبؤ (Pupil) الأسود في المنتصف
    math_node = nodes.new('ShaderNodeMath')
    math_node.operation = 'LESS_THAN'
    math_node.inputs[1].default_value = 0.12 # حجم البؤبؤ
    links.new(grad.outputs['Fac'], math_node.inputs[0])
    
    mix_pupil = nodes.new('ShaderNodeMixRGB')
    links.new(math_node.outputs['Value'], mix_pupil.inputs['Fac'])
    links.new(mix.outputs['Color'], mix_pupil.inputs['Color1'])
    mix_pupil.inputs['Color2'].default_value = (0, 0, 0, 1)
    
    # 5. الانعكاس السينمائي (Fresnel Reflection)
    layer_w = nodes.new('ShaderNodeLayerWeight')
    links.new(layer_w.outputs['Fresnel'], bsdf.inputs['Emission Strength'])
    bsdf.inputs['Emission Color'].default_value = (0.2, 0.4, 0.8, 1) # انعكاس أزرق
    
    links.new(mix_pupil.outputs['Color'], bsdf.inputs['Base Color'])
    eyeball.data.materials.append(mat)
    
    return eyeball

# ==========================================
# 5. بناء الشخصيات
# ==========================================
bpy.ops.mesh.primitive_cylinder_add(radius=0.8, depth=3, location=(0, 0, 1.5))
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.8, location=(0, 0, 3.5))
hero_head = bpy.context.active_object

# العيون (حمراء متوهجة)
eye_L = create_god_tier_eye("Hero_L", (0.3, -0.65, 3.5), (1.0, 0.0, 0.0, 1.0))
eye_R = create_god_tier_eye("Hero_R", (-0.3, -0.65, 3.5), (1.0, 0.0, 0.0, 1.0))

# شخصية الخصم
side_x = 3 if chosen_encounter == 'demon' else -3
bpy.ops.mesh.primitive_cylinder_add(radius=0.9, depth=3.5, location=(side_x, -2, 1.5))

if chosen_encounter == 'demon':
    bpy.ops.mesh.primitive_cone_add(radius1=0.2, depth=1, location=(side_x-0.5, -2, 3.5))
    bpy.ops.mesh.primitive_cone_add(radius1=0.2, depth=1, location=(side_x+0.5, -2, 3.5))
    side_eye_color = (0.6, 0.0, 0.8, 1.0) # بنفسجي شيطاني
elif chosen_encounter == 'animal':
    bpy.ops.mesh.primitive_cone_add(radius1=0.3, depth=0.8, location=(side_x-0.5, -2, 3.8))
    bpy.ops.mesh.primitive_cone_add(radius1=0.3, depth=0.8, location=(side_x+0.5, -2, 3.8))
    side_eye_color = (0.0, 1.0, 0.2, 1.0) # أخضر حيواني
else:
    side_eye_color = (0.0, 0.5, 1.0, 1.0) # أزرق بشري

bpy.ops.mesh.primitive_uv_sphere_add(radius=0.8, location=(side_x, -2, 3.5))
side_eye = create_god_tier_eye("Side_Eye", (side_x, -2.65, 3.5), side_eye_color)

# ==========================================
# 6. إضاءة وكاميرا ماكرو
# ==========================================
bpy.ops.object.camera_add(location=(0, -3.5, 3.5))
cam = bpy.context.active_object
cam.data.lens = 100 # عدسة ماكرو مقربة جداً
scene.camera = cam

# إضاءة درامية
bpy.ops.object.light_add(type='AREA', location=(1, -2, 4))
key_light = bpy.context.active_object
key_light.data.energy = 2000
key_light.data.size = 0.5

bpy.ops.object.light_add(type='SPOT', location=(side_x, 0, 5))
rim_light = bpy.context.active_object
rim_light.data.energy = 5000

# ==========================================
# 7. التحريك (10 ثواني)
# ==========================================
# زوم بطيء للكاميرا
cam.keyframe_insert(data_path="location", frame=1)
cam.location = (0, -1.8, 3.5)
cam.keyframe_insert(data_path="location", frame=240)

# حركة العيون المتوترة (Saccades)
for frame in [20, 50, 80, 110, 160, 190]:
    eye_L.rotation_euler = (0, math.radians(random.uniform(-8, 8)), math.radians(random.uniform(-10, 10)))
    eye_L.keyframe_insert(data_path="rotation_euler", frame=frame)
    eye_R.rotation_euler = (0, math.radians(random.uniform(-8, 8)), math.radians(random.uniform(-10, 10)))
    eye_R.keyframe_insert(data_path="rotation_euler", frame=frame)

# الرمش (Blink)
for frame in [90, 95, 200, 205]:
    scale_z = 0.05 if frame in [95, 205] else 1.0
    eye_L.scale = (1, 1, scale_z)
    eye_L.keyframe_insert(data_path="scale", frame=frame)
    eye_R.scale = (1, 1, scale_z)
    eye_R.keyframe_insert(data_path="scale", frame=frame)

# ==========================================
# 8. التصدير
# ==========================================
scene.render.image_settings.file_format = 'FFMPEG'
scene.render.ffmpeg.format = 'MPEG4'
scene.render.ffmpeg.codec = 'H264'
scene.render.filepath = "/kaggle/working/dry_run_eyes.mp4"

bpy.ops.render.render(animation=True)
