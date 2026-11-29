"""3D fight scene renderer — the replacement for the 2.5D cut-out fight shots.

One shot = an arena (ground, fog, backdrop) + two rigged fighters playing an
authored choreography + a camera that behaves like a fight camera (handheld,
impact pushes, speed ramps) + FX (slash arcs, sparks, impact frames, dust) +
cel shading + ink + the frame-level enhancement stack.

Everything is deterministic from a seed, so a shot can be re-rendered or farmed
out to Kaggle and produce identical frames.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .enhance import EnhanceSettings, enhance
from .fight import MOVES, Move, apply_move, build_katana, facing_matrix, resolve_bone
from .gltf import Model
from .meshopt import load_decimated
from .raster import (Camera, CelStyle, DepthFog, GBuffer, Light, animation_overrides,
                     ink_outline, rasterize, shade, skinned_vertices, world_matrices)

ASSET_ROOT = Path(__file__).resolve().parents[2] / "assets"


# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------
@dataclass
class Fighter:
    model_path: Path
    name: str
    # placement in the arena
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    yaw: float = 0.0
    scale: float = 1.0
    move: str = "slash_combo"
    move_offset: float = 0.0        # 0..1 phase offset (so both are not in sync)
    base_clip: str = "idle"
    tint: tuple[float, float, float] | None = None
    recolor_to: tuple[float, float, float] | None = None
    sword: bool = True
    flat_shade: bool | None = None      # None = تلقائي حسب نوع المادة
    sword_glow: float = 0.0
    # root motion: without it the two fighters stand still and trade poses at a
    # distance, which never reads as a fight. `advance` closes the gap over the
    # shot; `lunge` is a forward burst (start, distance, sharpness).
    advance: float = 0.0
    lunge: tuple[float, float, float] | None = None
    decimate_grid: float = 0.0        # 0 = full detail (cached copies at 0.02 are 1.5x faster)


@dataclass
class SceneConfig:
    width: int = 960
    height: int = 540
    fps: int = 24
    frames: int = 60
    seed: int = 7
    background: tuple[float, float, float] = (0.045, 0.06, 0.10)
    fog: DepthFog = field(default_factory=lambda: DepthFog(color=np.array([0.030, 0.041, 0.068]),
                                                          near=4.0, far=15.0, strength=1.0))
    light: Light = field(default_factory=lambda: Light(
        direction=np.array([0.38, -0.72, -0.58]), intensity=1.05,
        ambient=np.array([0.30, 0.36, 0.52])))
    rim_light: Light | None = field(default_factory=lambda: Light(
        direction=np.array([-0.7, -0.25, 0.7]), intensity=0.85,
        color=np.array([0.55, 0.78, 1.0]), ambient=np.array([0.0, 0.0, 0.0])))
    # anime palette: three hard bands — cool shadow, mid tone, warm key light.
    # أسلوب مسطّح لنماذج الأنمي المرسومة (MToon): بلا شرائط، الظل خفيف جداً
    cel_flat: CelStyle = field(default_factory=lambda: CelStyle(
        ramp=(0.97, 1.0),
        bands=(np.array([0.66, 0.70, 0.84]), np.array([0.94, 0.93, 0.92])),
        rim=0.10, spec=0.02))
    cel: CelStyle = field(default_factory=lambda: CelStyle(
        ramp=(0.28, 0.60, 0.99),
        bands=(np.array([0.26, 0.34, 0.62]), np.array([0.66, 0.73, 0.92]), np.array([1.12, 1.09, 1.02])),
        rim=0.55, spec=0.16))
    camera_dist: float = 4.8
    camera_height: float = 1.30
    handheld: float = 0.035
    dolly: float = 1.2              # push-in amount over the shot
    orbit: float = 14.0             # degrees of arc
    # موضع القمر في الكادر: تكراره في كل لقطة يجعل الحلقة تبدو لقطة واحدة طويلة
    fov: float = 38.0                # لقطة قريبة = عدسة أطول، لا مسافة أقصر
    aim_y: float = 1.22             # ارتفاع نقطة التصويب: بلقطة قريبة تُرفع للرأس
    moon_x: float = 0.80
    moon_y: float = 0.14
    shake_on_impact: float = 0.05
    # hit stop: أنمي قتالي بلا توقف عند الضربة يبدو سلساً بلا وزن. عند لحظة
    # الاصطدام يتباطأ الزمن إلى 15% لبضعة إطارات ثم يعود — هذا ما يجعل الضربة
    # تُحسّ. القيمة = عدد الإطارات التقريبي للتوقف (0 = معطّل).
    hit_stop_frames: float = 2.0
    enhance: EnhanceSettings | None = None


# ---------------------------------------------------------------------------
# stone floor texture
# ---------------------------------------------------------------------------
_STONE: np.ndarray | None = None


def stone_texture(size: int = 256, tiles: int = 4) -> np.ndarray:
    """Procedural flagstone: irregular slab grid, per-slab tone, cracks, wear.

    A flat-coloured ground is the clearest tell of a test render — the eye reads
    the whole lower half as empty. This is 1 KB of maths instead of an asset.
    """
    global _STONE
    if _STONE is not None:
        return _STONE
    rng = np.random.default_rng(7)
    img = np.zeros((size, size, 3), np.float32)
    cell = size // tiles
    # per-slab tone (a 4x4 grid, each slab slightly different stone)
    tones = rng.uniform(0.55, 1.0, (tiles, tiles))
    for j in range(tiles):
        for i in range(tiles):
            x0, y0 = i * cell, j * cell
            x1, y1 = x0 + cell, y0 + cell
            base = np.array([0.30, 0.335, 0.42], np.float32) * tones[j, i]
            if (i + j) % 2:
                base *= 0.92
            img[y0:y1, x0:x1] = base
            # irregular corner chip so the grid is not mechanical
            ch = rng.integers(3, 8)
            img[y0:y0 + ch, x0:x0 + ch] *= rng.uniform(0.6, 0.85)
    # grain: per-pixel noise, then fine cracks along slab borders
    n = rng.normal(0, 0.045, (size, size, 1)).astype(np.float32)
    img = img * (1.0 + n)
    mortar = np.ones((size, size), np.float32)
    for k in range(tiles + 1):
        c = min(size - 1, k * cell)
        mortar[:, max(0, c - 1):c + 1] = 0.62
        mortar[max(0, c - 1):c + 1, :] = 0.62
    img *= mortar[..., None]
    # moss/wet patches: cooler, darker blotches (they catch the rim light)
    for _ in range(14):
        cx, cy = rng.integers(0, size, 2)
        r = rng.integers(6, 26)
        yy, xx = np.mgrid[0:size, 0:size]
        d = np.sqrt(((xx - cx) % size) ** 2 + ((yy - cy) % size) ** 2) / r
        img *= (1.0 - 0.20 * np.clip(1 - d, 0, 1) ** 2)[..., None]
    _STONE = np.clip(img, 0, 1).astype(np.float32)
    return _STONE


def recolor_texture(tex: np.ndarray, rgb: tuple[float, float, float]) -> np.ndarray:
    """Keep the texture's shading, replace its hue (anime palette swap)."""
    if tex is None:
        return None
    lum = np.asarray(tex, np.float32).mean(axis=2, keepdims=True)
    base = np.array(rgb, np.float32)[None, None, :]
    return np.clip(base * (0.30 + 1.25 * lum), 0, 1)


def arena_geometry(radius: float = 46.0, segments: int = 72) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Ground disc + set dressing (rocks, a torii gate, distant city blocks).

        Everything here is *silhouette* geometry: it is only ever seen against
        the sky, so it is cheap and still gives the camera move real parallax.
        """
        # الأرض شبكة قطبية لا قرصاً واحداً: أي مثلث يمتد خلف الكاميرا يُسقَط
        # كاملاً في المخزّن، فالأرض القريبة تختفي ويبقى شريط بعيد فقط.
        rings = 22
        ang = np.linspace(0, 2 * math.pi, segments, endpoint=False)
        verts = [np.array([0.0, 0.0, 0.0])]
        radii = [radius * (k / rings) ** 2.0 for k in range(1, rings + 1)]
        for rr in radii:
            for a in ang:
                verts.append(np.array([math.cos(a) * rr, 0.0, math.sin(a) * rr]))
        tris = []
        for i in range(segments):                                   # centre fan
            tris.append([0, 1 + i, 1 + (i + 1) % segments])
        for k in range(rings - 1):
            inner = 1 + k * segments
            outer = 1 + (k + 1) * segments
            for i in range(segments):
                j = (i + 1) % segments
                tris.append([inner + i, outer + i, outer + j])
                tris.append([inner + i, outer + j, inner + j])
        n_ground = len(verts)

        def box(cx, y0, cz, w, h, d, rot=0.0):
            base = len(verts)
            ca, sa = math.cos(rot), math.sin(rot)
            corners = ((-w, -d), (w, -d), (w, d), (-w, d))
            for yy in (y0, y0 + h):
                for dx, dz in corners:
                    verts.append(np.array([cx + dx * ca - dz * sa, yy, cz + dx * sa + dz * ca]))
            for q in ((0, 1, 2), (0, 2, 3)):                       # bottom
                tris.append([base + q[0], base + q[1], base + q[2]])
            for q in ((4, 6, 5), (4, 7, 6)):                       # top
                tris.append([base + q[0], base + q[1], base + q[2]])
            for q in ((0, 4, 5), (0, 5, 1), (1, 5, 6), (1, 6, 2),
                      (2, 6, 7), (2, 7, 3), (3, 7, 4), (3, 4, 0)):
                tris.append([base + q[0], base + q[1], base + q[2]])

        # --- distant city blocks (parallax at the horizon) -----------------
        for k in range(11):
            a = -0.62 + k * 0.115
            box(math.cos(a) * 17.0, 0.0, math.sin(a) * 17.0,
                0.55 + 0.25 * math.sin(k * 2.1), 2.2 + 1.6 * math.sin(k * 1.7) ** 2,
                0.55, rot=a)
        # --- torii gate behind the fighters --------------------------------
        for side, xx in (("l", -2.35), ("r", 2.35)):
            box(xx, 0.0, -7.4, 0.20, 4.5, 0.20)          # pillars
        box(0.0, 4.35, -7.4, 3.05, 0.26, 0.26)           # top beam
        box(0.0, 3.55, -7.4, 2.55, 0.16, 0.16)           # second beam
        # --- low rocks at the frame edges (parallax, never blocking) --------
        for fx, fz, fw, fh in ((-5.2, 2.4, 0.42, 0.30), (5.4, 2.1, 0.38, 0.24),
                               (-4.6, 1.1, 0.30, 0.19), (4.9, 0.9, 0.26, 0.16)):
            box(fx, 0.0, fz, fw, fh, fw * 0.8, rot=fx * 0.2)
        # --- foreground rocks ---------------------------------------------
        rng = math.sin(3.0)
        for k in range(7):
            a = -1.25 + k * 0.42
            rr = 7.0 + 1.4 * math.sin(k * 1.3)
            box(math.cos(a) * rr, 0.0, math.sin(a) * rr,
                0.30 + 0.16 * abs(math.sin(k * 2.7)), 0.22 + 0.30 * abs(math.cos(k * 1.9)),
                0.30 + 0.12 * abs(math.cos(k * 2.3)), rot=a)

        pos = np.array(verts, dtype=np.float64)
        idx = np.array(tris, dtype=np.int64)
        nrm = np.zeros_like(pos)
        nrm[:, 1] = 1.0
        # radial falloff baked into the albedo: lit stone near the fighters,
        # swallowed by fog at the edge. Without this the plate reads as a moon.
        rad = np.linalg.norm(pos[:, [0, 2]], axis=1)
        fade = np.clip(1.0 - rad / radius, 0.0, 1.0)[:, None] ** 1.4
        ground_col = np.array([0.105, 0.115, 0.150]) * fade + np.array([0.013, 0.016, 0.026])
        col = ground_col
        col[n_ground:] = np.array([0.030, 0.034, 0.050])   # set dressing: near black
        # flagstones: world-space planar UVs, one texture tile = 7 m of stone
        uvs = np.zeros((pos.shape[0], 2), np.float32)
        uvs[:, 0] = pos[:, 0] / 4.5
        uvs[:, 1] = pos[:, 2] / 4.5
        return pos, nrm, col, idx, uvs


# ---------------------------------------------------------------------------
# camera behaviour
# ---------------------------------------------------------------------------
def fight_camera(t: float, cfg: SceneConfig, impact: float,
                 target: np.ndarray | None = None) -> Camera:
    """Handheld fight camera: slow orbit + push-in + impact shake."""
    # Fight coverage: a low 3/4 side angle (never head-on, or the fighters stack).
    # Fighters stand on the X axis (x = ±spread), so the camera must look down
    # Z: eye near (0, h, +d). A small yaw gives the 3/4 anime angle without ever
    # lining the two fighters up one behind the other.
    ang = math.radians(-13 + cfg.orbit * (t - 0.5))
    dist = cfg.camera_dist * (1.0 - cfg.dolly * 0.18 * t)
    rng = random.Random(int(t * 1000) + cfg.seed)
    shake = cfg.shake_on_impact * impact
    jitter = np.array([rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1)]) * (cfg.handheld + shake)
    eye = np.array([math.sin(ang) * dist, cfg.camera_height, math.cos(ang) * dist]) + jitter
    aim = (np.array([0.0, cfg.aim_y, 0.0]) if target is None
           else np.asarray(target, float) + np.array([0.0, max(0.14, cfg.aim_y - 1.10), 0.0]))
    aim = aim + jitter * 0.4
    # keep the eye on the same side as the aim point so the framing never slides
    eye[0] += aim[0] * 0.55
    return Camera(eye=eye, target=aim, fov_deg=cfg.fov, width=cfg.width, height=cfg.height)


# ---------------------------------------------------------------------------
# FX (2D, after the 3D pass)
# ---------------------------------------------------------------------------
def draw_fx(img: Image.Image, fx_list: list[tuple[float, str, float]], p: float,
            seed: int, actors: list[tuple[float, float, float]]) -> Image.Image:
    """Slash arcs, sparks, impact frames and dust, composited on the shaded frame."""
    if not fx_list:
        return img
    W, H = img.size
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rng = random.Random(seed + int(p * 997))
    for (ft, kind, strength) in fx_list:
        # each effect lives for ~8 frames around its keyframe
        dt = p - ft
        if not (-0.02 <= dt <= 0.20):
            continue
        life = max(0.0, 1.0 - dt / 0.20)
        s = strength * life
        if s <= 0.02:
            continue
        cx = W * (0.5 + rng.uniform(-0.06, 0.06))
        cy = H * (0.46 + rng.uniform(-0.05, 0.05))
        if kind == "slash_arc":
            r = W * (0.22 + 0.30 * (1 - life))
            for i, (w_col, width) in enumerate((((255, 245, 225, 190), 7), ((255, 190, 120, 210), 4),
                                                ((255, 255, 255, 240), 2))):
                span = 78 + i * 6
                d.arc([cx - r, cy - r * 0.42, cx + r, cy + r * 0.42], start=196 - span / 2,
                      end=196 + span / 2, fill=w_col, width=max(1, int(width * s)))
        elif kind == "impact":
            # Anime impact frame: a bright core plus radial wedges. A filled disc
            # reads as a hole punched in the frame, so the wedges do the work.
            core = W * 0.028 * (0.35 + 0.65 * life)
            d.ellipse([cx - core, cy - core, cx + core, cy + core],
                      fill=(255, 255, 255, int(230 * s)))
            wedges = 14
            for i in range(wedges):
                a = 2 * math.pi * i / wedges + rng.uniform(-0.1, 0.1)
                r1 = W * (0.12 + 0.30 * (1 - life)) * (0.7 + 0.6 * rng.random())
                hw = 0.045 + rng.uniform(0, 0.03)
                pts = [(cx + math.cos(a - hw) * core, cy + math.sin(a - hw) * core),
                       (cx + math.cos(a) * r1, cy + math.sin(a) * r1),
                       (cx + math.cos(a + hw) * core, cy + math.sin(a + hw) * core)]
                d.polygon(pts, fill=(255, 250, 235, int(150 * s)))
            for i in range(20):
                a = rng.uniform(0, 2 * math.pi)
                r0 = core * 1.2
                r1 = r0 + W * 0.22 * rng.random() * (0.4 + life)
                d.line([cx + math.cos(a) * r0, cy + math.sin(a) * r0,
                        cx + math.cos(a) * r1, cy + math.sin(a) * r1],
                       fill=(255, 236, 200, int(210 * s)), width=max(1, int(2.5 * s)))
        elif kind == "sparks":
            for i in range(26):
                a = rng.uniform(-0.5, 0.5) + (0 if i % 2 else math.pi)
                speed = rng.uniform(0.4, 1.4)
                r0 = W * 0.5 + math.cos(a) * W * 0.06
                r1 = r0 + math.cos(a) * W * 0.20 * speed * (1 - life)
                y0 = cy + math.sin(a) * H * 0.05
                y1 = y0 + math.sin(a) * H * 0.16 * speed * (1 - life) + 0.10 * H * (1 - life) ** 2
                d.line([r0, y0, r1, y1], fill=(255, 214, 140, int(220 * s)), width=2)
        elif kind == "dust":
            for i in range(18):
                px = cx + rng.uniform(-0.18, 0.18) * W
                py = cy + H * (0.24 + rng.uniform(0, 0.12)) * (1 - life * 0.4)
                rr = W * (0.012 + 0.03 * rng.random()) * (1.4 - life)
                d.ellipse([px - rr, py - rr * 0.6, px + rr, py + rr * 0.6],
                          fill=(190, 196, 210, int(70 * s)))
        elif kind == "speed_lines":
            for i in range(24):
                y = H * (i / 24.0) + rng.uniform(-4, 4)
                x0 = rng.uniform(0, 0.25) * W
                d.line([x0, y, x0 + W * (0.35 + 0.5 * rng.random()), y],
                       fill=(255, 255, 255, int(90 * s)), width=max(1, int(2 * s)))
    layer = layer.filter(ImageFilter.GaussianBlur(1.1))
    return Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")


# ---------------------------------------------------------------------------
# renderer
# ---------------------------------------------------------------------------
class FightRenderer:
    def __init__(self, cfg: SceneConfig, fighters: list[Fighter],
                 moves: list[Move] | None = None) -> None:
        self.cfg = cfg
        self.fighters = fighters
        self.models: list[Model] = [
            load_decimated(f.model_path, grid=f.decimate_grid) if f.decimate_grid > 0
            else Model(f.model_path) for f in fighters]
        self.moves: list[Move] = moves or [MOVES[f.move] for f in fighters]
        self.arena = arena_geometry()
        self.base_clips = [m.find_animation(f.base_clip) or (m.animations[0] if m.animations else None)
                           for m, f in zip(self.models, fighters)]
        self.texture_cache: dict[tuple[int, int], list[Any]] = {}
        self._flat_cache: dict[int, bool] = {}
        self._char_mask = None
        self._bg = np.array(cfg.background, np.float32)

    # ------------------------------------------------------------------ util
    def _textures(self, fi: int) -> list[Any]:
        key = (fi, id(self.models[fi]), tuple(self.fighters[fi].recolor_to or ()))
        if key not in self.texture_cache:
            tex = [mt.base_texture for mt in self.models[fi].materials]
            recolor = self.fighters[fi].recolor_to
            if recolor is not None:
                # الألوان الرأسية لا تُرى فوق المنسّج: إعادة تلوين الطرف الآخر
                # يجب أن تحدث في المنسّج نفسه وإلا بدا المقاتلان متطابقين
                tex = [recolor_texture(t, recolor) if t is not None else None for t in tex]
            self.texture_cache[key] = tex
        return self.texture_cache[key]

    def _model_triangles(self, model: Model) -> np.ndarray:
        offs = np.cumsum([0] + [p.positions.shape[0] for p in model.primitives[:-1]])
        return np.concatenate([p.indices.reshape(-1, 3) + o for p, o in zip(model.primitives, offs)])

    def _fighter_root(self, fi: int, p: float) -> np.ndarray:
        """World position of a fighter at shot time `p` (advance + lunge).

        بلا حركة جذرية يقف المقاتلان في مكانهما ويتبادلان الأوضاع من بعيد،
        وهذا لا يُقرأ أبداً كقتال. هنا يتقدّمان ويتقاربان ثم يندفع أحدهما.
        """
        f = self.fighters[fi]
        pos = np.array(f.position, dtype=np.float64)
        if f.advance or f.lunge:
            to_centre = -pos.copy()
            to_centre[1] = 0.0
            n = np.linalg.norm(to_centre)
            if n > 1e-6:
                dirv = to_centre / n
                # ease-in-out: no teleporting, weight shift at both ends
                e = p * p * (3 - 2 * p)
                pos = pos + dirv * (f.advance * e)
                if f.lunge:
                    t0, dist, sharp = f.lunge
                    pulse = math.exp(-((p - t0) / max(1e-3, sharp)) ** 2)
                    pos = pos + dirv * (dist * pulse)
        return pos

    def _pose_fighter(self, fi: int, p: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        fighter = self.fighters[fi]
        model = self.models[fi]
        move = self.moves[fi]
        local_p = (p + fighter.move_offset) % 1.0
        overrides, root_offset = apply_move(
            model, move, local_p, base_clip=self.base_clips[fi],
            base_t=p * 2.2, base_weight=0.22)
        root_pos = self._fighter_root(fi, p)
        root = facing_matrix(fighter.yaw, root_pos, fighter.scale)
        if root_offset.any():
            root = root.copy()
            root[:3, 3] += root[:3, :3] @ root_offset
        mats = world_matrices(model, overrides, root_transform=root)
        pos, nrm, col, uvs, pids = skinned_vertices(model, mats)
        if fighter.recolor_to is not None:
            # keep the texture's shading detail, replace its hue: normalsed albedo
            # times a new base colour (anime-style palette swap between fighters)
            lum = col.mean(axis=1, keepdims=True)
            col = np.clip(np.array(fighter.recolor_to)[None, :] * (0.35 + 1.15 * lum), 0, 1)
        if fighter.tint is not None:
            col = col * np.array(fighter.tint)[None, :]
        # ---- katana: rigid geometry parented to the right hand -------------
        self._sword_geo = None
        if fighter.sword:
            hand = resolve_bone(model, "r_hand")
            if hand is not None:
                # Grip: the blade must continue the forearm line (a sword held at a
                # random angle reads as a feather). Take the forearm's Y axis and
                # build an orthonormal frame around it.
                fore = resolve_bone(model, "r_fore") or hand
                hand_m = mats[hand]
                y = hand_m[:3, 1] / (np.linalg.norm(hand_m[:3, 1]) or 1.0)
                up_ref = mats[fore][:3, 1]
                up_ref = up_ref / (np.linalg.norm(up_ref) or 1.0)
                if abs(np.dot(y, up_ref)) > 0.95:
                    up_ref = np.array([0.0, 0.0, 1.0])
                z = np.cross(y, up_ref)
                z /= (np.linalg.norm(z) or 1.0)
                x = np.cross(y, z)
                grip = np.eye(4)
                grip[:3, 0], grip[:3, 1], grip[:3, 2] = x, y, z
                grip[:3, 3] = hand_m[:3, 3]
                sp, sn, sc, st = build_katana(grip, glow=fighter.sword_glow)
                self._sword_geo = (sp, sn, sc, st)
        return pos, nrm, col, uvs, pids

    def _impact_strength(self, p: float) -> float:
        best = 0.0
        for move in self.moves:
            for (ft, kind, strength) in (move.fx or []):
                if kind in ("impact", "slash_arc") and abs(p - ft) < 0.05:
                    best = max(best, strength * (1 - abs(p - ft) / 0.05))
        return best

    # ----------------------------------------------------------------- sky
    def _sky(self, p: float) -> np.ndarray:
        """Painted night sky: zenith gradient, star field, horizon mist, moon.

        A fight shot lives or dies on its background: a flat fill makes even a
        good character read as a test render. This is one static bitmap cached
        per shot, so it costs nothing per frame beyond the pan.
        """
        cfg = self.cfg
        if getattr(self, "_sky_cache", None) is not None:
            return self._sky_cache
        W, H = cfg.width, cfg.height
        yy = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None, None]
        zenith = np.array([0.016, 0.022, 0.048], np.float32)
        horizon = np.array([0.115, 0.160, 0.255], np.float32)
        grad = zenith + (horizon - zenith) * (yy ** 2.2)
        bg = np.broadcast_to(grad, (H, W, 3)).copy()

        gy, gx = np.mgrid[0:H, 0:W].astype(np.float32)
        aspect = H / W
        mx, my = cfg.moon_x, cfg.moon_y
        r = np.sqrt((gx / W - mx) ** 2 + ((gy / H - my) * aspect) ** 2)
        # a small moon disc + a tight halo (a big gaussian reads as a floor plate)
        disc = np.clip((0.048 - r) / 0.005, 0, 1)
        halo = np.exp(-(r / 0.085) ** 2) * 0.22
        bg += (disc * 0.95 + halo)[..., None] * np.array([0.60, 0.64, 0.76], np.float32)

        # --- stars: sparse, size-graded, brighter away from the moon --------
        rng = random.Random(cfg.seed * 31 + 7)
        for _ in range(190):
            sx = rng.random(); sy = rng.random() * 0.62
            if (sx - mx) ** 2 + (sy - my) ** 2 < 0.035:
                continue
            b = rng.uniform(0.25, 0.95) * (1.0 - sy * 0.7)
            px, py = int(sx * W), int(sy * H)
            if 1 <= px < W - 1 and 1 <= py < H - 1:
                bg[py, px] += b
                if b > 0.7:                                  # cross flare
                    bg[py - 1, px] += b * 0.35
                    bg[py + 1, px] += b * 0.35
                    bg[py, px - 1] += b * 0.35
                    bg[py, px + 1] += b * 0.35

        # --- horizon mist: a soft luminous band where the ground meets sky ---
        band = np.exp(-(((yy[:, :, 0] - 0.545) / 0.075) ** 2))[..., None]
        bg += band * np.array([0.085, 0.105, 0.155], np.float32)
        self._sky_cache = np.clip(bg, 0, 4).astype(np.float32)
        return self._sky_cache

    def _contact_shadows(self, img: np.ndarray, cam: Camera, p: float) -> np.ndarray:
        """Soft ellipse under each fighter, projected on the ground plane.

        ظل التلامس هو أرخص إشارة عمق في الصورة: بدونه يبدو المقاتل ملصقاً على
        الأرض. يُرسم كإهليلج ناعم حول نقطة القدم، ويُضرب في الصورة (لا يُضاف).
        """
        cfg = self.cfg
        W, H = cfg.width, cfg.height
        layer = Image.new("L", (W, H), 0)
        draw = ImageDraw.Draw(layer)
        view, proj = cam.matrices()
        mvp = proj @ view

        def project(pt):
            v = np.array([pt[0], pt[1], pt[2], 1.0]) @ mvp.T
            if v[3] <= 1e-5:
                return None
            ndc = v[:3] / v[3]
            if ndc[2] > 1.0:
                return None
            return ((ndc[0] * 0.5 + 0.5) * W, (1.0 - (ndc[1] * 0.5 + 0.5)) * H)

        for fi in range(len(self.fighters)):
            root = self._fighter_root(fi, p)
            c = project(root)
            ex = project(root + np.array([0.62, 0.0, 0.0]))
            ez = project(root + np.array([0.0, 0.0, 0.62]))
            if c is None or ex is None or ez is None:
                continue
            rx = max(2.0, abs(ex[0] - c[0]) + abs(ez[0] - c[0]) * 0.4)
            ry = max(1.5, rx * 0.34)                     # foreshortened by the camera
            draw.ellipse([c[0] - rx, c[1] - ry, c[0] + rx, c[1] + ry], fill=150)
        blur = layer.filter(ImageFilter.GaussianBlur(max(1.5, W / 260)))
        alpha = np.asarray(blur, np.float32)[..., None] / 255.0 * 0.75
        return img * (1.0 - alpha)

    def _is_flat(self, fi: int) -> bool:
        """نموذج أنمي مرسوم؟ يُكتشف من المواد ما لم يفرضه المستخدم."""
        explicit = self.fighters[fi].flat_shade
        if explicit is not None:
            return explicit
        if fi not in self._flat_cache:
            self._flat_cache[fi] = bool(getattr(self.models[fi], "is_anime", False))
        return self._flat_cache[fi]

    def _stone(self) -> np.ndarray:
        if getattr(self, "_stone_cache", None) is None:
            self._stone_cache = stone_texture()
        return self._stone_cache

    def _vig(self) -> np.ndarray:
        """Cinematic vignette: darkens the corners so the eye lands on the fight."""
        cfg = self.cfg
        if getattr(self, "_vig_cache", None) is None:
            W, H = cfg.width, cfg.height
            gy, gx = np.mgrid[0:H, 0:W].astype(np.float32)
            nx = (gx / W - 0.5) * 2.0
            ny = (gy / H - 0.5) * 2.0
            r = np.sqrt(nx ** 2 * 0.88 + ny ** 2)
            v = np.clip(1.04 - 0.26 * np.clip(r - 0.55, 0, None) ** 1.6, 0, 1)[..., None]
            self._vig_cache = v.astype(np.float32)
        return self._vig_cache

    # ----------------------------------------------------------------- frame
    def _hit_stop(self, p: float) -> float:
        """Slow time right after an impact keyframe (anime hit-stop)."""
        cfg = self.cfg
        if cfg.hit_stop_frames <= 0 or cfg.frames < 4:
            return p
        window = cfg.hit_stop_frames / max(1, cfg.frames - 1)
        best, best_t = 0.0, None
        for move in self.moves:
            for (ft, kind, strength) in (move.fx or []):
                if kind not in ("impact", "slash_arc"):
                    continue
                dt = p - ft
                if 0.0 <= dt <= window * 3:
                    score = strength * (1.0 - dt / (window * 3))
                    if score > best:
                        best, best_t = score, ft
        if best_t is None:
            return p
        # 15% of real time inside the freeze window, ramping back at its edge
        dt = p - best_t
        if dt <= window:
            return best_t + dt * 0.15
        return best_t + window * 0.15 + (dt - window)

    def render_frame(self, index: int) -> Image.Image:
        cfg = self.cfg
        p = index / max(1, cfg.frames - 1)
        # الزمن المُصيَّر ≠ الزمن الحقيقي: التوقف عند الضربة يُعيد الوضع والكاميرا
        # وFX معاً إلى اللحظة نفسها، ولهذا يُطبَّق قبل كل شيء.
        self._frame_p = p
        self._char_mask = None       # يُعاد ضبطه كل إطار: تراكمه يرسم أشباحاً
        p = self._hit_stop(p)
        impact = self._impact_strength(p)
        mid = np.mean([self._fighter_root(i, p) for i in range(len(self.fighters))], axis=0)
        cam = fight_camera(p, cfg, impact, target=mid)

        bg = self._sky(p)
        gbuf = GBuffer(np.full((cfg.height, cfg.width), np.inf, np.float32),
                       np.zeros((cfg.height, cfg.width, 3), np.float32),
                       np.zeros((cfg.height, cfg.width, 3), np.float32),
                       np.zeros((cfg.height, cfg.width), bool),
                       np.zeros((cfg.height, cfg.width, 3), np.float32))

        # ---- arena -------------------------------------------------------
        apos, anrm, acol, atri, auvs = self.arena
        abuf = rasterize(apos, anrm, acol, atri, cam, cull=False, uvs=auvs,
                         textures=[self._stone()])
        merged = _merge_buffers(gbuf, abuf)
        # the ground must *dissolve* into the sky at the horizon, otherwise the
        # disc edge reads as a wall; strength 1.0 means full fog at `far`
        ground_style = CelStyle(ramp=(0.50, 0.78, 1.0), shadow_tint=np.array([0.26, 0.33, 0.48]),
                                rim=0.0, spec=0.0,
                                bands=(np.array([0.40, 0.46, 0.62]), np.array([0.70, 0.75, 0.88]),
                                       np.array([0.98, 1.00, 1.06])))
        cfg.fog.strength = 1.0
        img = shade(merged, cfg.light, cam, cfg.fog, ground_style, None, background_image=bg)

        # ---- fighters: لكل مقاتل تظليله الخاص، والدمج بالعمق --------------
        # الأنمي المرسوم (MToon) يحتاج تظليلاً مسطّحاً، والمدرّع يحتاج شرائط cel،
        # وقد يقفان في اللقطة نفسها. لذلك يُظلَّل كل مقاتل وحده ثم يُركَّب بالعمق.
        for fi in range(len(self.fighters)):
            pos, nrm, col, uvs, pids = self._pose_fighter(fi, p)
            tri = self._model_triangles(self.models[fi])
            sword = getattr(self, "_sword_geo", None)
            tex_list = self._textures(fi)
            local_map = {}
            textures: list[Any] = []
            for local_pid in np.unique(pids):
                tex = tex_list[local_pid] if local_pid < len(tex_list) else None
                textures.append(tex)
                local_map[int(local_pid)] = len(textures) - 1
            mapped = np.vectorize(local_map.get)(pids)
            if sword is not None:
                sp, sn, sc, st = sword
                base = pos.shape[0]      # sword vertices start after the body's
                pos = np.concatenate([pos, sp]); nrm = np.concatenate([nrm, sn])
                col = np.concatenate([col, sc]); uvs = np.concatenate([uvs, np.zeros((sp.shape[0], 2))])
                mapped = np.concatenate([mapped, np.full(sp.shape[0], mapped[0], dtype=mapped.dtype)])
                tri = np.concatenate([tri, st + base])
            fbuf = rasterize(pos, nrm, col, tri, cam, uvs=uvs, textures=textures,
                             prim_of_vertex=mapped)
            if not fbuf.mask.any():
                continue
            style = cfg.cel_flat if self._is_flat(fi) else cfg.cel
            char_img = shade(fbuf, cfg.light, cam, cfg.fog, style, None, background_image=img)
            wins = fbuf.mask & (fbuf.depth < merged.depth + 1e-9)
            img = np.where(wins[..., None], char_img, img)
            merged = _merge_buffers(merged, fbuf)
            self._char_mask = wins if self._char_mask is None else (self._char_mask | wins)

        # ---- contact shadows: بلا ظل تحت القدمين يقف المقاتل «فوق» الصورة ----
        img = self._contact_shadows(img, cam, p)

        # ---- rim light: only grazing angles, never a flat grey wash ---------
        if cfg.rim_light is not None and getattr(self, "_char_mask", None) is not None \
                and self._char_mask.any():
            # الـ rim للشخصيات فقط: تسريبه على الحجر يعطي أرضاً لامعة كأنها ماء
            m = self._char_mask
            n = merged.normal[m]
            view = cam.eye - merged.world[m]
            v = view / np.maximum(np.linalg.norm(view, axis=1, keepdims=True), 1e-6)
            fres = np.clip(1.0 - np.abs((n * v).sum(axis=1)), 0, 1) ** 2.4
            rim_dir = -cfg.rim_light.direction / (np.linalg.norm(cfg.rim_light.direction) or 1)
            facing_light = np.clip(n @ rim_dir, 0, 1)
            rim = (fres * facing_light)[:, None] * cfg.rim_light.color * cfg.rim_light.intensity
            img[m] = np.clip(img[m] + rim * 0.85, 0, 1)

        # ---- ink ----------------------------------------------------------
        outline = ink_outline(merged, width=1, strength=0.92)
        img = img * (1 - outline[..., 0:1]) + outline[..., 1:4] * outline[..., 0:1]

        img = img * self._vig()
        frame = Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8), "RGB")

        # ---- FX + enhancement --------------------------------------------
        fx_list: list[tuple[float, str, float]] = []
        for move in self.moves:
            fx_list += list(move.fx or [])
        actors = [(self.fighters[i].position[0], 1.0, 1.6) for i in range(len(self.fighters))]
        frame = draw_fx(frame, fx_list, p, cfg.seed, actors)
        if cfg.enhance is not None:
            # ink stays off: 3D frames get their contours from ink_outline(), and a
            # global edge pass would band the sky gradient into scanlines.
            enh = cfg.enhance
            if enh.ink != 0.0:
                enh = EnhanceSettings(**{**enh.dict(), "ink": 0.0})
            frame = enhance(frame, enh, seed=cfg.seed * 31 + index)
        return frame

    def render(self, on_frame=None) -> list[Image.Image]:
        frames = []
        for i in range(self.cfg.frames):
            f = self.render_frame(i)
            frames.append(f)
            if on_frame:
                on_frame(i, self.cfg.frames)
        return frames


def _merge_buffers(a: GBuffer, b: GBuffer) -> GBuffer:
    """Composite two G-buffers: whichever is nearer wins per pixel."""
    nearer = b.depth < a.depth
    depth = np.where(nearer, b.depth, a.depth)
    normal = np.where(nearer[..., None], b.normal, a.normal)
    color = np.where(nearer[..., None], b.color, a.color)
    world = np.where(nearer[..., None], b.world, a.world)
    mask = a.mask | b.mask
    return GBuffer(depth, normal, color, mask, world)
