"""glTF 2.0 / GLB reader — enough of the spec to *animate and render* for real.

No dependencies: a GLB is a 12-byte header + a JSON chunk + a BIN chunk. Accessors
are typed views into the BIN buffer, so numpy can interpret them directly.

Supported (deliberately): nodes/hierarchy, matrices + TRS, meshes with
POSITION/NORMAL/COLOR_0/TEXCOORD_0, uint index buffers, skins (inverse bind
matrices, 4-influence JOINTS_0/WEIGHTS_0), PBR materials (baseColor), and
animation channels (translation/rotation/scale, LINEAR + STEP + CUBICSPLINE).
Draco/KTX2/meshopt are rejected with a clear error rather than silently wrong.

Why this exists: the studio must animate *real* rigged characters, not cylinders.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

COMPONENT_DTYPE = {
    5120: np.int8, 5121: np.uint8, 5122: np.int16,
    5123: np.uint16, 5125: np.uint32, 5126: np.float32,
}
TYPE_SIZE = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class GLTFError(RuntimeError):
    pass


@dataclass
class Primitive:
    positions: np.ndarray
    normals: np.ndarray | None = None
    colors: np.ndarray | None = None
    indices: np.ndarray | None = None
    joints: np.ndarray | None = None
    weights: np.ndarray | None = None
    uvs: np.ndarray | None = None
    material: int = -1


@dataclass
class Material:
    name: str = ""
    base_color: tuple[float, float, float, float] = (0.8, 0.8, 0.8, 1.0)
    emissive: tuple[float, float, float] = (0.0, 0.0, 0.0)
    metallic: float = 0.0
    roughness: float = 1.0
    double_sided: bool = False
    base_texture: Any = None          # np.uint8 (H,W,3) decoded from the GLB


@dataclass
class Node:
    name: str
    parent: int = -1
    children: list[int] = field(default_factory=list)
    translation: np.ndarray = field(default_factory=lambda: np.zeros(3, np.float64))
    rotation: np.ndarray = field(default_factory=lambda: np.array([0, 0, 0, 1], np.float64))
    scale: np.ndarray = field(default_factory=lambda: np.ones(3, np.float64))
    matrix: np.ndarray | None = None
    mesh: int = -1
    skin: int = -1


@dataclass
class Skin:
    joints: list[int]
    inverse_bind: np.ndarray          # (J,4,4)
    skeleton: int = -1


@dataclass
class Animation:
    name: str
    channels: list[dict[str, Any]]    # {node, path, times (T,), values (T,k), interp}


class Model:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.nodes: list[Node] = []
        self.primitives: list[Primitive] = []
        self.materials: list[Material] = []
        self.skins: list[Skin] = []
        self.animations: list[Animation] = []
        self.scene_roots: list[int] = []
        self._load()

    # ------------------------------------------------------------------ parse
    def _load(self) -> None:
        raw = self.path.read_bytes()
        magic, version, total = struct.unpack_from("<4sII", raw, 0)
        if magic != b"glTF":
            raise GLTFError(f"{self.name}: not a GLB file")
        # (bytes 0-3 are the 'glTF' magic; bytes 4-7 version; 8-11 total length)
        if version != 2:
            raise GLTFError(f"{self.name}: glTF version {version} unsupported")
        offset = 12
        gltf: dict[str, Any] | None = None
        bin_chunk = b""
        while offset < len(raw):
            length, kind = struct.unpack_from("<II", raw, offset)
            payload = raw[offset + 8: offset + 8 + length]
            if kind == 0x4E4F534A:      # JSON
                gltf = json.loads(payload.decode("utf-8"))
            elif kind == 0x004E4942:    # BIN
                bin_chunk = payload
            offset += 8 + length
        if gltf is None:
            raise GLTFError(f"{self.name}: missing JSON chunk")
        exts = set(gltf.get("extensionsRequired", []))
        for bad, why in (("KHR_draco_mesh_compression", "Draco-compressed"),
                         ("KHR_mesh_quantization", "quantised"),
                         ("EXT_meshopt_compression", "meshopt-compressed")):
            if bad in exts:
                raise GLTFError(f"{self.name}: {why} mesh ({bad}) — decode it first (gltf-transform)"
                                )
        self._json = gltf
        self._bin = bin_chunk
        self._read_materials()
        self._read_meshes()
        self._read_nodes()
        self._read_skins()
        self._read_animations()
        scenes = gltf.get("scenes", [])
        scene = scenes[gltf.get("scene", 0)] if scenes else {}
        self.scene_roots = scene.get("nodes", [n for n in range(len(self.nodes)) if self.nodes[n].parent < 0])

    # -------------------------------------------------------------- accessors
    def _accessor(self, index: int) -> np.ndarray:
        acc = self._json["accessors"][index]
        if "bufferView" not in acc:
            return np.zeros((acc.get("count", 0), TYPE_SIZE[acc["type"]]), np.float32)
        view = self._json["bufferViews"][acc["bufferView"]]
        dtype = COMPONENT_DTYPE[acc["componentType"]]
        comps = TYPE_SIZE[acc["type"]]
        count = acc["count"]
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = view.get("byteStride") or (comps * np.dtype(dtype).itemsize)
        if stride == comps * np.dtype(dtype).itemsize:
            arr = np.frombuffer(self._bin, dtype=dtype, count=count * comps, offset=start)
            arr = arr.reshape(count, comps)
        else:  # interleaved
            out = np.empty((count, comps), dtype=dtype)
            base = np.frombuffer(self._bin, dtype=np.uint8, offset=start,
                                 count=stride * (count - 1) + comps * np.dtype(dtype).itemsize)
            for i in range(count):
                chunk = base[i * stride: i * stride + comps * np.dtype(dtype).itemsize]
                out[i] = np.frombuffer(chunk.tobytes(), dtype=dtype, count=comps)
            arr = out
        return np.asarray(arr)

    # --------------------------------------------------------------- sections
    def _load_texture(self, tex_index: int) -> Any:
        """Decode a baseColor texture straight out of the GLB (PNG/JPEG)."""
        try:
            import io

            import numpy as np
            from PIL import Image

            tex = self._json["textures"][tex_index]
            image = self._json["images"][tex["source"]]
            if "bufferView" in image:
                view = self._json["bufferViews"][image["bufferView"]]
                start = view.get("byteOffset", 0)
                blob = self._bin[start:start + view["byteLength"]]
            else:
                return None
            img = Image.open(io.BytesIO(blob)).convert("RGB")
            # anime textures are authored at 1-4k; 1024 is plenty for our shots
            if max(img.size) > 1024:
                img = img.resize((1024, int(1024 * img.size[1] / img.size[0])), Image.LANCZOS)
            return np.asarray(img, dtype=np.float32) / 255.0
        except Exception:  # noqa: BLE001 — a missing texture must never kill a render
            return None

    def _read_materials(self) -> None:
        for m in self._json.get("materials", []):
            pbr = m.get("pbrMetallicRoughness", {})
            bct = pbr.get("baseColorTexture")
            tex = self._load_texture(bct["index"]) if bct else None
            self.materials.append(Material(
                name=m.get("name", ""),
                base_color=tuple(pbr.get("baseColorFactor", [0.8, 0.8, 0.8, 1.0])),
                emissive=tuple(m.get("emissiveFactor", [0.0, 0.0, 0.0])),
                metallic=float(pbr.get("metallicFactor", 0.0)),
                roughness=float(pbr.get("roughnessFactor", 1.0)),
                double_sided=bool(m.get("doubleSided", False)),
                base_texture=tex,
            ))

    def _read_meshes(self) -> None:
        for mesh in self._json.get("meshes", []):
            for prim in mesh.get("primitives", []):
                mode = prim.get("mode", 4)
                if mode != 4:
                    continue  # only triangles
                attrs = prim["attributes"]
                pos = self._accessor(attrs["POSITION"]).astype(np.float64)
                nrm = self._accessor(attrs["NORMAL"]).astype(np.float64) if "NORMAL" in attrs else None
                col = None
                if "COLOR_0" in attrs:
                    c = self._accessor(attrs["COLOR_0"]).astype(np.float64)
                    col = c[:, :3] / 255.0 if c.max() > 1.5 else c[:, :3]
                idx = self._accessor(prim["indices"]).ravel().astype(np.int64) if "indices" in prim else None
                uvs = self._accessor(attrs["TEXCOORD_0"]).astype(np.float64) if "TEXCOORD_0" in attrs else None
                joints = weights = None
                if "JOINTS_0" in attrs:
                    joints = self._accessor(attrs["JOINTS_0"]).astype(np.int64)
                if "WEIGHTS_0" in attrs:
                    weights = self._accessor(attrs["WEIGHTS_0"]).astype(np.float64)
                self.primitives.append(Primitive(
                    positions=pos, normals=nrm, colors=col, indices=idx,
                    joints=joints, weights=weights, uvs=uvs, material=prim.get("material", -1)))

    def _read_nodes(self) -> None:
        for i, n in enumerate(self._json.get("nodes", [])):
            node = Node(name=n.get("name", f"node{i}"))
            if "matrix" in n:
                node.matrix = np.array(n["matrix"], np.float64).reshape(4, 4).T
            node.translation = np.array(n.get("translation", [0, 0, 0]), np.float64)
            node.rotation = np.array(n.get("rotation", [0, 0, 0, 1]), np.float64)
            node.scale = np.array(n.get("scale", [1, 1, 1]), np.float64)
            node.mesh = n.get("mesh", -1)
            node.skin = n.get("skin", -1)
            node.children = list(n.get("children", []))
            self.nodes.append(node)
        for parent, node in enumerate(self.nodes):
            for child in node.children:
                self.nodes[child].parent = parent

    def _read_skins(self) -> None:
        for s in self._json.get("skins", []):
            ibm = self._accessor(s["inverseBindMatrices"]).astype(np.float64).reshape(-1, 4, 4)
            # glTF stores column-major; numpy wants row-major per matrix
            ibm = np.transpose(ibm, (0, 2, 1))
            self.skins.append(Skin(joints=list(s["joints"]), inverse_bind=ibm,
                                   skeleton=s.get("skeleton", -1)))

    def _read_animations(self) -> None:
        for a in self._json.get("animations", []):
            channels = []
            for ch in a.get("channels", []):
                sampler = a["samplers"][ch["sampler"]]
                times = self._accessor(sampler["input"]).ravel().astype(np.float64)
                vals = self._accessor(sampler["output"]).astype(np.float64)
                channels.append({
                    "node": ch["target"].get("node", -1),
                    "path": ch["target"]["path"],
                    "times": times, "values": vals,
                    "interp": sampler.get("interpolation", "LINEAR"),
                })
            self.animations.append(Animation(name=a.get("name", "anim"), channels=channels))

    # ------------------------------------------------------------------ utils
    @property
    def name(self) -> str:
        return self.path.name

    def animation_names(self) -> list[str]:
        return [a.name for a in self.animations]

    def find_animation(self, *hints: str) -> Animation | None:
        for hint in hints:
            for a in self.animations:
                if hint.lower() in a.name.lower():
                    return a
        return None

    @property
    def is_anime(self) -> bool:
        """MToon / unlit materials = a hand-painted anime model.

        نماذج VRM الأنمي مرسومة يدوياً ومظلّلة عمداً بشكل مسطّح؛ تطبيق شرائط cel
        فوقها يكسّر الوجه (بقعة داكنة على الجبهة، عيون منطفئة).
        """
        for mat in self._json.get("materials", []):
            ext = mat.get("extensions") or {}
            if "VRMC_materials_mtoon" in ext or "KHR_materials_unlit" in ext:
                return True
        return False

    def joint_names(self, skin_index: int = 0) -> list[str]:
        skin = self.skins[skin_index]
        return [self.nodes[j].name for j in skin.joints]

    def stats(self) -> dict[str, Any]:
        verts = sum(p.positions.shape[0] for p in self.primitives)
        tris = sum((p.indices.size if p.indices is not None else p.positions.shape[0]) // 3
                   for p in self.primitives)
        return {
            "file": self.name,
            "nodes": len(self.nodes),
            "meshes": len(self.primitives),
            "verts": int(verts),
            "tris": int(tris),
            "skins": [len(s.joints) for s in self.skins],
            "animations": self.animation_names(),
            "materials": [m.name for m in self.materials],
        }


# ---------------------------------------------------------------------------
# transforms
# ---------------------------------------------------------------------------
def trs_matrix(t: np.ndarray, r: np.ndarray, s: np.ndarray) -> np.ndarray:
    x, y, z, w = r / (np.linalg.norm(r) or 1.0)
    rot = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    m = np.eye(4)
    m[:3, :3] = rot * s[None, :]
    m[:3, 3] = t
    return m


def sample_channel(ch: dict[str, Any], t: float) -> np.ndarray:
    """Linear/step/cubicspline sample of one animation channel at time ``t``."""
    times, values = ch["times"], ch["values"]
    if times.size == 0:
        return values[0] if values.size else np.zeros(0)
    if t <= times[0]:
        return values[0]
    if t >= times[-1]:
        return values[-1]
    i = int(np.searchsorted(times, t) - 1)
    i = max(0, min(i, times.size - 2))
    span = times[i + 1] - times[i]
    u = 0.0 if span <= 0 else (t - times[i]) / span
    interp = ch["interp"]
    if interp == "STEP":
        return values[i]
    if interp == "CUBICSPLINE":
        v = values.reshape(3, -1, values.shape[-1])
        p0, m0, p1, m1 = v[0][i], v[1][i], v[2][i], v[1][i + 1]
        t2, t3 = u * u, u * u * u
        return ((2 * t3 - 3 * t2 + 1) * p0 + (t3 - 2 * t2 + u) * span * m0
                + (-2 * t3 + 3 * t2) * p1 + (t3 - t2) * span * m1)
    return values[i] * (1 - u) + values[i + 1] * u
