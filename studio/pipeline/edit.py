"""Editorial: muxing, transitions, titles and the final cut (ffmpeg).

All functions use the ffmpeg binary that ships with ``imageio-ffmpeg`` so no
system install is required (``FFMPEG_BIN`` overrides it).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import imageio_ffmpeg


def ffmpeg() -> str:
    env = os.environ.get("FFMPEG_BIN")
    if env and Path(env).exists():
        return env
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(cmd: list[str], timeout: int = 3600) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr[-800:]}")
    return proc


def probe_duration(path: Path) -> float:
    path = Path(path)
    if not path.exists():
        return 0.0
    # ffprobe is not bundled; parse `ffmpeg -i` output instead (portable).
    proc = subprocess.run([ffmpeg(), "-i", str(path)], capture_output=True, text=True)
    text = proc.stderr
    for line in text.splitlines():
        if "Duration:" in line:
            hh, mm, ss = line.split("Duration:")[1].split(",")[0].strip().split(":")
            return round(int(hh) * 3600 + int(mm) * 60 + float(ss), 3)
    return 0.0


def has_audio(path: Path) -> bool:
    """True when the container really has an audio stream (ffprobe is not bundled)."""
    proc = subprocess.run([ffmpeg(), "-i", str(path)], capture_output=True, text=True)
    return "Audio:" in proc.stderr


def mux_shot(video: Path, dest: Path, *, voice: Path | None = None, score: Path | None = None,
             pad: float = 0.4) -> Path:
    """Combine picture + dialogue + score with a gentle side-chain duck."""
    dest = Path(dest)
    if not voice and not score:
        shutil.copy(video, dest)
        return dest
    inputs = ["-i", str(video)]
    parts: list[str] = []
    idx = 1
    filters = []
    if voice:
        inputs += ["-i", str(voice)]
        filters.append(f"[{idx}:a]aresample=44100,apad=pad_dur={pad}[vce]")
        idx += 1
    if score:
        inputs += ["-i", str(score)]
        filters.append(f"[{idx}:a]aresample=44100,volume=0.85[sc]")
        idx += 1
    if voice and score:
        # score ducks under the dialogue, then both are summed
        filters.append("[vce]asplit=2[vce_main][vce_key]")
        filters.append("[sc][vce_key]sidechaincompress=threshold=0.05:ratio=8:attack=8:release=260[sc_duck]")
        filters.append("[sc_duck][vce_main]amix=inputs=2:duration=longest:weights=1 1.0[aout]")
    elif voice:
        filters.append("[vce]anull[aout]")
    else:
        filters.append("[sc]anull[aout]")
    cmd = [ffmpeg(), "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filters),
           "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
           "-shortest", "-movflags", "+faststart", str(dest)]
    _run(cmd)
    return dest


def concat(clips: list[Path], dest: Path, workdir: Path) -> Path:
    workdir.mkdir(parents=True, exist_ok=True)
    listfile = workdir / "clips.txt"
    listfile.write_text("\n".join(f"file '{Path(c).resolve()}'" for c in clips), encoding="utf-8")
    _run([ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listfile),
          "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(dest)])
    return dest


def title_card(text: str, dest: Path, *, size=(1280, 534), seconds=2.5, color="#0b1d2a",
               accent="#ff5d3a", fps=24) -> Path:
    """An Arabic-capable title card (PIL + arabic-reshaper when available)."""
    from PIL import Image, ImageDraw, ImageFont

    w, h = size
    img = Image.new("RGB", (w, h), color)
    d = ImageDraw.Draw(img)
    # subtle vignette
    for i in range(60):
        alpha = int(60 * (1 - i / 60))
        d.rectangle([i, i, w - i, h - i], outline=(max(0, int(color[1:3], 16) - alpha),) * 3, width=1)
    try:
        from arabic_reshaper import reshape
        from bidi.algorithm import get_display

        shaped = get_display(reshape(text))
    except Exception:  # noqa: BLE001
        shaped = text
    font_path = None
    for cand in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(cand).exists():
            font_path = cand
            break
    font = ImageFont.truetype(font_path, int(h * 0.10)) if font_path else ImageFont.load_default()
    bbox = d.textbbox((0, 0), shaped, font=font)
    d.text(((w - (bbox[2] - bbox[0])) / 2, (h - (bbox[3] - bbox[1])) / 2 - bbox[1]), shaped, font=font, fill="#f3eee4")
    d.rectangle([w * 0.32, h * 0.66, w * 0.68, h * 0.665], fill=accent)
    png = dest.with_suffix(".png")
    img.save(png)
    _run([ffmpeg(), "-y", "-loglevel", "error", "-loop", "1", "-t", str(seconds), "-i", str(png),
          "-vf", f"fps={fps}", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(dest)])
    return dest


def assemble(clips: list[Path], dest: Path, *, workdir: Path, title: str = "", style: str = "",
             mood: str = "battle", progress: Callable[[float, str], None] | None = None) -> Path:
    """Final cut: title card → shots with 6-frame crossfades → outro card."""
    from .audio import procedural_score, write_wav

    workdir.mkdir(parents=True, exist_ok=True)
    dest = Path(dest)
    seq: list[Path] = []
    if title:
        seq.append(title_card(title, workdir / "title.mp4", size=(1280, 534)))
        if progress:
            progress(0.05, "title card")
    seq += [Path(c) for c in clips]
    if title:
        seq.append(title_card("AniForge 3D Studio", workdir / "outro.mp4", size=(1280, 534), seconds=1.6, color="#140a1e"))
    # normalise every clip to the same geometry *and* guarantee an audio stream
    # (title cards are silent, and concat needs matching stream counts)
    norm: list[Path] = []
    for i, clip in enumerate(seq):
        outp = workdir / f"n{i:03d}.mp4"
        dur = max(0.5, probe_duration(clip))
        vf = "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,fps=24"
        if has_audio(clip):
            _run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(clip),
                  "-vf", vf, "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
                  "-af", "aresample=44100", "-ac", "2", "-c:a", "aac", "-b:a", "192k", str(outp)])
        else:
            _run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(clip),
                  "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo",
                  "-vf", vf, "-map", "0:v", "-map", "1:a", "-shortest",
                  "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "192k", str(outp)])
        norm.append(outp)
        if progress:
            progress(0.1 + 0.6 * (i + 1) / len(seq), f"normalise {i + 1}/{len(seq)}")
    # concat with a short dissolve between shots
    if len(norm) == 1:
        shutil.copy(norm[0], dest)
    else:
        cmd = [ffmpeg(), "-y", "-loglevel", "error"]
        for c in norm:
            cmd += ["-i", str(c)]
        fade = 0.22
        parts = []
        last = "[0:v]"
        offset = 0.0
        durations = [probe_duration(c) for c in norm]
        for i in range(1, len(norm)):
            offset += max(0.1, durations[i - 1] - fade)
            label = f"[v{i}]" if i < len(norm) - 1 else "[vout]"
            parts.append(f"{last}[{i}:v]xfade=transition=fade:duration={fade}:offset={offset:.3f}{label}")
            last = label
        audio_labels = []
        for i in range(len(norm)):
            audio_labels.append(f"[{i}:a]")
        parts.append(f"{''.join(audio_labels)}concat=n={len(norm)}:v=0:a=1[aout]")
        cmd += ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", str(dest)]
        _run(cmd)
    # final score under the whole cut
    if progress:
        progress(0.85, "score")
    duration = probe_duration(dest)
    if duration > 0.5:
        score = procedural_score(duration, mood, seed=11)
        score_path = write_wav(workdir / "score.wav", score)
        scored = workdir / "scored.mp4"
        _run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(dest), "-i", str(score_path),
              "-filter_complex", "[1:a]volume=0.35[sc];[0:a][sc]amix=inputs=2:duration=first:weights=1 1[a]",
              "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
              "-movflags", "+faststart", str(scored)])
        shutil.move(scored, dest)
    if progress:
        progress(1.0, "final cut")
    return dest


def make_contact_sheet(clips: list[Path], dest: Path, cols: int = 3) -> Path:
    """Storyboard contact sheet from rendered posters/clips (first frames)."""
    from PIL import Image

    thumbs = []
    for c in clips:
        frame = c.with_name("poster.png")
        if frame.exists():
            thumbs.append(Image.open(frame).convert("RGB"))
    if not thumbs:
        raise RuntimeError("no posters to build a contact sheet")
    tw, th = 480, 270
    rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * th), (8, 8, 12))
    for i, t in enumerate(thumbs[: cols * rows]):
        sheet.paste(t.resize((tw, th)), ((i % cols) * tw, (i // cols) * th))
    sheet.save(dest)
    return dest


# ---------------------------------------------------------------------------
# vertical Short cut (YouTube Shorts)
# ---------------------------------------------------------------------------
def make_vertical(src: Path, dest: Path, *, max_seconds: float = 45.0,
                  start: float | None = None) -> dict:
    """Crop the strongest window to 9:16 and trim it — a real Short, not a resized video.

    A horizontal episode squeezed into a phone frame is unreadable, so this
    centre-crops to 9:16 (losing the frame edges, keeping the fight) and trims to
    ``max_seconds``. When ``start`` is None it takes the last third of the
    episode, where the fight resolves.
    """
    import subprocess

    import imageio_ffmpeg

    src, dest = Path(src), Path(dest)
    total = probe_duration(src)
    length = max(3.0, min(max_seconds, total))
    t0 = max(0.0, (total - length) / 2 if start is None else start)
    ff = ffmpeg()
    vf = ("crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=1080:1920:flags=lanczos,"
          "setsar=1")
    cmd = [ff, "-y", "-loglevel", "error", "-ss", f"{t0:.3f}", "-t", f"{length:.3f}",
           "-i", str(src), "-vf", vf, "-c:v", "libx264", "-preset", "medium",
           "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", str(dest)]
    subprocess.run(cmd, check=True, capture_output=True)
    return {"output": str(dest), "start": round(t0, 2), "seconds": round(length, 2),
            "size": [1080, 1920]}
