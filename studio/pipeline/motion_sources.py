"""Motion sources — where the *acting* comes from.

The single biggest quality lesson of phase 4: procedurally posed rigs never read
as a fight. Real fights are acted. So the studio sources motion in four tiers,
best first, and every tier is explicit about which one produced a shot:

  1. ``choreography`` — an authored fight clip in ``assets/choreography/``.
     A human fighting performance (or a licensed stunt clip). This is the tier
     that reaches Demon-Slayer-class motion, because the performance is real.
  2. ``library`` — a clip fetched from a free motion library (Mixamo / CC0).
     Good, genericised, needs curation per shot.
  3. ``reference`` — a user-supplied driving video placed in
     ``assets/choreography/uploads/``.
  4. ``procedural`` — the built-in pose library (``fight.py``). Always available,
     reads as a duel but not as an authored fight. Recorded honestly as such.

Sources are *described*, never faked: a project that asks for choreography and
finds none records ``tier: procedural`` in its render metadata instead of
pretending it got a performance.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(ROOT / "assets" / "choreography")
UPLOADS = ASSETS / "uploads"
CLIP_DIRS = (ASSETS, UPLOADS)

VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv")
MOCAP_EXT = (".fbx", ".glb", ".bvh")


@dataclass
class MotionSource:
    tier: str                 # choreography | library | reference | procedural
    kind: str                 # video | mocap | none
    path: Path | None
    label: str
    detail: str = ""
    fps: float | None = None
    duration_s: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "kind": self.kind,
            "path": str(self.path) if self.path else None,
            "label": self.label,
            "detail": self.detail,
            "fps": self.fps,
            "duration_s": self.duration_s,
        }


def _probe_video(path: Path) -> tuple[float | None, float | None]:
    """(fps, duration) from ffprobe when available; never fatal."""
    import subprocess

    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=r_frame_rate:format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30)
        doc = json.loads(out.stdout or "{}")
        rate = (doc.get("streams") or [{}])[0].get("r_frame_rate", "0/1")
        num, _, den = rate.partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else None
        dur = doc.get("format", {}).get("duration")
        return fps, (float(dur) if dur else None)
    except Exception:  # noqa: BLE001
        return None, None


def candidates() -> list[Path]:
    """Every clip the studio can use as a driving performance."""
    found: list[Path] = []
    for folder in CLIP_DIRS:
        if not folder.exists():
            continue
        for ext in VIDEO_EXT + MOCAP_EXT:
            found += sorted(folder.glob(f"*{ext}"))
    return found


def catalog() -> list[dict[str, Any]]:
    """What is actually on disk, with metadata. This is what the UI lists."""
    out: list[dict[str, Any]] = []
    for path in candidates():
        kind = "video" if path.suffix.lower() in VIDEO_EXT else "mocap"
        fps, dur = _probe_video(path) if kind == "video" else (None, None)
        out.append({
            "name": path.name,
            "kind": kind,
            "tier": "reference" if path.parent == UPLOADS else "choreography",
            "mb": round(path.stat().st_size / 1e6, 2),
            "fps": fps,
            "duration_s": round(dur, 2) if dur else None,
        })
    return out


def pick(shot: dict[str, Any] | None = None, *, prefer: str | None = None) -> MotionSource:
    """Choose the best available source for a shot.

    A shot may name one explicitly: ``shot["motion"] = {"clip": "duel_fast.mp4"}``.
    Otherwise preference order is choreography → reference → (library) → procedural.
    """
    shot = shot or {}
    want = (shot.get("motion") or {})
    named = want.get("clip") or prefer
    if named:
        for path in candidates():
            if path.name == named:
                kind = "video" if path.suffix.lower() in VIDEO_EXT else "mocap"
                fps, dur = _probe_video(path) if kind == "video" else (None, None)
                tier = "reference" if path.parent == UPLOADS else "choreography"
                return MotionSource(tier, kind, path, path.name,
                                    "اللقطة تسمّي هذا المقطع صراحةً", fps, dur)
    available = candidates()
    for tier, folder in (("choreography", ASSETS), ("reference", UPLOADS)):
        for path in available:
            if path.parent == folder:
                kind = "video" if path.suffix.lower() in VIDEO_EXT else "mocap"
                fps, dur = _probe_video(path) if kind == "video" else (None, None)
                return MotionSource(tier, kind, path, path.name,
                                    "اختيار تلقائي: أفضل مصدر متاح", fps, dur)
    return MotionSource("procedural", "none", None, "مكتبة الأوضاع المدمجة",
                        "لا يوجد فيديو قتال في assets/choreography/ — الحركة مولّدة داخلياً")


def stage_upload(src: Path, name: str | None = None) -> Path:
    """Copy a driving clip into the reference folder (used by the API/UI)."""
    UPLOADS.mkdir(parents=True, exist_ok=True)
    dest = UPLOADS / (name or src.name)
    shutil.copy2(src, dest)
    return dest


def requirements_note() -> str:
    return ("ضع فيديو قتال مرجعياً (mp4) في assets/choreography/ ليستخدمه Wan-Animate؛ "
            "بلا ذلك تُستخدم مكتبة الأوضاع المدمجة (tier=procedural).")
