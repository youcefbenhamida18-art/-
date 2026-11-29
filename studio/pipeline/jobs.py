"""Job engine: the studio's render farm.

A job is any long task (a shot render, an episode assembly, an AI upscale).
Jobs run in daemon threads, stream progress into a ring buffer, write a log file,
and update their status in ``data/jobs/<id>.json`` so the UI can poll them.

Shot job flow
-------------
1. pick the renderer from ``project.engine.renderer``:
   ``aniforge_preview`` → built-in NPR renderer
   ``blender`` / ``goo_engine`` → real Blender build+render, falling back to preview
   ``anisora`` → AniSora image-to-video with a keyframe from the preview renderer
2. voice: text → TTS (piper/espeak/formant) + viseme timeline
3. lip-sync: LatentSync/MuseTalk when present, otherwise the visemes already
   drive the mouth in the preview renderer
4. mux: video + voice + score into ``shot_final.mp4``
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core.director import prompt_for_shot
from ..core.store import ROOT, STORE, atomic_write_json
from ..integrations import anisora, blender_runner, comfyui, lipsync
from . import audio, edit
from .blender_jobs import build_blender_job_manifest
from .npr import PreviewRenderer

# الأنماط الدرامية التي تُخرَج بمحرّك القتال ثلاثي الأبعاد
FIGHT_ACTIONS = {"duel", "flame_breath", "water_form"}

JOBS_DIR = ROOT / "jobs"


@dataclass
class Job:
    id: str
    kind: str
    project: str
    shot: str | None = None
    status: str = "queued"  # queued|running|done|error|cancelled
    stage: str = ""
    progress: float = 0.0
    message: str = ""
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    ended_at: float | None = None
    result: dict[str, Any] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    cancel: bool = False


class JobManager:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()
        JOBS_DIR.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ api
    def submit(self, kind: str, project: str, fn: Callable[[Job], dict], shot: str | None = None) -> Job:
        job = Job(id=f"job_{uuid.uuid4().hex[:10]}", kind=kind, project=project, shot=shot)
        with self._lock:
            self.jobs[job.id] = job
        self._persist(job)
        t = threading.Thread(target=self._run, args=(job, fn), daemon=True, name=f"job-{job.id}")
        self._threads[job.id] = t
        t.start()
        return job

    def get(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job:
            return job
        path = JOBS_DIR / f"{job_id}.json"
        if path.exists():
            data = json.loads(path.read_text())
            job = Job(**{k: v for k, v in data.items() if k in Job.__dataclass_fields__})
            self.jobs[job_id] = job
            return job
        raise KeyError(job_id)

    def list(self, project: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        items = [self.to_dict(j) for j in self.jobs.values() if project is None or j.project == project]
        return sorted(items, key=lambda j: j["created_at"], reverse=True)[:limit]

    def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        job.cancel = True
        self.log(job, "cancel requested")
        return job

    @staticmethod
    def to_dict(job: Job) -> dict[str, Any]:
        d = asdict(job)
        d.pop("cancel", None)
        return d

    # -------------------------------------------------------------- helpers
    def log(self, job: Job, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        job.log.append(f"[{stamp}] {line}")
        if len(job.log) > 800:
            job.log = job.log[-800:]
        job.message = line

    def progress(self, job: Job, value: float, stage: str | None = None) -> None:
        job.progress = max(job.progress, min(1.0, float(value)))
        if stage:
            job.stage = stage
        self._persist(job)

    def _persist(self, job: Job) -> None:
        atomic_write_json(JOBS_DIR / f"{job.id}.json", self.to_dict(job))

    def _run(self, job: Job, fn: Callable[[Job], dict]) -> None:
        job.status = "running"
        job.started_at = time.time()
        self.log(job, f"job {job.kind} started for {job.project}")
        self._persist(job)
        try:
            job.result = fn(job) or {}
            job.status = "done"
            job.progress = 1.0
            self.log(job, "done")
        except Exception as exc:  # noqa: BLE001
            job.status = "error"
            job.result = {"error": str(exc)}
            self.log(job, f"ERROR: {exc}")
            self.log(job, traceback.format_exc()[-1200:])
        finally:
            job.ended_at = time.time()
            self._persist(job)


MANAGER = JobManager()

# Render farm concurrency. The NPR renderer is pure Python/NumPy (GIL-bound), so
# threads do not speed it up; multiple *processes* do. The API server renders
# inline-serial; scripts/render_farm.py spawns N workers for bulk jobs.
RENDER_LOCK = threading.Semaphore(int(os.environ.get("ANIFORGE_RENDER_WORKERS", "1")))


# ---------------------------------------------------------------------------
# shot rendering
# ---------------------------------------------------------------------------
def _shot_dir(project_slug: str, shot_code: str) -> Path:
    return STORE.path(project_slug, "renders", shot_code)


def render_shot_job(project_slug: str, shot_id: str, *, renderer: str | None = None, with_audio: bool = True,
                    stage: str | None = None):
    def _job(job: Job) -> dict:
        project = STORE.load(project_slug)
        shot = STORE.find_shot(project, shot_id)
        renderer_choice = renderer or project.get("engine", {}).get("renderer", "aniforge_preview")
        out = _shot_dir(project_slug, shot["code"])
        out.mkdir(parents=True, exist_ok=True)
        project_path = STORE.dir(project_slug) / "project.json"

        # ---- 1. voice + visemes --------------------------------------
        voice_info: dict[str, Any] = {}
        dlg = shot.get("dialogue") or {}
        if with_audio and dlg.get("text"):
            MANAGER.progress(job, 0.04, "voice")
            speaker = dlg.get("speaker")
            ch = next((c for c in project["characters"] if c["id"] == speaker), None)
            voice_cfg = (ch or {}).get("voice", {})
            voice_info = audio.voice_for_text(
                dlg["text"], out / "voice.wav",
                speaker=voice_cfg.get("speaker", "male_hero"),
                pitch=float(voice_cfg.get("pitch", 0.0)),
                speed=float(voice_cfg.get("speed", 1.0)),
                seed=int(shot.get("seed", 0)),
            )
            MANAGER.log(job, f"voice backend: {voice_info.get('backend')} ({voice_info.get('duration_s')}s)")
            audio.write_rhubarb_json(voice_info.get("visemes", []), out / "mouth_cues.json", voice_info.get("duration_s", 0))

        # ---- 2. render ------------------------------------------------
        MANAGER.progress(job, 0.10, f"render:{renderer_choice}")
        info: dict[str, Any] = {}
        fallback_reason = ""
        if renderer_choice in ("blender", "goo_engine"):
            try:
                manifest = build_blender_job_manifest(project, shot, out)
                MANAGER.log(job, f"blender manifest → {manifest['blend_file']}")
                res = blender_runner.build(project_path, out)
                blend = Path(res["outputs"][0]) if res.get("outputs") else out / f"{shot['code']}.blend"
                frames_dir = out / "blender_frames"
                MANAGER.progress(job, 0.25, "blender-render")
                r = blender_runner.render(blend, frames_dir)
                MANAGER.log(job, f"blender rendered {r['frames']} frames")
                info = {"renderer": renderer_choice, "frames_dir": str(frames_dir), **r}
            except Exception as exc:  # noqa: BLE001
                fallback_reason = f"{type(exc).__name__}: {exc}"
                MANAGER.log(job, f"Blender unavailable ({exc}); falling back to AniForge preview")

        # ---- 2a. Wan-Animate-2: حركة ممثّلة من فيديو قتال مرجعي ---------
        # الطبقة الأعلى جودة: صورة الشخصية + فيديو القتال → أنيمي بنفس الأداء.
        # تعمل فقط عند وجود endpoint أو CUDA؛ وإلا تُسجَّل الخطة وتُترك الطبقة
        # التالية تتولّى المهمة — بلا فشل وبلا ادّعاء.
        motion = None
        if not info:
            try:
                from . import motion_sources

                motion = motion_sources.pick(shot)
                if motion.tier in ("choreography", "reference") and motion.kind == "video":
                    from ..integrations import wan_animate

                    state = wan_animate.available()
                    want_animate = (project.get("engine", {}).get("animate", True)
                                    and state["ok"])
                    if want_animate:
                        MANAGER.progress(job, 0.12, "render:wan-animate")
                        ref = out / "reference_frame.png"
                        ai = wan_animate.generate(
                            out / "poster.png", motion.path, out / "animate.mp4",
                            character=(project.get("characters") or [{}])[0].get("name", "the hero"),
                            style=project.get("style", {}).get("preset", "Demon Slayer"),
                            shot=shot, fps=int(shot.get("fps", 24)))
                        (out / "animate_plan.json").write_text(
                            json.dumps(ai, ensure_ascii=False, indent=2), encoding="utf-8")
                        if ai.get("output"):
                            info = {"renderer": "wan_animate", "video": ai["output"],
                                    "frames": ai["plan"]["frames"], "fps": ai["plan"]["fps"],
                                    "width": ai["plan"]["width"], "height": ai["plan"]["height"],
                                    "motion_source": motion.as_dict()}
                            MANAGER.log(job, f"wan-animate → {ai['output']}")
                        else:
                            fallback_reason = f"wan-animate: {ai.get('reason')}"
                            MANAGER.log(job, f"wan-animate skipped ({ai.get('reason')})")
                    else:
                        MANAGER.log(job, f"wan-animate unavailable: {state['detail']}")
                        (out / "animate_plan.json").write_text(json.dumps(
                            {"plan": wan_animate.plan(out / "poster.png", motion.path,
                                                      out / "animate.mp4",
                                                      character="hero",
                                                      style=project.get("style", {}).get("preset", ""),
                                                      shot=shot), "note": state["detail"]},
                            ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as exc:  # noqa: BLE001
                fallback_reason = f"motion: {type(exc).__name__}: {exc}"
                MANAGER.log(job, f"motion source skipped: {exc}")

        # ---- 2b. 3D fight (real rigged characters) --------------------
        # محرّك القتال ثلاثي الأبعاد: شخصيات مُهيكلة حقيقية + كاميرا سينمائية.
        # أي لقطة قتال تُصيَّر هنا افتراضياً لأنها تتفوّق على مقاطع القصاصات.
        want_3d = (renderer_choice == "fight3d"
                   or (renderer_choice == "aniforge_preview"
                       and shot.get("action", "duel") in FIGHT_ACTIONS
                       and project.get("engine", {}).get("fight3d", True)))
        if not info and want_3d:
            try:
                from . import fight_shot

                MANAGER.progress(job, 0.12, "render:fight3d")
                res = fight_shot.build({}, project, shot, out,
                                       frames=int(shot["frames"]),
                                       width=int(shot.get("resolution", [1280, 720])[0]),
                                       height=int(shot.get("resolution", [1280, 720])[1]),
                                       fps=int(shot.get("fps", 24)),
                                       seed=int(shot.get("seed", 7)),
                                       progress=lambda v, m: MANAGER.progress(job, 0.12 + 0.55 * v, m))
                info = dict(res)
                MANAGER.log(job, f"fight3d: {res['frames']} frames in {res['seconds']}s "
                                 f"({res['rigs'][0]} vs {res['rigs'][1]})")
            except Exception as exc:  # noqa: BLE001
                fallback_reason = f"fight3d: {type(exc).__name__}: {exc}"
                MANAGER.log(job, f"fight3d unavailable ({exc}); using NPR preview")

        if not info:
            preview = PreviewRenderer(project, shot, out)
            with RENDER_LOCK:
                info = preview.render(progress=lambda v, msg: MANAGER.progress(job, 0.15 + 0.70 * v, msg))

        # ---- 3. AI video pass (optional) ------------------------------
        ai_plan = anisora.plan_only(Path(info.get("poster", "")), prompt_for_shot(project, shot), shot)
        ai_result: dict[str, Any] = {"backend": "not-run", "plan": ai_plan}
        if renderer_choice in ("anisora", "comfyui"):
            MANAGER.progress(job, 0.88, "ai-video")
            try:
                keyframe = Path(info.get("poster") or "")
                if renderer_choice == "anisora":
                    ai_result = anisora.generate(keyframe, out / "ai_shot.mp4", ai_plan["prompt"], shot)
                else:
                    ai_result = comfyui.generate(keyframe, ai_plan["prompt"], ai_plan["negative_prompt"], shot, out / "ai_shot.mp4")
                if ai_result.get("output"):
                    info["video"] = ai_result["output"]
                    info["renderer"] = ai_result["backend"]
                MANAGER.log(job, f"ai backend: {ai_result.get('backend')}")
            except Exception as exc:  # noqa: BLE001
                ai_result = {"backend": "fallback", "error": str(exc), "plan": ai_plan}
                MANAGER.log(job, f"AI pass skipped: {exc}")

        # ---- 3.5 enhancement stage (ink/bloom/flare/grain) ------------
        if info.get("renderer") == "fight3d":
            pass          # 3D frames already carry ink + grade per frame
        elif stage == "enhance" or project.get("engine", {}).get("enhance"):
            try:
                from .enhance import EnhanceSettings, enhance_video

                MANAGER.progress(job, 0.86, "enhance")
                cfg = project.get("engine", {}).get("enhance")
                settings = EnhanceSettings.from_config(cfg if isinstance(cfg, dict) else None)
                src = Path(info["video"])
                enhanced = out / "shot_enhanced.mp4"
                fps = int(shot.get("fps", project.get("engine", {}).get("fps", 24)))
                res = enhance_video(src, enhanced, settings, fps=fps)
                MANAGER.log(job, f"enhanced {res['frames']} frames")
                info["video"] = str(enhanced)
            except Exception as exc:  # noqa: BLE001
                MANAGER.log(job, f"enhance skipped: {exc}")

        # ---- 4. mux with score + voice -------------------------------
        MANAGER.progress(job, 0.92, "edit")
        final = out / "shot_final.mp4"
        score_path = None
        try:
            duration = float(info.get("duration_s") or shot["frames"] / max(1, shot["fps"]))
            mood = {"duel": "battle", "flame_breath": "battle", "water_form": "heroic",
                    "dialogue": "somber", "walk_cycle": "somber", "reveal": "heroic"}.get(shot.get("action", "duel"), "tension")
            score = audio.procedural_score(max(1.0, duration), mood, seed=int(shot.get("seed", 0)))
            score_path = audio.write_wav(out / "score.wav", score)
            edit.mux_shot(
                video=Path(info["video"]),
                dest=final,
                voice=Path(voice_info["path"]) if voice_info.get("path") and Path(voice_info["path"]).exists() else None,
                score=score_path,
            )
            info["final"] = str(final)
        except Exception as exc:  # noqa: BLE001
            MANAGER.log(job, f"mux skipped: {exc}")
            shutil.copy(info["video"], final)
            info["final"] = str(final)

        # ---- 5. persist render info ----------------------------------
        rel = f"renders/{shot['code']}"
        render_info = {
            "renderer": info.get("renderer"),
            "duration_s": info.get("duration_s"),
            "frames": info.get("frames"),
            "fps": info.get("fps"),
            "width": info.get("width"),
            "height": info.get("height"),
            "preview": {
                "path": str(final),
                "url": f"/media/{project_slug}/{rel}/shot_final.mp4",
                "poster": f"/media/{project_slug}/{rel}/poster.png" if (out / "poster.png").exists() else None,
            },
            "voice": {k: v for k, v in voice_info.items() if k != "visemes"} | {"visemes": len(voice_info.get("visemes", []))},
            "ai": ai_result,
            "motion_source": (info or {}).get("motion_source"),
            "fallback_reason": fallback_reason,
            "at": time.time(),
            "job": job.id,
        }

        def _update(p):
            s = STORE.find_shot(p, shot["id"])
            s["renders"]["preview"] = render_info
            s["status"] = "rendered"
            return p

        STORE.mutate(project_slug, _update)
        MANAGER.progress(job, 1.0, "done")
        return render_info

    return _job


def assemble_episode_job(project_slug: str):
    def _job(job: Job) -> dict:
        project = STORE.load(project_slug)
        clips: list[Path] = []
        total = max(1, len(project["shots"]))
        for i, shot in enumerate(project["shots"]):
            final = _shot_dir(project_slug, shot["code"]) / "shot_final.mp4"
            if not final.exists():
                mp4 = _shot_dir(project_slug, shot["code"]) / "shot.mp4"
                final = mp4 if mp4.exists() else None
            if final and final.exists():
                clips.append(final)
            MANAGER.progress(job, 0.1 + 0.6 * (i + 1) / total, f"scan {shot['code']}")
        if not clips:
            raise RuntimeError("no rendered shots yet — render at least one shot first")
        dest = STORE.path(project_slug, "renders", "episode.mp4")
        edit.assemble(
            clips, dest,
            workdir=STORE.path(project_slug, "renders", "_assemble"),
            title=project.get("title", ""),
            style=project["style"].get("preset", ""),
            mood={"demon_slayer_night": "battle", "demon_slayer_infinity": "tension",
                  "snow_finale": "somber", "sunset_duel": "battle", "wisteria_calm": "somber",
                  "taisho_neon": "tension", "shonen_dawn": "heroic"}.get(project["style"].get("preset"), "battle"),
            progress=lambda v, m: MANAGER.progress(job, 0.7 + 0.3 * v, m),
        )
        info = {
            "url": f"/media/{project_slug}/renders/episode.mp4",
            "path": str(dest),
            "clips": len(clips),
            "duration_s": edit.probe_duration(dest),
        }

        def _update(p):
            p.setdefault("renders", {})["episode"] = {**info, "at": time.time()}
            return p

        STORE.mutate(project_slug, _update)
        return info

    return _job


def submit_shot_render(project_slug: str, shot_id: str, **kw) -> Job:
    project = STORE.load(project_slug)
    shot = STORE.find_shot(project, shot_id)

    def _mark(p):
        s = STORE.find_shot(p, shot["id"])
        s["status"] = "queued"
        return p

    STORE.mutate(project_slug, _mark)
    job = MANAGER.submit("shot_render", project_slug, render_shot_job(project_slug, shot["id"], **kw), shot=shot["id"])

    def _link(p):
        s = STORE.find_shot(p, shot["id"])
        s["job_ids"].append(job.id)
        return p

    STORE.mutate(project_slug, _link)
    return job
