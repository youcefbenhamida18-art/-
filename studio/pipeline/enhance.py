"""Enhancement stage — post-processing that makes cheap geometry look *drawn*.

Why: the NPR renderer produces graphic silhouettes, but raw frames are clean,
flat and slightly muddy. Ufotable frames are the opposite: hard ink contours,
luminous halos around light sources, anamorphic flares on highlights, paper-like
grain, chromatic fringe at the edges and a deliberate warm/cool split.

This module implements that stack with NumPy + Pillow only (no GPU, no OpenCV):

    ink          bilateral-ish edge pass → dark contour lines, thickness control
    bloom        bright-pass + multi-radius blur → light spill around glows
    flare        anamorphic horizontal streak from the brightest highlight
    halation     small red-shifted blur near hot edges (film-like)
    grain        animated luminance noise, avoids float/dither
    fringe       subtle chromatic aberration at the frame edges
    split_tone   cool shadows / warm highlights (teal & amber like Demon Slayer OPs)
    vignette     gentle lens falloff, keeps the centre of attention
    sharp        final unsharp mask to survive H.264

Every stage is a pure function on a PIL RGB image so it can be tuned or dropped
per shot from project.json (``engine.enhance``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from typing import Any

import numpy as np
from PIL import Image, ImageFilter


@dataclass
class EnhanceSettings:
    ink: float = 0.42          # 0 = off, 1 = heavy contour
    ink_threshold: float = 0.22
    bloom: float = 0.28
    bloom_radius: int = 20
    flare: float = 0.12
    halation: float = 0.10
    grain: float = 0.014
    fringe: float = 0.22
    split_tone: float = 0.46
    vignette: float = 0.40
    sharp: float = 0.38

    @classmethod
    def from_config(cls, cfg: dict[str, Any] | None) -> "EnhanceSettings":
        cfg = cfg or {}
        inst = cls()
        for k, v in cfg.items():
            if k == "preset":
                continue
            if hasattr(inst, k):
                setattr(inst, k, float(v))
        if cfg.get("preset") == "cinematic_anime":
            inst = cls(ink=0.40, bloom=0.34, flare=0.16, halation=0.13,
                       grain=0.018, fringe=0.24, split_tone=0.52, vignette=0.44, sharp=0.40)
        elif cfg.get("preset") == "subtle":
            inst = cls(ink=0.30, bloom=0.20, flare=0.09, halation=0.08,
                       grain=0.016, fringe=0.16, split_tone=0.38, vignette=0.32, sharp=0.28)
        return inst

    def dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# primitives
# ---------------------------------------------------------------------------
def _to_f(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0


def _to_img(arr: np.ndarray) -> Image.Image:
    """float array (H,W) or (H,W,3) → PIL image (mode L or RGB)."""
    data = np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)
    if data.ndim == 2:
        return Image.fromarray(data, "L")
    return Image.fromarray(data, "RGB")


def _blur(arr: np.ndarray, radius: float) -> np.ndarray:
    """Gaussian blur preserving the input rank (2-D luma or 3-D RGB)."""
    if radius <= 0.5:
        return arr
    if arr.ndim == 2:
        img = _to_img(arr)
        return np.asarray(img.filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255.0
    return _to_f(_to_img(arr).filter(ImageFilter.GaussianBlur(radius)))


def _luma(arr: np.ndarray) -> np.ndarray:
    return arr[..., 0] * 0.2126 + arr[..., 1] * 0.7152 + arr[..., 2] * 0.0722


def _smoothstep(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    t = np.clip((x - lo) / max(1e-6, hi - lo), 0.0, 1.0)
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------------------
# stages
# ---------------------------------------------------------------------------
def ink_lines(arr: np.ndarray, strength: float, threshold: float) -> np.ndarray:
    """Contour pass: gradient magnitude of the blurred luma → dark lines."""
    if strength <= 0.01:
        return arr
    base = _blur(arr, 1.2)
    y = _luma(base)
    gx = np.zeros_like(y)
    gy = np.zeros_like(y)
    gx[:, 1:-1] = y[:, 2:] - y[:, :-2]
    gy[1:-1, :] = y[2:, :] - y[:-2, :]
    mag = np.sqrt(gx * gx + gy * gy)
    # normalise by local contrast so both dark and bright areas get contours
    local = _blur(mag, 6.0) + 1e-4  # 2-D blur stays 2-D
    edge = np.clip(mag / (local * 3.0), 0, 1)
    line = _smoothstep(edge, threshold, threshold + 0.45)
    # Glows and highlights are drawn with *soft* edges in anime: never ink them
    # (this is what stopped the flame/clouds from getting a cell-membrane rim).
    glow_guard = 1.0 - np.clip((_luma(base) - 0.55) / 0.35, 0, 1) ** 1.2
    line = (line * glow_guard)[..., None]
    return arr * (1.0 - strength * line * 0.92)


def highlight_knee(arr: np.ndarray, start: float = 0.74, k: float = 2.6) -> np.ndarray:
    """Compress highlights *before* adding light, so glows keep their structure
    instead of clipping to a white blob (the single biggest quality killer)."""
    over = np.clip(arr - start, 0.0, None)
    return np.where(arr > start, start + over / (1.0 + over * k), arr).astype(np.float32)


def _add_light(arr: np.ndarray, light: np.ndarray, amount: float) -> np.ndarray:
    """Additive light that respects per-channel headroom (no blow-outs)."""
    headroom = np.clip(1.0 - arr, 0.0, 1.0)
    return np.clip(arr + light * amount * (0.30 + 0.70 * headroom), 0, 1)


def bloom_pass(arr: np.ndarray, strength: float, radius: int) -> np.ndarray:
    if strength <= 0.01:
        return arr
    lum = _luma(arr)[..., None]
    bright = np.clip((lum - 0.58) / 0.42, 0, 1) ** 1.6
    src = arr * bright
    glow = _blur(src, radius) * 0.62 + _blur(src, radius * 2.6) * 0.34
    # Spill *outward* only: subtract the source so the flame keeps its internal
    # structure instead of blooming itself into a white blob.
    glow = np.clip(glow - src * 0.55, 0, None)
    return _add_light(arr, np.clip(glow, 0, 1), strength * 1.25)


def anamorphic_flare(arr: np.ndarray, strength: float) -> np.ndarray:
    """Horizontal streak from the hottest pixels (blue-tinted, like a lens)."""
    if strength <= 0.01:
        return arr
    lum = _luma(arr)
    hot = np.clip((lum - 0.86) / 0.14, 0, 1)
    if hot.max() < 0.05:
        return arr
    streak = hot[..., None]
    kernel = np.zeros((1, 121), dtype=np.float32)
    xs = np.arange(121) - 60
    kernel[0] = np.exp(-(xs ** 2) / (2 * 26.0 ** 2)) * (1.0 - np.abs(xs) / 61.0)
    kernel /= kernel.max()
    h, w = lum.shape
    pad = np.pad(streak, ((0, 0), (60, 60), (0, 0)), mode="edge")
    out = np.zeros_like(streak)
    for i in range(121):
        out += pad[:, i:i + w] * kernel[0, i]
    tint = np.array([0.55, 0.72, 1.0], dtype=np.float32)
    return _add_light(arr, np.clip(out, 0, 1) * tint, strength)


def halation(arr: np.ndarray, strength: float) -> np.ndarray:
    if strength <= 0.01:
        return arr
    lum = _luma(arr)[..., None]
    hot = np.clip((lum - 0.62) / 0.38, 0, 1) * arr
    red = _blur(hot * np.array([1.0, 0.35, 0.25], dtype=np.float32), 9.0)
    return _add_light(arr, np.clip(red, 0, 1), strength)


def grain(arr: np.ndarray, amount: float, seed: int) -> np.ndarray:
    if amount <= 0.001:
        return arr
    rng = np.random.default_rng(seed)
    h, w = arr.shape[:2]
    # Film grain lives in the midtones. Dark skies must stay clean, so gate by
    # sqrt(luma) — raw noise in the shadows reads as "dirty" and kills the grade.
    lum = _luma(arr)[..., None]
    weight = np.sqrt(np.clip(lum, 0, 1)) * (1.0 - np.abs(lum * 2 - 1) ** 1.6)
    noise = rng.normal(0, 1, (h, w, 1)).astype(np.float32)
    noise = np.repeat(noise, 3, axis=2)
    return np.clip(arr + noise * amount * weight, 0, 1)


def chromatic_fringe(arr: np.ndarray, strength: float) -> np.ndarray:
    if strength <= 0.01:
        return arr
    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = w / 2.0, h / 2.0
    r = np.sqrt(((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2)
    shift = (r ** 2) * strength * 1.6
    img = _to_img(arr)
    out = np.array(img, dtype=np.float32) / 255.0
    for ch, sgn in ((0, 1.0), (2, -1.0)):
        ch_img = Image.fromarray((arr[..., ch] * 255).astype(np.uint8), "L")
        # scale about the centre instead of resampling per pixel: cheap and stable
        scale = 1.0 + sgn * 0.0015 * strength
        new_w, new_h = int(round(w * scale)), int(round(h * scale))
        scaled = ch_img.resize((new_w, new_h), Image.BILINEAR)
        left, top = (new_w - w) // 2, (new_h - h) // 2
        cropped = scaled.crop((left, top, left + w, top + h))
        out[..., ch] = np.asarray(cropped, dtype=np.float32) / 255.0
    return np.clip(out, 0, 1)


def split_tone(arr: np.ndarray, strength: float) -> np.ndarray:
    """Cool shadows + warm highlights — the Demon Slayer night palette."""
    if strength <= 0.01:
        return arr
    lum = _luma(arr)[..., None]
    shadow = np.clip(1.0 - lum * 1.9, 0, 1)
    high = np.clip((lum - 0.55) / 0.45, 0, 1)
    cool = np.array([0.86, 0.95, 1.10], dtype=np.float32)
    warm = np.array([1.10, 1.02, 0.90], dtype=np.float32)
    return np.clip(arr * (1 + (cool - 1) * shadow * strength + (warm - 1) * high * strength), 0, 1)


def vignette(arr: np.ndarray, strength: float) -> np.ndarray:
    if strength <= 0.01:
        return arr
    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    r = np.sqrt(((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2) / math.sqrt(2)
    falloff = 1.0 - strength * np.clip((r - 0.35) / 0.65, 0, 1) ** 1.6
    return np.clip(arr * falloff[..., None], 0, 1)


def unsharp(arr: np.ndarray, strength: float) -> np.ndarray:
    if strength <= 0.01:
        return arr
    blurred = _blur(arr, 2.0)
    return np.clip(arr + (arr - blurred) * strength * 1.4, 0, 1)


# ---------------------------------------------------------------------------
# composite
# ---------------------------------------------------------------------------
def enhance(img: Image.Image, settings: EnhanceSettings | None = None, *, seed: int = 7) -> Image.Image:
    s = settings or EnhanceSettings()
    arr = _to_f(img)
    arr = highlight_knee(arr)              # room for the light passes
    arr = ink_lines(arr, s.ink, s.ink_threshold)
    arr = bloom_pass(arr, s.bloom, s.bloom_radius)
    arr = halation(arr, s.halation)
    arr = anamorphic_flare(arr, s.flare)
    arr = chromatic_fringe(arr, s.fringe)
    arr = split_tone(arr, s.split_tone)
    arr = vignette(arr, s.vignette)
    arr = unsharp(arr, s.sharp)
    arr = grain(arr, s.grain, seed)
    arr = highlight_knee(arr, start=0.90, k=1.2)  # final soft clip
    return _to_img(arr)


def enhance_video(src, dest, settings: EnhanceSettings | None = None, *, fps: int = 24,
                  ffmpeg: str | None = None) -> dict[str, Any]:
    """Frame-accurate video enhancement (extract → enhance → re-encode)."""
    import os
    import subprocess
    import tempfile
    from pathlib import Path

    import imageio_ffmpeg

    ff = ffmpeg or os.environ.get("FFMPEG_BIN") or imageio_ffmpeg.get_ffmpeg_exe()
    src, dest = Path(src), Path(dest)
    work = Path(tempfile.mkdtemp(prefix="anf_enh_"))
    fin, fout = work / "in", work / "out"
    fin.mkdir()
    fout.mkdir()
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(src), str(fin / "%05d.png")], check=True)
    frames = sorted(fin.glob("*.png"))
    s = settings or EnhanceSettings()
    for i, f in enumerate(frames):
        img = Image.open(f).convert("RGB")
        enhance(img, s, seed=i * 13 + 7).save(fout / f.name)
    subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(fout / "%05d.png"),
                    "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(dest)], check=True)
    return {"frames": len(frames), "output": str(dest), "settings": s.dict()}
