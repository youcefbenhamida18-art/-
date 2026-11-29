"""Parallel render farm — N worker processes share one project folder.

    python scripts/render_farm.py snow-moon-demo --workers 8

Each worker is an independent process (the NPR renderer is CPU-bound), claims a
shot via a lock file, renders it, and writes the result back into the project.
Safe to run on Kaggle/Colab multi-core boxes; jobs appear in the studio UI too.
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio.core.store import STORE  # noqa: E402
from studio.pipeline import jobs as J  # noqa: E402


def _claim(slug: str, shot_id: str) -> bool:
    lock = STORE.path(slug, "renders", "_locks", f"{shot_id}.lock")
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    return True


def worker(args) -> str:
    slug, shot_id, code = args
    if not _claim(slug, shot_id):
        return f"skip {code} (claimed)"
    # Run the shot synchronously in this process: no thread pool, no job
    # bookkeeping races across processes — just render, log, and exit.
    log: list[str] = []
    fn = J.render_shot_job(slug, shot_id)
    job = J.Job(id=f"farm_{os.getpid()}_{code}", kind="shot_render", project=slug, shot=shot_id)
    job.status = "running"
    try:
        result = fn(job)
        ok = True
        detail = result.get("renderer", "")
    except Exception as exc:  # noqa: BLE001
        ok = False
        detail = f"{type(exc).__name__}: {exc}"
        result = {}
    return f"{'ok ' if ok else 'ERR'} {code} {detail} {job.log[-1] if job.log else ''}"




def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--assemble", action="store_true", help="also cut the episode when done")
    ap.add_argument("--force", action="store_true", help="re-render shots that already have output")
    args = ap.parse_args()

    project = STORE.load(args.slug)
    todo = []
    for shot in project["shots"]:
        final = STORE.dir(args.slug) / "renders" / shot["code"] / "shot_final.mp4"
        if final.exists() and not args.force:
            continue
        todo.append((args.slug, shot["id"], shot["code"]))
    if not todo:
        print("nothing to render — every shot already has output")
    else:
        print(f"rendering {len(todo)} shots with {args.workers} workers")
        t0 = time.time()
        with mp.Pool(args.workers) as pool:
            for line in pool.imap_unordered(worker, todo):
                print(f"  {line}  [{round(time.time() - t0, 1)}s]", flush=True)

    if args.assemble:
        print("assembling…")
        fn = J.assemble_episode_job(args.slug)
        job = J.Job(id=f"farm_asm_{os.getpid()}", kind="episode_assemble", project=args.slug)
        try:
            result = fn(job)
            print("episode →", result.get("path"))
        except Exception as exc:  # noqa: BLE001
            print("assembly failed:", exc)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
