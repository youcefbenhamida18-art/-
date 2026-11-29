"""Fight choreography — authored poses, timing and impacts on top of real rigs.

The models ship with locomotion clips (idle/walk/run), not sword fights, so the
studio *authors* the fight: keyframed joint rotations in local space, blended with
easing over the shot duration, layered over a base clip so the character keeps
breathing and shifting weight.

A "move" is a list of (t, pose, easing) keyframes. A pose maps bone names to
Euler deltas in degrees. Names are glTF node names, so the same move works on any
Mixamo-rigged character (Xbot, Soldier, Michelle …).

Choreography is data, not code: adding a new move is adding a dict entry, which is
how the library can grow to hundreds of moves without touching the renderer.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

BONE_ALIASES = {
    "hips": ("mixamorig:Hips", "Hips"),
    "spine": ("mixamorig:Spine", "Spine"),
    "spine1": ("mixamorig:Spine1", "Spine1"),
    "spine2": ("mixamorig:Spine2", "Spine2"),
    "neck": ("mixamorig:Neck", "Neck"),
    "head": ("mixamorig:Head", "Head"),
    "l_shoulder": ("mixamorig:LeftShoulder", "LeftShoulder"),
    "l_arm": ("mixamorig:LeftArm", "LeftArm"),
    "l_fore": ("mixamorig:LeftForeArm", "LeftForeArm"),
    "l_hand": ("mixamorig:LeftHand", "LeftHand"),
    "r_shoulder": ("mixamorig:RightShoulder", "RightShoulder"),
    "r_arm": ("mixamorig:RightArm", "RightArm"),
    "r_fore": ("mixamorig:RightForeArm", "RightForeArm"),
    "r_hand": ("mixamorig:RightHand", "RightHand"),
    "l_thigh": ("mixamorig:LeftUpLeg", "LeftUpLeg"),
    "l_shin": ("mixamorig:LeftLeg", "LeftLeg"),
    "r_thigh": ("mixamorig:RightUpLeg", "RightUpLeg"),
    "r_shin": ("mixamorig:RightLeg", "RightLeg"),
    # VRM 1.0 (VRoid) rig — the anime models use these names. بلا هذه الأسماء
    # يقف نموذج VRM في وضع T ولا يستجيب لأي حركة في المكتبة.
    "vr_hips": ("J_Bip_C_Hips",),
    "vr_spine": ("J_Bip_C_Spine",),
    "vr_spine1": ("J_Bip_C_Chest",),
    "vr_spine2": ("J_Bip_C_UpperChest",),
    "vr_neck": ("J_Bip_C_Neck",),
    "vr_head": ("J_Bip_C_Head",),
    "vr_l_shoulder": ("J_Bip_L_Shoulder",),
    "vr_l_arm": ("J_Bip_L_UpperArm",),
    "vr_l_fore": ("J_Bip_L_LowerArm",),
    "vr_l_hand": ("J_Bip_L_Hand",),
    "vr_r_shoulder": ("J_Bip_R_Shoulder",),
    "vr_r_arm": ("J_Bip_R_UpperArm",),
    "vr_r_fore": ("J_Bip_R_LowerArm",),
    "vr_r_hand": ("J_Bip_R_Hand",),
    "vr_l_thigh": ("J_Bip_L_UpperLeg",),
    "vr_l_shin": ("J_Bip_L_LowerLeg",),
    "vr_r_thigh": ("J_Bip_R_UpperLeg",),
    "vr_r_shin": ("J_Bip_R_LowerLeg",),
}


def resolve_bone(model, alias: str) -> int | None:
    """Map a friendly bone name to a node index for this particular model."""
    names = BONE_ALIASES.get(alias, (alias,))
    # نفس العظمة في هيكل العائلة الأخرى (Mixamo ↔ VRM): الحركة المكتوبة لواحد
    # تعمل على الآخر بدل أن يقف النموذج في وضع T
    partner = {"r_": "vr_r_", "l_": "vr_l_", "spine": "vr_spine", "neck": "vr_neck",
               "head": "vr_head", "hips": "vr_hips"}
    extra: list[str] = []
    for prefix, twin in partner.items():
        if alias.startswith(prefix):
            twin_alias = twin if not alias.startswith(("r_", "l_")) else twin + alias[2:]
            extra += list(BONE_ALIASES.get(twin_alias, ()))
    for i, node in enumerate(model.nodes):
        for n in names + tuple(extra):
            if node.name == n:
                return i
    return None


def euler_quat(x: float, y: float, z: float) -> np.ndarray:
    """XYZ Euler (degrees) → quaternion (x,y,z,w)."""
    rx, ry, rz = (math.radians(v) * 0.5 for v in (x, y, z))
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    q = np.array([
        sx * cy * cz + cx * sy * sz,
        cx * sy * cz - sx * cy * sz,
        cx * cy * sz + sx * sy * cz,
        cx * cy * cz - sx * sy * sz,
    ])
    return q / (np.linalg.norm(q) or 1.0)


# ---------------------------------------------------------------------------
# poses (degrees, local space)
# ---------------------------------------------------------------------------
GUARD = {
    "spine": (4, 0, 0), "spine2": (6, 0, -6), "neck": (-4, 0, 0),
    "r_arm": (-72, 18, -34), "r_fore": (-58, 0, 0), "r_hand": (0, 0, 22),
    "l_arm": (-58, -12, 34), "l_fore": (-66, 0, 0),
    "r_thigh": (-16, 0, 6), "r_shin": (30, 0, 0),
    "l_thigh": (12, 0, -6), "l_shin": (16, 0, 0),
}

WIND_UP = {
    "spine": (-8, -16, 0), "spine2": (-10, -22, 12), "neck": (6, 10, 0),
    "r_arm": (-96, 30, -58), "r_fore": (-34, 0, 0), "r_hand": (0, 0, 30),
    "l_arm": (-30, -20, 40), "l_fore": (-84, 0, 0),
    "r_thigh": (-24, 0, 8), "r_shin": (44, 0, 0),
    "l_thigh": (18, 0, -8), "l_shin": (10, 0, 0),
}

SLASH = {
    "spine": (14, 22, 0), "spine2": (16, 30, -18), "neck": (-10, -12, 0),
    "r_arm": (-24, -18, 46), "r_fore": (-14, 0, 0), "r_hand": (0, 0, -24),
    "l_arm": (-66, 10, -30), "l_fore": (-52, 0, 0),
    "r_thigh": (-30, 0, 10), "r_shin": (52, 0, 0),
    "l_thigh": (26, 0, -10), "l_shin": (6, 0, 0),
}

RECOVER = {
    "spine": (8, 6, 0), "spine2": (8, 8, -10), "neck": (-2, -4, 0),
    "r_arm": (-44, 4, -10), "r_fore": (-48, 0, 0), "r_hand": (0, 0, 10),
    "l_arm": (-40, -6, 30), "l_fore": (-64, 0, 0),
    "r_thigh": (-20, 0, 8), "r_shin": (36, 0, 0),
    "l_thigh": (16, 0, -8), "l_shin": (12, 0, 0),
}

BLOCK = {
    "spine": (-6, 8, 0), "spine2": (-4, 12, 6), "neck": (4, -6, 0),
    "r_arm": (-104, 18, -40), "r_fore": (-96, 0, 0), "r_hand": (0, 0, 34),
    "l_arm": (-92, -14, 44), "l_fore": (-88, 0, 0),
    "r_thigh": (-30, 0, 10), "r_shin": (58, 0, 0),
    "l_thigh": (22, 0, -10), "l_shin": (26, 0, 0),
}

DODGE_BACK = {
    "spine": (-16, 0, 0), "spine2": (-12, 0, 8), "neck": (10, 0, 0),
    "r_arm": (-30, 20, -34), "r_fore": (-40, 0, 0),
    "l_arm": (-26, -20, 34), "l_fore": (-44, 0, 0),
    "r_thigh": (-52, 0, 12), "r_shin": (30, 0, 0),
    "l_thigh": (28, 0, -12), "l_shin": (58, 0, 0),
}

LUNGE = {
    "spine": (18, 0, 0), "spine2": (16, 6, -8), "neck": (-12, 0, 0),
    "r_arm": (-40, 8, 22), "r_fore": (-26, 0, 0), "r_hand": (0, 0, -8),
    "l_arm": (-20, -30, -20), "l_fore": (-30, 0, 0),
    "r_thigh": (-46, 0, 10), "r_shin": (24, 0, 0),
    "l_thigh": (34, 0, -10), "l_shin": (52, 0, 0),
}

IMPACT_HIT = {
    "spine": (-22, 0, 0), "spine2": (-20, 0, 16), "neck": (18, 0, -8),
    "r_arm": (-16, 26, -44), "r_fore": (-24, 0, 0),
    "l_arm": (-14, -26, 44), "l_fore": (-28, 0, 0),
    "r_thigh": (-34, 0, 14), "r_shin": (46, 0, 0),
    "l_thigh": (18, 0, -14), "l_shin": (40, 0, 0),
}

KNEEL = {
    "spine": (26, 0, 0), "spine2": (22, 0, -6), "neck": (-20, 0, 0),
    "r_arm": (-24, 6, -14), "r_fore": (-30, 0, 0),
    "l_arm": (-20, -6, 14), "l_fore": (-26, 0, 0),
    "r_thigh": (-88, 0, 10), "r_shin": (104, 0, 0),
    "l_thigh": (-40, 0, -10), "l_shin": (96, 0, 0),
}


# ---------------------------------------------------------------------------
# moves: (time fraction, pose, easing)
# ---------------------------------------------------------------------------
@dataclass
class Move:
    name: str
    keys: list[tuple[float, dict[str, tuple[float, float, float]]]]
    root_path: list[tuple[float, tuple[float, float, float]]] = None  # hips offset (m)
    fx: list[tuple[float, str, float]] = None                          # (t, kind, strength)
    duration_s: float = 1.6

    def at(self, p: float) -> tuple[dict[str, np.ndarray], np.ndarray]:
        """Interpolate the pose at progress ``p`` in [0,1]; returns (rotations, root offset)."""
        p = min(1.0, max(0.0, p))
        prev = self.keys[0]
        nxt = self.keys[-1]
        for i in range(len(self.keys) - 1):
            if self.keys[i][0] <= p <= self.keys[i + 1][0]:
                prev, nxt = self.keys[i], self.keys[i + 1]
                break
        span = max(1e-6, nxt[0] - prev[0])
        u = (p - prev[0]) / span
        u = u * u * (3 - 2 * u)                                    # smoothstep ease
        pose: dict[str, np.ndarray] = {}
        for bone in set(prev[1]) | set(nxt[1]):
            a = np.array(prev[1].get(bone, (0, 0, 0)), float)
            b = np.array(nxt[1].get(bone, (0, 0, 0)), float)
            pose[bone] = euler_quat(*(a * (1 - u) + b * u))
        offset = np.zeros(3)
        if self.root_path:
            prev_r = max((k for k in self.root_path if k[0] <= p), key=lambda k: k[0], default=(0.0, (0, 0, 0)))
            nxt_r = min((k for k in self.root_path if k[0] >= p), key=lambda k: k[0], default=(1.0, (0, 0, 0)))
            a, b = np.array(prev_r[1], float), np.array(nxt_r[1], float)
            span_r = max(1e-6, nxt_r[0] - prev_r[0])
            ur = min(1.0, max(0.0, (p - prev_r[0]) / span_r))
            offset = a * (1 - ur) + b * ur
        return pose, offset


def _m(name: str, keys, *, root=None, fx=None, duration=1.6) -> Move:
    return Move(name=name, keys=keys, root_path=root, fx=fx, duration_s=duration)


MOVES: dict[str, Move] = {
    # a full sword strike: guard → wind-up → slash → recover
    "slash_combo": _m("slash_combo", [
        (0.00, GUARD), (0.30, WIND_UP), (0.46, SLASH), (0.62, RECOVER), (1.00, GUARD),
    ], root=[(0.0, (0, 0, 0)), (0.46, (0, 0, 0.55)), (1.0, (0, 0, 0.1))],
        fx=[(0.44, "slash_arc", 1.0), (0.50, "impact", 0.8)], duration=1.5),

    "dodge_counter": _m("dodge_counter", [
        (0.00, GUARD), (0.22, DODGE_BACK), (0.48, WIND_UP), (0.66, SLASH), (1.00, GUARD),
    ], root=[(0.0, (0, 0, 0)), (0.22, (0, 0, -0.7)), (0.66, (0, 0, 0.35)), (1.0, (0, 0, 0.1))],
        fx=[(0.30, "dust", 0.8), (0.64, "slash_arc", 0.9)], duration=1.7),

    "block_hit": _m("block_hit", [
        (0.00, GUARD), (0.18, BLOCK), (0.42, IMPACT_HIT), (0.70, BLOCK), (1.00, GUARD),
    ], root=[(0.0, (0, 0, 0)), (0.42, (0, 0, -0.35)), (1.0, (0, 0, 0))],
        fx=[(0.40, "sparks", 1.0), (0.42, "impact", 0.7)], duration=1.4),

    "lunge_thrust": _m("lunge_thrust", [
        (0.00, GUARD), (0.26, WIND_UP), (0.50, LUNGE), (0.78, RECOVER), (1.00, GUARD),
    ], root=[(0.0, (0, 0, 0)), (0.5, (0, 0, 0.9)), (1.0, (0, 0, 0.15))],
        fx=[(0.50, "slash_arc", 0.7), (0.52, "impact", 0.6)], duration=1.6),

    "finisher": _m("finisher", [
        (0.00, RECOVER), (0.30, WIND_UP), (0.52, SLASH), (0.70, IMPACT_HIT), (1.00, KNEEL),
    ], root=[(0.0, (0, 0, 0)), (0.52, (0, 0, 1.1)), (1.0, (0, 0, 0.5))],
        fx=[(0.30, "speed_lines", 0.9), (0.52, "slash_arc", 1.4), (0.54, "impact", 1.2),
            (0.60, "sparks", 1.0)], duration=2.0),

    "idle_guard": _m("idle_guard", [(0.0, GUARD), (1.0, GUARD)], duration=2.0),
}


# ---------------------------------------------------------------------------
# applying a move to a model
# ---------------------------------------------------------------------------
def apply_move(model, move: Move, p: float, *, weight: float = 1.0,
               base_clip=None, base_t: float = 0.0, base_weight: float = 0.25):
    """Layer an authored move over an optional breathing base clip."""
    from .raster import animation_overrides, merge_overrides

    base = animation_overrides(model, base_clip, base_t, weight=base_weight) if base_clip else {}
    pose, root_offset = move.at(p)
    layer: dict[int, dict[str, np.ndarray]] = {}
    for alias, quat in pose.items():
        idx = resolve_bone(model, alias)
        if idx is None:
            continue
        node = model.nodes[idx]
        rest = node.rotation / (np.linalg.norm(node.rotation) or 1.0)
        # compose authored delta on top of the rest pose (shortest arc)
        q = _quat_mul(rest, quat)
        if weight < 1.0:
            q = rest * (1 - weight) + q * weight
            q = q / (np.linalg.norm(q) or 1.0)
        layer.setdefault(idx, {})["rotation"] = q
    merged = merge_overrides(base, layer)
    return merged, root_offset


def _quat_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    x1, y1, z1, w1 = a
    x2, y2, z2, w2 = b
    return np.array([
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
    ])


KATANA = {
    "blade_length": 0.78,
    "blade_width": 0.035,
    "handle_length": 0.24,
}


def build_katana(hand_matrix: np.ndarray, *, tint: tuple[float, float, float] = (0.72, 0.78, 0.88),
                 glow: float = 0.0) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """A katana built in the hand's local frame: blade along +Y, handle below.

    Returns (positions, normals, colors, indices) in world space, ready to be
    concatenated with the fighter's skinned vertices.
    """
    L, W = KATANA["blade_length"], KATANA["blade_width"]
    h = KATANA["handle_length"]
    verts: list[list[float]] = []
    tris: list[list[int]] = []

    def box(cx, cy, cz, sx, sy, sz, base):
        for dz in (-sz, sz):
            for dy in (-sy, sy):
                for dx in (-sx, sx):
                    verts.append([cx + dx, cy + dy, cz + dz])
        b = base
        faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
                 (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
        tris.extend([[b + f[0], b + f[1], b + f[2]] for f in faces])

    # blade: thin, tapered toward the tip
    verts += [[-W, 0, -0.006], [W, 0, -0.006], [W, L, -0.006], [-W, L, -0.006],
              [-W, 0, 0.006], [W, 0, 0.006], [W, L, 0.006], [-W, L, 0.006],
              [0, L + 0.10, 0]]  # tip
    tris += [[0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4],
             [1, 5, 7], [1, 7, 3], [3, 7, 8], [3, 8, 2], [2, 8, 6], [6, 8, 7]]
    # handguard + handle
    box(0, 0.0, 0, 0.075, 0.012, 0.014, len(verts))
    box(0, -h * 0.5, 0, 0.020, h * 0.5, 0.020, len(verts))

    pos = np.array(verts, np.float64)
    nrm = np.zeros_like(pos)
    nrm[:, 2] = 1.0
    col = np.tile(np.array(tint), (pos.shape[0], 1))
    # blade edge glows when charged
    if glow > 0:
        edge = pos[:, 1] > L * 0.4
        col[edge] = col[edge] * (1 - glow) + np.array([1.0, 0.86, 0.62]) * glow
    hom = np.concatenate([pos, np.ones((pos.shape[0], 1))], axis=1)
    pos_w = (hom @ hand_matrix.T)[:, :3]
    nrm_w = (np.concatenate([nrm, np.zeros((pos.shape[0], 1))], axis=1) @ hand_matrix.T)[:, :3]
    return pos_w, nrm_w, col, np.array(tris, np.int64)


def facing_matrix(yaw_deg: float, position: np.ndarray, scale: float = 1.0) -> np.ndarray:
    """Root transform that places + turns a character in the arena."""
    yaw = math.radians(yaw_deg)
    m = np.eye(4)
    m[:3, :3] = np.array([[math.cos(yaw), 0, math.sin(yaw)],
                          [0, 1, 0],
                          [-math.sin(yaw), 0, math.cos(yaw)]]).T * scale
    m[:3, 3] = position
    return m
