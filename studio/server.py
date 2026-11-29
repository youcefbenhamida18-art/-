"""AniForge 3D Studio — HTTP API + static studio UI.

    python -m studio.server                 # http://0.0.0.0:8000
    ANIFORGE_HOME=/data python -m studio.server --port 8080

Endpoints (all JSON):

projects
    GET  /api/health
    GET  /api/projects                      list
    POST /api/projects                      {title, brief?, runtime_s?, characters?, style?}
    GET  /api/projects/{slug}
    PUT  /api/projects/{slug}               patch project (style, engine, characters…)
    DELETE /api/projects/{slug}

direction / casting
    POST /api/projects/{slug}/plan          {brief, runtime_s, characters, style, action, seed}
    POST /api/projects/{slug}/characters
    PUT  /api/projects/{slug}/characters/{cid}
    DELETE /api/projects/{slug}/characters/{cid}

shots
    POST /api/projects/{slug}/shots         add
    PUT  /api/projects/{slug}/shots/{sid}   edit (prompt, camera, dialogue…)
    DELETE /api/projects/{slug}/shots/{sid}
    POST /api/projects/{slug}/shots/{sid}/render    {renderer?, with_audio?}
    POST /api/projects/{slug}/render-all
    POST /api/projects/{slug}/shots/{sid}/voice      generate dialogue audio + visemes
    POST /api/projects/{slug}/shots/{sid}/blender-package   write .blend job manifest

jobs
    GET  /api/jobs?project=…      GET /api/jobs/{id}      POST /api/jobs/{id}/cancel
    POST /api/projects/{slug}/assemble                     final cut

integrations / system
    GET  /api/integrations        GET /api/integrations/stages       GET /api/integrations/{slug}
    GET  /api/styles              GET /api/system
    GET  /api/presets             (styles, camera moves, action templates)

media
    /media/{slug}/…               rendered posters / mp4s
"""
from __future__ import annotations

import json
import mimetypes
import os
import platform
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Header, HTTPException, Request
from fastapi import UploadFile as AsyncFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .core.director import plan_episode, prompt_for_shot
from .core.models import ACTION_TEMPLATES, CAMERA_MOVES, STYLE_PRESETS, blank_character, blank_project, blank_shot
from .core.store import STORE, ROOT, slugify
from .farm.hub import HUB, auth_ok as farm_auth_ok, farm_token, token_fingerprint
from .integrations import registry
from .pipeline import audio, edit, upscale
from .assets import library as asset_lib
from .integrations import demo_vid_mcp, kaggle as kaggle_int
from .integrations import youtube as yt
from .pipeline.blender_jobs import build_blender_job_manifest
from .pipeline.jobs import MANAGER, assemble_episode_job, submit_shot_render

WEB = Path(__file__).parent / "web"
app = FastAPI(title="AniForge 3D Studio", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ---------------------------------------------------------------------------
# schemas
# ---------------------------------------------------------------------------
class ProjectCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    brief: str | None = None
    runtime_s: int = 60
    characters: int | None = None
    style: str | None = None
    action: str | None = None
    seed: int | None = None


class PlanRequest(BaseModel):
    brief: str
    runtime_s: int = 60
    characters: int | None = None
    style: str | None = None
    action: str | None = None
    seed: int | None = None
    replace_shots: bool = True


class CharacterIn(BaseModel):
    name: str
    role: str = "lead"
    data: dict[str, Any] | None = None


class ShotIn(BaseModel):
    code: str | None = None
    title: str = ""
    beat: str = ""
    style: str | None = None
    action: str = "duel"
    frames: int = 48
    camera: dict[str, Any] | None = None
    characters: list[str] | None = None
    dialogue_text: str | None = None
    speaker: str | None = None
    motion: float | None = None
    seed: int | None = None


class RenderIn(BaseModel):
    renderer: str | None = None
    with_audio: bool = True


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _project_or_404(slug: str) -> dict[str, Any]:
    try:
        return STORE.load(slug)
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, f"project '{slug}' not found")


def _shot_payload(project: dict[str, Any], shot: dict[str, Any]) -> dict[str, Any]:
    view = dict(shot)
    view["prompt"] = prompt_for_shot(project, shot)
    view["style_label"] = STYLE_PRESETS.get(shot.get("style", ""), {}).get("label", shot.get("style"))
    view["duration_s"] = round(shot.get("frames", 48) / max(1, shot.get("fps", 24)), 2)
    return view


def _project_view(project: dict[str, Any]) -> dict[str, Any]:
    view = dict(project)
    view["shots"] = [_shot_payload(project, s) for s in project.get("shots", [])]
    view["stats"] = {
        "shots": len(project.get("shots", [])),
        "rendered": sum(1 for s in project.get("shots", []) if (s.get("renders") or {}).get("preview")),
        "approved": sum(1 for s in project.get("shots", []) if s.get("status") == "approved"),
        "characters": len(project.get("characters", [])),
        "runtime_s": round(sum(s.get("frames", 48) for s in project.get("shots", [])) / max(1, project.get("engine", {}).get("fps", 24)), 1),
    }
    view["episode_url"] = f"/media/{project['slug']}/renders/episode.mp4" if (STORE.dir(project["slug"]) / "renders" / "episode.mp4").exists() else None
    return view


# ---------------------------------------------------------------------------
# meta
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health():
    return {"ok": True, "version": __version__, "home": str(ROOT)}


@app.get("/api/system")
def system():
    return {
        "version": __version__,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "home": str(ROOT),
        "projects": len(STORE.list()),
        "jobs_running": len([j for j in MANAGER.jobs.values() if j.status == "running"]),
        "ffmpeg": edit.ffmpeg(),
        "audio_backends": audio.available_backends(),
        "blender": shutil.which(os.environ.get("BLENDER_BIN", "blender") or "blender"),
        "goo": os.environ.get("GOO_ENGINE_BIN"),
        "farm_workers": len(HUB.workers),
        "farm_queue": HUB.queued_count(),
    }


@app.get("/api/styles")
def styles():
    return STYLE_PRESETS


@app.get("/api/presets")
def presets():
    return {"styles": STYLE_PRESETS, "camera_moves": CAMERA_MOVES, "actions": ACTION_TEMPLATES}


@app.get("/api/integrations")
def integrations():
    return {"integrations": registry.all_status(), "stages": registry.stage_report()}


@app.get("/api/integrations/stages")
def integration_stages():
    return registry.stage_report()


@app.get("/api/integrations/{slug}")
def integration_detail(slug: str):
    try:
        return registry.status(slug)
    except KeyError:
        raise HTTPException(404, "unknown integration")


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------
@app.get("/api/projects")
def list_projects():
    return {"projects": STORE.list()}


@app.post("/api/projects")
def create_project(body: ProjectCreate):
    project = STORE.create(body.title)
    if body.brief:
        planned = plan_episode(
            body.brief,
            title=body.title,
            runtime_s=body.runtime_s,
            style=body.style,
            action=body.action,
            characters=body.characters,
            seed=body.seed,
        )
        for key in ("logline", "style", "characters", "shots", "plan"):
            project[key] = planned[key]
        project["episode"]["runtime_s"] = body.runtime_s
    STORE.save(project)
    return _project_view(project)


@app.get("/api/projects/{slug}")
def get_project(slug: str):
    return _project_view(_project_or_404(slug))


@app.put("/api/projects/{slug}")
def update_project(slug: str, patch: dict[str, Any]):
    allowed = {"title", "logline", "style", "engine", "episode", "pipeline_targets"}
    clean = {k: v for k, v in patch.items() if k in allowed}

    def _apply(p):
        p.update(clean)
        return p

    return _project_view(STORE.mutate(slug, _apply))


@app.delete("/api/projects/{slug}")
def delete_project(slug: str):
    _project_or_404(slug)
    STORE.delete(slug)
    return {"deleted": slug}


@app.post("/api/projects/{slug}/plan")
def plan_project(slug: str, body: PlanRequest):
    project = _project_or_404(slug)
    planned = plan_episode(
        body.brief,
        title=project["title"],
        runtime_s=body.runtime_s,
        style=body.style,
        action=body.action,
        characters=body.characters,
        fps=project["engine"].get("fps", 24),
        resolution=tuple(project["engine"].get("resolution", [1920, 1080])),
        seed=body.seed,
    )

    def _apply(p):
        p["logline"] = planned["logline"]
        p["style"].update(planned["style"])
        if body.replace_shots or not p.get("shots"):
            p["characters"] = planned["characters"]
            p["shots"] = planned["shots"]
        else:
            # keep the cast & shots, only restyle
            for s in p["shots"]:
                s["style"] = planned["style"]["preset"]
        p["plan"] = planned["plan"]
        return p

    return _project_view(STORE.mutate(slug, _apply))


@app.post("/api/projects/{slug}/characters")
def add_character(slug: str, body: CharacterIn):
    project = _project_or_404(slug)
    ch = blank_character(body.name, body.role, len(project["characters"]))
    if body.data:
        ch.update(body.data)

    def _apply(p):
        p["characters"].append(ch)
        return p

    STORE.mutate(slug, _apply)
    return ch


@app.put("/api/projects/{slug}/characters/{cid}")
def update_character(slug: str, cid: str, patch: dict[str, Any]):
    def _apply(p):
        ch = STORE.find_character(p, cid)
        ch.update(patch)
        return p

    STORE.mutate(slug, _apply)
    return {"ok": True}


@app.delete("/api/projects/{slug}/characters/{cid}")
def delete_character(slug: str, cid: str):
    def _apply(p):
        ch = STORE.find_character(p, cid)
        p["characters"] = [c for c in p["characters"] if c["id"] != ch["id"]]
        for s in p["shots"]:
            s["characters"] = [x for x in s.get("characters", []) if x != ch["id"]]
        return p

    STORE.mutate(slug, _apply)
    return {"deleted": cid}


# ---------------------------------------------------------------------------
# shots
# ---------------------------------------------------------------------------
@app.post("/api/projects/{slug}/shots")
def add_shot(slug: str, body: ShotIn):
    project = _project_or_404(slug)
    code = body.code or f"SH{len(project['shots']) + 1:03d}"
    shot = blank_shot(code, len(project["shots"]))
    shot["title"] = body.title or code
    shot["beat"] = body.beat
    shot["style"] = body.style or project["style"]["preset"]
    shot["action"] = body.action
    shot["frames"] = body.frames
    shot["fps"] = project["engine"].get("fps", 24)
    shot["resolution"] = project["engine"].get("resolution", [1920, 1080])
    shot["seed"] = body.seed if body.seed is not None else 1000 + len(project["shots"]) * 7919
    if body.motion is not None:
        shot["motion"] = body.motion
    if body.camera:
        shot["camera"].update(body.camera)
    shot["characters"] = body.characters if body.characters is not None else [c["id"] for c in project["characters"]]
    if body.dialogue_text:
        shot["dialogue"]["text"] = body.dialogue_text
        shot["dialogue"]["speaker"] = body.speaker or (shot["characters"][0] if shot["characters"] else None)

    def _apply(p):
        p["shots"].append(shot)
        return p

    STORE.mutate(slug, _apply)
    return _shot_payload(STORE.load(slug), shot)


@app.put("/api/projects/{slug}/shots/{sid}")
def update_shot(slug: str, sid: str, patch: dict[str, Any]):
    allowed = {"title", "beat", "prompt", "negative", "style", "action", "frames", "fps", "seed",
               "motion", "camera", "characters", "dialogue", "status", "resolution", "depth_control"}
    clean = {k: v for k, v in patch.items() if k in allowed}

    def _apply(p):
        shot = STORE.find_shot(p, sid)
        for k, v in clean.items():
            if isinstance(v, dict) and isinstance(shot.get(k), dict):
                shot[k].update(v)
            else:
                shot[k] = v
        return p

    project = STORE.mutate(slug, _apply)
    return _shot_payload(project, STORE.find_shot(project, sid))


@app.delete("/api/projects/{slug}/shots/{sid}")
def delete_shot(slug: str, sid: str):
    def _apply(p):
        shot = STORE.find_shot(p, sid)
        p["shots"] = [s for s in p["shots"] if s["id"] != shot["id"]]
        return p

    STORE.mutate(slug, _apply)
    return {"deleted": sid}


@app.post("/api/projects/{slug}/shots/{sid}/render")
def render_shot(slug: str, sid: str, body: RenderIn | None = None):
    _project_or_404(slug)
    body = body or RenderIn()
    job = submit_shot_render(slug, sid, renderer=body.renderer, with_audio=body.with_audio)
    return MANAGER.to_dict(job)


@app.post("/api/projects/{slug}/render-all")
def render_all(slug: str, body: RenderIn | None = None):
    project = _project_or_404(slug)
    body = body or RenderIn()
    jobs = [MANAGER.to_dict(submit_shot_render(slug, s["id"], renderer=body.renderer, with_audio=body.with_audio))
            for s in project["shots"]]
    return {"jobs": jobs}


@app.post("/api/projects/{slug}/shots/{sid}/voice")
def shot_voice(slug: str, sid: str):
    project = _project_or_404(slug)
    shot = STORE.find_shot(project, sid)
    text = (shot.get("dialogue") or {}).get("text")
    if not text:
        raise HTTPException(400, "this shot has no dialogue text")
    speaker = next((c for c in project["characters"] if c["id"] == shot["dialogue"].get("speaker")), None)
    cfg = (speaker or {}).get("voice", {})
    out_dir = STORE.path(slug, "renders", shot["code"])
    info = audio.voice_for_text(text, out_dir / "voice.wav", speaker=cfg.get("speaker", "male_hero"),
                                pitch=float(cfg.get("pitch", 0.0)), speed=float(cfg.get("speed", 1.0)),
                                seed=int(shot.get("seed", 0)))
    audio.write_rhubarb_json(info.get("visemes", []), out_dir / "mouth_cues.json", info.get("duration_s", 0))
    url = f"/media/{slug}/renders/{shot['code']}/voice.wav"
    return {**{k: v for k, v in info.items() if k != "visemes"}, "visemes": info.get("visemes", []), "url": url}


@app.post("/api/projects/{slug}/shots/{sid}/blender-package")
def blender_package(slug: str, sid: str):
    project = _project_or_404(slug)
    shot = STORE.find_shot(project, sid)
    out = STORE.path(slug, "renders", shot["code"])
    manifest = build_blender_job_manifest(project, shot, out)
    return {"manifest": manifest, "path": str(out / "blender_job.json"),
            "run": f"blender -b -P studio/blender/build_scene.py -- --project {STORE.dir(slug)} --out {out}"}


@app.post("/api/projects/{slug}/assemble")
def assemble(slug: str):
    _project_or_404(slug)
    job = MANAGER.submit("episode_assemble", slug, assemble_episode_job(slug))
    return MANAGER.to_dict(job)


# ---------------------------------------------------------------------------
# jobs
# ---------------------------------------------------------------------------
@app.get("/api/jobs")
def jobs(project: str | None = None):
    return {"jobs": MANAGER.list(project)}


@app.get("/api/jobs/{job_id}")
def job_detail(job_id: str):
    try:
        return MANAGER.to_dict(MANAGER.get(job_id))
    except KeyError:
        raise HTTPException(404, "job not found")


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    try:
        return MANAGER.to_dict(MANAGER.cancel(job_id))
    except KeyError:
        raise HTTPException(404, "job not found")




# ---------------------------------------------------------------------------
# render farm — Kaggle / GPU workers pull jobs here
# ---------------------------------------------------------------------------
def _farm_guard(authorization: str | None) -> None:
    if not farm_token():
        raise HTTPException(503, "render farm disabled: set ANIFORGE_FARM_TOKEN to enable it")
    if not farm_auth_ok(authorization):
        raise HTTPException(401, "invalid farm token")


class FarmEnqueueIn(BaseModel):
    shots: list[str] | None = None          # shot ids; default = every unrendered shot
    renderer: str | None = None
    with_audio: bool = True
    priority: int = 0


@app.get("/api/farm")
def farm_snapshot():
    snap = HUB.snapshot()
    snap["token_fingerprint"] = token_fingerprint()
    snap["join_command"] = HUB.worker_script("https://<your-studio-host>")
    snap["kaggle"] = {
        "dataset_gb": 200,
        "working_gb": 20,
        "session_hours": 12,
        "gpu": "2×T4 (16 GB each) free tier, 30 h/week",
        "docs": "https://www.kaggle.com/docs/efficient-gpu-usage",
    }
    return snap


@app.post("/api/projects/{slug}/farm/enqueue")
def farm_enqueue(slug: str, body: FarmEnqueueIn):
    project = _project_or_404(slug)
    shots = [STORE.find_shot(project, sid) for sid in body.shots] if body.shots else [
        s for s in project["shots"] if not ((s.get("renders") or {}).get("preview"))
    ]
    renderer = body.renderer or project.get("engine", {}).get("renderer", "aniforge_preview")
    jobs = [HUB.enqueue(slug, s["id"], s["code"], renderer=renderer, with_audio=body.with_audio,
                        priority=body.priority) for s in shots]
    return {"enqueued": len(jobs), "jobs": [j.id for j in jobs], "queue": HUB.queued_count()}


@app.post("/api/farm/workers/register")
def farm_register(body: dict[str, Any], authorization: str | None = Header(default=None)):
    _farm_guard(authorization)
    worker = HUB.register(body)
    return {"ok": True, "worker": {"id": worker.id, "name": worker.name, "status": worker.status}}


@app.post("/api/farm/workers/{worker_id}/heartbeat")
def farm_heartbeat(worker_id: str, body: dict[str, Any] | None = None,
                   authorization: str | None = Header(default=None)):
    _farm_guard(authorization)
    try:
        return HUB.heartbeat(worker_id, body or {})
    except KeyError:
        raise HTTPException(404, "unknown worker — register again")


@app.post("/api/farm/jobs/claim")
def farm_claim(body: dict[str, Any] | None = None,
               authorization: str | None = Header(default=None)):
    """Worker asks for the next job it can actually render."""
    _farm_guard(authorization)
    worker_id = str((body or {}).get("worker") or "")
    if not worker_id:
        raise HTTPException(400, "worker id required")
    try:
        job = HUB.claim(worker_id)
    except KeyError:
        raise HTTPException(404, "unknown worker — register again")
    return {"ok": True, "job": job.public() if job else None, "queue": HUB.queued_count()}


@app.get("/api/farm/jobs/{job_id}/payload")
def farm_payload(job_id: str, authorization: str | None = Header(default=None)):
    _farm_guard(authorization)
    try:
        job = HUB.jobs[job_id]
    except KeyError:
        raise HTTPException(404, "unknown job")
    project = _project_or_404(job.project)
    shot = STORE.find_shot(project, job.shot)
    return {
        "project": project,
        "shot": _shot_payload(project, shot),
        "renderer": job.renderer,
        "with_audio": job.with_audio,
        "prompt": prompt_for_shot(project, shot),
    }


@app.post("/api/farm/jobs/{job_id}/progress")
def farm_progress(job_id: str, body: dict[str, Any], authorization: str | None = Header(default=None)):
    _farm_guard(authorization)
    try:
        job = HUB.progress(job_id, float(body.get("progress", 0)), str(body.get("message", "")))
    except KeyError:
        raise HTTPException(404, "unknown job")
    return {"ok": True, "status": job.status, "progress": job.progress}


@app.post("/api/farm/jobs/{job_id}/artifacts")
async def farm_artifacts(job_id: str, file: AsyncFile | None = File(default=None), name: str = Form(default=""),
                         authorization: str | None = Header(default=None)):
    _farm_guard(authorization)
    try:
        job = HUB.jobs[job_id]
    except KeyError:
        raise HTTPException(404, "unknown job")
    ref = name or file.filename or "artifact"
    safe = Path(ref).name
    subdir = Path(ref).parent.name if Path(ref).parent.name not in ("", ".") else job.shot_code
    dest = STORE.path(job.project, "renders", subdir, safe)
    data = await file.read() if file is not None else b""
    dest.write_bytes(data)
    return {"ok": True, "path": str(dest), "bytes": len(data),
            "url": f"/media/{job.project}/renders/{subdir}/{safe}"}


@app.post("/api/farm/jobs/{job_id}/complete")
def farm_complete(job_id: str, body: dict[str, Any], authorization: str | None = Header(default=None)):
    _farm_guard(authorization)
    try:
        job = HUB.complete(job_id, ok=bool(body.get("ok")), result=body.get("result") or {},
                           message=str(body.get("message", "")))
    except KeyError:
        raise HTTPException(404, "unknown job")
    if job.status == "done":
        result = job.result or {}

        def _apply(p):
            shot = STORE.find_shot(p, job.shot)
            preview = {
                "renderer": result.get("renderer", job.renderer),
                "duration_s": result.get("duration_s"),
                "frames": result.get("frames"),
                "fps": result.get("fps"),
                "width": result.get("width"),
                "height": result.get("height"),
                "preview": {
                    "path": result.get("final") or result.get("video"),
                    "url": f"/media/{job.project}/renders/{job.shot_code}/shot_final.mp4",
                    "poster": f"/media/{job.project}/renders/{job.shot_code}/poster.png",
                },
                "worker": result.get("worker"),
                "gpu": result.get("gpu"),
                "farm_job": job.id,
                "at": time.time(),
            }
            shot["renders"]["preview"] = preview
            shot["status"] = "rendered"
            return p

        STORE.mutate(job.project, _apply)
    return HUB.snapshot()


@app.post("/api/farm/jobs/{job_id}/cancel")
def farm_cancel(job_id: str):
    try:
        return {"ok": True, "job": HUB.cancel(job_id).__dict__}
    except KeyError:
        raise HTTPException(404, "unknown job")




# ---------------------------------------------------------------------------
# asset library (curated catalogue + real disk index)
# ---------------------------------------------------------------------------
class AssetScanIn(BaseModel):
    root: str
    max_files: int = 20000


@app.get("/api/assets/catalogue")
def assets_catalogue(kind: str | None = None, stage: str | None = None, commercial_only: bool = True):
    return {
        "entries": asset_lib.query(kind=kind, stage=stage, commercial_only=commercial_only),
        "problems": asset_lib.validate_catalogue(),
        "policy": {"min_quality": 9, "note": "لا تدخل قائمة إلا أصول بجودة 9/10 أو أعلى مع رخصة موثقة"},
    }


@app.post("/api/assets/scan")
def assets_scan(body: AssetScanIn):
    try:
        report = asset_lib.scan(body.root, max_files=body.max_files)
    except FileNotFoundError:
        raise HTTPException(404, f"path not found: {body.root}")
    return {**{k: v for k, v in report.items() if k != "index"},
            "sample": {k: v[:8] for k, v in report["index"].items()},
            "coverage": asset_lib.coverage(report)}


@app.get("/api/assets/index")
def assets_index():
    idx = asset_lib.load_index()
    if not idx:
        return {"indexed": False, "coverage": asset_lib.coverage()}
    return {"indexed": True, "root": idx.get("root"), "files": idx.get("files"),
            "total_gb": idx.get("total_gb"), "by_kind": idx.get("by_kind"),
            "coverage": asset_lib.coverage(idx)}


# ---------------------------------------------------------------------------
# YouTube publishing
# ---------------------------------------------------------------------------
class YouTubeIn(BaseModel):
    privacy: str | None = None
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    publish_at: str | None = None
    renderer_hint: str | None = None


@app.get("/api/youtube/status")
def youtube_status():
    info: dict[str, Any] = {"configured": yt.available()}
    if yt.available():
        try:
            info.update(yt.channel_info())
            info["ok"] = True
        except Exception as exc:  # noqa: BLE001
            info["ok"] = False
            info["error"] = str(exc)
    else:
        info["hint"] = "python -m studio.integrations.youtube --auth  ثم --code <code>"
    return info


@app.post("/api/projects/{slug}/publish/youtube")
def publish_youtube(slug: str, body: YouTubeIn | None = None):
    project = _project_or_404(slug)
    body = body or YouTubeIn()
    episode = STORE.dir(slug) / "renders" / "episode.mp4"
    if not episode.exists():
        raise HTTPException(400, "no episode.mp4 yet — run the assembly first")
    if not yt.available():
        raise HTTPException(400, "YouTube not configured: set YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN")
    meta = yt.build_metadata(project, episode)
    poster = STORE.dir(slug) / "renders" / "poster.png"
    try:
        result = yt.upload(
            episode,
            title=body.title or meta["title"],
            description=body.description or meta["description"],
            tags=body.tags or meta["tags"],
            privacy=body.privacy,
            thumbnail=poster if poster.exists() else None,
            publish_at=body.publish_at,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"YouTube upload failed: {exc}")

    def _apply(p):
        p.setdefault("publishing", {}).setdefault("youtube", []).append({**result, "at": time.time()})
        return p

    STORE.mutate(slug, _apply)
    return result


# ---------------------------------------------------------------------------
# 4× upscale (Real-ESRGAN via ComfyUI when present, Lanczos fallback)
# ---------------------------------------------------------------------------
class UpscaleIn(BaseModel):
    factor: int = 4
    engine: str = "auto"       # auto | comfyui | lanczos
    shot: str | None = None


@app.post("/api/projects/{slug}/upscale")
def upscale_endpoint(slug: str, body: UpscaleIn):
    project = _project_or_404(slug)
    src = STORE.dir(slug) / "renders" / "episode.mp4"
    if body.shot:
        src = STORE.dir(slug) / "renders" / STORE.find_shot(project, body.shot)["code"] / "shot_final.mp4"
    if not src.exists():
        raise HTTPException(400, f"no rendered file at {src.name}")
    info = upscale.upscale_video(src, STORE.path(slug, "renders", f"{src.stem}_x{body.factor}.mp4"),
                                 factor=max(2, min(4, body.factor)), engine=body.engine)
    info["url"] = f"/media/{slug}/renders/{Path(info['output']).name}"
    return info




# ---------------------------------------------------------------------------
# Kaggle (workers + the 200 GB asset dataset)
# ---------------------------------------------------------------------------
@app.get("/api/kaggle/status")
def kaggle_status():
    info = {"configured": kaggle_int.configured(), "cli": kaggle_int.cli(),
            "kernel": kaggle_int.WORKER_KERNEL, "dataset": kaggle_int.ASSET_DATASET,
            "limits": {"dataset_gb": 200, "working_gb": 20, "session_h": 12, "gpu": "2×T4 · 30 h/week"}}
    if info["cli"]:
        info["kernel_status"] = kaggle_int.status()
    return info


class KagglePushIn(BaseModel):
    kernel_dir: str = "kaggle_kernel"
    message: str = "aniforge render worker"


@app.post("/api/kaggle/push-worker")
def kaggle_push(body: KagglePushIn | None = None):
    body = body or KagglePushIn()
    try:
        return kaggle_int.push_worker(body.kernel_dir, body.message)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc))


@app.get("/api/kaggle/worker-log")
def kaggle_log(tail: int = 120):
    try:
        return kaggle_int.worker_log(tail=tail)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc))


class KagglePackIn(BaseModel):
    folder: str
    limit_gb: float = 200.0
    max_files: int = 50
    push: bool = False


@app.post("/api/kaggle/pack-assets")
def kaggle_pack(body: KagglePackIn):
    try:
        result = kaggle_int.pack_assets(body.folder, limit_gb=body.limit_gb, max_files=body.max_files)
    except FileNotFoundError:
        raise HTTPException(404, f"folder not found: {body.folder}")
    if body.push:
        try:
            result["push"] = kaggle_int.push_dataset()
        except Exception as exc:  # noqa: BLE001
            result["push"] = {"ok": False, "error": str(exc)}
    return result


# ---------------------------------------------------------------------------
# demo-vid-mcp (release trailer from the studio's own UI)
# ---------------------------------------------------------------------------
class TrailerIn(BaseModel):
    base_url: str = "http://localhost:8000"
    repo: str = "youcefbenhamida18-art/-"
    theme: str = "dark"
    aspect_ratio: str = "16:9"
    resolution: str = "1080p"
    voice: str | None = None
    music_enabled: bool = False
    music_prompt: str | None = None
    script_yaml: str | None = None
    timeout_s: int = 900


@app.get("/api/demo-vid/status")
def demo_vid_status():
    return {"available": demo_vid_mcp.available(),
            "modes": {"url": demo_vid_mcp.os.environ.get("DEMO_VID_MCP_URL", ""), "stdio": "uvx mcpb run sandraschi/demo-vid-mcp"},
            "install": "uvx mcpb install sandraschi/demo-vid-mcp"}


@app.get("/api/projects/{slug}/trailer/script")
def trailer_script(slug: str, base_url: str = "http://localhost:8000"):
    project = _project_or_404(slug)
    return {"script_yaml": demo_vid_mcp.script_for_project(project, base_url)}


@app.post("/api/projects/{slug}/trailer")
def trailer(slug: str, body: TrailerIn | None = None):
    project = _project_or_404(slug)
    body = body or TrailerIn()
    if not demo_vid_mcp.available():
        raise HTTPException(400, "demo-vid-mcp not available: `uvx mcpb install sandraschi/demo-vid-mcp` "
                                 "or set DEMO_VID_MCP_URL")
    script = body.script_yaml or demo_vid_mcp.script_for_project(project, body.base_url)
    try:
        with demo_vid_mcp.DemoVidClient() as client:
            validation = None
            try:
                validation = client.script_validate(script)
            except Exception:  # noqa: BLE001 — validation is advisory
                pass
            result = client.generate(
                body.repo, script, base_url=body.base_url, theme=body.theme,
                aspect_ratio=body.aspect_ratio, resolution=body.resolution,
                voice=body.voice, music_enabled=body.music_enabled,
                music_prompt=body.music_prompt, timeout=body.timeout_s,
            )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"demo-vid-mcp failed: {exc}")
    out = {"result": result, "validation": validation}

    def _apply(p):
        p.setdefault("publishing", {})["trailer"] = {**out, "at": time.time()}
        return p

    STORE.mutate(slug, _apply)
    return out


# ---------------------------------------------------------------------------
# media + UI
# ---------------------------------------------------------------------------
@app.get("/media/{slug}/{path:path}")
def media(slug: str, path: str):
    base = STORE.dir(slug).resolve()
    target = (base / path).resolve()
    if not str(target).startswith(str(base)) or not target.exists() or target.is_dir():
        raise HTTPException(404, "not found")
    mime, _ = mimetypes.guess_type(str(target))
    headers = {"Cache-Control": "no-cache"}
    if target.suffix == ".mp4":
        return FileResponse(target, media_type="video/mp4", headers=headers)
    return FileResponse(target, media_type=mime or "application/octet-stream", headers=headers)


if WEB.exists():
    app.mount("/", StaticFiles(directory=str(WEB), html=True), name="studio")


def main() -> None:
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "0.0.0.0")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
