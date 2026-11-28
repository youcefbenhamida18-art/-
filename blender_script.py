import bpy
import math
import random
import time

# ==========================================
# 1. إعداد العشوائية (Seed) - يتغير في كل تشغيل
# ==========================================
current_time = int(time.time())
random.seed(current_time)

environments = ['farm', 'market', 'forest']
encounters = ['demon', 'animal', 'human']

chosen_env = random.choice(environments)
chosen_encounter = random.choice(encounters)

print(f"--- DRY RUN: Environment: {chosen_env} | Encounter: {chosen_encounter} ---")

# ==========================================
# 2. تنظيف المشهد والإعدادات
# ==========================================
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'BLENDER_EEVEE' # أسرع محرك للـ Render في Kaggle
scene.eevee.taa_render_samples = 64 # جودة عالية
scene.eevee.use_gtao = True # إضاءة واقعية
scene.eevee.use_ssr = True # انعكاسات حقيقية (مهم جداً للعين)
scene.render.resolution_x = 1920
scene.render.resolution_y = 1080
scene.render.fps = 24
scene.frame_end = 240 # 10 ثواني

# ==========================================
# 3. بناء البيئة العشوائية
# ==========================================
bpy.ops.mesh.primitive_plane_add(size=100)
ground = bpy.context.active_object

# إضاءة البيئة (HDRI بديل عبر World)
world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (0.05, 0.05, 0.1, 1) # ليل داكن يناسب الأجواء السينمائية
bg.inputs[1].default_value = 1.0

if chosen_env == 'farm':
    for i in range(10): # حظائر وأشجار
        bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=4, location=(random.uniform(-20,20), random.uniform(-20,20), 2))
elif chosen_env == 'market':
    for i in range(15): # أكشاك
        bpy.ops.mesh.primitive_cube_add(size=2, location=(random.uniform(-20,20), random.uniform(-20,20), 1))
        bpy.context.active_object.scale = (1, 1, 0.5)
elif chosen_env == 'forest':
    for i in range(20): # أشجار
        bpy.ops.mesh.primitive_cone_add(radius1=1, depth=6, location=(random.uniform(-30,30), random.uniform(-30,30), 3))

# ==========================================
# 4. ماكينة العيون (Demon Slayer Quality)
# ==========================================
def create_masterpiece_eye(name, location, iris_color):
    """
    شيدر معقد: عروق دموية، ألياف قزحية، بؤبؤ متوهج، وانعكاس.
    """
    # مقلة العين
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=64, radius=0.5, location=location)
    eyeball = bpy.context.active_object
    eyeball.name = f"{name}_Eyeball"
    
    # شيدر العين
    mat = bpy.data.materials.new(name=f"{name}_EyeMat")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    
    out = nodes.new('ShaderNodeOutputMaterial')
    bsdf = nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.inputs['Roughness'].default_value = 0.0 # لامع جداً (زجاجي)
    bsdf.inputs['Coat Weight'].default_value = 1.0
    links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
    
    tex = nodes.new('ShaderNodeTexCoord')
    mapping = nodes.new('ShaderNodeMapping')
    links.new(tex.outputs['Object'], mapping.inputs['Vector'])
    
    # عروق الدماء (Veins)
    noise = nodes.new('ShaderNodeTexNoise')
    noise.inputs['Scale'].default_value = 25.0
    noise.inputs['Detail'].default_value = 10.0
    noise.inputs['Roughness'].default_value = 0.8
    links.new(mapping.outputs['Vector'], noise.inputs['Vector'])
    
    ramp_veins = nodes.new('ShaderNodeValToRGB')
    ramp_veins.color_ramp.elements[0].color = (0.1, 0.0, 0.0, 1) # أحمر داكن جداً
    ramp_veins.color_ramp.elements[1].color = (1, 1, 1, 1) # أبيض (بياض العين)
    links.new(noise.outputs['Fac'], ramp_veins.inputs['Fac'])
    
    # القزحية (Iris) - باستخدام Voronoi
    voronoi = nodes.new('ShaderNodeTexVoronoi')
    voronoi.feature = 'DISTANCE_TO_EDGE'
    voronoi.inputs['Scale'].default_value = 15.0
    links.new(mapping.outputs['Vector'], voronoi.inputs['Vector'])
    
    ramp_iris = nodes.new('ShaderNodeValToRGB')
    ramp_iris.color_ramp.elements[0].color = iris_color
    ramp_iris.color_ramp.elements[1].color = (0.0, 0.0, 0.0, 1) # سواد
    links.new(voronoi.outputs['Distance'], ramp_iris.inputs['Fac'])
    
    # دمج القزحية مع بياض العين (عبر Gradient Texture كقناع)
    grad = nodes.new('ShaderNodeTexGradient')
    grad.gradient_type = 'SPHERICAL'
    links.new(mapping.outputs['Vector'], grad.inputs['Vector'])
    
    ramp_mask = nodes.new('ShaderNodeValToRGB')
    ramp_mask.color_ramp.elements[0].position = 0.4
    ramp_mask.color_ramp.elements[1].position = 0.5
    links.new(grad.outputs['Fac'], ramp_mask.inputs['Fac'])
    
    mix = nodes.new('ShaderNodeMixRGB')
    links.new(ramp_mask.outputs['Color'], mix.inputs['Fac'])
    links.new(ramp_veins.outputs['Color'], mix.inputs['Color1'])
    links.new(ramp_iris.outputs['Color'], mix.inputs['Color2'])
    
    # البؤبؤ (Pupil) الأسود
    math_node = nodes.new('ShaderNodeMath')
    math_node.operation = 'LESS_THAN'
    math_node.inputs[1].default_value = 0.15 # حجم البؤبؤ
    links.new(grad.outputs['Fac'], math_node.inputs[0])
    
    mix_pupil = nodes.new('ShaderNodeMixRGB')
    links.new(math_node.outputs['Value'], mix_pupil.inputs['Fac'])
    links.new(mix.outputs['Color'], mix_pupil.inputs['Color1'])
    mix_pupil.inputs['Color2'].default_value = (0, 0, 0, 1)
    
    # انعكاس خفيف (Reflection of the other character)
    # نستخدم Layer Weight لعمل حافة زرقاء/بيضاء خفيفة توحي بانعكاس ضوء
    layer_w = nodes.new('ShaderNodeLayerWeight')
    links.new(layer_w.outputs['Fresnel'], bsdf.inputs['Emission Strength'])
    bsdf.inputs['Emission Color'].default_value = (0.2, 0.5, 1.0, 1) # انعكاس سماوي
    
    links.new(mix_pupil.outputs['Color'], bsdf.inputs['Base Color'])
    eyeball.data.materials.append(mat)
    
    return eyeball

# ==========================================
# 5. بناء الشخصيات (التركيز على العيون)
# ==========================================
# الشخصية الرئيسية (البطل)
bpy.ops.mesh.primitive_cylinder_add(radius=0.8, depth=3, location=(0, 0, 1.5))
hero_body = bpy.context.active_object
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.8, location=(0, 0, 3.5))
hero_head = bpy.context.active_object

# العيون (حمراء متوهجة للبطل)
eye_L = create_masterpiece_eye("Hero_L", (0.3, -0.65, 3.5), (1.0, 0.1, 0.0, 1.0))
eye_R = create_masterpiece_eye("Hero_R", (-0.3, -0.65, 3.5), (1.0, 0.1, 0.0, 1.0))

# الشخصية الجانبية (الشيطان / الحيوان)
side_x = 3 if chosen_encounter == 'demon' else -3
bpy.ops.mesh.primitive_cylinder_add(radius=0.9, depth=3.5, location=(side_x, -2, 1.5))
side_body = bpy.context.active_object

if chosen_encounter == 'demon':
    # قرون للشيطان
    bpy.ops.mesh.primitive_cone_add(radius1=0.2, depth=1, location=(side_x-0.5, -2, 3.5))
    bpy.ops.mesh.primitive_cone_add(radius1=0.2, depth=1, location=(side_x+0.5, -2, 3.5))
    side_eye_color = (0.5, 0.0, 0.8, 1.0) # بنفسجي شيطاني
elif chosen_encounter == 'animal':
    # آذان حيوان
    bpy.ops.mesh.primitive_cone_add(radius1=0.3, depth=0.8, location=(side_x-0.5, -2, 3.8))
    bpy.ops.mesh.primitive_cone_add(radius1=0.3, depth=0.8, location=(side_x+0.5, -2, 3.8))
    side_eye_color = (0.0, 1.0, 0.2, 1.0) # أخضر حيواني
else:
    side_eye_color = (0.0, 0.5, 1.0, 1.0) # أزرق بشري

bpy.ops.mesh.primitive_uv_sphere_add(radius=0.8, location=(side_x, -2, 3.5))
side_head = bpy.context.active_object
side_eye = create_masterpiece_eye("Side_Eye", (side_x, -2.65, 3.5), side_eye_color)

# ==========================================
# 6. الكاميرا والإضاءة السينمائية (ماكرو)
# ==========================================
# كاميرا قريبة جداً من عين البطل
bpy.ops.object.camera_add(location=(0, -3.5, 3.5))
cam = bpy.context.active_object
cam.data.lens = 85 # عدسة ماكرو
scene.camera = cam

# إضاءة رئيسية (Key Light) على العين
bpy.ops.object.light_add(type='AREA', location=(1, -2, 4))
key_light = bpy.context.active_object
key_light.data.energy = 1500
key_light.data.size = 1

# إضاءة خلفية (Rim Light) للشخصية الجانبية
bpy.ops.object.light_add(type='SPOT', location=(side_x, 0, 5))
rim_light = bpy.context.active_object
rim_light.data.energy = 3000

# ==========================================
# 7. التحريك (10 ثواني - 240 إطار)
# ==========================================
# 1. حركة الكاميرا (Push-in بطيء)
cam.keyframe_insert(data_path="location", frame=1)
cam.location = (0, -2.0, 3.5)
cam.keyframe_insert(data_path="location", frame=240)

# 2. حركة العيون (Saccades سريعة)
for frame in [30, 60, 90, 120, 180, 210]:
    eye_L.rotation_euler = (0, math.radians(random.uniform(-10, 10)), math.radians(random.uniform(-15, 15)))
    eye_L.keyframe_insert(data_path="rotation_euler", frame=frame)
    eye_R.rotation_euler = (0, math.radians(random.uniform(-10, 10)), math.radians(random.uniform(-15, 15)))
    eye_R.keyframe_insert(data_path="rotation_euler", frame=frame)

# 3. الرمش (Blink)
for frame in [100, 105, 200, 205]:
    scale_z = 0.05 if frame in [105, 205] else 1.0
    eye_L.scale = (1, 1, scale_z)
    eye_L.keyframe_insert(data_path="scale", frame=frame)
    eye_R.scale = (1, 1, scale_z)
    eye_R.keyframe_insert(data_path="scale", frame=frame)

# 4. تمدد البؤبؤ (Pupil Dilation) عند رؤية الشخصية الأخرى
bpy.context.scene.frame_set(150)
# (سيتم محاكاته عبر تغيير إضاءة العين أو شيدر لاحقاً في المراحل المتقدمة)

# ==========================================
# 8. التصدير
# ==========================================
scene.render.image_settings.file_format = 'FFMPEG'
scene.render.ffmpeg.format = 'MPEG4'
scene.render.ffmpeg.codec = 'H264'
scene.render.filepath = "/kaggle/working/dry_run_eyes.mp4"

print("Rendering Animation...")
bpy.ops.render.render(animation=True)
print("Video Generated successfully!")
