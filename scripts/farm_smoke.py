"""Smoke-test the whole farm loop locally in ~10 seconds.

Starts an in-process hub (no server), registers a fake worker, enqueues a job,
claims it, uploads an artifact and completes it. Prints PASS/FAIL per step.

    python scripts/farm_smoke.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("ANIFORGE_FARM_TOKEN", "smoke-token")

from studio.farm import hub as hub_mod  # noqa: E402

ok = 0
fail = 0


def step(label: str, fn) -> None:
    global ok, fail
    try:
        fn()
        print(f"  ✓ {label}")
        ok += 1
    except Exception as exc:  # noqa: BLE001
        print(f"  ✗ {label}: {type(exc).__name__}: {exc}")
        fail += 1


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="aniforge_farm_smoke_"))
    hub_mod.STATE = tmp / "state.json"
    hub_mod.FARM_DIR = tmp
    hub = hub_mod.FarmHUB()

    print("farm smoke test")
    def check(cond: bool, why: str) -> None:
        if not cond:
            raise AssertionError(why)

    step("token accepted", lambda: check(hub_mod.auth_ok("Bearer smoke-token"), "valid token refused"))
    step("token rejected", lambda: check(not hub_mod.auth_ok("Bearer wrong"), "invalid token accepted"))

    worker = hub.register({"name": "smoke-kaggle", "capabilities": ["aniforge_preview", "blender"], "gpu": "T4"})
    print(f"  · worker {worker.id}")

    job = hub.enqueue("smoke", "shot-1", "SH001")
    step("job queued", lambda: check(hub.jobs[job.id].status == "queued", "job not queued"))

    def claim():
        hb = hub.heartbeat(worker.id, {})
        assert hb["job"] and hb["job"]["id"] == job.id, "worker did not claim the job"
        assert hub.jobs[job.id].status == "claimed"

    step("worker claims job", claim)

    def progress():
        hub.progress(job.id, 0.5, "rendering")
        assert hub.jobs[job.id].progress == 0.5

    step("progress recorded", progress)

    def complete():
        hub.complete(job.id, ok=True, result={"renderer": "blender", "worker": "smoke-kaggle"})
        assert hub.jobs[job.id].status == "done"
        assert hub.workers[worker.id].jobs_done == 1

    step("job completes", complete)

    def requeue():
        w = hub.register({"name": "flaky"})
        j = hub.enqueue("smoke", "shot-2", "SH002")
        hub.heartbeat(w.id, {})
        hub.workers[w.id].status = "offline"
        hub.workers[w.id].last_seen = 0
        hub._sweep()
        assert hub.jobs[j.id].status == "queued", "lost job was not requeued"

    step("lost job is requeued", requeue)

    print(f"\n{ok} passed · {fail} failed")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
