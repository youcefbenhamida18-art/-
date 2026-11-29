# AniForge 3D Studio — Kaggle worker (Blender + 200 GB storage + farm join)
#
# Kaggle free tier facts this notebook is built around (checked 2026-11):
#   • 2× Tesla T4 (16 GB each) · 4 CPU cores · ~29 GB RAM · 30 GPU-hours/week
#   • 12 h max per session · /kaggle/working persists up to 20 GB
#   • one private *dataset* can hold up to 200 GB  → use it as the asset/weights disk
#
# What it does
#   1. installs Blender (portable, inside /kaggle/working so it survives sessions)
#   2. mounts the studio's 200 GB dataset as an asset library
#   3. joins your AniForge studio as a render worker and pulls shots
#
# Set these two secrets first (Add-ons ▸ Secrets):
#   ANIFORGE_HUB         e.g. https://my-studio.example.com
#   ANIFORGE_FARM_TOKEN  the same value you exported in the studio
# Optional secrets/environment:
#   ANIFORGE_DATASET     e.g. youcef/assets-200gb      (mounted at /kaggle/input/<slug>)
#   BLENDER_URL          override the Blender build
#   ANISORA_HOME         if your AniSora weights live in a mounted dataset
#   COMFYUI_URL          if a ComfyUI instance is reachable

# %% [1] environment check ----------------------------------------------------
import os, sys, shutil, subprocess, json, glob

def sh(cmd: str) -> str:
    print(f"$ {cmd}")
    out = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if out.stdout.strip():
        print(out.stdout[-2000:])
    if out.returncode != 0:
        print(out.stderr[-2000:])
    return out.stdout

print("python", sys.version.split()[0])
print("cwd", os.getcwd())
sh("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || echo 'no GPU'")
sh("df -h /kaggle/working /kaggle/input 2>/dev/null | tail -3")
print("datasets mounted:", os.listdir("/kaggle/input") if os.path.isdir("/kaggle/input") else "none")

# %% [2] workspace + asset library (the 200 GB disk) --------------------------
WORK = "/kaggle/working/aniforge"
ASSETS = os.environ.get("ANIFORGE_ASSETS", f"{WORK}/assets")
for p in (WORK, ASSETS, f"{ASSETS}/characters", f"{ASSETS}/env", f"{ASSETS}/weights",
          f"{ASSETS}/hdri", f"{ASSETS}/audio", f"{ASSETS}/luts"):
    os.makedirs(p, exist_ok=True)

# link any mounted dataset into the asset library (read-only, but visible to
# Blender / AniSora / the studio's asset registry)
import pathlib
for d in pathlib.Path("/kaggle/input").glob("*"):
    link = pathlib.Path(ASSETS) / d.name
    if d.is_dir() and not link.exists():
        try:
            link.symlink_to(d, target_is_directory=True)
            print("linked dataset →", link)
        except OSError as exc:
            print("could not link", d, exc)

# %% [3] install AniForge (worker side only — no FastAPI needed) --------------
REPO = os.environ.get("ANIFORGE_REPO_ZIP", "")
if REPO:
    sh(f"curl -L -o /kaggle/working/aniforge.zip {REPO} && unzip -q -o /kaggle/working/aniforge.zip -d {WORK}")
else:
    # when running inside Kaggle with this repo attached as a dataset/notebook:
    print("attach the repo (or set ANIFORGE_REPO_ZIP to a zip URL), then sys.path it:")
if WORK not in sys.path:
    sys.path.insert(0, WORK)
sh("pip -q install pillow numpy imageio-ffmpeg python-multipart")

# %% [4] install Blender (persisted in /kaggle/working) ----------------------
BLENDER_DIR = "/kaggle/working/blender"
if not glob.glob(f"{BLENDER_DIR}/blender*/blender"):
    url = os.environ.get("BLENDER_URL", "https://download.blender.org/release/Blender4.2/blender-4.2.3-linux-x64.tar.xz")
    sh(f"curl -L --retry 3 -o /tmp/blender.tar.xz {url}")
    sh(f"mkdir -p {BLENDER_DIR} && tar -xf /tmp/blender.tar.xz -C {BLENDER_DIR}")
found = sorted(glob.glob(f"{BLENDER_DIR}/blender*/blender"))
BLENDER = found[-1] if found else shutil.which("blender")
os.environ["BLENDER_BIN"] = BLENDER or ""
print("blender:", BLENDER)
if BLENDER:
    sh(f"{BLENDER} --version | head -2")

# %% [5] join the studio farm ------------------------------------------------
HUB = os.environ.get("ANIFORGE_HUB", "")
TOKEN = os.environ.get("ANIFORGE_FARM_TOKEN", "")
if not (HUB and TOKEN):
    print("⚠ set ANIFORGE_HUB and ANIFORGE_FARM_TOKEN secrets, then re-run this cell")
else:
    os.environ["ANIFORGE_HUB"] = HUB
    os.environ["ANIFORGE_FARM_TOKEN"] = TOKEN
    os.environ["ANIFORGE_WORKDIR"] = WORK
    sh(f"cd {WORK} && python -m studio.worker --hub {HUB} --name kaggle-t4 "
       f"--renderer aniforge_preview --workers 2")

# %% [6] optional: run the studio itself on Kaggle (public URL via cloudflared) -
# Uncomment when you want the *editing* UI hosted on Kaggle instead of locally.
#
# sh("pip -q install fastapi 'uvicorn[standard]' arabic-reshaper python-bidi")
# sh(f"curl -L -o /kaggle/working/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 && chmod +x /kaggle/working/cloudflared")
# import threading, time
# os.environ["PORT"] = "8000"
# threading.Thread(target=lambda: os.system(f"cd {WORK} && python -m studio.server"), daemon=True).start()
# time.sleep(8)
# sh("/kaggle/working/cloudflared tunnel --url http://127.0.0.1:8000 --no-autoupdate &")

# %% [7] disk truth ----------------------------------------------------------
print("""
Memory model on Kaggle (important):
  /kaggle/working  → 20 GB persisted output  (Blender, caches, episode masters)
  /kaggle/temp     → scratch, deleted at session end (~ big, use for frames)
  datasets         → 200 GB per dataset, read-only, mounted at /kaggle/input/<slug>
  → keep the *asset library* in a 200 GB dataset and render frames into /kaggle/temp.
""")
