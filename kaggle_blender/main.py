# AniForge — Blender render kernel (runs on Kaggle GPU, no interaction needed)
#
# Input : the dataset pushed by studio/integrations/kaggle_run.py
#         /kaggle/input/<dataset>/jobs/<SHOT>/{scene.py,render_frames.py,job.json}
# Output: /kaggle/working/aniforge_out/<SHOT>/*.png  (+ per-shot mp4 when ffmpeg exists)
#
# The kernel is deliberately boring: install Blender, render every job folder,
# verify the frames, encode an mp4 per shot, and print a machine-readable summary
# the studio parses back.
import json, os, shutil, subprocess, sys, time, glob, hashlib

WORK = "/kaggle/working"
OUT = f"{WORK}/aniforge_out"
JOBS = None

def sh(cmd, check=False, quiet=False):
    if not quiet:
        print(f"$ {cmd}", flush=True)
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if p.stdout and not quiet:
        print(p.stdout[-3000:], flush=True)
    if p.stderr and (check or p.returncode != 0):
        print("STDERR:", p.stderr[-3000:], flush=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"command failed ({p.returncode}): {cmd}")
    return p

def find_jobs():
    global JOBS
    cands = sorted(glob.glob("/kaggle/input/*/jobs")) + sorted(glob.glob("/kaggle/input/*/*/jobs"))
    if cands:
        JOBS = cands[0]
        return JOBS
    for root, dirs, files in os.walk("/kaggle/input"):
        if "manifest.json" in files and "jobs" in dirs:
            JOBS = os.path.join(root, "jobs")
            return JOBS
    raise SystemExit("no jobs/ folder found in /kaggle/input")

print("=== AniForge Blender render kernel ===", flush=True)
print("python", sys.version.split()[0], flush=True)
sh("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || echo no-gpu")
print("datasets:", os.listdir("/kaggle/input") if os.path.isdir("/kaggle/input") else "none", flush=True)

jobs = find_jobs()
manifest = {}
mf = os.path.join(os.path.dirname(jobs), "manifest.json")
if os.path.exists(mf):
    manifest = json.load(open(mf))
print("jobs dir:", jobs, "| shots:", sorted(os.listdir(jobs)), flush=True)

# ---------------------------------------------------------------- Blender
BLENDER = None
for candidate in glob.glob("/kaggle/working/blender*/blender") + glob.glob("/opt/blender*/blender"):
    BLENDER = candidate
    break
if not BLENDER:
    url = os.environ.get("BLENDER_URL", "https://download.blender.org/release/Blender4.2/blender-4.2.3-linux-x64.tar.xz")
    sh(f"curl -sL --retry 3 -o /tmp/blender.tar.xz {url}", check=True)
    sh("mkdir -p /kaggle/working && tar -xf /tmp/blender.tar.xz -C /kaggle/working", check=True)
    found = glob.glob("/kaggle/working/blender*/blender")
    BLENDER = found[0] if found else None
print("BLENDER =", BLENDER, flush=True)
if BLENDER:
    sh(f"{BLENDER} --version | head -2")

shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT, exist_ok=True)
summary = {"shots": [], "blender": BLENDER, "started": time.time()}

# ---------------------------------------------------------------- render
for shot in sorted(os.listdir(jobs)):
    src = os.path.join(jobs, shot)
    if not os.path.isdir(src):
        continue
    dst = os.path.join(OUT, shot)
    shutil.copytree(src, dst, dirs_exist_ok=True)
    t0 = time.time()
    entry = {"shot": shot, "ok": False}
    try:
        if not BLENDER:
            raise RuntimeError("Blender unavailable")
        os.environ["EEVEE_SAMPLES"] = os.environ.get("EEVEE_SAMPLES", "24")
        sh(f'cd "{dst}" && "{BLENDER}" -b -P scene.py -- dump', check=True)
        sh(f'cd "{dst}" && "{BLENDER}" -b scene.blend -P render_frames.py', check=True)
        frames = sorted(glob.glob(os.path.join(dst, "frames", "*.png")))
        entry.update({"ok": len(frames) > 0, "frames": len(frames),
                      "first": os.path.basename(frames[0]) if frames else None})
        if frames:
            # encode the shot: PNG sequence -> mp4 (24 fps, high quality)
            mp4 = os.path.join(dst, "shot_blender.mp4")
            fps = (json.load(open(os.path.join(dst, "job.json"))).get("fps") if os.path.exists(os.path.join(dst, "job.json")) else 24) or 24
            r = sh(f'ffmpeg -y -framerate {fps} -i "{dst}/frames/%04d.png" -c:v libx264 -crf 16 '
                   f'-pix_fmt yuv420p "{mp4}"', quiet=True)
            if os.path.exists(mp4):
                entry["mp4"] = os.path.basename(mp4)
                entry["mp4_mb"] = round(os.path.getsize(mp4) / 1e6, 2)
            # poster
            if frames:
                shutil.copy(frames[len(frames) // 2], os.path.join(dst, "poster.png"))
        # drop the heavy frame sequence? keep it, /kaggle/working has 20 GB
    except Exception as exc:
        entry["error"] = f"{type(exc).__name__}: {exc}"
        print("SHOT FAILED:", shot, entry["error"], flush=True)
    entry["seconds"] = round(time.time() - t0, 1)
    summary["shots"].append(entry)
    print("RESULT", json.dumps(entry), flush=True)

summary["finished"] = time.time()
summary["elapsed_s"] = round(summary["finished"] - summary["started"], 1)
summary["gpu"] = sh("nvidia-smi --query-gpu=name --format=csv,noheader", quiet=True).stdout.strip()

with open(os.path.join(OUT, "summary.json"), "w") as fh:
    json.dump(summary, fh, indent=2)
print("ANIFORGE_SUMMARY", json.dumps({k: v for k, v in summary.items() if k != "shots"}), flush=True)
print("ANIFORGE_DONE", flush=True)
