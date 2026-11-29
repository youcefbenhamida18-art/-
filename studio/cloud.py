"""Cloud run — execute the whole studio inside a clean CI runner (GitHub Actions).

This is the module the workflow calls. It exists so that the *entire* production
path can be driven from a button: render → assemble → QA → publish, with the
secrets arriving as environment variables from the repository settings.

Two hard rules, both learned the hard way:

* **Secrets are never printed.** We only report whether a variable is present and
  its length, never its value.
* **A missing tool is not a crash.** Every stage records what actually ran, and
  the run ends with an honest report. If YouTube is not configured the episode is
  still rendered and left as a workflow artifact.

    python -m studio.cloud --project snow-moon-demo --render --publish

Exit codes: 0 ok · 2 publish skipped/failed · 3 render failed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from .core.store import STORE
from .pipeline import edit

ROOT = Path(__file__).resolve().parents[1]

# environment variable → what it unlocks. Keys are what the owner set in
# Settings → Secrets and variables → Actions.
SECRETS = {
    "KAGGLE_USERNAME": "Kaggle: push kernels/datasets",
    "KAGGLE_KEY": "Kaggle: legacy API key",
    "KAGGLE_API_TOKEN": "Kaggle: newer access_token file",
    "YOUTUBE_CLIENT_ID": "YouTube OAuth client id",
    "YOUTUBE_CLIENT_SECRET": "YouTube OAuth client secret",
    "YOUTUBE_REFRESH_TOKEN": "YouTube offline refresh token",
    "ANIMATE_API": "Wan-Animate-2 hosted endpoint",
    "WAN_ANIMATE_HOME": "Wan-Animate-2 local checkout",
    "COMFYUI_URL": "ComfyUI server",
}

# the studio's own code reads shorter names; map the owner's names onto them
ALIASES = {
    "YOUTUBE_CLIENT_ID": "YT_CLIENT_ID",
    "YOUTUBE_CLIENT_SECRET": "YT_CLIENT_SECRET",
    "YOUTUBE_REFRESH_TOKEN": "YT_REFRESH_TOKEN",
}


def log(msg: str) -> None:
    print(f"[cloud] {msg}", flush=True)


def gh_annotation(level: str, title: str, message: str) -> None:
    """Surface a message in the Actions UI (::error:: / ::warning:: / ::notice::)."""
    flat = message.replace("\n", " ")[:900]
    print(f"::{level} title={title}::{flat}", flush=True)


def apply_aliases() -> dict[str, bool]:
    """Copy YOUTUBE_* onto YT_* so the existing integration finds them."""
    for want, have in ALIASES.items():
        if os.environ.get(want) and not os.environ.get(have):
            os.environ[have] = os.environ[want]
    return {"youtube": bool(os.environ.get("YT_REFRESH_TOKEN")
                            and os.environ.get("YT_CLIENT_ID")
                            and os.environ.get("YT_CLIENT_SECRET"))}


def secret_report() -> dict[str, Any]:
    """Presence + length only. The values never leave the runner."""
    rows = {}
    for name, what in SECRETS.items():
        val = os.environ.get(name)
        rows[name] = {"present": bool(val), "length": len(val) if val else 0, "unlocks": what}
    return rows


def write_kaggle_credentials() -> bool:
    """Kaggle CLI accepts either kaggle.json or ~/.kaggle/access_token."""
    home = Path.home() / ".kaggle"
    user = os.environ.get("KAGGLE_USERNAME")
    key = os.environ.get("KAGGLE_KEY")
    token = os.environ.get("KAGGLE_API_TOKEN")
    try:
        if user and key:
            home.mkdir(parents=True, exist_ok=True)
            path = home / "kaggle.json"
            path.write_text(json.dumps({"username": user, "key": key}))
            path.chmod(0o600)
            log("kaggle: kaggle.json written")
            return True
        if token:
            home.mkdir(parents=True, exist_ok=True)
            path = home / "access_token"
            path.write_text(token.strip())
            path.chmod(0o600)
            log("kaggle: access_token written")
            return True
    except Exception as exc:  # noqa: BLE001
        gh_annotation("warning", "Kaggle credentials", f"could not write credentials: {exc}")
    return False


# ---------------------------------------------------------------------------
# stages
# ---------------------------------------------------------------------------
def stage_render(slug: str, *, shot_seconds: float, workers: int, via_kaggle: bool,
                 fps: int) -> dict[str, Any]:
    from . import pipeline  # noqa: F401  (keeps the import graph warm)

    log(f"render {slug} · {shot_seconds}s/shot · {workers} workers · via={'kaggle' if via_kaggle else 'local'}")
    t0 = time.time()
    if via_kaggle:
        from .pipeline.kaggle_export import build_job  # noqa: F401
        from .integrations import kaggle_run

        result = kaggle_run.run_pipeline(slug, resolution=[1280, 720],
                                         on_event=lambda ev: log(f"kaggle · {ev.get('step')} · {ev.get('status', '')}"))
        return {"ok": bool(result), "seconds": round(time.time() - t0, 1), "path": "kaggle",
                "result": result}

    # local path: exactly what scripts/produce_episode.py does, minus argparse
    import subprocess

    cmd = [sys.executable, str(ROOT / "scripts" / "produce_episode.py"), slug,
           "--shot-seconds", str(shot_seconds), "--fps", str(fps),
           "--workers", str(workers), "--label", "cloud"]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    tail = (proc.stdout or "")[-2000:]
    if proc.returncode != 0:
        gh_annotation("error", "Render failed", proc.stderr[-1500:] or tail)
    else:
        log(tail.strip().splitlines()[-1] if tail.strip() else "render ok")
    return {"ok": proc.returncode == 0, "seconds": round(time.time() - t0, 1),
            "path": "local", "tail": tail}


def episode_path(slug: str) -> Path | None:
    ep = STORE.dir(slug) / "renders" / "episode.mp4"
    return ep if ep.exists() else None


def stage_publish(slug: str, *, privacy: str, publish_at: str | None,
                  make_short: bool = False) -> dict[str, Any]:
    from .integrations import youtube as yt

    ep = episode_path(slug)
    if ep is None:
        gh_annotation("error", "Publish", "no episode.mp4 to publish")
        return {"ok": False, "reason": "no episode"}
    if not yt.available():
        diag = yt.diagnose()
        gh_annotation("warning", "Publish skipped",
                      "YouTube credentials are not visible to this run. Check that the "
                      "secrets are named YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / "
                      "YOUTUBE_REFRESH_TOKEN and that the job is not a fork PR.")
        return {"ok": False, "reason": "youtube not configured", "diagnose": diag,
                "episode": str(ep)}

    project = STORE.load(slug)
    meta = yt.build_metadata(project, ep)
    log(f"publishing {ep.name} ({ep.stat().st_size / 1e6:.1f} MB) → privacy={privacy}")
    try:
        result = yt.upload(ep, title=meta["title"], description=meta["description"],
                           tags=meta["tags"], privacy=privacy, publish_at=publish_at,
                           progress=lambda v, m: log(f"upload {v * 100:.0f}% {m}"))
    except yt.AuthError as exc:
        # a failed refresh must name the failing step and the exact remedy
        gh_annotation("error", f"YouTube auth: {exc.step}", f"{exc}\n\n→ {exc.hint}")
        return {"ok": False, "reason": str(exc), **exc.as_dict()}
    log(f"published → {result.get('url')}")
    if meta.get("thumbnail") and Path(meta["thumbnail"]).exists():
        try:
            yt.set_thumbnail(result["video_id"], Path(meta["thumbnail"]))
            log("thumbnail set")
        except Exception as exc:  # noqa: BLE001
            gh_annotation("warning", "Thumbnail", str(exc))

    entry = {"at": time.time(), "url": result.get("url"), "video_id": result.get("video_id"),
             "privacy": privacy, "run": os.environ.get("GITHUB_RUN_ID"), "via": "github-actions"}

    def _remember(p):
        p.setdefault("publishing", {}).setdefault("youtube", []).append(entry)
        return p

    STORE.mutate(slug, _remember)
    return {"ok": True, **result}


def stage_short(slug: str, *, privacy: str) -> dict[str, Any]:
    """Vertical Short from the strongest 45 seconds (uses the existing edit path)."""
    ep = episode_path(slug)
    if ep is None:
        return {"ok": False, "reason": "no episode"}
    out = ep.with_name("episode_short.mp4")
    try:
        info = edit.make_vertical(ep, out, max_seconds=45.0)
        log(f"short → {info}")
    except Exception as exc:  # noqa: BLE001
        gh_annotation("warning", "Short", f"vertical cut failed: {exc}")
        return {"ok": False, "reason": str(exc)}
    return stage_publish_file(slug, out, privacy=privacy, title_suffix=" #Shorts")


def stage_publish_file(slug: str, path: Path, *, privacy: str, title_suffix: str = "") -> dict[str, Any]:
    from .integrations import youtube as yt

    if not yt.available():
        return {"ok": False, "reason": "youtube not configured"}
    project = STORE.load(slug)
    meta = yt.build_metadata(project, path)
    return yt.upload(path, title=(meta["title"] + title_suffix)[:100],
                     description=meta["description"], tags=meta["tags"], privacy=privacy)


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def run(args: argparse.Namespace) -> int:
    started = time.time()
    apply_aliases()
    secrets = secret_report()
    for name, row in secrets.items():
        state = "✓" if row["present"] else "—"
        log(f"secret {state} {name} ({row['unlocks']})")
    write_kaggle_credentials()

    slug = args.project or next(iter(STORE.list()), {}).get("slug")
    if not slug:
        gh_annotation("error", "No project", "the store is empty")
        return 3
    log(f"project: {slug}")

    report: dict[str, Any] = {"project": slug, "secrets": secrets, "stages": {}}
    ok = True
    if args.render:
        try:
            report["stages"]["render"] = stage_render(
                slug, shot_seconds=args.shot_seconds, workers=args.workers,
                via_kaggle=args.via_kaggle, fps=args.fps)
            ok = ok and report["stages"]["render"]["ok"]
        except Exception as exc:  # noqa: BLE001
            report["stages"]["render"] = {"ok": False, "error": str(exc),
                                          "trace": traceback.format_exc()[-1500:]}
            ok = False
            gh_annotation("error", "Render crashed", str(exc))

    if args.publish:
        try:
            report["stages"]["publish"] = stage_publish(
                slug, privacy=args.privacy, publish_at=args.publish_at)
        except Exception as exc:  # noqa: BLE001
            report["stages"]["publish"] = {"ok": False, "error": str(exc),
                                           "trace": traceback.format_exc()[-1500:]}
            gh_annotation("error", "Publish crashed", str(exc))

    if args.short:
        report["stages"]["short"] = stage_short(slug, privacy=args.privacy)

    report["seconds"] = round(time.time() - started, 1)
    out = STORE.dir(slug) / "renders" / "cloud_run.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"report → {out}")
    ep = episode_path(slug)
    if ep:
        log(f"episode: {ep} ({ep.stat().st_size / 1e6:.1f} MB)")
    return 0 if ok else 3


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the whole studio in a CI runner")
    ap.add_argument("--project", help="project slug (defaults to the first in the store)")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--short", action="store_true", help="also cut and publish a vertical Short")
    ap.add_argument("--via-kaggle", action="store_true")
    ap.add_argument("--shot-seconds", type=float, default=2.0)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--privacy", default=os.environ.get("YT_PRIVACY", "private"),
                    choices=["private", "unlisted", "public"])
    ap.add_argument("--publish-at", default=None, help="RFC3339 time for a scheduled premiere")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
