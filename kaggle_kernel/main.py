import os
import subprocess

print("Downloading Blender...")
# تحميل Blender 3.6 LTS (مستقر ويدعم EEVEE)
subprocess.run("wget -q https://download.blender.org/release/Blender3.6/blender-3.6.5-linux-x64.tar.xz", shell=True)
subprocess.run("tar -xf blender-3.6.5-linux-x64.tar.xz", shell=True)

blender_path = "./blender-3.6.5-linux-x64/blender"

print("Starting Blender Render...")
# تشغيل Blender في وضع الخلفية (Headless) مع السكربت الخاص بنا
subprocess.run(f"{blender_path} -b -P blender_script.py", shell=True)

print("Done! Video should be generated.")
