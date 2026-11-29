"""Produce a real episode — the "make it happen" front door.

    # full quality run, local renderer (no Kaggle needed)
    python scripts/produce_episode.py snow-moon-demo --shot-seconds 3.5 --draft-label v1

    # render the shots on Kaggle's T4s instead (uses KAGGLE_USERNAME/KAGGLE_KEY)
    python scripts/produce_episode.py snow-moon-demo --via kaggle --shot-seconds 3.5

Steps, all logged to ``data/projects/<slug>/production/<label>.json``:
    1. lengthen shots      (more frames per shot = a real runtime, not 2.5 s each)
    2. render              (local parallel workers or the Kaggle Blender kernel)
    3. assemble            (title card → crossfades → procedural score → outro)
    4. grade               (cinematic contrast + teal/amber + vignette + grain)
    5. upscale             (2× Lanczos/Real-ESRGAN to 1920×1080 when asked)
    6. QA sheet            (contact sheet + per-shot metrics + honest verdict)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.core.store import STORE, atomic_write_json            # noqa: E402
from studio.pipeline import edit                                   # noqa: E402
from studio.pipeline.edit import probe_duration                   # noqa: E402

MOODS = {"demon_slayer_night": "battle", "demon_slayer_infinity": "tension", "snow_finale": "somber",
         "sunset_duel": "battle", "wisteria_calm": "somber", "taishon_neon": "tension",
         "taisho_neon": "tension", "shonen_dawn": "heroic"}


def log(msg: str) -> None:
    print(f"[produce] {msg}", flush=True)


# ---------------------------------------------------------------------------
# 1. shot lengths
# ---------------------------------------------------------------------------
def lengthen_shots(slug: str, shot_seconds: float, fps: int) -> dict:
    project = STORE.load(slug)
    frames = max(8, int(round(shot_seconds * fps)))

    def _apply(p):
        for s in p["shots"]:
            s["frames"] = frames
            s["fps"] = fps
            s["resolution"] = [1280, 720]
        p["engine"]["fps"] = fps
        return p

    project = STORE.mutate(slug, _apply)
    total = frames * len(project["shots"]) / fps
    log(f"{len(project['shots'])} shots × {frames} frames @ {fps} fps → ~{total:.1f}s")
    return project


# ---------------------------------------------------------------------------
# 2. render
# ---------------------------------------------------------------------------
def render_local(slug: str, workers: int) -> bool:
    cmd = [sys.executable, str(ROOT / "scripts" / "render_farm.py"), slug,
           "--workers", str(workers), "--force"]
    log("local render: " + " ".join(cmd[1:]))
    return subprocess.run(cmd, cwd=ROOT).returncode == 0


def render_kaggle(slug: str) -> dict:
    from studio.integrations import kaggle_run

    events: list[dict] = []

    def on_event(ev: dict) -> None:
        events.append(ev)
        step = ev.get("step")
        if step == "export":
            log(f"exported {ev['shots']} shots / {ev['frames']} frames ({ev['resolution']})")
        elif step == "dataset":
            log(f"dataset {'ok' if ev.get('ok') else 'FAILED'} · {ev.get('dataset')}")
        elif step == "kernel":
            log(f"kernel {'pushed' if ev.get('ok') else 'FAILED'} · {ev.get('kernel')}")
        elif step == "watching":
            log(f"  t={ev['elapsed_s']}s status={ev['status']}")
        elif step == "finished":
            log(f"finished: {ev['status']} after {ev['elapsed_s']}s")
        elif step == "download":
            log(f"downloaded {ev['count']} files → {ev['dest']}")

    result = kaggle_run.run_pipeline(slug, resolution=[1280, 720], on_event=on_event)
    result["events"] = events
    return result


# ---------------------------------------------------------------------------
# 3-4. assemble + grade
# ---------------------------------------------------------------------------
def grade_filter(strength: float = 1.0, grain: int = 5) -> str:
    """Cinematic grade: filmic curve, teal shadows / amber highlights, vignette, grain."""
    # gamma > 1 lifts the midtones (night scenes must stay readable, not crushed),
    # contrast stays moderate, vignette is gentle — QA measures the result below.
    return (
        "eq=gamma={gm}:contrast={c}:saturation={s}:brightness=0.015,"
        "colorbalance=rs=-0.03:gs=-0.01:bs=0.05:rh=0.04:gh=0.01:bh=-0.03,"
        "unsharp=5:5:0.5:3:3:0.0,"
        "vignette=PI/5.6,"
        "noise=alls={g}:allf=t+u"
    ).format(gm=round(1.0 + 0.16 * strength, 3), c=round(1.06 * strength, 2),
             s=round(1.06 * strength, 2), g=max(0, int(grain * strength)))


def assemble_and_grade(slug: str, *, grade: bool = True, reuse_raw: bool = False) -> Path | None:
    project = STORE.load(slug)
    rdir = STORE.dir(slug) / "renders"
    clips = []
    for shot in project["shots"]:
        d = rdir / shot["code"]
        cand = d / "shot_final.mp4"
        if not cand.exists():
            cand = d / "shot.mp4"
        if not cand.exists():
            log(f"missing {shot['code']} — aborting assemble")
            return None
        clips.append(cand)
    raw = rdir / "episode_raw.mp4"
    if reuse_raw and raw.exists():
        log(f"reusing the existing master {raw.name} ({probe_duration(raw):.1f}s)")
        clips = []
    if clips:
        edit.assemble(clips, raw, workdir=rdir / "_assemble",
                      title=project.get("title", ""), style=project["style"].get("preset", ""),
                      mood=MOODS.get(project["style"].get("preset"), "battle"),
                      progress=lambda v, m: None)
    final = rdir / "episode.mp4"
    if grade:
        import imageio_ffmpeg

        ff = os.environ.get("FFMPEG_BIN") or imageio_ffmpeg.get_ffmpeg_exe()
        per_shot_grain = bool(project.get("engine", {}).get("enhance"))
        cmd = [ff, "-y", "-loglevel", "error", "-i", str(raw), "-vf",
               grade_filter(1.0, grain=0 if per_shot_grain else 5),
               "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
               "-c:a", "copy", "-movflags", "+faststart", str(final)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        if proc.returncode != 0:
            log(f"grade failed, keeping raw: {proc.stderr[-300:]}")
            final = raw
    else:
        final = raw
    info = {"path": str(final), "duration_s": probe_duration(final),
            "mb": round(final.stat().st_size / 1e6, 2), "graded": bool(grade)}

    def _apply(p):
        p.setdefault("renders", {})["episode"] = {**info, "url": f"/media/{slug}/renders/{final.name}",
                                                  "at": time.time()}
        return p

    STORE.mutate(slug, _apply)
    log(f"episode: {info['duration_s']}s · {info['mb']} MB · graded={info['graded']}")
    return final


# ---------------------------------------------------------------------------
# 5. upscale
# ---------------------------------------------------------------------------
def upscale(slug: str, factor: int) -> Path | None:
    from studio.pipeline import upscale as up

    src = STORE.dir(slug) / "renders" / "episode.mp4"
    if not src.exists():
        return None
    dest = STORE.dir(slug) / "renders" / f"episode_{('1080p' if factor == 2 else f'x{factor}')}.mp4"
    log(f"upscaling ×{factor} → {dest.name} (this is the slow step)")
    info = up.upscale_video(src, dest, factor=factor, engine="auto")
    log(f"upscaled {info['from']} → {info['to']} · {info['bytes'] / 1e6:.1f} MB · engine={info['engine']}")
    return dest


# ---------------------------------------------------------------------------
# 6. QA sheet + honest verdict
# ---------------------------------------------------------------------------
def qa_report(slug: str) -> dict:
    """Contact sheet + objective metrics. No marketing: numbers and thresholds."""
    import imageio_ffmpeg
    from PIL import Image, ImageDraw, ImageFont, ImageStat

    rdir = STORE.dir(slug) / "renders"
    episode = rdir / "episode.mp4"
    if not episode.exists():
        return {"ok": False, "reason": "no episode"}
    ff = os.environ.get("FFMPEG_BIN") or imageio_ffmpeg.get_ffmpeg_exe()
    dur = probe_duration(episode)
    # title card ≈ 2.4 s at the head, outro ≈ 1.6 s at the tail: sample the film
    head = min(2.8, dur * 0.12)
    tail = dur - min(2.0, dur * 0.10)
    span = max(0.5, tail - head)
    stamps = [round(head + span * f, 2) for f in (0.02, 0.15, 0.3, 0.43, 0.56, 0.7, 0.84, 0.97)]
    frames = []
    tmp = rdir / "_qa"
    tmp.mkdir(exist_ok=True)
    for t in stamps:
        out = tmp / f"f_{t}.png"
        subprocess.run([ff, "-y", "-loglevel", "error", "-ss", str(t), "-i", str(episode),
                        "-frames:v", "1", str(out)], timeout=120)
        if out.exists():
            frames.append((t, out))

    metrics = []
    for t, p in frames:
        img = Image.open(p).convert("RGB")
        stat = ImageStat.Stat(img)
        gray = img.convert("L")
        hist = gray.histogram()
        n = sum(hist)
        # fraction of pixels that are "crushed" (<8) or "blown" (>247)
        crush = sum(hist[:8]) / n
        blown = sum(hist[248:]) / n
        # local contrast: std of the downsized luminance
        small = gray.resize((64, 36))
        contrast = ImageStat.Stat(small).stddev[0]
        metrics.append({
            "t": t, "size": img.size,
            "mean_luma": round(sum(stat.mean) / 3, 1),
            "contrast": round(contrast, 1),
            "crushed": round(crush * 100, 2),
            "blown": round(blown * 100, 2),
            "saturation": round(ImageStat.Stat(img.convert("HSV")).mean[1], 1),
        })

    # contact sheet
    cols, rows = 4, 2
    tw, th = 480, 270
    sheet = Image.new("RGB", (cols * tw, rows * th + 40), "#0b1018")
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    for i, (t, p) in enumerate(frames[:cols * rows]):
        img = Image.open(p).convert("RGB").resize((tw, th), Image.LANCZOS)
        x, y = (i % cols) * tw, (i // cols) * th
        sheet.paste(img, (x, y))
        draw.text((x + 10, y + 8), f"t={t}s", fill="#e8f0ff", font=font)
    verdict = {
        "episode_s": round(dur, 2),
        "size": metrics[0]["size"] if metrics else None,
        "mb": round(episode.stat().st_size / 1e6, 2),
        "frames_sampled": len(metrics),
        "mean_luma": round(sum(m["mean_luma"] for m in metrics) / max(1, len(metrics)), 1),
        "avg_contrast": round(sum(m["contrast"] for m in metrics) / max(1, len(metrics)), 1),
        "avg_saturation": round(sum(m["saturation"] for m in metrics) / max(1, len(metrics)), 1),
        "crushed_pct": round(sum(m["crushed"] for m in metrics) / max(1, len(metrics)), 2),
        "blown_pct": round(sum(m["blown"] for m in metrics) / max(1, len(metrics)), 2),
    }
    checks = [
        ("المدة ≥ 20 ثانية", verdict["episode_s"] >= 20),
        ("لا إضاءة ميتة (luma ≥ 25)", verdict["mean_luma"] >= 25),
        ("لا حرق عالٍ (blown ≤ 3%)", verdict["blown_pct"] <= 3),
        ("لا تفاصيل مفقودة (crushed ≤ 12%)", verdict["crushed_pct"] <= 12),
        ("تباين كافٍ (contrast ≥ 18)", verdict["avg_contrast"] >= 18),
        ("تشبّع ملوّن (sat ≥ 45)", verdict["avg_saturation"] >= 45),
        ("دقة ≥ 720p", (verdict["size"] or (0, 0))[1] >= 720),
    ]
    verdict["checks"] = [{"label": l, "pass": bool(p)} for l, p in checks]
    verdict["score"] = round(100 * sum(c["pass"] for c in verdict["checks"]) / len(checks), 1)

    y = rows * th + 8
    draw.text((12, y), f"{verdict['score']}% · {verdict['episode_s']}s · {verdict['size']} · "
                       f"luma {verdict['mean_luma']} · contrast {verdict['avg_contrast']} · sat {verdict['avg_saturation']}",
              fill="#8be9c0" if verdict["score"] >= 80 else "#f0a35e", font=font)
    out_sheet = rdir / "qa_sheet.png"
    sheet.save(out_sheet)
    atomic_write_json(rdir / "qa_report.json", {**verdict, "per_frame": metrics})
    log(f"QA {verdict['score']}% → {out_sheet}")
    return {**verdict, "sheet": str(out_sheet), "ok": verdict["score"] >= 70}


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Produce a real episode end to end")
    ap.add_argument("project")
    ap.add_argument("--via", choices=["local", "kaggle"], default="local")
    ap.add_argument("--shot-seconds", type=float, default=3.5)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--upscale", type=int, choices=[0, 2, 3, 4], default=0)
    ap.add_argument("--no-grade", action="store_true")
    ap.add_argument("--skip-render", action="store_true")
    ap.add_argument("--regrade-only", action="store_true",
                    help="re-use the existing raw master (no re-render, no re-assemble)")
    ap.add_argument("--label", default="")
    args = ap.parse_args(argv)

    slug = args.project
    label = args.label or time.strftime("run-%Y%m%d-%H%M")
    started = time.time()
    record: dict = {"slug": slug, "label": label, "args": vars(args), "at": started}

    project = lengthen_shots(slug, args.shot_seconds, args.fps)

    rendered = True
    if not args.skip_render:
        if args.via == "kaggle":
            result = render_kaggle(slug)
            record["kaggle"] = result
            rendered = bool(result.get("ok"))
            if not rendered:
                log(f"Kaggle path failed ({result.get('step')}): {result.get('reason', '')}")
                log("falling back to the local renderer so you still get a real episode")
                rendered = render_local(slug, args.workers)
        else:
            rendered = render_local(slug, args.workers)
    if not rendered:
        log("render failed")
        return 1

    episode = assemble_and_grade(slug, grade=not args.no_grade, reuse_raw=args.regrade_only)
    if not episode:
        return 1
    if args.upscale:
        hd = upscale(slug, args.upscale)
        if hd:
            episode = hd
    qa = qa_report(slug)

    record.update({"episode": str(episode), "qa": qa, "elapsed_s": round(time.time() - started, 1)})
    prod_dir = STORE.dir(slug) / "production"
    prod_dir.mkdir(exist_ok=True)
    atomic_write_json(prod_dir / f"{label}.json", record)
    log(f"done in {record['elapsed_s']}s · QA {qa.get('score')}% · {episode.name}")
    return 0 if qa.get("score", 0) >= 70 else 3


if __name__ == "__main__":
    raise SystemExit(main())
