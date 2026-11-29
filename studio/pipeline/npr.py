"""AniForge preview renderer — a self-contained cel-shaded (NPR) cinematic engine.

This is the studio's zero-dependency fallback: it produces a *real* animated
clip for every shot without a GPU, so the whole pipeline (direction → render →
voice → lip-sync → assembly) can be exercised end-to-end on any machine.

The look targets the Demon Slayer class of 3D NPR: deep teal night air, ember
rim light, hard two-tone cel shadows, ink outlines, volumetric fog, sakuga
impact frames, film grain, chromatic aberration and a 2.39:1 letterbox.

Every decision is seeded from ``shot["seed"]`` so renders are reproducible.
Upgrade path: set ``engine.renderer`` to ``blender`` or ``goo_engine`` and the
same shot descriptions are re-rendered by real Blender (see blender_jobs.py).
"""
from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from ..core.models import STYLE_PRESETS

SS = 2  # supersampling factor for clean ink lines
MAX_W = 1280  # preview cap (quality/speed trade-off, documented in the UI)


# --------------------------------------------------------------------------- #
# colour helpers
# --------------------------------------------------------------------------- #
def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def shade(rgb: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(c * k))) for c in rgb)  # type: ignore[return-value]


def mix(a, b, t: float):
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def rgba(c, alpha: int = 255):
    return (int(c[0]), int(c[1]), int(c[2]), int(alpha))


# --------------------------------------------------------------------------- #
# easing
# --------------------------------------------------------------------------- #
def ease_in_out(t: float) -> float:
    return t * t * (3 - 2 * t)


def ease_out(t: float) -> float:
    return 1 - (1 - t) ** 2


# --------------------------------------------------------------------------- #
# geometry helpers
# --------------------------------------------------------------------------- #
def polygon(draw: ImageDraw.ImageDraw, pts, fill, outline=None, width=1):
    draw.polygon([(float(x), float(y)) for x, y in pts], fill=fill, outline=outline, width=width)


def ellipse(draw, box, fill=None, outline=None, width=1):
    draw.ellipse([float(v) for v in box], fill=fill, outline=outline, width=width)


def radial_glow(size, center, radius, color, strength=1.0) -> Image.Image:
    """Additive radial glow, returned as RGBA with a real alpha ramp."""
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.sqrt((xx - center[0]) ** 2 + (yy - center[1]) ** 2) / max(1.0, radius)
    falloff = np.clip(1.0 - d, 0.0, 1.0) ** 2.2 * strength
    arr = np.zeros((h, w, 4), dtype=np.float32)
    for i in range(3):
        arr[..., i] = color[i]
    arr[..., 3] = np.clip(falloff, 0, 1) * 255.0
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")


def add_glow(img: Image.Image, center, radius, color, strength=1.0) -> Image.Image:
    """True additive light on a bounded region: never touches alpha, so it can't flood a layer."""
    w, h = img.size
    x0 = max(0, int(center[0] - radius)); x1 = min(w, int(center[0] + radius) + 1)
    y0 = max(0, int(center[1] - radius)); y1 = min(h, int(center[1] + radius) + 1)
    if x1 <= x0 or y1 <= y0:
        return img
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = np.sqrt((xx - center[0]) ** 2 + (yy - center[1]) ** 2) / max(1.0, radius)
    add = (np.clip(1.0 - d, 0.0, 1.0) ** 2.2 * strength)[..., None] * np.array(color, dtype=np.float32)
    patch = np.asarray(img.crop((x0, y0, x1, y1)).convert("RGBA"), dtype=np.float32)
    patch[..., :3] = np.clip(patch[..., :3] + add, 0, 255)
    out = img.copy()
    out.paste(Image.fromarray(patch.astype(np.uint8), "RGBA"), (x0, y0))
    return out


# --------------------------------------------------------------------------- #
# the renderer
# --------------------------------------------------------------------------- #
class PreviewRenderer:
    """Renders one shot to an MP4 (via ffmpeg) plus a poster frame + manifest."""

    def __init__(self, project: dict[str, Any], shot: dict[str, Any], out_dir: Path, max_w: int = MAX_W):
        self.project = project
        self.shot = shot
        preset = STYLE_PRESETS.get(shot.get("style") or project["style"].get("preset"), STYLE_PRESETS["demon_slayer_night"])
        self.p = preset
        self.pal = [hex_rgb(c) for c in preset["palette"]]
        self.seed = int(shot.get("seed") or project.get("style", {}).get("seed") or 7)
        req_w, req_h = shot.get("resolution", [1920, 1080])
        self.aspect = req_w / req_h
        self.out_w = min(int(req_w), max_w)
        self.out_h = int(round(self.out_w / self.aspect))
        # Master canvas in "world space"; the camera crops/scales it (see _camera_crop).
        self.W = int(self.out_w * SS * 1.18)
        self.H = int(self.out_h * SS * 1.18)
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.cast = [c for c in project.get("characters", []) if c["id"] in shot.get("characters", [])]
        self.rng = random.Random(self.seed)

    # ------------------------------------------------------------------ utils
    # shot size -> (actor scale, vertical crop centre, focus cast only)
    # shot size -> (zoom, crop-centre, focus cast only).
    # Wide sizes shrink the actors (crop cannot widen past the canvas);
    # tight sizes keep actors at scale and let the camera crop in.
    FRAMING = {
        "extreme_wide": (0.60, 0.54, False),
        "wide": (0.82, 0.53, False),
        "medium": (1.00, 0.52, False),
        "over_shoulder": (1.55, 0.44, True),
        "close": (2.45, 0.43, True),
        "extreme_close": (3.60, 0.41, True),
    }

    def _framing(self) -> tuple[float, float, bool]:
        size = (self.shot.get("camera") or {}).get("shot_size", "medium")
        return self.FRAMING.get(size, (1.0, 0.52, False))

    def _actor_scale(self) -> float:
        zoom, _, _ = self._framing()
        return min(1.0, zoom)

    def _camera(self, p: float) -> dict[str, float]:
        """Camera at normalised time p∈[0,1] -> zoom/pan/shake."""
        move = self.shot.get("camera", {}).get("move", "push_in")
        shake = 0.0
        zoom, dx, dy, rot = 1.0, 0.0, 0.0, 0.0
        if move == "push_in":
            zoom = 1.0 + 0.14 * ease_in_out(p)
        elif move == "dolly_back":
            zoom = 1.16 - 0.14 * ease_in_out(p)
        elif move == "orbit_arc":
            zoom = 1.06 + 0.04 * math.sin(p * math.pi)
            dx = (p - 0.5) * 0.10
            dy = 0.01 * math.sin(p * math.pi * 2)
        elif move == "rise_crane":
            zoom = 1.02 + 0.05 * p
            dy = 0.06 * (1 - ease_out(p))
        elif move == "handheld":
            shake = 1.0
            zoom = 1.03
        elif move == "whip_pan":
            dx = (0.5 - p) * 0.5 if p < 0.35 else (0.5 - p) * 0.08
            zoom = 1.02
            rot = (0.5 - p) * 0.02 if p > 0.2 else 0.0
        elif move == "macro_eyes":
            zoom = 1.05 + 0.30 * ease_in_out(p)
            dy = -0.02 * p
        if shake:
            dx += math.sin(p * 41.0) * 0.0035
            dy += math.cos(p * 33.0) * 0.0030
            rot += math.sin(p * 17.0) * 0.0015
        return {"zoom": zoom, "dx": dx, "dy": dy, "rot": rot}

    def _camera_crop(self, img: Image.Image, cam: dict[str, float]) -> Image.Image:
        """Crop a window out of the world canvas and scale it to the output size."""
        W, H = img.size
        framing_zoom, _, _ = self._framing()
        zoom = max(1.0, cam["zoom"] * 1.18 * max(1.0, framing_zoom))
        cw, ch = W / zoom, H / zoom
        cx = W / 2 - cam["dx"] * W
        _, centre_frac, _ = self._framing()
        cy = H * centre_frac - cam["dy"] * H
        left, top = cx - cw / 2, cy - ch / 2
        left = max(0, min(W - cw, left))
        top = max(0, min(H - ch, top))
        crop = img.crop((left, top, left + cw, top + ch))
        if cam["rot"]:
            crop = crop.rotate(math.degrees(cam["rot"]), resample=Image.BICUBIC, center=(cw / 2, ch / 2))
        return crop.resize((self.out_w, self.out_h), Image.LANCZOS)

    def _xf(self, x: float, y: float, cam: dict[str, float]) -> tuple[float, float]:
        W, H = self.W, self.H
        cx, cy = W * 0.5, H * 0.5
        nx = cx + (x - cx) * cam["zoom"] + cam["dx"] * W
        ny = cy + (y - cy) * cam["zoom"] + cam["dy"] * H
        if cam["rot"]:
            a = cam["rot"]
            rx, ry = nx - cx, ny - cy
            nx = cx + rx * math.cos(a) - ry * math.sin(a)
            ny = cy + rx * math.sin(a) + ry * math.cos(a)
        return nx, ny

    # ------------------------------------------------------------ backgrounds
    def _build_plate(self) -> None:
        """Render the static background plate + cloud band once per shot (cached)."""
        W, H = self.W, self.H
        deep, mid, accent = self.pal[0], self.pal[1], self.pal[2]
        yy = np.linspace(0, 1, H, dtype=np.float32)[:, None]
        top = np.array(shade(deep, 0.6), dtype=np.float32)
        horizon = np.array(mix(accent, deep, 0.45), dtype=np.float32)
        grad = (1 - yy)[..., None] * top + yy[..., None] * horizon
        arr = np.repeat(grad, W, axis=1) / 255.0
        base = Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8), "RGB").convert("RGBA")

        # moon disc + halo (static in world space)
        mx, my = W * 0.70, H * 0.19
        r = H * 0.062
        moon = Image.new("RGB", (W, H), (0, 0, 0))
        md = ImageDraw.Draw(moon)
        ellipse(md, (mx - r, my - r, mx + r, my + r), fill=shade(self.pal[5], 0.95))
        moon = moon.filter(ImageFilter.GaussianBlur(H * 0.010))
        base = Image.fromarray(np.clip(np.asarray(base, np.float32) + np.asarray(moon.convert("RGBA"), np.float32), 0, 255).astype(np.uint8), "RGBA")
        base = add_glow(base, (mx, my), r * 5.2, self.pal[4], 0.42)
        base = add_glow(base, (mx, my), r * 2.0, mix(self.pal[5], self.pal[4], 0.5), 0.20)

        # ---- cloud band (separate layer so it can drift cheaply)
        cloud = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        cd = ImageDraw.Draw(cloud)
        rng = random.Random(self.seed + 11)
        for band, (yy0, alpha) in enumerate([(0.10, 40), (0.26, 62)]):
            for i in range(9):
                bw = W * rng.uniform(0.16, 0.40)
                bx = (i / 9 + rng.random() * 0.1) * W
                by = H * (yy0 + rng.uniform(-0.03, 0.04))
                bh = H * rng.uniform(0.012, 0.038)
                cd.ellipse([bx - bw / 2, by - bh, bx + bw / 2, by + bh], fill=rgba(mix(accent, self.pal[5], 0.35), alpha))
        cloud = cloud.filter(ImageFilter.BoxBlur(SS * 4))
        self._clouds = cloud

        # ---- far mountains + optional castle
        far = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        fd = ImageDraw.Draw(far)
        rng = random.Random(self.seed + 3)
        horizon_y = H * 0.62
        pts = [(-W * 0.1, H)]
        x = -W * 0.1
        while x < W * 1.1:
            x += W * rng.uniform(0.04, 0.11)
            pts.append((x, horizon_y - rng.uniform(0.10, 0.24) * H))
        pts += [(W * 1.1, H)]
        polygon(fd, pts, fill=rgba(mix(mid, deep, 0.55), 190))
        if self.project["style"].get("preset") == "demon_slayer_infinity":
            for i in range(4):
                tx = W * (0.18 + i * 0.17)
                tw, th = W * 0.035, H * (0.16 + 0.05 * (i % 2))
                polygon(fd, [(tx - tw, horizon_y), (tx - tw, horizon_y - th), (tx + tw, horizon_y - th), (tx + tw, horizon_y)], fill=rgba(shade(mid, 0.7), 220))
                polygon(fd, [(tx - tw * 1.4, horizon_y - th), (tx, horizon_y - th * 1.35), (tx + tw * 1.4, horizon_y - th)], fill=rgba(shade(mid, 0.6), 220))
                for wy in range(3):
                    ellipse(fd, (tx - tw * 0.15, horizon_y - th + wy * th * 0.28, tx + tw * 0.15, horizon_y - th + wy * th * 0.28 + th * 0.09), fill=rgba(self.pal[4], 200))
        far = far.filter(ImageFilter.BoxBlur(SS))
        base = Image.alpha_composite(base, far)

        # ---- haze band above the horizon
        haze = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        hz = ImageDraw.Draw(haze)
        band_top = horizon_y - H * 0.22
        steps = 16
        for k in range(steps):
            y0 = band_top + (horizon_y - band_top) * k / steps
            a = int(self.p["fog_density"] * 900 * (1 - k / steps))
            hz.rectangle([0, y0, W, y0 + (horizon_y - band_top) / steps + 1], fill=rgba(hex_rgb(self.p["fog_color"]), min(110, a)))
        haze = haze.filter(ImageFilter.BoxBlur(SS * 6))
        base = Image.alpha_composite(base, haze)

        # ---- mid ground (bamboo / wisteria / pines / lanterns)
        mid_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        mdraw = ImageDraw.Draw(mid_layer)
        env = self.project["style"].get("preset", "")
        ground_y = H * 0.80
        rng = random.Random(self.seed + 5)
        if env in ("wisteria_calm", "demon_slayer_infinity"):
            for i in range(7):
                tx = W * (0.04 + i * 0.145) + rng.uniform(-0.02, 0.02) * W
                trunk_h = H * rng.uniform(0.10, 0.16)
                mdraw.rectangle([tx - W * 0.006, ground_y - trunk_h, tx + W * 0.006, ground_y], fill=rgba(shade(hex_rgb("#2a1c2e"), 0.8), 235))
                for k in range(14):
                    bx = tx + rng.uniform(-0.05, 0.05) * W
                    by = ground_y - trunk_h + rng.uniform(-0.02, 0.05) * H
                    rr = W * rng.uniform(0.006, 0.012)
                    ellipse(mdraw, (bx - rr, by - rr * 1.6, bx + rr, by + rr * 1.6), fill=rgba(mix(self.pal[3], self.pal[4], rng.random()), 210))
        elif env == "snow_finale":
            for i in range(9):
                tx = W * (0.03 + i * 0.12) + rng.uniform(-0.02, 0.02) * W
                th = H * rng.uniform(0.18, 0.28)
                for k in range(3):
                    wy = ground_y - th * (0.25 + k * 0.26)
                    ww = W * (0.05 - k * 0.011)
                    polygon(mdraw, [(tx - ww, wy), (tx, wy - th * 0.34), (tx + ww, wy)], fill=rgba(shade(self.pal[1], 0.9), 240))
        elif env == "taisho_neon":
            for i in range(6):
                lx = W * (0.08 + i * 0.16)
                ly = H * rng.uniform(0.30, 0.55)
                rr = W * 0.012
                ellipse(mdraw, (lx - rr, ly - rr, lx + rr, ly + rr), fill=rgba(self.pal[3], 235))
                mdraw.line([(lx, ly), (lx, ly - H * 0.06)], fill=rgba(shade(self.pal[0], 0.9), 200), width=SS * 2)
        else:
            for i in range(11):
                bx = W * (0.02 + i * 0.098) + rng.uniform(-0.015, 0.015) * W
                bw = W * rng.uniform(0.004, 0.009)
                bh = H * rng.uniform(0.30, 0.55)
                mdraw.rectangle([bx - bw, ground_y - bh, bx + bw, ground_y], fill=rgba(shade(mix(self.pal[1], self.pal[0], 0.4), 0.85), 235))
                for k in range(4):
                    yy0 = ground_y - bh * (0.3 + k * 0.18)
                    mdraw.line([(bx - bw, yy0), (bx + bw, yy0)], fill=rgba(shade(self.pal[0], 0.6), 220), width=SS)
        base = Image.alpha_composite(base, mid_layer)

        # ---- ground plane
        ground = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd = ImageDraw.Draw(ground)
        if self.project["style"].get("preset") == "snow_finale":
            gcol = shade(mix(self.pal[2], self.pal[4], 0.30), 0.62)
        elif self.project["style"].get("preset") in ("sunset_duel", "taisho_neon"):
            gcol = shade(mix(self.pal[1], self.pal[2], 0.45), 0.9)
        else:
            gcol = shade(mix(self.pal[0], self.pal[1], 0.5), 0.95)
        polygon(gd, [(-W * 0.1, H), (-W * 0.1, ground_y + H * 0.01), (W * 0.33, ground_y), (W * 0.66, ground_y + H * 0.012),
                     (W * 1.1, ground_y - H * 0.004), (W * 1.1, H)], fill=rgba(gcol, 255))
        base = Image.alpha_composite(base, ground)
        # soft ground shading so the floor never reads as a flat band
        shade_band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sbd = ImageDraw.Draw(shade_band)
        for k in range(10):
            yv = ground_y + (H - ground_y) * k / 10
            sbd.rectangle([0, yv, W, yv + (H - ground_y) / 9], fill=rgba(shade(self.pal[0], 1.0), int(10 + k * 5)))
        base = Image.alpha_composite(base, shade_band.filter(ImageFilter.BoxBlur(SS * 3)))

        # ---- low fog (static)
        fog = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        fd2 = ImageDraw.Draw(fog)
        for k in range(8):
            fy = ground_y - H * 0.13 + k * H * 0.024
            fd2.ellipse([-W * 0.2, fy, W * 1.2, fy + H * 0.05], fill=rgba(hex_rgb(self.p["fog_color"]), 24))
        fog = fog.filter(ImageFilter.BoxBlur(SS * 8))
        base = Image.alpha_composite(base, fog)

        self._plate = base
        self._ground_y = ground_y
        self._horizon_y = horizon_y

    def _background(self, cam, p, beat_i, beat_n) -> Image.Image:
        if getattr(self, "_plate", None) is None:
            self._build_plate()
        layer = self._plate.copy()
        # clouds drift with the shot — a cheap horizontal offset of a cached band
        drift = int((p * 0.06 + 0.01 * beat_i) * self.W) % self.W
        clouds = ImageChops.offset(self._clouds, drift, 0)
        layer = Image.alpha_composite(layer, clouds)
        return layer

    # ----------------------------------------------------------------- actors
    def _draw_actor(self, layer: Image.Image, ch: dict[str, Any], slot: int, slots: int, p: float,
                    beat_i: int, beat_n: int, action: str):
        """Composite one cel-shaded actor onto ``layer``; returns (layer, anchor)."""
        W, H = self.W, self.H
        rng = random.Random(self.seed * 31 + slot * 977)
        scale, centre_frac, focus_cast = self._framing()
        scale = min(1.0, scale)
        h = H * (0.40 if slots < 3 else 0.32) * scale * (1 + 0.03 * (ch.get("height_m", 1.72) - 1.72))
        if slots > 1 and not focus_cast:
            frac = [0.36, 0.64, 0.25, 0.75, 0.50, 0.86][slot % 6]
        elif slots > 1:
            frac = [0.50, 0.62, 0.38, 0.66, 0.34, 0.70][slot % 6]
        elif focus_cast:
            frac = 0.50
        else:
            frac = 0.45
        cx = W * frac
        facing = -1 if slot % 2 == 1 else 1
        feet = self._ground_y - H * 0.005

        outfit = ch.get("outfit", {})
        base = hex_rgb(outfit.get("primary", "#16202c"))
        light = hex_rgb(outfit.get("secondary", "#e8e2d4"))
        accent = hex_rgb(outfit.get("accent", "#c8341f"))
        hair_c = hex_rgb(ch.get("hair", {}).get("color", "#141010"))
        iris_c = hex_rgb(ch.get("eyes", {}).get("iris_color", "#c8341f"))
        skin = (250, 232, 214)
        line_w = max(2, int(SS * 2.2))
        rim_c = hex_rgb(self.p["rim_color"])

        # pose timing
        bp = ((beat_i + ease_in_out(p)) / max(1, beat_n)) % 1.0
        swing = math.sin(bp * math.pi * 2)
        breathe = math.sin(p * math.pi * 2) * h * 0.005
        motion = float(self.shot.get("motion", 0.6))
        lean = swing * h * 0.02 * motion
        swing_leg = swing * h * 0.05 * motion

        # proportions (head = 1/7.5 of height)
        head_r = h * 0.066
        head_cy = feet - h * 0.93 + breathe
        neck_y = head_cy + head_r * 1.15
        sh_y = feet - h * 0.80 + breathe
        sh_w = h * 0.083
        waist_y = feet - h * 0.60
        waist_w = h * 0.050
        hip_y = feet - h * 0.50
        knee_y = feet - h * 0.26
        hem_y = feet - h * 0.30

        body = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(body)
        X = lambda x: cx + x  # noqa: E731

        # ---------- hair behind the shoulders (style varies per cast slot)
        hstyle = ch.get("hair", {}).get("style") or ("long_layer", "short_spiky", "twin_tails", "ponytail")[slot % 4]
        if hstyle in ("long_layer", "ponytail"):
            polygon(d, [(X(-head_r * 1.0), head_cy - head_r * 0.5), (X(head_r * 1.0), head_cy - head_r * 0.5),
                        (X(head_r * 1.55), feet - h * 0.55), (X(head_r * 0.35), feet - h * 0.48),
                        (X(-head_r * 1.5), feet - h * 0.56)], fill=rgba(shade(hair_c, 0.8), 250),
                    outline=rgba(shade(hair_c, 0.3), 255), width=line_w)
        elif hstyle == "twin_tails":
            for sgn in (-1, 1):
                tx = X(sgn * head_r * 1.35)
                sway = math.sin(p * 3.0 + slot + sgn) * h * 0.012
                polygon(d, [(tx - head_r * 0.3, head_cy - head_r * 0.3), (tx + head_r * 0.45, head_cy - head_r * 0.1),
                            (tx + head_r * 0.55 + sway, feet - h * 0.52), (tx - head_r * 0.25 + sway, feet - h * 0.50)],
                        fill=rgba(shade(hair_c, 0.85), 250), outline=rgba(shade(hair_c, 0.3), 255), width=line_w)

        # ---------- legs
        leg_c = shade(light, 0.62)
        for sgn in (-1, 1):
            kx = X(sgn * waist_w * 0.55)
            fx = X(sgn * waist_w * 0.55 + sgn * swing_leg + facing * swing_leg * 0.4)
            polygon(d, [(kx - h * 0.024, hip_y), (kx + h * 0.024, hip_y),
                        (fx + h * 0.020, feet), (fx - h * 0.022, feet)],
                    fill=rgba(leg_c, 255), outline=rgba(shade(leg_c, 0.35), 255), width=line_w)
            # boot
            polygon(d, [(fx - h * 0.026, feet - h * 0.045), (fx + h * 0.026, feet - h * 0.045),
                        (fx + h * 0.032 + facing * h * 0.012, feet), (fx - h * 0.026, feet)],
                    fill=rgba(shade(base, 0.5), 255), outline=rgba((10, 8, 8), 255), width=line_w)

        # ---------- haori coat (open, flaring behind)
        wind = math.sin(p * 3.4 + slot * 1.7) * h * 0.012 * (0.5 + motion)
        coat = [
            (X(-sh_w * 1.02), sh_y - h * 0.005),
            (X(-sh_w * 1.10), waist_y),
            (X(-h * 0.112 + wind), hem_y),
            (X(-waist_w * 0.9), hem_y + h * 0.012),
            (X(waist_w * 0.6), hem_y),
            (X(h * 0.108 + wind * 0.7), hem_y - h * 0.005),
            (X(sh_w * 1.08), waist_y),
            (X(sh_w * 1.02), sh_y - h * 0.005),
        ]
        polygon(d, coat, fill=rgba(mix(base, (255, 255, 255), 0.06), 250),
                outline=rgba(shade(base, 0.28), 255), width=line_w)
        # coat pattern: cloud/checker bands for the Demon Slayer read
        for k in range(3):
            yy = sh_y + (hem_y - sh_y) * (0.28 + k * 0.22)
            d.line([(X(-h * 0.10 + wind * 0.3 + k * 0.002 * h), yy), (X(h * 0.10 + wind * 0.3), yy)],
                   fill=rgba(shade(base, 0.72), 200), width=max(2, int(h * 0.006)))

        # ---------- torso + uniform
        polygon(d, [(X(-sh_w * 0.92), sh_y), (X(sh_w * 0.92), sh_y),
                    (X(waist_w * 1.0), waist_y), (X(waist_w * 1.0), hip_y), (X(-waist_w * 1.0), hip_y),
                    (X(-waist_w * 1.0), waist_y)],
                fill=rgba(shade(base, 0.85), 255), outline=rgba(shade(base, 0.25), 255), width=line_w)
        # white collar V
        polygon(d, [(X(-sh_w * 0.42), sh_y - h * 0.002), (X(0), sh_y + h * 0.10), (X(sh_w * 0.42), sh_y - h * 0.002),
                    (X(sh_w * 0.16), sh_y - h * 0.012), (X(-sh_w * 0.16), sh_y - h * 0.012)],
                fill=rgba(mix(light, base, 0.25), 255), outline=rgba(shade(light, 0.45), 255), width=line_w)
        # obi belt
        d.rectangle([X(-waist_w * 1.05), waist_y - h * 0.028, X(waist_w * 1.05), waist_y + h * 0.004],
                    fill=rgba(accent, 255), outline=rgba(shade(accent, 0.4), 255), width=line_w)

        # ---------- arms
        for sgn in (-1, 1):
            ax = X(sgn * sh_w * 0.86)
            ay = sh_y + h * 0.012
            hand_x = X(sgn * sh_w * 1.16 + facing * swing * h * 0.015)
            hand_y = waist_y + h * 0.10 - (h * 0.10 if sgn == facing else 0)
            d.line([(ax, ay), (hand_x, hand_y)], fill=rgba(shade(base, 0.9), 255), width=max(3, int(h * 0.038)))
            ellipse(d, (hand_x - h * 0.019, hand_y - h * 0.019, hand_x + h * 0.019, hand_y + h * 0.019),
                    fill=rgba(mix(skin, base, 0.25), 255), outline=rgba(shade(base, 0.3), 255), width=line_w)
            if sgn == facing and ch.get("sword", {}).get("present"):
                ang = math.radians(28 + bp * 70) * facing
                sl = h * 0.52
                tipx, tipy = hand_x + math.cos(ang) * sl * facing, hand_y - math.sin(ang) * sl
                d.line([(hand_x, hand_y), (tipx, tipy)], fill=rgba((235, 240, 245), 255), width=max(3, int(h * 0.011)))
                d.line([(hand_x, hand_y), (tipx, tipy)], fill=rgba(rim_c, 110), width=max(2, int(h * 0.004)))
                ellipse(d, (hand_x - h * 0.022, hand_y - h * 0.008, hand_x + h * 0.022, hand_y + h * 0.008),
                        fill=rgba(hex_rgb(ch.get("sword", {}).get("guard_color", "#c9a227")), 255),
                        outline=rgba((40, 30, 10), 255), width=line_w)

        # ---------- neck + head
        d.rectangle([X(-head_r * 0.28), neck_y - head_r * 0.2, X(head_r * 0.28), sh_y + h * 0.01], fill=rgba(shade(skin, 0.9), 255))
        ellipse(d, (X(-head_r * 0.96), head_cy - head_r * 1.10, X(head_r * 0.96), head_cy + head_r * 1.05),
                fill=rgba(skin, 255), outline=rgba((60, 42, 40), 255), width=line_w)
        # jaw taper
        polygon(d, [(X(-head_r * 0.7), head_cy + head_r * 0.5), (X(0), head_cy + head_r * 1.18), (X(head_r * 0.7), head_cy + head_r * 0.5)],
                fill=rgba(shade(skin, 0.93), 255))
        # hair cap + bangs (spiky / soft / side-part variants)
        if hstyle == "short_spiky":
            cap = [(X(-head_r * 1.05), head_cy - head_r * 0.15), (X(-head_r * 0.9), head_cy - head_r * 0.95),
                   (X(-head_r * 0.4), head_cy - head_r * 1.45), (X(head_r * 0.1), head_cy - head_r * 1.1),
                   (X(head_r * 0.55), head_cy - head_r * 1.5), (X(head_r * 0.95), head_cy - head_r * 0.9),
                   (X(head_r * 1.12), head_cy - head_r * 0.1), (X(head_r * 0.5), head_cy - head_r * 0.42),
                   (X(0), head_cy + head_r * 0.05), (X(-head_r * 0.55), head_cy - head_r * 0.3)]
        else:
            cap = [(X(-head_r * 1.02), head_cy - head_r * 0.25), (X(-head_r * 0.65), head_cy - head_r * 1.22),
                   (X(head_r * 0.55), head_cy - head_r * 1.28), (X(head_r * 1.05), head_cy - head_r * 0.20),
                   (X(head_r * 0.62), head_cy - head_r * 0.30), (X(head_r * 0.18), head_cy + head_r * 0.02),
                   (X(-head_r * 0.2), head_cy - head_r * 0.28), (X(-head_r * 0.62), head_cy + head_r * 0.06)]
        polygon(d, cap, fill=rgba(hair_c, 255), outline=rgba(shade(hair_c, 0.3), 255), width=line_w)
        # eyes
        for sgn in (-1, 1):
            ex = X(sgn * head_r * 0.40 + facing * head_r * 0.10)
            ey = head_cy - head_r * 0.02
            ew, eh = head_r * 0.26, head_r * 0.15
            ellipse(d, (ex - ew, ey - eh, ex + ew, ey + eh), fill=rgba(mix(iris_c, (255, 255, 255), 0.2), 255),
                    outline=rgba((36, 22, 22), 255), width=line_w)
            if ch.get("eyes", {}).get("pupil_shape") == "slit":
                d.line([(ex, ey - eh * 0.85), (ex, ey + eh * 0.85)], fill=rgba((12, 8, 8), 255), width=max(2, int(eh * 0.55)))
            else:
                ellipse(d, (ex - eh * 0.6, ey - eh * 0.6, ex + eh * 0.6, ey + eh * 0.6), fill=rgba((12, 8, 8), 255))
            ellipse(d, (ex - ew * 0.7, ey - eh * 0.55, ex - ew * 0.35, ey - eh * 0.15), fill=rgba((255, 255, 255), 235))
        # cel shadow across the face (unlit half) + blush
        fsh = Image.new("L", (W, H), 0)
        fsd = ImageDraw.Draw(fsh)
        fx0, fx1 = sorted([X(facing * head_r * 0.1), X(facing * head_r * 1.4)])
        fsd.rectangle([fx0, head_cy - head_r * 1.4, fx1, head_cy + head_r * 1.4], fill=70)
        face_mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(face_mask).ellipse((X(-head_r * 0.96), head_cy - head_r * 1.10, X(head_r * 0.96), head_cy + head_r * 1.05), fill=255)
        body_shadow = Image.new("RGBA", (W, H), rgba(shade(skin, 0.72), 255))
        body_shadow.putalpha(Image.composite(fsh, Image.new("L", (W, H), 0), face_mask))
        body = Image.alpha_composite(body, body_shadow)
        # brow + mouth line
        d.line([(X(-head_r * 0.62), head_cy - head_r * 0.34), (X(-head_r * 0.18), head_cy - head_r * 0.42)],
               fill=rgba(shade(hair_c, 0.7), 255), width=max(2, line_w - 1))
        d.line([(X(head_r * 0.18), head_cy - head_r * 0.42), (X(head_r * 0.62), head_cy - head_r * 0.34)],
               fill=rgba(shade(hair_c, 0.7), 255), width=max(2, line_w - 1))
        d.line([(X(-head_r * 0.16), head_cy + head_r * 0.55), (X(head_r * 0.16), head_cy + head_r * 0.55)],
               fill=rgba((120, 70, 70), 220), width=max(2, line_w - 1))

        # ---------- cel shadow, masked by the body silhouette
        shadow = Image.new("L", (W, H), 0)
        sd = ImageDraw.Draw(shadow)
        shx0, shx1 = sorted([X(facing * h * 0.012), X(facing * h * 0.35)])
        sd.rectangle([shx0, 0, shx1, H], fill=230 if self.p["cel_steps"] <= 3 else 160)
        body_alpha = body.split()[-1]
        shadow_patch = Image.composite(
            Image.new("RGBA", (W, H), rgba(shade(base, 0.52), 255)),
            Image.new("RGBA", (W, H), (0, 0, 0, 0)),
            Image.composite(shadow, Image.new("L", (W, H), 0), body_alpha).point(lambda v: int(v * 0.72)),
        )
        body = Image.alpha_composite(body, shadow_patch)
        # key light wash from the moon side of the frame (kept subtle & cel-flat)
        keydir = 1 if cx > W * 0.5 else -1
        wash = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        wd = ImageDraw.Draw(wash)
        wx0, wx1 = sorted([X(keydir * -h * 1.2), X(keydir * h * 1.2)])
        wd.rectangle([wx0, sh_y, wx1, feet], fill=rgba(mix(light, self.pal[3], 0.35), 22))
        body = Image.alpha_composite(body, Image.composite(wash, Image.new("RGBA", (W, H), (0, 0, 0, 0)), body_alpha.point(lambda v: int(v * 0.5))))
        d = ImageDraw.Draw(body)
        d.line([(X(keydir * sh_w * 1.05), sh_y), (X(keydir * h * 0.105), hem_y)],
               fill=rgba(mix(light, rim_c, 0.4), 150), width=max(2, line_w))

        # ---------- composite the actor on its own bounding box (fast + clean rim)
        a = body.split()[-1]
        bb = a.getbbox()
        if not bb:
            return layer, (cx, feet - h * 0.5, h)
        pad = max(SS * 10, int(h * 0.10))
        x0 = max(0, bb[0] - pad); y0 = max(0, bb[1] - pad)
        x1 = min(W, bb[2] + pad); y1 = min(H, bb[3] + pad)
        bw, bh = x1 - x0, y1 - y0
        alpha_c = a.crop((x0, y0, x1, y1))
        body_c = body.crop((x0, y0, x1, y1))

        # rim: tinted silhouette, offset away from the light side, blurred, placed behind
        rim = Image.new("RGBA", (bw, bh), rgba(rim_c, 255))
        rim.putalpha(alpha_c.point(lambda v: int(v * 0.9)))
        ox, oy = -facing * SS * 4, -SS * 4
        rim = rim.transform((bw, bh), Image.AFFINE, (1, 0, -ox, 0, 1, -oy), resample=Image.BILINEAR)
        rim = rim.filter(ImageFilter.BoxBlur(max(2, SS * 2)))
        comp = Image.alpha_composite(rim, body_c)

        # aura behind the actor (additive, bounded to the patch)
        patch = layer.crop((x0, y0, x1, y1))
        patch = add_glow(patch, (cx - x0, feet - h * 0.55 - y0), h * 0.55, mix(rim_c, accent, 0.4), 0.22 + 0.18 * p)
        patch = Image.alpha_composite(patch, comp)
        # eye glow, additive on top
        if ch.get("eyes", {}).get("glow", 0) > 0.05:
            for sgn in (-1, 1):
                ex = cx + sgn * head_r * 0.40 + facing * head_r * 0.10
                patch = add_glow(patch, (ex - x0, head_cy - head_r * 0.02 - y0), head_r * 0.55,
                                 iris_c, 0.22 * ch["eyes"]["glow"])
        layer.paste(patch, (x0, y0))
        return layer, (cx, feet - h * 0.5, h)

    # --------------------------------------------------------------- fx layer
    def _fx(self, layer: Image.Image, cam, p: float, beat_i: int, beat_n: int, actors) -> Image.Image:
        W, H = self.W, self.H
        fx = self.p.get("fx", "")
        rng = random.Random(self.seed * 7 + beat_i * 131 + int(p * 1000))
        out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(out)

        # ambient particles
        if fx in ("petals", "petals_embers", "snow", "flame_water", "sparks_speedlines", "dust_sparks", "lanterns_bokeh"):
            count = 80 if fx != "snow" else 95
            for i in range(count):
                px = ((rng.random() + p * (0.35 + rng.random() * 0.4)) % 1.0) * W
                py = ((rng.random() + p * (0.5 + rng.random() * 0.9)) % 1.0) * H
                depth = rng.random()
                size = (0.8 + depth * 2.6) * SS
                if fx == "snow":
                    col, a = (255, 255, 255), 150 + int(80 * depth)
                elif fx in ("petals", "petals_embers"):
                    col, a = mix(self.pal[3], self.pal[4], rng.random()), 170
                else:
                    col, a = mix(self.pal[4], self.pal[5], rng.random()), 150 + int(100 * depth)
                ellipse(d, (px - size, py - size, px + size, py + size), fill=rgba(col, a))

        # impact frames / slash arcs on the strongest beat
        if self.shot.get("action") in ("duel", "flame_breath", "water_form") and beat_i % 3 == 1:
            k = math.sin(min(1.0, p * 3.2) * math.pi)
            if k > 0.05:
                cx, cy, h = actors[len(actors) // 2] if actors else (W * 0.5, H * 0.5, H * 0.4)
                rad = h * (0.9 + 0.5 * k)
                col = mix(self.p["pal"][4] if "pal" in self.p else self.pal[4], (255, 255, 255), 0.35)
                d.arc([cx - rad, cy - rad * 0.75, cx + rad, cy + rad * 0.75], start=200, end=340,
                      fill=rgba(col, int(210 * k)), width=max(2, int(SS * 7 * k)))
                for i in range(14):  # radial speed lines
                    a0 = math.radians(200 + i * 10)
                    r0, r1 = rad * 0.96, rad * 1.35
                    d.line([(cx + math.cos(a0) * r0, cy + math.sin(a0) * r0 * 0.75),
                            (cx + math.cos(a0) * r1, cy + math.sin(a0) * r1 * 0.75)],
                           fill=rgba(col, int(120 * k)), width=max(1, int(SS * 2)))

        if fx in ("fire_streak", "flame_water") and self.shot.get("action") == "flame_breath":
            # A directional breath jet: tapered cone with a white-hot core,
            # layered flame tongues and ember sparks. Anchored on the caster's head.
            k = min(1.0, p * 2.6)
            if actors:
                ax, ay, ah = actors[0]
            else:
                ax, ay, ah = W * 0.28, H * 0.52, H * 0.40
            head_y = ay - ah * 0.45
            direction = 1.0
            reach = ah * (1.15 + 0.55 * k)
            core_end = (ax + direction * reach, head_y - ah * 0.05)
            # Flame tongues built as *additive light*: three intensity masks
            # (body / mid / core) are summed into the frame, so overlapping
            # tongues brighten instead of tiling into grey bands.
            masks = {"body": Image.new("L", (W, H), 0), "mid": Image.new("L", (W, H), 0), "core": Image.new("L", (W, H), 0)}
            md = {k: ImageDraw.Draw(v) for k, v in masks.items()}
            tongues = 34
            for i in range(tongues):
                t = (i / tongues) ** 0.75 + 0.03
                x = ax + direction * reach * t
                spread = ah * (0.03 + 0.20 * t)
                swirl = math.sin(t * 6.5 - p * 24.0 + i * 0.7) * spread * 0.75
                y = head_y + swirl
                r = spread * (0.55 + 0.45 * math.sin(t * 3.6 + p * 9.0))
                md["body"].ellipse((x - r * 1.7, y - r * 1.05, x + r * 1.7, y + r * 1.05), fill=int(210 * (1 - t * 0.55) * k))
                md["mid"].ellipse((x - r * 1.05, y - r * 0.62, x + r * 1.05, y + r * 0.62), fill=int(230 * (1 - t * 0.65) * k))
                md["core"].ellipse((x - r * 0.45, y - r * 0.26, x + r * 0.45, y + r * 0.26), fill=int(255 * (1 - t * 0.8) * k))
            arr = np.zeros((H, W, 3), dtype=np.float32)
            # Heat ramp: deep orange body → amber mid → *pale gold* core. The core
            # must never be pure white or the jet reads as a marshmallow, and the
            # additive light is capped near white so it cannot clip the scene.
            heat = {
                "body": np.array((255, 78, 20), dtype=np.float32),
                "mid": np.array((255, 138, 34), dtype=np.float32),
                "core": np.array((255, 214, 132), dtype=np.float32),
            }
            gain = {"body": 0.72, "mid": 0.80, "core": 0.92}
            for key in ("body", "mid", "core"):
                m = np.asarray(masks[key], dtype=np.float32)[..., None] / 255.0
                arr = arr + m * heat[key] * gain[key]
            # soft heat bloom around the jet (also warm, never neutral white)
            blur_src = np.clip(np.asarray(masks["body"], dtype=np.float32) / 255.0, 0, 1)
            blur_img = Image.fromarray((blur_src * 255).astype(np.uint8), "L").filter(ImageFilter.BoxBlur(SS * 6))
            bm = np.asarray(blur_img, dtype=np.float32)[..., None] / 255.0
            arr = arr + bm * np.array((255, 110, 40), dtype=np.float32) * 0.42
            arr = np.clip(arr, 0, 246)  # keep headroom for the grade
            # additively light the *scene* (not the FX layer) — set in render_frame
            self._flame_add = arr
            d = ImageDraw.Draw(out)
            # ember sparks thrown along the jet
            for i in range(26):
                t = rng.random()
                ex = ax + direction * reach * t * (0.6 + 0.6 * rng.random())
                ey = head_y + (rng.random() - 0.5) * ah * (0.10 + 0.28 * t)
                r = ah * (0.004 + 0.010 * rng.random())
                ellipse(d, (ex - r, ey - r, ex + r, ey + r),
                        fill=rgba(mix(self.pal[4], self.pal[5], rng.random()), int(190 * k)))
            # heat haze in front of the jet
            out = add_glow(out, core_end, ah * 0.55, mix(self.pal[4], self.pal[5], 0.4), 0.45 * k)
            d = ImageDraw.Draw(out)

        out = out.filter(ImageFilter.BoxBlur(max(1, SS)))
        return Image.alpha_composite(layer, out)

    # ------------------------------------------------------------- post stack
    def _post(self, img: Image.Image, p: float, frame_idx: int) -> Image.Image:
        W, H = img.size
        arr = np.asarray(img.convert("RGB"), dtype=np.float32)

        # bloom (screen blend of a blurred highlight pass)
        if self.p.get("bloom"):
            lum = arr.max(axis=2)
            mask = np.clip((lum - 165) / 90.0, 0, 1)[..., None]
            hi = (arr * mask).astype(np.uint8)
            blurred = np.asarray(Image.fromarray(hi).filter(ImageFilter.GaussianBlur(H * 0.012)), dtype=np.float32)
            arr = 255 - (255 - arr) * (255 - blurred * self.p["bloom"] * 1.6) / 255.0

        # filmic contrast + saturation (the "Demon Slayer" grade)
        exposure = 2 ** float(self.p.get("exposure", 0.0))
        arr = np.clip(arr * exposure, 0, 255) / 255.0
        arr = arr * 1.06 - 0.03
        lum = (arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114)[..., None]
        arr = np.clip(lum + (arr - lum) * 1.12, 0, 1)
        # S-curve
        arr = np.clip(arr, 0, 1)
        arr = arr * arr * (3 - 2 * arr) * 0.35 + arr * 0.65

        # chromatic aberration at the frame edges
        ca = float(self.p.get("chromatic_aberration", 0.001))
        if ca > 0:
            shift = ca * W
            r = np.roll(arr[..., 0], int(shift), axis=1)
            b = np.roll(arr[..., 2], -int(shift), axis=1)
            arr = np.stack([r, arr[..., 1], b], axis=-1)

        # vignette (cached per size)
        if getattr(self, "_vig", None) is None or self._vig.shape[:2] != (H, W):
            yy, xx = np.mgrid[0:H, 0:W]
            r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
            self._vig = np.clip(1.0 - 0.36 * np.clip(r - 0.55, 0, None) ** 1.4, 0, 1)[..., None].astype(np.float32)
        arr = arr * self._vig

        # grain (animated)
        gr = float(self.p.get("grain", 0.04))
        if gr > 0:
            rng = np.random.default_rng((self.seed * 100003 + frame_idx) & 0xFFFFFFFF)
            noise = rng.normal(0, gr * 46, (H, W, 1))
            arr = arr + noise / 255.0

        arr = np.clip(arr, 0, 1) * 255
        out = Image.fromarray(arr.astype(np.uint8), "RGB")

        # letterbox for cinematic aspect
        if self.project.get("style", {}).get("letterbox", True) and self.out_h / self.out_w > 0.42:
            bar = int(out.size[1] * 0.055)
            dd = ImageDraw.Draw(out)
            dd.rectangle([0, 0, out.size[0], bar], fill=(4, 4, 6))
            dd.rectangle([0, out.size[1] - bar, out.size[0], out.size[1]], fill=(4, 4, 6))
        return out

    # ------------------------------------------------------------------- main
    def render_frame(self, frame_idx: int, total: int) -> Image.Image:
        p = frame_idx / max(1, total - 1)
        cam = self._camera(p)
        beat_n = max(1, int(total / 24))
        beat_i = min(beat_n - 1, int(p * beat_n))
        img = self._background(cam, p, beat_i, beat_n)

        actors = []
        cast = self.cast
        _, _, focus_cast = self._framing()
        if focus_cast and cast:
            speaker = (self.shot.get("dialogue") or {}).get("speaker")
            lead = next((c for c in cast if c["id"] == speaker), None) or cast[0]
            cast = [lead]
        slots = len(cast)
        for i, ch in enumerate(cast):
            img, anchor = self._draw_actor(img, ch, i, slots, p, beat_i, beat_n, self.shot.get("action", "duel"))
            actors.append(anchor)
        # (actor drawing composites onto img already)
        img = self._fx(img, cam, p, beat_i, beat_n, actors)
        if getattr(self, "_flame_add", None) is not None:
            base = np.asarray(img.convert("RGB"), dtype=np.float32)
            lit = base + self._flame_add
            # Soft-knee the additive light: values above 0.86 are compressed toward
            # 1.0 instead of being clipped, so the scene keeps its gradients.
            over = np.maximum(lit - 220.0, 0.0)
            lit = np.where(lit > 220.0, 220.0 + over / (1.0 + over / 70.0), lit)
            img = Image.fromarray(np.clip(lit, 0, 255).astype(np.uint8), "RGB").convert("RGBA")
            self._flame_add = None
        img = self._camera_crop(img.convert("RGB"), cam)
        return self._post(img, p, frame_idx)

    def render(self, progress=None) -> dict[str, Any]:
        import subprocess
        import imageio_ffmpeg

        total = int(self.shot.get("frames", 48))
        fps = int(self.shot.get("fps", 24))
        frames_dir = self.out_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        for old in frames_dir.glob("*.png"):
            old.unlink()

        poster = None
        for i in range(total):
            frame = self.render_frame(i, total)
            frame.save(frames_dir / f"{i:05d}.png")
            if i == int(total * 0.42):
                poster = self.out_dir / "poster.png"
                frame.save(poster)
            if progress and i % 6 == 0:
                progress(i / total, f"frame {i}/{total}")

        if poster is None:
            poster = self.out_dir / "poster.png"
            self.render_frame(int(total * 0.42), total).save(poster)

        mp4 = self.out_dir / "shot.mp4"
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [
            ffmpeg, "-y", "-loglevel", "error",
            "-framerate", str(fps), "-i", str(frames_dir / "%05d.png"),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17",
            "-preset", "medium", "-movflags", "+faststart", str(mp4),
        ]
        subprocess.run(cmd, check=True)
        return {
            "renderer": "aniforge_preview",
            "width": self.out_w,
            "height": self.out_h,
            "fps": fps,
            "frames": total,
            "duration_s": round(total / fps, 3),
            "video": str(mp4),
            "poster": str(poster),
            "style": self.project["style"].get("preset"),
            "camera": self.shot.get("camera", {}).get("move"),
        }
