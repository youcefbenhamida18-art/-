"""Execute a real render on Kaggle — dataset → kernel → logs → outputs.

This is the "make it actually happen" layer on top of ``kaggle.py``:

1. ``export_shots()``   turns studio shots into Blender job folders (scene.py,
   render_frames.py, job.json) under ``data/kaggle_upload/``.
2. ``create_dataset()`` pushes them as a private Kaggle dataset (pinned version).
3. ``push_kernel()``    renders the kernel from ``kaggle_blender/`` templates.
4. ``watch()``          polls `kaggle kernels status` and streams the log.
5. ``download()``       pulls the PNG frames / mp4s back into the project.

Everything is fail-soft and explicit: if a step is impossible (missing CLI,
quota, no GPU) the caller gets ``{"ok": False, "reason": ...}``, never a silence.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from ..core.store import ROOT, STORE
from ..pipeline.kaggle_export import build_job

UPLOAD_DIR = ROOT / "data" / "kaggle_upload"
KERNEL_TEMPLATE = ROOT / "kaggle_blender"
DEFAULT_DATASET = os.environ.get("KAGGLE_DATASET_SLUG", "")
DEFAULT_KERNEL = os.environ.get("KAGGLE_KERNEL_SLUG", "")


# ---------------------------------------------------------------------------
# credentials
# ---------------------------------------------------------------------------
def creds_present() -> dict[str, Any]:
    user = os.environ.get("KAGGLE_USERNAME")
    key = os.environ.get("KAGGLE_KEY")
    cfg = Path.home() / ".kaggle" / "kaggle.json"
    return {
        "env": bool(user and key),
        "file": cfg.exists(),
        "username": user or (json.loads(cfg.read_text()).get("username") if cfg.exists() else None),
        "cli": shutil.which("kaggle"),
    }


def ensure_cli() -> dict[str, Any]:
    """Install the kaggle CLI into the active venv on first use (no sudo)."""
    if shutil.which("kaggle"):
        return {"ok": True, "path": shutil.which("kaggle")}
    import sys

    proc = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "kaggle"],
                          capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        return {"ok": False, "reason": proc.stderr[-400:]}
    bindir = str(Path(sys.executable).parent)
    return {"ok": True, "path": shutil.which("kaggle") or f"{bindir}/kaggle", "installed": True}


def _run(args: list[str], timeout: int = 900, cwd: Path | None = None) -> dict[str, Any]:
    cli = shutil.which("kaggle")
    if not cli:
        return {"ok": False, "code": -1, "stdout": "", "stderr": "kaggle CLI not installed"}
    env = dict(os.environ)
    # .env values already loaded by the caller; make sure the CLI sees them
    proc = subprocess.run([cli, *args], capture_output=True, text=True, timeout=timeout,
                          cwd=str(cwd or ROOT), env=env)
    return {"ok": proc.returncode == 0, "code": proc.returncode,
            "stdout": proc.stdout[-6000:], "stderr": proc.stderr[-6000:]}


# ---------------------------------------------------------------------------
# 1. export studio shots as Blender jobs
# ---------------------------------------------------------------------------
def export_shots(slug: str, shot_ids: list[str] | None = None, *, resolution: list[int] | None = None,
                 max_frames: int | None = None) -> dict[str, Any]:
    project = STORE.load(slug)
    shots = [STORE.find_shot(project, sid) for sid in shot_ids] if shot_ids else project["shots"]
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    jobs_dir = UPLOAD_DIR / "jobs"
    if jobs_dir.exists():
        shutil.rmtree(jobs_dir)
    jobs_dir.mkdir(parents=True)
    exported = []
    for shot in shots:
        s = dict(shot)
        if resolution:
            s["resolution"] = resolution
        if max_frames:
            s["frames"] = min(int(s.get("frames", 48)), max_frames)
        d = jobs_dir / s["code"]
        cfg = build_job(project, s, d)
        exported.append({"code": s["code"], "frames": cfg["frames"], "resolution": cfg["resolution"],
                         "lens": cfg["shot"]["lens"], "path": str(d)})
    manifest = {
        "project": slug,
        "title": project.get("title"),
        "shots": exported,
        "fps": int(project.get("engine", {}).get("fps", 24)),
        "created": time.time(),
    }
    (UPLOAD_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (UPLOAD_DIR / "dataset-metadata.json").write_text(json.dumps({
        "title": f"AniForge render jobs {slug}"[:50],
        "id": f"{creds_present()['username']}/aniforge-jobs-{slug}".lower().replace("_", "-"),
        "licenses": [{"name": "CC0-1.0"}],
    }, indent=2), encoding="utf-8")
    total_frames = sum(e["frames"] for e in exported)
    return {"ok": True, "shots": len(exported), "frames": total_frames,
            "resolution": exported[0]["resolution"] if exported else None,
            "dir": str(UPLOAD_DIR), "detail": exported}


def dataset_slug(slug: str) -> str:
    user = (creds_present()["username"] or "user").lower()
    return f"{user}/aniforge-jobs-{slug}".replace("_", "-")


# ---------------------------------------------------------------------------
# 2-4. dataset + kernel lifecycle
# ---------------------------------------------------------------------------
def push_dataset_version(slug: str, message: str = "job export") -> dict[str, Any]:
    ds = DEFAULT_DATASET or dataset_slug(slug)
    meta_path = UPLOAD_DIR / "dataset-metadata.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
        meta["id"] = ds
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    # try update first (faster when the dataset exists), then create
    res = _run(["datasets", "version", "-p", str(UPLOAD_DIR), "-m", message])
    if not res["ok"] and "not found" in (res["stderr"] + res["stdout"]).lower():
        res = _run(["datasets", "create", "-p", str(UPLOAD_DIR)])
    res["dataset"] = ds
    return res


def _kernel_dir() -> Path:
    return KERNEL_TEMPLATE


def push_kernel(slug: str, *, dataset: str, kernel: str | None = None,
                accelerator: str = "gpu", timeout_hours: float = 9.0) -> dict[str, Any]:
    """Render the kernel template with real ids, then push it (it runs on push)."""
    kdir = _kernel_dir()
    if not kdir.exists():
        return {"ok": False, "reason": f"missing kernel template {kdir}"}
    user = (creds_present()["username"] or "user").lower()
    kernel_id = kernel or DEFAULT_KERNEL or f"{user}/aniforge-blender-render"
    meta = {
        "id": kernel_id,
        "title": "AniForge Blender Render",
        "code_file": "main.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": "true",
        "enable_gpu": "true" if accelerator == "gpu" else "false",
        "enable_tpu": "false",
        "enable_internet": "true",
        "dataset_sources": [dataset],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }
    (kdir / "kernel-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    res = _run(["kernels", "push", "-p", str(kdir), "-m", f"render {slug}"], timeout=1200)
    res["kernel"] = kernel_id
    res["dataset"] = dataset
    return res


def kernel_status(kernel: str) -> dict[str, Any]:
    res = _run(["kernels", "status", kernel], timeout=120)
    text = (res.get("stdout") or "") + (res.get("stderr") or "")
    status = "unknown"
    for candidate in ("complete", "running", "queued", "error", "cancel", "failed"):
        if re.search(candidate, text, re.I):
            status = candidate
            break
    return {**res, "status": status, "raw": text.strip()[-500:]}


STATUS_ALIASES = {"complete": "complete", "failed": "error", "cancel": "cancelled"}


def watch(kernel: str, *, poll_s: int = 30, max_wait_s: int = 3 * 3600,
          on_tick: Callable[[int, str], None] | None = None) -> dict[str, Any]:
    """Poll until the kernel finishes. Returns the final status + elapsed time."""
    t0 = time.time()
    last = "unknown"
    while time.time() - t0 < max_wait_s:
        st = kernel_status(kernel)
        last = STATUS_ALIASES.get(st["status"], st["status"])
        if on_tick:
            on_tick(int(time.time() - t0), last)
        if last in ("complete", "error", "cancelled"):
            return {"ok": last == "complete", "status": last, "elapsed_s": round(time.time() - t0, 1), **st}
        time.sleep(poll_s)
    return {"ok": False, "status": "timeout", "elapsed_s": round(time.time() - t0, 1)}


def download_outputs(slug: str, kernel: str | None = None, dest: Path | None = None) -> dict[str, Any]:
    user = (creds_present()["username"] or "user").lower()
    kernel = kernel or DEFAULT_KERNEL or f"{user}/aniforge-blender-render"
    dest = dest or (STORE.dir(slug) / "renders" / "kaggle")
    dest.mkdir(parents=True, exist_ok=True)
    res = _run(["kernels", "output", kernel, "-p", str(dest)], timeout=1800)
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    return {**res, "dest": str(dest), "files": files[:200], "count": len(files)}


def logs(kernel: str | None = None, dest: Path | None = None, tail: int = 200) -> dict[str, Any]:
    user = (creds_present()["username"] or "user").lower()
    kernel = kernel or DEFAULT_KERNEL or f"{user}/aniforge-blender-render"
    dest = dest or (ROOT / "data" / "kaggle_logs" / kernel.split("/")[-1])
    dest.mkdir(parents=True, exist_ok=True)
    res = _run(["kernels", "output", kernel, "-p", str(dest)], timeout=900)
    text = ""
    for p in dest.rglob("*.log"):
        text += p.read_text(errors="replace")
    return {**res, "tail": "\n".join(text.splitlines()[-tail:])}


# ---------------------------------------------------------------------------
# full pipeline
# ---------------------------------------------------------------------------
def run_pipeline(slug: str, *, shot_ids: list[str] | None = None, resolution: list[int] | None = None,
                 max_frames: int | None = None, on_event: Callable[[dict], None] | None = None) -> dict[str, Any]:
    """export → dataset → kernel → watch → download, reporting every step."""
    def emit(step: str, **kw: Any) -> None:
        if on_event:
            on_event({"step": step, "at": time.time(), **kw})

    facts = creds_present()
    emit("creds", **facts)
    if not (facts["env"] or facts["file"]):
        return {"ok": False, "step": "creds",
                "reason": "KAGGLE_USERNAME / KAGGLE_KEY غير موجودين في البيئة (ضعهما في .env)"}
    cli = ensure_cli()
    emit("cli", **cli)
    if not cli["ok"]:
        return {"ok": False, "step": "cli", "reason": cli.get("reason")}

    exp = export_shots(slug, shot_ids, resolution=resolution, max_frames=max_frames)
    emit("export", shots=exp["shots"], frames=exp["frames"], resolution=exp["resolution"])

    ds = push_dataset_version(slug)
    emit("dataset", ok=ds["ok"], dataset=ds.get("dataset"), log=(ds.get("stdout") or ds.get("stderr") or "")[-400:])
    if not ds["ok"]:
        return {"ok": False, "step": "dataset", "detail": ds}

    push = push_kernel(slug, dataset=ds["dataset"])
    emit("kernel", ok=push["ok"], kernel=push.get("kernel"), log=(push.get("stdout") or push.get("stderr") or "")[-400:])
    if not push["ok"]:
        return {"ok": False, "step": "kernel", "detail": push}

    kernel = push["kernel"]
    final = watch(kernel, poll_s=45, on_tick=lambda s, st: emit("watching", elapsed_s=s, status=st))
    emit("finished", status=final["status"], elapsed_s=final["elapsed_s"])

    out = download_outputs(slug, kernel)
    emit("download", ok=out["ok"], count=out["count"], dest=out["dest"],
         sample=out["files"][:10])
    return {"ok": final["ok"] and out["ok"], "kernel": kernel, "dataset": ds["dataset"],
            "export": exp, "status": final, "outputs": out}
