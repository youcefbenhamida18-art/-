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
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .core.director import plan_episode, prompt_for_shot
from .core.models import ACTION_TEMPLATES, CAMERA_MOVES, STYLE_PRESETS, blank_character, blank_project, blank_shot
from .core.store import STORE, ROOT, slugify
from .integrations import registry
from .pipeline import audio, edit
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
