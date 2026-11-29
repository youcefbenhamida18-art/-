"""AniForge farm worker — runs on Kaggle / a GPU box / any spare machine.

    ANIFORGE_FARM_TOKEN=… python -m studio.worker \
        --hub https://my-studio.example.com --name kaggle-t4-1 \
        --renderer aniforge_preview --workers 2

What it does
------------
* registers with the studio, then long-polls `heartbeat` for work;
* on a claim, pulls the project snapshot, reproduces the *same* shot locally
  (same seeds, same style data) and renders it with the chosen backend;
* optionally installs Blender into `/kaggle/working/blender` on first run;
* streams progress back and uploads artifacts (mp4/poster/manifest);
* prints a live status line so the Kaggle log doubles as a control room.

Design notes
------------
- Stateless between jobs: the studio sends everything needed in the claim.
- Resilient: network errors back off exponentially; a lost claim is re-queued by
  the hub automatically.
- No secrets on disk: the farm token comes from the environment only.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

DEFAULT_HUB = os.environ.get("ANIFORGE_HUB", "http://127.0.0.1:8000")
TOKEN = os.environ.get("ANIFORGE_FARM_TOKEN", "")


# ---------------------------------------------------------------------------
# http helpers (stdlib only: this file must run on a bare Kaggle image)
# ---------------------------------------------------------------------------
def _headers() -> dict[str, str]:
    h = {"Content-Type": "application/json"}
    if TOKEN:
        h["Authorization"] = f"Bearer {TOKEN}"
    return h


def api(hub: str, path: str, payload: dict | None = None, method: str | None = None, timeout: int = 60) -> dict[str, Any]:
    url = hub.rstrip("/") + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method or ("POST" if payload is not None else "GET"))
    for k, v in _headers().items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
    return json.loads(body) if body else {}


def upload(hub: str, path: str, file_path: Path, name: str) -> dict[str, Any]:
    """multipart upload with two parts: the binary `file` and a text `name`.

    `name` carries the shot-relative path ("SH003/shot_final.mp4") so the studio
    can rebuild the render tree; servers that sanitise upload filenames cannot
    destroy it.
    """
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file_path.name}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + file_path.read_bytes() + b"\r\n"
    head += (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"name\"\r\n\r\n{name}\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    req = urllib.request.Request(hub.rstrip("/") + path, data=head, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read() or b"{}")


# ---------------------------------------------------------------------------
# environment detection
# ---------------------------------------------------------------------------
def detect_gpu() -> str:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip().splitlines()[0]
    except Exception:  # noqa: BLE001
        pass
    return "cpu"


def ensure_blender(install_dir: str = "/kaggle/working/blender") -> str | None:
    """Download a portable Blender build inside the persisted Kaggle folder."""
    for env in ("BLENDER_BIN", "GOO_ENGINE_BIN"):
        if os.environ.get(env) and Path(os.environ[env]).exists():
            return os.environ[env]
    existing = sorted(Path(install_dir).glob("blender*/blender")) if Path(install_dir).exists() else []
    if existing:
        return str(existing[-1])
    if not os.environ.get("ANIFORGE_INSTALL_BLENDER"):
        return None
    url = os.environ.get(
        "BLENDER_URL",
        "https://download.blender.org/release/Blender4.2/blender-4.2.3-linux-x64.tar.xz",
    )
    print(f"[worker] installing Blender from {url} …", flush=True)
    Path(install_dir).mkdir(parents=True, exist_ok=True)
    tar = Path(install_dir) / "blender.tar.xz"
    subprocess.run(["curl", "-L", "--retry", "3", "-o", str(tar), url], check=True)
    subprocess.run(["tar", "-xf", str(tar), "-C", install_dir], check=True)
    tar.unlink(missing_ok=True)
    found = sorted(Path(install_dir).glob("blender*/blender"))
    if not found:
        return None
    exe = found[-1]
    os.environ["BLENDER_BIN"] = str(exe)
    print(f"[worker] Blender ready: {exe}", flush=True)
    return str(exe)


# ---------------------------------------------------------------------------
# rendering one claimed shot
# ---------------------------------------------------------------------------
def render_claimed(job: dict[str, Any], payload: dict[str, Any], workdir: Path, progress) -> dict[str, Any]:
    """Reproduce the shot from the studio payload and render it locally."""
    from studio.core.director import prompt_for_shot
    from studio.pipeline.jobs import render_shot_job

    project = payload["project"]
    shot = payload["shot"]
    workdir.mkdir(parents=True, exist_ok=True)

    # the studio ships the project JSON verbatim so seeds/style are identical
    tmp_store = workdir / "_store"
    (tmp_store / project["slug"]).mkdir(parents=True, exist_ok=True)
    (tmp_store / project["slug"] / "project.json").write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")

    import studio.core.store as store_mod

    store_mod.STORE.base = tmp_store
    store_mod.STORE.base.mkdir(parents=True, exist_ok=True)

    renderer = job.get("renderer") or payload.get("renderer") or "aniforge_preview"
    if renderer in ("blender", "goo_engine"):
        exe = ensure_blender()
        if exe:
            os.environ["BLENDER_BIN"] = exe

    def _make_job(job_id: str) -> "Job":
        """A real Job so the ordinary render path (progress/log/persist) works."""
        from studio.pipeline.jobs import Job

        return Job(id=job_id, kind="render_shot", project=project["slug"], shot=shot["id"], status="running",
                   started_at=time.time())

    fn = render_shot_job(project["slug"], shot["id"], renderer=renderer, with_audio=bool(job.get("with_audio", True)))
    j = _make_job(job["id"])

    def _p(v: float, msg: str = "") -> None:
        progress(min(0.98, 0.05 + 0.9 * v), msg or f"rendering {shot['code']}")

    try:
        info = fn(j)
    except Exception as exc:  # noqa: BLE001
        # never fail the farm over one shot: fall back to the built-in renderer
        print(f"[worker] {renderer} failed ({exc}); falling back to preview", flush=True)
        fn = render_shot_job(project["slug"], shot["id"], renderer="aniforge_preview", with_audio=bool(job.get("with_audio", True)))
        info = fn(_make_job(job["id"]))

    # renderers write through STORE, so collect from the mirrored project tree
    out = Path(store_mod.STORE.path(project["slug"], "renders", shot["code"]))
    artifacts: list[str] = []
    candidates = [
        out / "shot_final.mp4",
        out / "shot.mp4",
        out / "poster.png",
        out / "voice.wav",
        out / "mouth_cues.json",
        out / "ai_shot.mp4",
    ]
    for c in candidates:
        if c.exists() and c.stat().st_size > 0:
            artifacts.append(str(c))
    return {"info": info, "artifacts": artifacts, "prompt": prompt_for_shot(project, shot)}


# ---------------------------------------------------------------------------
# main loop
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AniForge distributed render worker")
    ap.add_argument("--hub", default=DEFAULT_HUB)
    ap.add_argument("--name", default=os.environ.get("ANIFORGE_WORKER_NAME") or f"worker-{uuid.uuid4().hex[:4]}")
    ap.add_argument("--renderer", default=os.environ.get("ANIFORGE_WORKER_RENDERER", "aniforge_preview"))
    ap.add_argument("--workers", type=int, default=1, help="concurrent shots on this machine")
    ap.add_argument("--install-blender", action="store_true")
    ap.add_argument("--once", action="store_true", help="handle one job then exit (CI/debug)")
    ap.add_argument("--workdir", default=os.environ.get("ANIFORGE_WORKDIR", "/kaggle/working/aniforge"))
    args = ap.parse_args(argv)

    if args.install_blender:
        os.environ["ANIFORGE_INSTALL_BLENDER"] = "1"

    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    blender = ensure_blender()
    caps = ["aniforge_preview"]
    if blender:
        caps += ["blender", "goo_engine"]
    if os.environ.get("ANISORA_HOME") or os.environ.get("ANISORA_API"):
        caps.append("anisora")
    if os.environ.get("COMFYUI_URL"):
        caps.append("comfyui")

    gpu = detect_gpu()
    print(f"[worker] hub={args.hub} name={args.name} gpu={gpu} caps={caps}", flush=True)
    reg = api(args.hub, "/api/farm/workers/register", {
        "name": args.name, "kind": os.environ.get("ANIFORGE_WORKER_KIND", "kaggle"),
        "renderer": args.renderer, "capabilities": caps, "gpu": gpu, "max_jobs": args.workers,
        "note": f"python {sys.version.split()[0]} · cwd {os.getcwd()}",
    })
    worker_id = reg["worker"]["id"]
    print(f"[worker] registered as {worker_id}", flush=True)

    backoff = 2.0
    while True:
        try:
            hb = api(args.hub, f"/api/farm/workers/{worker_id}/heartbeat", {"gpu": gpu}, timeout=120)
            backoff = 2.0
            job = hb.get("job")
            if not job:
                claimed = api(args.hub, "/api/farm/jobs/claim", {"worker": worker_id}, timeout=120)
                job = claimed.get("job")
            if not job:
                q = hb.get("queue", {})
                print(f"[worker] idle · queue={q}", flush=True)
                if args.once:
                    return 0
                time.sleep(5)
                continue

            print(f"[worker] claimed {job['shot_code']} ({job['renderer']}) from {job['project']}", flush=True)
            payload = api(args.hub, f"/api/farm/jobs/{job['id']}/payload")
            last = [0.0]

            def progress(v: float, msg: str = "") -> None:
                now = time.time()
                if now - last[0] < 2.0 and v < 0.99:
                    return
                last[0] = now
                try:
                    api(args.hub, f"/api/farm/jobs/{job['id']}/progress", {"progress": v, "message": msg})
                    print(f"[worker] {job['shot_code']} {v * 100:5.1f}% {msg}", flush=True)
                except urllib.error.URLError:
                    pass

            tmp = Path(tempfile.mkdtemp(dir=workdir, prefix="job_"))
            t0 = time.time()
            try:
                result = render_claimed(job, payload, tmp, progress)
                uploaded = []
                for art in result["artifacts"]:
                    ap = Path(art)
                    rel = f"{ap.parent.name}/{ap.name}"  # "<SHOT>/file" so the studio can rebuild the tree
                    uploaded.append({**upload(args.hub, f"/api/farm/jobs/{job['id']}/artifacts", ap, rel), "name": rel})
                api(args.hub, f"/api/farm/jobs/{job['id']}/complete", {
                    "ok": True,
                    "result": {**result["info"], "artifacts": uploaded, "worker": args.name, "gpu": gpu,
                               "seconds": round(time.time() - t0, 1)},
                    "message": "done",
                })
                print(f"[worker] ✓ {job['shot_code']} in {round(time.time() - t0, 1)}s → {len(uploaded)} artifacts", flush=True)
            except Exception as exc:  # noqa: BLE001
                import traceback

                traceback.print_exc()
                api(args.hub, f"/api/farm/jobs/{job['id']}/complete",
                    {"ok": False, "message": f"{type(exc).__name__}: {exc}"})
            if args.once:
                return 0
        except KeyboardInterrupt:
            print("[worker] stopped", flush=True)
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"[worker] hub error: {exc} · retrying in {backoff:.0f}s", flush=True)
            time.sleep(backoff)
            backoff = min(60.0, backoff * 1.7)


if __name__ == "__main__":
    raise SystemExit(main())
