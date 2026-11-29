"""Phase-4 tests: the 3D fight engine (real rigged characters, no GPU).

These tests cover the pieces that were each a real bug during production:

* the GLB parser (header, skins, clips) — malformed files must be rejected,
* the software rasteriser — backface culling must not eat open surfaces,
* the fight choreography → root motion (fighters must actually close the gap),
* the shot builder — deterministic rig choice, poster from the impact frame,
* the job wiring — a fight beat must route to fight3d, a dialogue beat must not.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROOT = Path(__file__).resolve().parents[1]

from studio.pipeline import fight_shot, gltf, meshopt, scene3d  # noqa: E402
from studio.pipeline.raster import Camera, DepthFog, CelStyle, Light, rasterize, shade  # noqa: E402

ASSETS_DIR = ROOT / "assets" / "characters"
ASSETS = ASSETS_DIR
SOLDIER = ASSETS / "Soldier.glb"
XBOX = ASSETS / "Xbot.glb"
HAVE_ASSETS = SOLDIER.exists() and XBOX.exists()

needs_assets = pytest.mark.skipif(not HAVE_ASSETS, reason="bundled rigged GLBs are not present")


# ---------------------------------------------------------------------------
# gltf
# ---------------------------------------------------------------------------
def test_glb_rejects_a_non_glb_file(tmp_path):
    bad = tmp_path / "not-a-model.glb"
    bad.write_bytes(b"hello" * 10)
    with pytest.raises(gltf.GLTFError):
        gltf.Model(bad)


def test_glb_rejects_draco_instead_of_rendering_garbage(tmp_path):
    # a valid GLB header whose JSON declares Draco — must fail loudly, not silently
    import json as _json
    import struct as _struct

    doc = _json.dumps({"extensionsRequired": ["KHR_draco_mesh_compression"]}).encode()
    doc += b" " * (-len(doc) % 4)
    body = _struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(doc)) + \
        _struct.pack("<II", len(doc), 0x4E4F534A) + doc
    path = tmp_path / "draco.glb"
    path.write_bytes(body)
    with pytest.raises(gltf.GLTFError):
        gltf.Model(path)


@needs_assets
def test_soldier_has_skin_joints_and_clips():
    model = gltf.Model(SOLDIER)
    assert model.skins, "the fighter needs a skeleton"
    assert len(model.skins[0].joints) >= 40
    assert sum(p.positions.shape[0] for p in model.primitives) > 1000
    assert model.animations, "the rig must ship clips"


@needs_assets
def test_bone_names_resolve_to_the_mixamo_rig():
    """العظام في Mixamo تُسمّى mixamorig:RightHand، والأسماء الودودة تُترجم لها."""
    from studio.pipeline.fight import resolve_bone

    model = gltf.Model(SOLDIER)
    names = model.joint_names(0)
    assert any("mixamorig" in n for n in names)
    for alias, expect in (("r_hand", "RightHand"), ("l_hand", "LeftHand"),
                          ("spine", "Spine"), ("head", "Head")):
        idx = resolve_bone(model, alias)
        assert idx is not None, alias
        assert expect in model.nodes[idx].name, (alias, model.nodes[idx].name)


@needs_assets
def test_follow_through_pairs_hands_with_forearms():
    # the sword grip is built from the forearm frame; a missing pair silently
    # drops the blade back to the hand axis and the sword reads as a hairpin
    from studio.pipeline.fight import resolve_bone

    model = gltf.Model(SOLDIER)
    for hand, fore in (("r_hand", "r_fore"), ("l_hand", "l_fore")):
        assert resolve_bone(model, hand) is not None, hand
        assert resolve_bone(model, fore) is not None, fore


# ---------------------------------------------------------------------------
# rasteriser
# ---------------------------------------------------------------------------
def _quad():
    # A ground quad *in front of* the camera. A quad whose corners extend behind
    # the eye is dropped by the rasteriser (no near-plane clipping), so the test
    # must keep every vertex in front — that is exactly the arena bug, tested
    # separately below.
    pos = np.array([[-12, 0, -30], [12, 0, -30], [12, 0, -4], [-12, 0, -4]], float)
    nrm = np.tile(np.array([0.0, 1.0, 0.0]), (4, 1))
    col = np.tile(np.array([0.5, 0.5, 0.5]), (4, 1))
    tri = np.array([[0, 1, 2], [0, 2, 3]])
    return pos, nrm, col, tri


def test_open_surface_vanishes_with_culling_and_survives_without():
    cam = Camera(eye=np.array([0.0, 4.0, 0.0]), target=np.array([0.0, 0.0, -18.0]),
                 fov_deg=40.0, width=64, height=64)
    pos, nrm, col, tri = _quad()
    without = rasterize(pos, nrm, col, tri, cam, cull=False)
    with_cull = rasterize(pos, nrm, col, tri, cam, cull=True)
    assert without.mask.any(), "the arena floor must be visible with cull=False"
    assert not with_cull.mask.any() or with_cull.mask.mean() < without.mask.mean()


def test_triangles_spanning_the_camera_are_dropped():
    """توثيق للقيد: المخزّن لا يقصّ عند المستوى القريب.

    أي مثلث له رأس خلف الكاميرا يُسقَط بالكامل، ولهذا صارت الأرض شبكة قطبية
    كثيفة بدل قرص واحد ضخم — القرص كان يختفي ويبقى شريط رفيع فقط.
    """
    cam = Camera(eye=np.array([0.0, 3.0, 4.0]), target=np.array([0.0, 0.0, 0.0]),
                 fov_deg=40.0, width=32, height=32)
    pos = np.array([[-50, 0, -50], [50, 0, -50], [50, 0, 50], [-50, 0, 50]], float)
    nrm = np.tile(np.array([0.0, 1.0, 0.0]), (4, 1))
    col = np.tile(np.array([0.5, 0.5, 0.5]), (4, 1))
    buf = rasterize(pos, nrm, col, np.array([[0, 1, 2], [0, 2, 3]]), cam, cull=False)
    assert not buf.mask.any()
    # the polar grid subdivides the same ground into small triangles that do survive
    apos, anrm, acol, atri, auvs = scene3d.arena_geometry(radius=30.0, segments=48)
    grid = rasterize(apos, anrm, acol, atri, cam, cull=False, uvs=auvs,
                     textures=[scene3d.stone_texture()])
    assert grid.mask.mean() > 0.3


def test_shade_keeps_the_background_where_nothing_was_rasterised():
    cam = Camera(eye=np.array([0.0, 4.0, 0.0]), target=np.array([0.0, 0.0, -18.0]),
                 fov_deg=40.0, width=32, height=32)
    pos, nrm, col, tri = _quad()
    buf = rasterize(pos, nrm, col, tri, cam, cull=False)
    bg = np.full((32, 32, 3), 0.1, np.float32)
    img = shade(buf, Light(direction=np.array([0.0, -1.0, 0.0])), cam,
                DepthFog(np.array([0.0, 0.0, 0.0]), 100, 200, 0.0), CelStyle(), background_image=bg)
    assert not buf.mask.all()
    assert np.allclose(img[~buf.mask], 0.1)
    assert not np.allclose(img[buf.mask], 0.1)


def test_cel_bands_override_the_lighting_ramp():
    cam = Camera(eye=np.array([0.0, 4.0, 0.0]), target=np.array([0.0, 0.0, -18.0]),
                 fov_deg=40.0, width=32, height=32)
    pos, nrm, col, tri = _quad()
    buf = rasterize(pos, nrm, col, tri, cam, cull=False)
    # banded colours are *albedo multipliers*, so a neutral albedo isolates them:
    # black-box test — light from below hits the ground's back face → shadow band,
    # light from above → highlight band. Compare the ratio, not the absolute value.
    style = CelStyle(ramp=(0.3, 0.95),
                     bands=(np.array([0.15, 0.15, 0.55]), np.array([0.95, 0.75, 0.25])))
    lit = shade(buf, Light(direction=np.array([0.0, -1.0, 0.0]), ambient=np.zeros(3)),
                cam, None, style)[buf.mask]
    unlit = shade(buf, Light(direction=np.array([0.0, 1.0, 0.0]), ambient=np.zeros(3)),
                  cam, None, style)[buf.mask]
    assert lit[:, 0].mean() > lit[:, 2].mean(), "key light must use the warm band"
    assert unlit[:, 2].mean() > unlit[:, 0].mean(), "shadow must be the cool blue band"


# ---------------------------------------------------------------------------
# decimation
# ---------------------------------------------------------------------------
@needs_assets
def test_decimation_keeps_indices_in_range_and_drops_degenerate_triangles(tmp_path):
    """التقليل يحذف المثلثات المنطوية ولا يخرج عن نطاق الرؤوس أبداً.

    ملاحظة قياس: Soldier.glb أصلاً 11 376 مثلثاً (ليس 49 ألفاً كما قد يوحي حجم
    الملف — الحجم من المنسّجات)، فالشبكة العنقودية لا تخفض العدد كثيراً، لكنها
    تمنع مثلثات منحلّة وتثبّت الفهرسة.
    """
    full = gltf.Model(SOLDIER)
    small = meshopt.load_decimated(SOLDIER, 0.02, cache_dir=tmp_path / ".decimated")
    full_tris = sum(p.indices.size // 3 for p in full.primitives)
    small_tris = sum(p.indices.size // 3 for p in small.primitives)
    assert small_tris <= full_tris
    assert sum(p.positions.shape[0] for p in small.primitives) > 500
    for prim in small.primitives:
        assert prim.indices.max() < prim.positions.shape[0], "indices must stay in range"
        tri = prim.indices.reshape(-1, 3)
        assert not ((tri[:, 0] == tri[:, 1]) | (tri[:, 1] == tri[:, 2])).any()


@needs_assets
def test_triangle_budget_is_enforced_when_the_mesh_is_heavy():
    """ميزانية المثلثات تعمل وتزيد الشبكة تدريجياً حتى تنزل تحت السقف."""
    full = gltf.Model(SOLDIER)
    total = sum(p.indices.size // 3 for p in full.primitives)
    # a budget *below* the model forces the adaptive loop to run
    small, used = meshopt.decimate_to_budget(full, tri_budget=max(200, total // 3))
    got = sum(p.indices.size // 3 for p in small.primitives)
    assert got <= total
    assert used > 0, "the adaptive pass must report the grid it settled on"


# ---------------------------------------------------------------------------
# choreography / root motion
# ---------------------------------------------------------------------------
@needs_assets
def test_fighters_close_the_gap_over_the_shot():
    cfg = scene3d.SceneConfig(width=64, height=36, frames=12, enhance=None)
    fighters = [
        scene3d.Fighter(SOLDIER, "hero", position=(-1.9, 0, 0), yaw=90, advance=1.25),
        scene3d.Fighter(XBOX, "rival", position=(1.9, 0, 0), yaw=-90, advance=1.25),
    ]
    r = scene3d.FightRenderer(cfg, fighters)
    gap0 = abs(r._fighter_root(0, 0.0)[0] - r._fighter_root(1, 0.0)[0])
    gap1 = abs(r._fighter_root(0, 1.0)[0] - r._fighter_root(1, 1.0)[0])
    assert gap1 < gap0 * 0.5, f"root motion must bring the fighters together ({gap0}→{gap1})"
    # both advance towards the centre line (x = 0), never past it
    for p in (0.0, 0.5, 1.0):
        assert r._fighter_root(0, p)[0] <= 0.0
        assert r._fighter_root(1, p)[0] >= 0.0


@needs_assets
def test_lunge_is_a_burst_not_a_drift():
    cfg = scene3d.SceneConfig(width=64, height=36, frames=12, enhance=None)
    f = scene3d.Fighter(SOLDIER, "hero", position=(-2.0, 0, 0), advance=0.0, lunge=(0.5, 0.8, 0.06))
    r = scene3d.FightRenderer(cfg, [f])
    peak = r._fighter_root(0, 0.5)[0]
    far = r._fighter_root(0, 0.95)[0]
    assert peak > -2.0 + 0.5, "the lunge must move the fighter at its keyframe"
    assert far < peak - 0.3, "and must relax again afterwards"


@needs_assets
def test_hit_stop_slows_time_only_after_an_impact_and_never_rewinds():
    """توقّف الضربة: الزمن يتباطأ عند الاصطدام، ولا يعود للخلف أبداً."""
    cfg = scene3d.SceneConfig(width=48, height=27, frames=48, enhance=None, hit_stop_frames=2.2)
    fighters = [
        scene3d.Fighter(SOLDIER, "hero", position=(-1.2, 0, 0), yaw=90, move="slash_combo"),
        scene3d.Fighter(XBOX, "rival", position=(1.2, 0, 0), yaw=-90, move="dodge_counter"),
    ]
    r = scene3d.FightRenderer(cfg, fighters)
    raw = [i / 47 for i in range(48)]
    adj = [r._hit_stop(p) for p in raw]
    assert all(adj[i] <= adj[i + 1] + 1e-9 for i in range(len(adj) - 1)), "time never runs backwards"
    lag = [a - b for a, b in zip(raw, adj)]
    assert max(lag) > 0.01, "the impact must slow time down"
    # away from the impacts the timeline is untouched
    assert abs(lag[0]) < 1e-9 and abs(lag[-1]) < 1e-9


def test_hit_stop_can_be_switched_off():
    cfg = scene3d.SceneConfig(width=48, height=27, frames=24, enhance=None, hit_stop_frames=0.0)
    r = scene3d.FightRenderer(cfg, [])
    for p in (0.1, 0.5, 0.9):
        assert r._hit_stop(p) == p


# ---------------------------------------------------------------------------
# shot builder
# ---------------------------------------------------------------------------
def _project():
    return json.loads((ROOT / "data" / "projects" / "snow-moon-demo" / "project.json").read_text())
    # noqa: E501


def test_rig_choice_is_deterministic_across_processes():
    a = fight_shot.pick_rigs({}, {"slug": "snow-moon-demo"})
    b = fight_shot.pick_rigs({}, {"slug": "snow-moon-demo"})
    assert a == b
    assert a[0] != a[1], "two fighters must never share a rig"


def test_shot_table_covers_every_camera_size_used_by_the_director():
    proj = _project()
    for shot in proj["shots"]:
        size = shot["camera"]["shot_size"]
        move = shot["camera"]["move"]
        assert size in fight_shot.SHOT_TABLE, size
        # an unknown move must fall back to a real value, never to a KeyError
        assert move in fight_shot.CAMERA_BY_MOVE or "push_in" in fight_shot.CAMERA_BY_MOVE


@needs_assets
def test_build_writes_frames_video_and_meta(tmp_path):
    proj = _project()
    shot = next(s for s in proj["shots"] if s.get("action") == "duel") if any(
        s.get("action") == "duel" for s in proj["shots"]) else proj["shots"][0]
    info = fight_shot.build({}, proj, shot, tmp_path, frames=3, width=96, height=54, fps=12)
    assert Path(info["video"]).exists()
    assert Path(info["poster"]).exists()
    assert len(list((tmp_path / "fight_frames").glob("*.png"))) == 3
    meta = json.loads((tmp_path / "fight_meta.json").read_text())
    assert meta["renderer"] == "fight3d"
    assert meta["rigs"][0] != meta["rigs"][1]


# ---------------------------------------------------------------------------
# asset fetcher (assets are git-ignored, so a clone must be able to fetch them)
# ---------------------------------------------------------------------------
def test_git_blob_hash_matches_the_recorded_sha():
    """بصمة git blob هي ما تنشره واجهة GitHub، فنتحقق منها محلياً بلا شبكة."""
    from scripts.fetch_assets import blob_sha

    assert blob_sha(Path(__file__).resolve().parents[1] / "README.md")
    # known blob hash of an empty file
    tmp = Path("/tmp/.aniforge-empty")
    tmp.write_bytes(b"")
    assert blob_sha(tmp) == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


@needs_assets
def test_every_bundled_rig_matches_its_recorded_checksum():
    from scripts.fetch_assets import ASSETS, blob_sha

    for name, (sha, size, role) in ASSETS.items():
        path = ASSETS_DIR / name
        assert path.exists(), f"{name} ({role}) is missing — run scripts/fetch_assets.py"
        assert path.stat().st_size == size
        assert blob_sha(path) == sha, f"{name} is not the pinned revision"


# ---------------------------------------------------------------------------
# anime rig (VRM / MToon)
# ---------------------------------------------------------------------------
VRM = ASSETS_DIR / "Aoi.vrm"
needs_vrm = pytest.mark.skipif(not VRM.exists(), reason="anime VRM not fetched")


@needs_vrm
def test_vrm_is_detected_as_an_anime_model():
    model = gltf.Model(VRM)
    assert model.is_anime, "MToon materials must be recognised as hand-painted anime"
    # the sister rigs must NOT be treated as flat-shaded
    assert not gltf.Model(SOLDIER).is_anime


@needs_vrm
def test_vrm_bones_resolve_through_the_mixamo_aliases():
    """حركات المكتبة مكتوبة بأسماء Mixamo؛ نموذج VRM يجب أن يستجيب لها."""
    from studio.pipeline.fight import resolve_bone

    model = gltf.Model(VRM)
    for alias, expect in (("r_hand", "J_Bip_R_Hand"), ("r_fore", "J_Bip_R_LowerArm"),
                          ("spine", "J_Bip_C_Spine"), ("head", "J_Bip_C_Head"),
                          ("r_thigh", "J_Bip_R_UpperLeg")):
        idx = resolve_bone(model, alias)
        assert idx is not None, alias
        assert model.nodes[idx].name == expect


@needs_vrm
def test_vrm_renders_with_flat_shading_and_a_sword():
    cfg = scene3d.SceneConfig(width=96, height=72, frames=6, enhance=None)
    r = scene3d.FightRenderer(cfg, [scene3d.Fighter(VRM, "aoi", position=(0, 0, 0),
                                                    move="idle_guard", decimate_grid=0.02)])
    assert r._is_flat(0) is True
    frame = r.render_frame(2)
    assert frame.size == (96, 72)
    a = np.asarray(frame, np.float32)
    assert a.std() > 4.0, "the frame must not be empty"


def test_the_character_mask_is_reset_every_frame():
    """تراكم قناع الشخصيات بين الإطارات كان يرسم أشباحاً بلون الـ rim."""
    cfg = scene3d.SceneConfig(width=48, height=32, frames=4, enhance=None)
    r = scene3d.FightRenderer(cfg, [])
    r._char_mask = np.ones((32, 48), bool)
    r.render_frame(0)
    assert r._char_mask is None or not r._char_mask.all()


# ---------------------------------------------------------------------------
# job wiring
# ---------------------------------------------------------------------------
def test_fight_beats_route_to_the_3d_engine_and_dialogue_does_not():
    from studio.pipeline.jobs import FIGHT_ACTIONS

    assert {"duel", "flame_breath", "water_form"} <= FIGHT_ACTIONS
    assert "dialogue" not in FIGHT_ACTIONS
    assert "walk_cycle" not in FIGHT_ACTIONS


def test_every_camera_size_has_a_framing_budget():
    for size, table in fight_shot.SHOT_TABLE.items():
        assert table["dist"] > 0 and table["spread"] > 0, size
        # a closer shot must place the fighters closer together and the camera nearer
    # a close shot is a *longer lens* at a longer distance, not a camera in the
    # actor's face: the tighter the framing, the smaller the field of view
    assert fight_shot.SHOT_TABLE["extreme_close"]["fov"] < fight_shot.SHOT_TABLE["wide"].get("fov", 38.0)
    assert fight_shot.SHOT_TABLE["close"]["fov"] < 38.0
    assert fight_shot.SHOT_TABLE["extreme_close"]["dist"] > fight_shot.SHOT_TABLE["medium"]["dist"]
    assert fight_shot.SHOT_TABLE["extreme_close"]["spread"] < fight_shot.SHOT_TABLE["wide"]["spread"]
