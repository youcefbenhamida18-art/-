"""Render-farm hub — the in-process job board workers pull from.

This module was *lost* once: ``.gitignore`` had a bare ``farm/`` pattern meant for
runtime state, and it silently matched ``studio/farm/`` too, so the package was
never committed and disappeared with the tree. The ignore rule is now anchored
(``/farm/``) and this file is deliberately self-contained.

Design: a token-guarded HTTP surface (see ``studio/server.py``) over three
in-memory collections plus a JSON spill file, so a studio restart does not lose
the queue.

* workers register → heartbeat → poll → claim → upload artifacts → complete
* the studio enqueues shots and watches progress
* **a worker only ever claims work it declares it can do**: capabilities are
  matched against the job's renderer, and ``aniforge_preview`` (CPU) is claimable
  by everyone because it is the universal fallback
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
STATE = Path(os.environ.get("ANIFORGE_HOME", ROOT / "data")) / "farm" / "hub.json"

CPU_RENDERER = "aniforge_preview"
HEARTBEAT_DEAD_S = 180          # a worker silent for this long stops being offered work


# ---------------------------------------------------------------------------
# auth
# ---------------------------------------------------------------------------
def farm_token() -> str | None:
    token = os.environ.get("ANIFORGE_FARM_TOKEN")
    return token.strip() if token and token.strip() else None


def token_fingerprint() -> str | None:
    """Short, non-reversible id so the UI can show *which* token is in use."""
    token = farm_token()
    return hashlib.sha256(token.encode()).hexdigest()[:10] if token else None


def auth_ok(authorization: str | None) -> bool:
    token = farm_token()
    if not token:
        return False
    supplied = (authorization or "")
    if supplied.lower().startswith("bearer "):
        supplied = supplied[7:].strip()
    import hmac

    return hmac.compare_digest(supplied, token)


# ---------------------------------------------------------------------------
# records
# ---------------------------------------------------------------------------
@dataclass
class Worker:
    id: str
    name: str
    renderer: str = CPU_RENDERER
    capabilities: list[str] = field(default_factory=lambda: [CPU_RENDERER])
    gpu: str = ""
    status: str = "idle"          # idle | busy | gone
    job: str | None = None
    registered: float = field(default_factory=time.time)
    heartbeat: float = field(default_factory=time.time)
    jobs_done: int = 0
    jobs_failed: int = 0

    last_seen: float = 0.0          # alias kept for the UI/tests: == heartbeat

    def __post_init__(self) -> None:
        if not self.last_seen:
            self.last_seen = self.heartbeat

    @property
    def alive(self) -> bool:
        return (time.time() - self.heartbeat) < HEARTBEAT_DEAD_S

    def public(self) -> dict[str, Any]:
        row = asdict(self)
        row["alive"] = self.alive
        row["idle_s"] = round(time.time() - self.heartbeat, 1)
        return row


@dataclass
class FarmJob:
    id: str
    project: str
    shot: str
    shot_code: str
    renderer: str = CPU_RENDERER
    with_audio: bool = True
    priority: int = 0
    status: str = "queued"        # queued | claimed | done | failed | cancelled
    worker: str | None = None
    progress: float = 0.0
    message: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    created: float = field(default_factory=time.time)
    started: float | None = None
    ended: float | None = None
    attempts: int = 0

    def public(self) -> dict[str, Any]:
        row = asdict(self)
        if self.started and self.ended:
            row["seconds"] = round(self.ended - self.started, 1)
        return row


# ---------------------------------------------------------------------------
# hub
# ---------------------------------------------------------------------------
class FarmHUB:
    def __init__(self, state: Path | None = None) -> None:
        self.lock = threading.RLock()
        self.state = Path(state or STATE)
        self.workers: dict[str, Worker] = {}
        self.jobs: dict[str, FarmJob] = {}
        self._load()

    # ---- persistence ---------------------------------------------------
    def _load(self) -> None:
        try:
            doc = json.loads(self.state.read_text())
        except Exception:  # noqa: BLE001
            return
        for row in doc.get("workers", []):
            try:
                self.workers[row["id"]] = Worker(**row)
            except TypeError:
                continue
        for row in doc.get("jobs", []):
            try:
                self.jobs[row["id"]] = FarmJob(**row)
            except TypeError:
                continue
        # jobs that were running when the process died must not stay "running"
        for job in self.jobs.values():
            if job.status == "running":
                job.status = "queued"
                job.progress = 0.0
                job.worker = None
                job.message = "re-queued after a studio restart"

    def save(self) -> None:
        try:
            self.state.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "workers": [asdict(w) for w in self.workers.values()],
                "jobs": [asdict(j) for j in self.jobs.values()][-500:],
                "at": time.time(),
            }
            tmp = self.state.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1))
            tmp.replace(self.state)
        except Exception:  # noqa: BLE001
            pass

    # ---- workers -------------------------------------------------------
    def register(self, body: dict[str, Any]) -> Worker:
        with self.lock:
            name = str(body.get("name") or f"worker-{uuid.uuid4().hex[:6]}")
            caps = list(body.get("capabilities") or [body.get("renderer") or CPU_RENDERER])
            if CPU_RENDERER not in caps:
                caps.append(CPU_RENDERER)
            for worker in self.workers.values():
                if worker.name == name:            # re-registering keeps history
                    worker.capabilities = caps
                    worker.gpu = str(body.get("gpu") or worker.gpu)
                    worker.renderer = str(body.get("renderer") or worker.renderer)
                    worker.heartbeat = time.time()
                    worker.status = "idle" if worker.job is None else "busy"
                    self.save()
                    return worker
            worker = Worker(id=f"w_{uuid.uuid4().hex[:10]}", name=name,
                            renderer=str(body.get("renderer") or CPU_RENDERER),
                            capabilities=caps, gpu=str(body.get("gpu") or ""))
            self.workers[worker.id] = worker
            self.save()
            return worker

    def heartbeat(self, worker_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.lock:
            worker = self.workers[worker_id]
            worker.heartbeat = time.time()
            if body and body.get("gpu"):
                worker.gpu = str(body["gpu"])
            if worker.job and worker.status != "busy":
                worker.status = "busy"
            job = self.jobs.get(worker.job) if worker.job else None
            if job is None:
                job = self.claim(worker_id)      # polling == asking for work
            return {"ok": True, "status": worker.status,
                    "job": job.public() if job else None,
                    "queue": self.queued_count()}

    def _sweep(self) -> None:
        """Expire silent workers and put their jobs back on the board."""
        with self.lock:
            for worker in self.workers.values():
                if worker.last_seen and (time.time() - worker.last_seen) < HEARTBEAT_DEAD_S:
                    continue
                if worker.status in ("gone", "offline"):
                    pass
                worker.status = "offline" if worker.job else "gone"
                if worker.job and worker.job in self.jobs:
                    job = self.jobs[worker.job]
                    if job.status == "claimed":
                        job.status = "queued"
                        job.worker = None
                        job.progress = 0.0
                        job.message = "requeued: worker went silent"
                    worker.job = None

    def _expire_workers(self) -> None:
        for worker in self.workers.values():
            if not worker.alive and worker.status != "gone":
                worker.status = "gone"
                if worker.job and self.jobs.get(worker.job, FarmJob("", "", "", "")).status == "running":
                    job = self.jobs[worker.job]
                    job.status = "queued"       # its work goes back on the board
                    job.worker = None
                    job.message = "requeued: worker went silent"
                worker.job = None

    # ---- jobs ----------------------------------------------------------
    def enqueue(self, project: str, shot: str, shot_code: str, *,
                renderer: str = CPU_RENDERER, with_audio: bool = True,
                priority: int = 0) -> FarmJob:
        with self.lock:
            for existing in self.jobs.values():
                if (existing.project == project and existing.shot == shot
                        and existing.status in ("queued", "claimed")):
                    return existing          # enqueueing the same shot twice is a no-op
            job = FarmJob(id=f"j_{uuid.uuid4().hex[:10]}", project=project, shot=shot,
                          shot_code=shot_code, renderer=renderer, with_audio=with_audio,
                          priority=int(priority))
            self.jobs[job.id] = job
            self.save()
            return job

    def claim(self, worker_id: str) -> FarmJob | None:
        """Hand the best queued job this worker can actually render to it."""
        with self.lock:
            self._expire_workers()
            worker = self.workers.get(worker_id)
            if worker is None or worker.job:
                return self.jobs.get(worker.job) if worker and worker.job else None
            queue = [j for j in self.jobs.values()
                     if j.status == "queued"
                     and (j.renderer in worker.capabilities or j.renderer == CPU_RENDERER)]
            if not queue:
                return None
            # highest priority first, then oldest
            queue.sort(key=lambda j: (-j.priority, j.created))
            job = queue[0]
            job.status = "claimed"
            job.worker = worker_id
            job.started = time.time()
            job.attempts += 1
            job.progress = 0.0
            worker.job = job.id
            worker.status = "busy"
            self.save()
            return job

    def progress(self, job_id: str, value: float, message: str = "") -> FarmJob:
        with self.lock:
            job = self.jobs[job_id]
            job.progress = max(0.0, min(1.0, float(value)))
            if message:
                job.message = message
            return job

    def complete(self, job_id: str, *, ok: bool, result: dict[str, Any] | None = None,
                 message: str = "") -> FarmJob:
        with self.lock:
            job = self.jobs[job_id]
            job.status = "done" if ok else "failed"
            job.result = result or {}
            job.message = message or job.message
            job.ended = time.time()
            job.progress = 1.0 if ok else job.progress
            if job.worker and job.worker in self.workers:
                worker = self.workers[job.worker]
                worker.job = None
                worker.status = "idle"
                worker.heartbeat = time.time()
                if ok:
                    worker.jobs_done += 1
                else:
                    worker.jobs_failed += 1
            self.save()
            return job

    def cancel(self, job_id: str) -> FarmJob:
        with self.lock:
            job = self.jobs[job_id]
            if job.status in ("queued", "running"):
                job.status = "cancelled"
                job.ended = time.time()
                if job.worker and job.worker in self.workers:
                    worker = self.workers[job.worker]
                    worker.job = None
                    worker.status = "idle"
            self.save()
            return job

    # ---- views ---------------------------------------------------------
    def queued_count(self) -> int:
        return sum(1 for j in self.jobs.values() if j.status == "queued")

    def queue_depth(self) -> dict[str, int]:
        """Per-status counts — the UI shows all of them, not just the queue."""
        out = {"queued": 0, "claimed": 0, "done": 0, "failed": 0, "cancelled": 0}
        for job in self.jobs.values():
            if job.status in out:
                out[job.status] += 1
        return out

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            self._expire_workers()
            jobs = sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)
            workers = sorted(self.workers.values(), key=lambda w: w.name)
            return {
                "enabled": bool(farm_token()),
                "workers": [w.public() for w in workers],
                "jobs": [j.public() for j in jobs[:60]],
                "queue": self.queued_count(),
                "running": sum(1 for j in jobs if j.status == "claimed"),
                "done": sum(1 for j in jobs if j.status == "done"),
                "failed": sum(1 for j in jobs if j.status == "failed"),
                "cpu_renderer": CPU_RENDERER,
            }

    def worker_script(self, hub_url: str) -> str:
        caps = f"{CPU_RENDERER},fight3d,blender"
        return (f"python -m studio.worker --hub {hub_url} --name kaggle-t4 "
                f"--renderer {CPU_RENDERER} --capabilities {caps} --workers 1")


# a single hub per process, exactly like the store
FarmHub = FarmHUB          # historical alias

HUB = FarmHUB()
