"""Render a complete demo episode end-to-end (no GPU, no external tools needed).

    python scripts/demo_episode.py            # ~3-5 minutes on a laptop CPU
    python scripts/demo_episode.py --shots 3  # quicker preview

It exercises the *whole* pipeline: Director → cast → shots → NPR render →
voice + visemes → score → mux → crossfade assembly.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio.core.director import plan_episode  # noqa: E402
from studio.core.store import STORE  # noqa: E402
from studio.pipeline.jobs import MANAGER, assemble_episode_job, submit_shot_render  # noqa: E402

BRIEF = (
    "تانجيرو يحمل سيفه ويواجه شيطاناً في ليلة ثلجية على قمة جبل، أخته نيزوكو بجانبه. "
    "يستخدم تنفس النار في معركة أخيرة تحت القمر، وتنتهي المواجهة بظهور بطولي هادئ."
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=int, default=0, help="limit number of shots")
    ap.add_argument("--frames", type=int, default=48, help="frames per shot")
    ap.add_argument("--title", default="Blade of the Snow Moon")
    ap.add_argument("--slug", default="snow-moon-demo")
    args = ap.parse_args()

    if STORE.exists(args.slug):
        print(f"• reusing project '{args.slug}' (delete {STORE.dir(args.slug)} to rebuild)")
        project = STORE.load(args.slug)
    else:
        project = plan_episode(BRIEF, title=args.title, runtime_s=24, characters=2, style="demon_slayer_night")
        project["slug"] = args.slug
        if args.shots:
            project["shots"] = project["shots"][: args.shots]
        for i, shot in enumerate(project["shots"]):
            shot["frames"] = args.frames
            shot["resolution"] = [1280, 720]
            if i in (1, 3):
                shot["action"] = "dialogue"
                shot["dialogue"] = {
                    "text": "هذه الليلة لن أهرب بعد الآن… سأحمي أختي مهما كان الثمن." if i == 1
                    else "انظر إلى القمر… هناك دائماً من يقف في وجه الظلام.",
                    "speaker": project["characters"][i % 2]["id"],
                    "audio_path": None,
                    "language": "ar",
                }
            shot["title"] = f"{shot['beat']} — {args.title}"
        STORE.save(project)
        print(f"• planned {len(project['shots'])} shots → {STORE.dir(args.slug)}")

    t0 = time.time()
    jobs = [submit_shot_render(args.slug, s["id"]) for s in project["shots"]]
    for n, job in enumerate(jobs, 1):
        while job.status in ("queued", "running"):
            time.sleep(1)
        mark = "✓" if job.status == "done" else "✗"
        print(f"  {mark} shot {n}/{len(jobs)} [{job.status}] {job.result.get('renderer', job.result.get('error', ''))}")

    print("• assembling final cut…")
    job = MANAGER.submit("episode_assemble", args.slug, assemble_episode_job(args.slug))
    while job.status in ("queued", "running"):
        time.sleep(1)
    if job.status != "done":
        print("assembly failed:", job.result)
        return 1
    out = job.result.get("path")
    print(f"✓ episode → {out}")
    print(f"  {job.result.get('clips')} clips · {job.result.get('duration_s')}s · {round(time.time() - t0, 1)}s total")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
