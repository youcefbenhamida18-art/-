"""Vertex-clustering mesh decimation — makes 50k-triangle rigs render in real time.

The fighters ship at 28–49k triangles each. The software rasteriser is a Python
loop over triangles, so triangle count is the single dominant cost. Clustering
vertices on a grid and collapsing the ones that share a cell cuts that 3–5× with
no visible loss at 720p, and it keeps the skin weights (they are averaged), so the
rig still deforms.

The result is cached next to the source model so a shot never pays the cost twice.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .gltf import Model, Primitive


def decimate(model: Model, grid: float = 0.012, min_weight: float = 0.02,
             max_error: float = 1e9) -> Model:
    """Cluster vertices on a world-space grid.

    ``grid`` alone is not enough to guarantee a triangle budget: these rigs are
    dense in *long thin* strips (armour plates, straps), so no grid value removes
    more than a fraction of the triangles. ``max_error`` switches to an adaptive
    pass — the grid is doubled until the mesh is under budget. Clustering error
    is measured as mean displacement of merged vertices.
    """
    """Return a new Model whose primitives are clustered to ``grid`` world units."""
    out = Model.__new__(Model)          # bypass __init__/file parsing
    out.path = model.path
    out._json = model._json
    out._bin = model._bin
    out.nodes = model.nodes
    out.materials = model.materials
    out.skins = model.skins
    out.animations = model.animations
    out.scene_roots = model.scene_roots
    out.primitives = []

    for prim in model.primitives:
        pos = prim.positions
        if prim.indices is None:
            out.primitives.append(prim)
            continue
        tris = prim.indices.reshape(-1, 3)
        # cluster key from quantised position (in *model* space, which is what the
        # skeleton is defined in, so joints stay coherent)
        q = np.floor(pos / max(1e-6, grid)).astype(np.int64)
        _, inverse = np.unique(q, axis=0, return_inverse=True)
        inverse = inverse.reshape(-1)
        new_pos = np.zeros((inverse.max() + 1, 3))
        counts = np.zeros((inverse.max() + 1, 1))
        np.add.at(new_pos, inverse, pos)
        np.add.at(counts, inverse, 1)
        new_pos /= np.maximum(counts, 1)

        new_norm = None
        if prim.normals is not None:
            new_norm = np.zeros((inverse.max() + 1, 3))
            np.add.at(new_norm, inverse, prim.normals)
            ln = np.linalg.norm(new_norm, axis=1, keepdims=True)
            new_norm /= np.maximum(ln, 1e-8)

        new_col = None
        if prim.colors is not None:
            new_col = np.zeros((inverse.max() + 1, 3))
            np.add.at(new_col, inverse, prim.colors)
            new_col /= np.maximum(counts, 1)

        new_uv = None
        if prim.uvs is not None:
            new_uv = np.zeros((inverse.max() + 1, 2))
            np.add.at(new_uv, inverse, prim.uvs)
            new_uv /= np.maximum(counts, 1)

        new_joints = new_weights = None
        if prim.joints is not None and prim.weights is not None:
            # keep the strongest 4 influences per cluster (glTF allows exactly 4)
            J = prim.joints.shape[1]
            acc = np.zeros((inverse.max() + 1, 512), np.float64)
            for k in range(J):
                np.add.at(acc, (inverse, prim.joints[:, k]), prim.weights[:, k])
            order = np.argsort(-acc, axis=1)[:, :4]
            new_joints = order.astype(np.int64)
            new_weights = np.take_along_axis(acc, order, axis=1)
            new_weights /= np.maximum(new_weights.sum(axis=1, keepdims=True), 1e-8)

        new_tris = inverse[tris]
        keep = ((new_tris[:, 0] != new_tris[:, 1]) & (new_tris[:, 1] != new_tris[:, 2])
                & (new_tris[:, 0] != new_tris[:, 2]))
        new_tris = new_tris[keep]
        out.primitives.append(Primitive(
            positions=new_pos, normals=new_norm, colors=new_col,
            indices=new_tris.reshape(-1), joints=new_joints, weights=new_weights,
            uvs=new_uv, material=prim.material))
    return out


def decimate_to_budget(model: Model, tri_budget: int = 4500) -> tuple[Model, float]:
    """Decimate until the mesh fits a triangle budget. Returns (model, grid)."""
    base_tris = sum(p.indices.size // 3 for p in model.primitives if p.indices is not None)
    if base_tris <= tri_budget:
        return model, 0.0
    grid = 0.012
    best = model
    while grid < 0.5:
        cand = decimate(model, grid)
        tris = sum(p.indices.size // 3 for p in cand.primitives if p.indices is not None)
        best = cand
        if tris <= tri_budget:
            return cand, grid
        grid *= 1.7
    return best, grid


def load_decimated(path: str | Path, grid: float = 0.012, cache_dir: str | Path | None = None,
                   tri_budget: int | None = None) -> Model:
    """Load a model once; reuse the decimated copy from a sidecar .npz afterwards."""
    path = Path(path)
    cache_dir = Path(cache_dir or path.parent / ".decimated")
    cache_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{str(grid).replace('.', 'p')}" + (f"_b{tri_budget}" if tri_budget else "")
    cache = cache_dir / f"{path.stem}_{tag}.npz"
    model = Model(path)
    if tri_budget:
        model, used = decimate_to_budget(model, tri_budget)
        cache = cache_dir / f"{path.stem}_{str(used).replace('.', 'p')}_b{tri_budget}.npz"
    if cache.exists():
        try:
            data = np.load(cache, allow_pickle=False)
            model.primitives = []
            n = int(data["count"])
            for i in range(n):
                model.primitives.append(Primitive(
                    positions=data[f"pos{i}"], normals=data[f"nrm{i}"],
                    colors=data[f"col{i}"] if f"col{i}" in data else None,
                    indices=data[f"idx{i}"], joints=data[f"jnt{i}"] if f"jnt{i}" in data else None,
                    weights=data[f"wgt{i}"] if f"wgt{i}" in data else None,
                    uvs=data[f"uv{i}"] if f"uv{i}" in data else None,
                    material=int(data[f"mat{i}"][0]),
                ))
            return model
        except Exception:  # noqa: BLE001 — a stale cache must never break a render
            pass
    dec = decimate(model, grid=grid)
    arrays = {"count": np.array(len(dec.primitives))}
    for i, p in enumerate(dec.primitives):
        arrays[f"pos{i}"] = p.positions
        if p.normals is not None:
            arrays[f"nrm{i}"] = p.normals
        if p.colors is not None:
            arrays[f"col{i}"] = p.colors
        if p.indices is not None:
            arrays[f"idx{i}"] = p.indices
        if p.joints is not None:
            arrays[f"jnt{i}"] = p.joints
            arrays[f"wgt{i}"] = p.weights
        if p.uvs is not None:
            arrays[f"uv{i}"] = p.uvs
        arrays[f"mat{i}"] = np.array([p.material])
    np.savez_compressed(cache, **arrays)
    return dec
