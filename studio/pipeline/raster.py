"""A small software 3D renderer: linear-blend skinning + z-buffer + cel shading.

This is what makes the studio *3D* instead of 2.5D. It takes real glTF characters
with real skeletons, poses them from animation clips (or authored fight moves),
rasterises them and shades the result like anime:

    skinned normals → N·L ramp (2-3 flat bands) → rim light → material colour
    → depth fog → ink outline pass on the depth/normal buffer

Design choices, all for speed on a 2-core CPU:
* numpy only, float32, per-triangle bounding boxes, vectorised inner pixel work;
* one shared z-buffer; per-pixel attributes gathered with quantised barycentrics;
* shading is computed *after* rasterisation in screen space (deferred), so each
  pixel is shaded once, not once per triangle.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .gltf import Animation, Model, sample_channel, trs_matrix


# ---------------------------------------------------------------------------
# camera + scene primitives
# ---------------------------------------------------------------------------
@dataclass
class Camera:
    eye: np.ndarray
    target: np.ndarray
    up: np.ndarray = field(default_factory=lambda: np.array([0.0, 1.0, 0.0]))
    fov_deg: float = 40.0
    width: int = 960
    height: int = 540

    def matrices(self) -> tuple[np.ndarray, np.ndarray]:
        eye = np.asarray(self.eye, np.float64)
        target = np.asarray(self.target, np.float64)
        forward = target - eye
        n = np.linalg.norm(forward)
        forward = forward / (n or 1.0)
        up = np.asarray(self.up, np.float64)
        right = np.cross(forward, up)
        rn = np.linalg.norm(right)
        if rn < 1e-6:                     # degenerate: pick an arbitrary right
            right = np.cross(forward, np.array([0.0, 0.0, 1.0]))
            rn = np.linalg.norm(right) or 1.0
        right = right / rn
        true_up = np.cross(right, forward)

        view = np.eye(4)
        view[0, :3], view[1, :3], view[2, :3] = right, true_up, -forward
        view[:3, 3] = -view[:3, :3] @ eye

        f = 1.0 / np.tan(np.radians(self.fov_deg) / 2.0)
        aspect = self.width / max(1, self.height)
        proj = np.zeros((4, 4))
        proj[0, 0] = f / aspect
        proj[1, 1] = f
        proj[2, 2] = (1000 + 0.1) / (0.1 - 1000)
        proj[2, 3] = (2 * 1000 * 0.1) / (0.1 - 1000)
        proj[3, 2] = -1.0
        return view, proj


@dataclass
class Light:
    direction: np.ndarray                       # pointing *from* the light
    color: np.ndarray = field(default_factory=lambda: np.array([1.0, 0.96, 0.88]))
    intensity: float = 1.0
    ambient: np.ndarray = field(default_factory=lambda: np.array([0.26, 0.30, 0.40]))


@dataclass
class DepthFog:
    color: np.ndarray = field(default_factory=lambda: np.array([0.10, 0.15, 0.22]))
    near: float = 6.0
    far: float = 30.0
    strength: float = 0.75


# ---------------------------------------------------------------------------
# posed geometry
# ---------------------------------------------------------------------------
def world_matrices(model: Model, local_override: dict[int, dict[str, np.ndarray]] | None = None,
                   root_transform: np.ndarray | None = None) -> list[np.ndarray]:
    """World matrix per node, with optional per-node TRS overrides (animation)."""
    override = local_override or {}
    mats: list[np.ndarray] = [np.eye(4)] * len(model.nodes)

    def local(i: int) -> np.ndarray:
        node = model.nodes[i]
        if node.matrix is not None:
            m = node.matrix.copy()
        else:
            m = trs_matrix(node.translation, node.rotation, node.scale)
        over = override.get(i)
        if over:
            m = trs_matrix(over.get("translation", node.translation),
                           over.get("rotation", node.rotation),
                           over.get("scale", node.scale))
        return m

    # iterative DFS to avoid recursion limits on deep rigs
    order: list[int] = []
    stack = list(model.scene_roots)
    while stack:
        i = stack.pop()
        order.append(i)
        stack.extend(model.nodes[i].children)
    roots = set(model.scene_roots)
    for i in order:
        parent = model.nodes[i].parent
        lm = local(i)
        if parent < 0:
            # the actor's placement transform must wrap the *whole* subtree, not
            # just the root node — otherwise children stay at the model origin.
            mats[i] = root_transform @ lm if (root_transform is not None and i in roots) else lm
        else:
            mats[i] = mats[parent] @ lm
    return mats


def animation_overrides(model: Model, anim: Animation | None, t: float,
                        weight: float = 1.0) -> dict[int, dict[str, np.ndarray]]:
    """Sample an animation clip at time ``t`` into node-local TRS overrides."""
    if anim is None:
        return {}
    out: dict[int, dict[str, np.ndarray]] = {}
    for ch in anim.channels:
        node_index = ch["node"]
        if node_index < 0:
            continue
        val = sample_channel(ch, t)
        node = model.nodes[node_index]
        if weight < 1.0 and ch["path"] == "rotation":
            # slerp toward the rest pose (shortest arc, normalised lerp)
            base = node.rotation / (np.linalg.norm(node.rotation) or 1.0)
            v = val / (np.linalg.norm(val) or 1.0)
            if np.dot(base, v) < 0:
                v = -v
            val = base * (1 - weight) + v * weight
        elif weight < 1.0:
            rest = {"translation": node.translation, "scale": node.scale}.get(ch["path"])
            if rest is not None:
                val = rest * (1 - weight) + val * weight
        out.setdefault(node_index, {})[ch["path"]] = val
    return out


def merge_overrides(*layers: dict[int, dict[str, np.ndarray]]) -> dict[int, dict[str, np.ndarray]]:
    """Later layers win per (node, path) — used to layer authored moves on clips."""
    merged: dict[int, dict[str, np.ndarray]] = {}
    for layer in layers:
        for node, paths in layer.items():
            merged.setdefault(node, {}).update(paths)
    return merged


def skinned_vertices(model: Model, mats: list[np.ndarray]):
    """Return (positions, normals, colors, uvs, primitive_ids) for every skinned vertex."""
    positions, normals, colors, pids, uv_list = [], [], [], [], []
    for pid, prim in enumerate(model.primitives):
        pos = prim.positions
        nrm = prim.normals if prim.normals is not None else np.tile([0.0, 1.0, 0.0], (pos.shape[0], 1))
        if prim.joints is not None and prim.weights is not None:
            # find the mesh node that carries this skin (first node with this mesh)
            skin_index = next((n.skin for n in model.nodes if n.mesh is not None and n.mesh >= 0
                               and model._json["meshes"][n.mesh].get("primitives", []) and n.skin >= 0), -1)
            skin = model.skins[skin_index] if 0 <= skin_index < len(model.skins) else None
            if skin is None:
                skin = model.skins[0]
            joint_mats = np.stack([mats[j] for j in skin.joints])          # (J,4,4)
            joint_mats = joint_mats @ skin.inverse_bind                     # model → joint space → world
            j = np.clip(prim.joints, 0, joint_mats.shape[0] - 1)
            w = prim.weights
            w = w / np.maximum(w.sum(axis=1, keepdims=True), 1e-8)
            skin_mat = np.einsum("vk,vkij->vij", w, joint_mats[j])
            pos_h = np.concatenate([pos, np.ones((pos.shape[0], 1))], axis=1)
            nrm_h = np.concatenate([nrm, np.zeros((nrm.shape[0], 1))], axis=1)
            skinned = np.einsum("vij,vj->vi", skin_mat, pos_h)[:, :3]
            # normal transform: inverse-transpose of the 3x3 part
            inv_t = np.linalg.inv(np.transpose(skin_mat[:, :3, :3], (0, 2, 1)))
            skinned_n = np.einsum("vij,vj->vi", inv_t, nrm_h[:, :3])
        else:
            mesh_matrix = np.eye(4)
            for node in model.nodes:
                if node.mesh is not None and node.mesh >= 0:
                    mesh_matrix = mats[model.nodes.index(node)]
                    break
            pos_h = np.concatenate([pos, np.ones((pos.shape[0], 1))], axis=1)
            skinned = (pos_h @ mesh_matrix.T)[:, :3]
            skinned_n = nrm_h = (np.concatenate([nrm, np.zeros((nrm.shape[0], 1))], axis=1)
                                 @ mesh_matrix.T)[:, :3]
        positions.append(skinned)
        normals.append(skinned_n)
        if prim.colors is not None:
            colors.append(prim.colors)
        else:
            mat = model.materials[prim.material] if 0 <= prim.material < len(model.materials) else None
            base = np.array(mat.base_color[:3]) if mat else np.array([0.78, 0.78, 0.82])
            colors.append(np.tile(base, (pos.shape[0], 1)))
        pids.append(np.full(pos.shape[0], pid, dtype=np.int32))
        uv_list.append(prim.uvs if prim.uvs is not None else np.zeros((pos.shape[0], 2)))
    return (np.concatenate(positions), np.concatenate(normals),
            np.concatenate(colors), np.concatenate(uv_list), np.concatenate(pids))


# ---------------------------------------------------------------------------
# rasteriser
# ---------------------------------------------------------------------------
@dataclass
class GBuffer:
    depth: np.ndarray      # (H,W) float32, +inf where empty
    normal: np.ndarray     # (H,W,3) world-space normal
    color: np.ndarray      # (H,W,3) albedo
    mask: np.ndarray       # (H,W) bool
    world: np.ndarray      # (H,W,3) world position (for fog/rim)


def rasterize(positions: np.ndarray, normals: np.ndarray, colors: np.ndarray,
              triangles: np.ndarray, camera: Camera, *,
              uvs: np.ndarray | None = None, textures: list[Any] | None = None,
              prim_of_vertex: np.ndarray | None = None, cull: bool = True) -> GBuffer:
    """Z-buffer rasterisation of a triangle soup into a deferred G-buffer.

    When ``uvs``/``textures``/``prim_of_vertex`` are given, albedo is sampled from
    the glTF baseColor texture (nearest-neighbour, which keeps anime textures crisp).
    """
    W, H = camera.width, camera.height
    view, proj = camera.matrices()
    mvp = proj @ view

    hom = np.concatenate([positions, np.ones((positions.shape[0], 1))], axis=1)
    clip = hom @ mvp.T
    w = clip[:, 3]
    valid = w > 1e-5
    ndc = np.zeros((clip.shape[0], 3), np.float32)
    ndc[valid] = clip[valid, :3] / w[valid, None]

    sx = (ndc[:, 0] * 0.5 + 0.5) * W
    sy = (1.0 - (ndc[:, 1] * 0.5 + 0.5)) * H
    sz = ndc[:, 2]

    depth = np.full((H, W), np.inf, np.float32)
    tnorm = np.zeros((H, W, 3), np.float32)
    tcolor = np.zeros((H, W, 3), np.float32)
    tworld = np.zeros((H, W, 3), np.float32)
    mask = np.zeros((H, W), bool)

    # camera-space light from world normals (normals are already world-space)
    tri = triangles
    x0, y0, z0 = sx[tri[:, 0]], sy[tri[:, 0]], sz[tri[:, 0]]
    x1, y1, z1 = sx[tri[:, 1]], sy[tri[:, 1]], sz[tri[:, 1]]
    x2, y2, z2 = sx[tri[:, 2]], sy[tri[:, 2]], sz[tri[:, 2]]
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    # A triangle smaller than ~1.2 px² cannot change the image — skipping it is
    # the single biggest speed win on dense meshes.
    keep = (np.abs(area) > 1.2) & valid[tri].all(axis=1)
    idx = np.nonzero(keep)[0]
    if idx.size == 0:
        return GBuffer(depth, tnorm, tcolor, mask, tworld)

    x0, y0, z0 = x0[idx], y0[idx], z0[idx]
    x1, y1, z1 = x1[idx], y1[idx], z1[idx]
    x2, y2, z2 = x2[idx], y2[idx], z2[idx]
    area = area[idx]
    # backface culling: screen-space winding (y is flipped, so counter-clockwise = negative).
    # Ground planes and other open surfaces must pass cull=False.
    facing = (area < 0) | (area > 0) if not cull else (area < 0)
    vis = np.nonzero(facing)[0]
    if vis.size == 0:
        return GBuffer(depth, tnorm, tcolor, mask, tworld)

    x0, y0, z0 = x0[vis], y0[vis], z0[vis]
    x1, y1, z1 = x1[vis], y1[vis], z1[vis]
    x2, y2, z2 = x2[vis], y2[vis], z2[vis]
    area = area[vis]
    tri_idx = tri[idx[vis]]

    inv_area = 1.0 / area
    minx = np.clip(np.floor(np.minimum(np.minimum(x0, x1), x2)), 0, W - 1).astype(np.int32)
    maxx = np.clip(np.ceil(np.maximum(np.maximum(x0, x1), x2)), 0, W - 1).astype(np.int32)
    miny = np.clip(np.floor(np.minimum(np.minimum(y0, y1), y2)), 0, H - 1).astype(np.int32)
    maxy = np.clip(np.ceil(np.maximum(np.maximum(y0, y1), y2)), 0, H - 1).astype(np.int32)

    # sort by depth so we can early-out on a mostly-filled buffer (helps a lot)
    order = np.argsort((z0 + z1 + z2) / 3.0)
    for t in order:
        xa, xb = minx[t], maxx[t]
        ya, yb = miny[t], maxy[t]
        if xb - xa < 0 or yb - ya < 0:
            continue
        xs = np.arange(xa, xb + 1, dtype=np.float32) + 0.5
        ys = np.arange(ya, yb + 1, dtype=np.float32) + 0.5
        X, Y = np.meshgrid(xs, ys)
        w0 = ((x1[t] - X) * (y2[t] - Y) - (x2[t] - X) * (y1[t] - Y)) * inv_area[t]
        w1 = ((x2[t] - X) * (y0[t] - Y) - (x0[t] - X) * (y2[t] - Y)) * inv_area[t]
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not inside.any():
            continue
        Z = w0 * z0[t] + w1 * z1[t] + w2 * z2[t]
        sub_depth = depth[ya:yb + 1, xa:xb + 1]
        closer = inside & (Z < sub_depth)
        if not closer.any():
            continue
        yy, xx = np.nonzero(closer)
        gi = tri_idx[t]
        A = np.stack([w0[yy, xx], w1[yy, xx], w2[yy, xx]], axis=1)[:, :, None]
        n = (A * normals[gi]).sum(axis=1)
        ln = np.linalg.norm(n, axis=1, keepdims=True)
        n = n / np.maximum(ln, 1e-8)
        if uvs is not None and textures:
            uv = (A * uvs[gi]).sum(axis=1)
            # triangles belong to one primitive; take the texture from its first vertex
            tex_id = int(prim_of_vertex[gi[0]]) if prim_of_vertex is not None else 0
            tex = textures[tex_id] if 0 <= tex_id < len(textures) else None
            if tex is not None:
                th, tw = tex.shape[:2]
                tx = np.clip((uv[:, 0] % 1.0) * (tw - 1), 0, tw - 1).astype(np.int32)
                ty = np.clip((1.0 - (uv[:, 1] % 1.0)) * (th - 1), 0, th - 1).astype(np.int32)
                c = tex[ty, tx]
            else:
                c = (A * colors[gi]).sum(axis=1)
        else:
            c = (A * colors[gi]).sum(axis=1)
        dst_y, dst_x = ya + yy, xa + xx
        sub_depth[yy, xx] = Z[yy, xx]
        tnorm[dst_y, dst_x] = n
        tcolor[dst_y, dst_x] = c
        # reconstruct world position from depth (cheap: interpolate vertex world pos)
        vw = (A * positions[gi]).sum(axis=1)
        tworld[dst_y, dst_x] = vw
        mask[dst_y, dst_x] = True
    return GBuffer(depth, tnorm, tcolor, mask, tworld)


# ---------------------------------------------------------------------------
# cel shading
# ---------------------------------------------------------------------------
@dataclass
class CelStyle:
    ramp: tuple[float, ...] = (0.30, 0.62, 1.0)      # N·L bands
    shadow_tint: np.ndarray = field(default_factory=lambda: np.array([0.42, 0.52, 0.72]))
    rim: float = 0.65
    rim_color: np.ndarray = field(default_factory=lambda: np.array([0.75, 0.88, 1.0]))
    spec: float = 0.22
    bands: tuple[np.ndarray, ...] | None = None   # explicit banded *colours*


def ink_outline(gbuf: GBuffer, width: int = 1, strength: float = 0.85,
                color: np.ndarray | None = None) -> np.ndarray:
    """Screen-space contour + depth-discontinuity lines (the anime 'ink' pass)."""
    H, W = gbuf.mask.shape
    mask = gbuf.mask
    # silhouette: mask edge
    sil = np.zeros((H, W), bool)
    sil[:, :-1] |= mask[:, :-1] != mask[:, 1:]
    sil[:-1, :] |= mask[:-1, :] != mask[1:, :]
    # interior folds: normal discontinuity
    n = gbuf.normal
    nd = np.zeros((H, W), np.float32)
    diff_x = np.abs(n[:, :-1, 0] - n[:, 1:, 0]) + np.abs(n[:, :-1, 1] - n[:, 1:, 1]) + np.abs(n[:, :-1, 2] - n[:, 1:, 2])
    diff_y = np.abs(n[:-1, :, 0] - n[1:, :, 0]) + np.abs(n[:-1, :, 1] - n[1:, :, 1]) + np.abs(n[:-1, :, 2] - n[1:, :, 2])
    nd[:, :-1] = np.maximum(nd[:, :-1], diff_x)
    nd[:-1, :] = np.maximum(nd[:-1, :], diff_y)
    edge = sil | (mask & (nd > 0.55))
    # depth step (occlusion boundaries between limbs)
    d = np.where(np.isfinite(gbuf.depth), gbuf.depth, 1.0)
    dd = np.zeros((H, W), np.float32)
    dd[:, :-1] = np.maximum(dd[:, :-1], np.abs(d[:, :-1] - d[:, 1:]))
    dd[:-1, :] = np.maximum(dd[:-1, :], np.abs(d[:-1, :] - d[1:, :]))
    edge |= mask & (dd > 0.02)
    if width > 1:
        grown = edge.copy()
        for _ in range(width - 1):
            g2 = grown.copy()
            g2[:, :-1] |= grown[:, 1:]
            g2[:, 1:] |= grown[:, :-1]
            g2[:-1, :] |= grown[1:, :]
            g2[1:, :] |= grown[:-1, :]
            grown = g2
        edge = grown
    line = np.zeros((H, W, 1), np.float32)
    line[edge] = strength
    tint = np.array(color if color is not None else [0.05, 0.06, 0.09], np.float32)
    return np.concatenate([line, tint[None, None, :].repeat(H, 0).repeat(W, 1)], axis=2)


def shade(gbuf: GBuffer, light: Light, camera: Camera, fog: DepthFog | None,
          style: CelStyle, background: np.ndarray | None = None, *,
          background_image: np.ndarray | None = None) -> np.ndarray:
    """Cel-shade a G-buffer over a flat colour or a pre-rendered background image."""
    H, W = gbuf.mask.shape
    if background_image is not None:
        img = np.asarray(background_image, np.float32).reshape(H, W, 3).copy()
    elif background is not None:
        img = np.broadcast_to(np.asarray(background, np.float32)[None, None, :], (H, W, 3)).copy()
    else:
        img = np.zeros((H, W, 3), np.float32)

    m = gbuf.mask
    if not m.any():
        return img
    n = gbuf.normal[m]                                   # (P,3)
    albedo = gbuf.color[m]
    P = n.shape[0]

    lam = np.clip(n @ (-light.direction), 0.0, 1.0)
    bands = np.array(style.ramp, np.float32)
    # quantise into bands (cel look)
    band_i = np.searchsorted(bands, lam, side="right")
    band_i = np.clip(band_i, 0, len(bands) - 1)
    if style.bands is not None:
        # explicit anime palette: each band is a *colour*, not a brightness
        # multiplier, so the shadow can be a saturated blue instead of mud
        pal = np.stack([np.asarray(c, np.float32) for c in style.bands])[band_i]
        shade_col = albedo * pal
    else:
        lit = bands[band_i] / bands[-1]
        shade_col = albedo * (lit[:, None] * light.color * light.intensity
                              + (1.0 - lit[:, None]) * style.shadow_tint * light.ambient)
    # rim light: grazing angles glow (anime hero lighting)
    view_dir = camera.eye - gbuf.world[m]
    vn = view_dir / np.maximum(np.linalg.norm(view_dir, axis=1, keepdims=True), 1e-6)
    rim = np.clip(1.0 - np.abs((n * vn).sum(axis=1)), 0, 1) ** 3
    shade_col = shade_col + rim[:, None] * style.rim_color * style.rim
    # cheap specular band
    half = (-light.direction + vn)
    half = half / np.maximum(np.linalg.norm(half, axis=1, keepdims=True), 1e-6)
    spec = np.clip((n * half).sum(axis=1), 0, 1) ** 24
    shade_col = shade_col + spec[:, None] * style.spec

    if fog is not None:
        cam_space = np.concatenate([gbuf.world[m], np.ones((P, 1))], axis=1) @ camera.matrices()[0].T
        dist = np.linalg.norm(cam_space[:, :3], axis=1)
        f = np.clip((dist - fog.near) / max(1e-6, fog.far - fog.near), 0, 1) * fog.strength
        shade_col = shade_col * (1 - f[:, None]) + fog.color * f[:, None]

    img[m] = np.clip(shade_col, 0, 1)
    return img
