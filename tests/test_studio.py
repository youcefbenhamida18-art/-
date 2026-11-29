"""AniForge test suite — runs without Blender, GPU or network.

    pytest -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import os  # noqa: E402

os.environ.setdefault("ANIFORGE_HOME", str(ROOT / "data-test"))

from fastapi.testclient import TestClient  # noqa: E402

from studio.core.director import plan_episode, prompt_for_shot  # noqa: E402
from studio.core.models import STYLE_PRESETS, blank_project  # noqa: E402
from studio.core.store import ProjectStore  # noqa: E402
from studio.integrations import registry  # noqa: E402
from studio.pipeline import audio, edit  # noqa: E402
from studio.pipeline.blender_jobs import build_blender_job_manifest  # noqa: E402
from studio.pipeline.npr import PreviewRenderer  # noqa: E402
from studio.server import app  # noqa: E402


# ---------------------------------------------------------------------------
# director
# ---------------------------------------------------------------------------
def test_director_detects_style_and_action():
    night = plan_episode("نزال ليلي تحت القمر في معركة", runtime_s=20)
    assert night["style"]["preset"] == "demon_slayer_night"
    snow = plan_episode("فتاة تبحث عن أخيها في الثلج", runtime_s=20)
    assert snow["style"]["preset"] == "snow_finale"
    fire = plan_episode("تنفس النار وإطلاق اللهب", runtime_s=20)
    assert fire["plan"]["action"] == "flame_breath"
    talk = plan_episode("حوار هادئ بين اثنين", runtime_s=20)
    assert talk["plan"]["action"] == "dialogue"


def test_director_is_deterministic_with_seed():
    a = plan_episode("نزال في الليل", runtime_s=30, seed=42)
    b = plan_episode("نزال في الليل", runtime_s=30, seed=42)
    assert [s["seed"] for s in a["shots"]] == [s["seed"] for s in b["shots"]]
    assert a["plan"]["shot_count"] == b["plan"]["shot_count"]
    c = plan_episode("نزال في الليل", runtime_s=30, seed=43)
    assert [s["seed"] for s in a["shots"]] != [s["seed"] for s in c["shots"]]


def test_director_shot_structure():
    p = plan_episode("ثلاثة محاربين يواجهون شيطاناً", runtime_s=40, characters=3)
    assert len(p["characters"]) == 3
    assert len(p["shots"]) >= 3
    for shot in p["shots"]:
        assert shot["frames"] > 0
        assert shot["camera"]["move"] in {
            "push_in", "dolly_back", "orbit_arc", "rise_crane", "handheld", "whip_pan", "macro_eyes", "static"
        }
        assert shot["style"] in STYLE_PRESETS
        prompt = prompt_for_shot(p, shot)
        assert "Demon Slayer" in prompt and len(prompt) > 200
    assert p["plan"]["estimated_runtime_s"] > 0
    assert p["plan"]["checklist"]


def test_director_extracts_names_and_handles_empty():
    p = plan_episode("بطلنا اسمه تانجيرو يواجه شيطاناً", runtime_s=20)
    assert p["characters"][0]["name"] == "تانجيرو"
    with pytest.raises(ValueError):
        plan_episode("   ")


# ---------------------------------------------------------------------------
# store
# ---------------------------------------------------------------------------
def test_store_roundtrip(tmp_path):
    store = ProjectStore(tmp_path)
    p = plan_episode("نزال", title="Store Test", runtime_s=12)
    p["slug"] = "store-test"
    store.save(p)
    loaded = store.load("store-test")
    assert loaded["title"] == "Store Test"
    assert len(loaded["shots"]) == len(p["shots"])
    assert any(item["slug"] == "store-test" for item in store.list())

    def _rename(proj):
        proj["title"] = "Renamed"
        return proj

    store.mutate("store-test", _rename)
    assert store.load("store-test")["title"] == "Renamed"
    store.delete("store-test")
    assert not store.exists("store-test")


def test_store_slug_dedupe(tmp_path):
    store = ProjectStore(tmp_path)
    a = store.create("Same Name")
    b = store.create("Same Name")
    assert a["slug"] != b["slug"]


# ---------------------------------------------------------------------------
# renderer
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("style", list(STYLE_PRESETS.keys()))
def test_renderer_every_style(style, tmp_path):
    p = plan_episode("نزال في الليل", title="R", runtime_s=8, style=style)
    p["slug"] = f"render-{style}"
    shot = p["shots"][0]
    shot["frames"] = 4
    shot["resolution"] = [640, 360]
    r = PreviewRenderer(p, shot, tmp_path, max_w=640)
    frame = r.render_frame(2, 4)
    assert frame.size == (640, 360)
    px = frame.convert("RGB").load()
    assert len({px[x, 40] for x in range(0, 640, 40)}) > 1  # not a flat image


def test_renderer_outputs_mp4(tmp_path):
    p = plan_episode("نزال في الليل", title="R", runtime_s=8)
    p["slug"] = "render-mp4"
    shot = p["shots"][0]
    shot["frames"] = 6
    shot["resolution"] = [480, 270]
    info = PreviewRenderer(p, shot, tmp_path, max_w=480).render()
    video = Path(info["video"])
    assert video.exists() and video.stat().st_size > 10_000
    assert Path(info["poster"]).exists()
    assert info["frames"] == 6
    assert edit.probe_duration(video) > 0.1


# ---------------------------------------------------------------------------
# audio
# ---------------------------------------------------------------------------
def test_visemes_cover_the_line():
    text = "هذه الليلة لن أهرب بعد الآن."
    vis = audio.visemes_from_text(text, wpm=150)
    assert vis, "visemes must not be empty"
    assert vis[-1]["end"] > 1.0
    for v in vis[:-1]:
        assert v["end"] >= v["start"]
        assert v["value"] in audio.VISEME_SHAPES
    o, w = audio.mouth_at(vis, vis[0]["start"] + 0.01)
    assert 0 <= o <= 1 and 0 <= w <= 1


def test_voice_synthesis_and_score(tmp_path):
    info = audio.voice_for_text("سأحمي أختي.", tmp_path / "v.wav", speaker="female_hero")
    assert info["path"] and Path(info["path"]).exists()
    assert info["duration_s"] > 0.3
    score = audio.procedural_score(2.0, "battle", seed=1)
    assert score.shape[0] == int(2.0 * audio.SR)
    assert float(abs(score).max()) > 0.1
    out = audio.write_wav(tmp_path / "s.wav", score)
    assert out.exists() and out.stat().st_size > 1000


def test_rhubarb_export(tmp_path):
    vis = audio.visemes_from_text("مرحبا", wpm=150)
    path = audio.write_rhubarb_json(vis, tmp_path / "mouth.json", 1.2)
    payload = json.loads(path.read_text())
    assert payload["mouthCues"][0]["value"] in audio.VISEME_SHAPES


# ---------------------------------------------------------------------------
# blender manifest
# ---------------------------------------------------------------------------
def test_blender_manifest(tmp_path):
    p = plan_episode("نزال في الليل", title="B", runtime_s=10)
    p["slug"] = "blender-manifest"
    shot = p["shots"][0]
    manifest = build_blender_job_manifest(p, shot, tmp_path)
    assert manifest["render"]["engine"] == "BLENDER_EEVEE_NEXT"
    assert manifest["render"]["frame_end"] == shot["frames"]
    assert manifest["camera"]["lens_mm"] == shot["camera"]["focal_mm"]
    assert 2.0 <= manifest["ai"]["motion_score"] <= 4.0
    assert set(manifest["style"]) >= {"palette", "key_temp", "rim_color", "cel_steps", "outline_px"}
    assert (tmp_path / "blender_job.json").exists()
    assert manifest["passes"]["depth"] and manifest["passes"]["lineart"]


# ---------------------------------------------------------------------------
# integrations registry
# ---------------------------------------------------------------------------
def test_integrations_catalogue_is_honest():
    statuses = registry.all_status()
    slugs = {s["slug"] for s in statuses}
    assert {"anisora", "blender", "goo_engine", "comfyui", "piper", "lipsync", "kitsu"} <= slugs
    for s in statuses:
        assert s["repo"].startswith("https://github.com/")
        assert s["license"]
        assert s["commercial_ok"] in {"yes", "yes_with_conditions", "no", "check"}
        assert isinstance(s["available"], bool)
        assert s["install"], "every integration must ship install steps"
        if not s["available"]:
            assert s["detail"], "unavailable integrations must explain why"


def test_stage_report_covers_every_stage():
    report = registry.stage_report()
    assert {r["stage"] for r in report} >= {"direction", "render", "audio", "lipsync", "edit"}
    for row in report:
        assert row["tools"] >= 1
        assert row["builtin_fallback"] is True


def test_anisora_command_shape(tmp_path):
    from studio.integrations import anisora

    shot = {"frames": 48, "fps": 24, "motion": 0.5, "seed": 7, "resolution": [1280, 720], "negative": "blur"}
    cmd = anisora.build_command(tmp_path / "k.png", tmp_path / "o.mp4", "anime shot", shot)
    joined = " ".join(cmd)
    assert "--motion_score 3.0" in joined
    assert "--num_frames 48" in joined
    plan = anisora.plan_only(tmp_path / "k.png", "anime shot", shot)
    assert plan["motion_score"] == 3.0
    assert "Index-anisora" in plan["reference"]


# ---------------------------------------------------------------------------
# api
# ---------------------------------------------------------------------------
@pytest.fixture()
def client():
    return TestClient(app)


def test_api_health_and_presets(client):
    assert client.get("/api/health").json()["ok"] is True
    presets = client.get("/api/presets").json()
    assert len(presets["styles"]) == len(STYLE_PRESETS)
    assert len(presets["camera_moves"]) == 8


def test_api_full_project_lifecycle(client):
    created = client.post("/api/projects", json={
        "title": "API Lifecycle", "brief": "نزال ليلي بين محاربين في الثلج", "runtime_s": 12, "characters": 2,
    }).json()
    slug = created["slug"]
    assert created["stats"]["shots"] >= 3

    detail = client.get(f"/api/projects/{slug}").json()
    assert detail["plan"]["style"]
    shot = detail["shots"][0]
    assert "Demon Slayer" in shot["prompt"]

    updated = client.put(f"/api/projects/{slug}/shots/{shot['id']}", json={
        "title": "Edited", "frames": 12, "camera": {"move": "orbit_arc"},
    }).json()
    assert updated["title"] == "Edited"
    assert updated["camera"]["move"] == "orbit_arc"
    assert updated["duration_s"] == 0.5

    new_shot = client.post(f"/api/projects/{slug}/shots", json={"title": "Extra", "frames": 10}).json()
    assert new_shot["code"].startswith("SH")

    ch = client.post(f"/api/projects/{slug}/characters", json={"name": "Zenitsu", "role": "rival"}).json()
    assert ch["id"]
    client.put(f"/api/projects/{slug}/characters/{ch['id']}", json={"outfit": {"accent": "#00ffaa"}})

    voice = client.post(f"/api/projects/{slug}/shots/{new_shot['id']}/voice")
    assert voice.status_code == 400  # no dialogue yet → honest 400

    pkg = client.post(f"/api/projects/{slug}/shots/{shot['id']}/blender-package").json()
    assert pkg["manifest"]["render"]["frame_end"] == 12

    jobs = client.get(f"/api/jobs?project={slug}").json()
    assert isinstance(jobs["jobs"], list)

    assert client.delete(f"/api/projects/{slug}/shots/{new_shot['id']}").json()["deleted"] == new_shot["id"]
    assert client.delete(f"/api/projects/{slug}").status_code == 200
    assert client.get(f"/api/projects/{slug}").status_code == 404


def test_api_plan_endpoint(client):
    created = client.post("/api/projects", json={"title": "Plan Test"}).json()
    slug = created["slug"]
    planned = client.post(f"/api/projects/{slug}/plan", json={
        "brief": "حوار هادئ في غابة الزهور بين البطل ومعلمه", "runtime_s": 20, "characters": 2,
    }).json()
    assert planned["plan"]["action"] == "dialogue"
    assert planned["stats"]["shots"] > 0
    client.delete(f"/api/projects/{slug}")


def test_api_integrations_endpoint(client):
    body = client.get("/api/integrations").json()
    assert len(body["integrations"]) >= 10
    assert any(i["slug"] == "anisora" for i in body["integrations"])
    assert client.get("/api/integrations/anisora").json()["name"].startswith("bilibili")


def test_media_route_rejects_traversal(client):
    assert client.get("/media/../project.json").status_code in (404, 400)


def test_static_ui_is_served(client):
    html = client.get("/")
    assert html.status_code == 200
    assert "AniForge" in html.text
    assert client.get("/app.js").status_code == 200


def test_shot_size_actually_changes_framing(tmp_path):
    """Wide and close-up must not produce the same picture (a real production bug
    we fixed: every shot was rendered at medium size)."""
    p = plan_episode("نزال في الليل", title="Framing", runtime_s=8)
    p["slug"] = "framing"
    shot = dict(p["shots"][0])
    shot["camera"] = dict(shot["camera"], move="static")
    shot["frames"] = 4
    shot["resolution"] = [480, 270]

    def frame(size):
        s = dict(shot, camera=dict(shot["camera"], shot_size=size))
        return PreviewRenderer(p, s, tmp_path / size, max_w=480).render_frame(2, 4)

    wide = frame("extreme_wide").convert("L")
    close = frame("extreme_close").convert("L")
    diff = sum(abs(a - b) for a, b in zip(wide.getdata(), close.getdata())) / (480 * 270)
    # a night scene is dark, so absolute luminance differences stay small; a
    # genuinely different framing still scores ~16, identical framings ~0-2
    assert diff > 8, f"shot sizes render almost identically (mean diff {diff:.1f})"

    # a close-up crops the cast down to the focused character
    r_close = PreviewRenderer(p, dict(shot, camera=dict(shot["camera"], shot_size="close")), tmp_path / "c", max_w=480)
    _, _, focus = r_close._framing()
    assert focus is True


def test_flame_fx_is_additive_not_a_flat_band(tmp_path):
    p = plan_episode("تنفس النار في الليل", title="Flame", runtime_s=8)
    p["slug"] = "flame"
    shot = dict(p["shots"][0], action="flame_breath", frames=4, resolution=[480, 270])
    r = PreviewRenderer(p, shot, tmp_path, max_w=480)
    frame = r.render_frame(3, 4).convert("RGB")
    px = list(frame.getdata())
    warm = sum(1 for r_, g_, b_ in px if r_ > 200 and g_ > 120 and b_ < 140)
    assert warm > 400, "flame jet should light a meaningful warm area"
    # the jet must not wash out the whole frame
    assert warm < len(px) * 0.35
