"""AniForge autopilot — plan → render → assemble → publish, unattended.

Typical uses
------------
    # render locally (2 workers is the safe maximum on a 2-core box)
    python scripts/studio_autopilot.py snow-moon-demo --workers 2 --publish

    # render on the Kaggle farm instead of locally, then publish
    python scripts/studio_autopilot.py snow-moon-demo --via-farm \
        --farm-url https://my-studio.example.com --publish

    # nightly: make sure every project has a fresh episode on YouTube
    python scripts/studio_autopilot.py --all --publish --privacy unlisted

Exit codes: 0 all good · 1 something failed · 2 nothing to do.

Everything it does is also reachable from the web UI / REST API; this script is
just the cron-friendly front door.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.core.director import plan_episode          # noqa: E402
from studio.core.store import STORE                    # noqa: E402
from studio.integrations import youtube as yt          # noqa: E402
from studio.pipeline import edit                       # noqa: E402
from studio.pipeline.jobs import MANAGER, render_shot_job  # noqa: E402


def log(msg: str) -> None:
    print(f"[autopilot] {msg}", flush=True)


# ---------------------------------------------------------------------------
# 1. project
# ---------------------------------------------------------------------------
def ensure_project(slug: str | None, brief: str | None, runtime: float) -> dict:
    if slug and STORE.exists(slug):
        return STORE.load(slug)
    project = plan_episode(brief or "حلقة أنمي قصيرة: بطل بسيف مهيب في ليلة مثلجة", runtime_s=runtime)
    if slug:
        project["slug"] = slug
    STORE.save(project)
    log(f"planned new project {project['slug']} · {len(project['shots'])} shots")
    return project


# ---------------------------------------------------------------------------
# 2. render
# ---------------------------------------------------------------------------
def render_locally(slug: str, workers: int) -> bool:
    """Delegate to scripts/render_farm.py (process-based, the proven path)."""
    cmd = [sys.executable, str(ROOT / "scripts" / "render_farm.py"), slug,
           "--workers", str(workers), "--assemble"]
    log("local render: " + " ".join(cmd[1:]))
    proc = subprocess.run(cmd, cwd=ROOT)
    return proc.returncode == 0


def render_via_farm(project: dict, farm_url: str, timeout_s: int, token_env: str = "ANIFORGE_FARM_TOKEN") -> bool:
    import urllib.error
    import urllib.request

    token = os.environ.get(token_env, "")

    def call(path: str, payload: dict | None = None) -> dict:
        req = urllib.request.Request(
            farm_url.rstrip("/") + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            method="POST" if payload is not None else "GET",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read() or b"{}")

    jobs = call(f"/api/projects/{project['slug']}/farm/enqueue", {"renderer": project.get("engine", {}).get("renderer")})
    log(f"enqueued {jobs['enqueued']} shots on the farm")
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        snap = call("/api/farm")
        q = snap["queue"]
        pending = q.get("queued", 0) + q.get("claimed", 0)
        log(f"farm: queued={q.get('queued', 0)} claimed={q.get('claimed', 0)} done={q.get('done', 0)} "
            f"error={q.get('error', 0)} · workers={len(snap['workers'])}")
        if pending == 0:
            if q.get("error", 0):
                log("some shots failed on the farm")
                return False
            break
        time.sleep(15)
    else:
        log("farm timed out")
        return False

    project = STORE.load(project["slug"])
    missing = [s["code"] for s in project["shots"] if not (s.get("renders") or {}).get("preview")]
    if missing:
        log(f"still unrendered: {missing}")
        return False
    log("all shots rendered remotely; assembling locally")
    return True


# ---------------------------------------------------------------------------
# 3. assemble
# ---------------------------------------------------------------------------
MOODS = {"demon_slayer_night": "battle", "demon_slayer_infinity": "tension", "snow_finale": "somber",
         "sunset_duel": "battle", "wisteria_calm": "somber", "taisho_neon": "tension", "shonen_dawn": "heroic"}


def assemble(slug: str) -> Path | None:
    """Same cut the studio UI makes: title card → shots (xfade) → outro."""
    project = STORE.load(slug)
    out = STORE.dir(slug) / "renders" / "episode.mp4"
    clips = []
    for shot in project["shots"]:
        d = STORE.dir(slug) / "renders" / shot["code"]
        cand = d / "shot_final.mp4"
        if not cand.exists():
            cand = d / "shot.mp4"
        if not cand.exists():
            log(f"missing render for {shot['code']}")
            return None
        clips.append(cand)
    edit.assemble(clips, out, workdir=STORE.dir(slug) / "renders" / "_assemble",
                  title=project.get("title", ""), style=project["style"].get("preset", ""),
                  mood=MOODS.get(project["style"].get("preset"), "battle"),
                  progress=lambda v, m: log(f"assemble {v * 100:.0f}% {m}"))
    log(f"episode: {edit.probe_duration(out)}s · {out.stat().st_size / 1e6:.1f} MB")

    def _apply(p):
        p.setdefault("renders", {})["episode"] = {
            "path": str(out), "url": f"/media/{slug}/renders/episode.mp4",
            "duration_s": edit.probe_duration(out), "clips": len(clips), "at": time.time(),
        }
        return p

    STORE.mutate(slug, _apply)
    return out


# ---------------------------------------------------------------------------
# 4. publish
# ---------------------------------------------------------------------------
def publish(slug: str, privacy: str | None, publish_at: str | None) -> dict | None:
    project = STORE.load(slug)
    episode = STORE.dir(slug) / "renders" / "episode.mp4"
    if not episode.exists():
        log("nothing to publish")
        return None
    if not yt.available():
        log("YouTube credentials missing — skipping publish "
            "(python -m studio.integrations.youtube --auth)")
        return None
    meta = yt.build_metadata(project, episode)
    poster = STORE.dir(slug) / "renders" / "poster.png"
    result = yt.upload(episode, title=meta["title"], description=meta["description"],
                       tags=meta["tags"], privacy=privacy, thumbnail=poster if poster.exists() else None,
                       publish_at=publish_at,
                       progress=lambda v, m: log(f"upload {v * 100:.0f}% {m}"))
    log(f"published → {result['url']}")

    def _apply(p):
        p.setdefault("publishing", {}).setdefault("youtube", []).append({**result, "at": time.time()})
        return p

    STORE.mutate(slug, _apply)
    return result


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AniForge unattended pipeline")
    ap.add_argument("project", nargs="?", help="project slug (omit with --all)")
    ap.add_argument("--all", action="store_true", help="every project in the store")
    ap.add_argument("--brief", help="brief for a brand-new project")
    ap.add_argument("--runtime", type=float, default=20.0, help="target runtime seconds")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--via-farm", action="store_true")
    ap.add_argument("--farm-url", default=os.environ.get("ANIFORGE_HUB", "http://127.0.0.1:8000"))
    ap.add_argument("--farm-timeout", type=int, default=4 * 3600)
    ap.add_argument("--skip-render", action="store_true")
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--privacy", choices=["public", "unlisted", "private"])
    ap.add_argument("--publish-at", help="ISO-8601 UTC timestamp for a scheduled premiere")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    if args.dry_run:
        log("dry run — nothing will be rendered or published")

    slugs: list[str] = []
    if args.all:
        slugs = [p["slug"] for p in STORE.list()]
    elif args.project:
        slugs = [args.project]
    else:
        ap.error("give a project slug or --all")

    failed = 0
    for slug in slugs:
        log(f"=== {slug} ===")
        project = ensure_project(slug, args.brief, args.runtime)
        slug = project["slug"]
        if args.dry_run:
            log(f"{len(project['shots'])} shots → would render, assemble, publish")
            continue
        ok = True
        if not args.skip_render:
            ok = render_via_farm(project, args.farm_url, args.farm_timeout) if args.via_farm \
                else render_locally(slug, args.workers)
            if not ok:
                failed += 1
                continue
        episode = assemble(slug)
        if not episode:
            failed += 1
            continue
        if args.publish:
            if not publish(slug, args.privacy, args.publish_at):
                failed += 1
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
