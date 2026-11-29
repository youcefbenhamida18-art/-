import os
import subprocess

print("Installing system dependencies for headless Blender...")
subprocess.run("apt-get update -y", shell=True)
subprocess.run("apt-get install -y xvfb libxi6 libgconf-2-4 libxrender1 libgl1-mesa-glx", shell=True)

print("Downloading Blender...")
subprocess.run("wget -q https://download.blender.org/release/Blender3.6/blender-3.6.5-linux-x64.tar.xz", shell=True)
subprocess.run("tar -xf blender-3.6.5-linux-x64.tar.xz", shell=True)

blender_path = "./blender-3.6.5-linux-x64/blender"

print("Starting Blender Render with xvfb (Virtual Display)...")
# تشغيل Blender داخل شاشة وهمية
command = f"xvfb-run -a {blender_path} -b -P blender_script.py"
result = subprocess.run(command, shell=True, capture_output=True, text=True)

# طباعة المخرجات لرؤية أي خطأ
print("STDOUT:", result.stdout)
print("STDERR:", result.stderr)

if result.returncode != 0:
    print("Error: Blender failed to render.")
else:
    print("Done! Video generated.")
