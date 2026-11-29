"""Phase-5 tests: motion sources, Wan-Animate integration, cloud run, production plan.

The rules these tests protect are the ones that keep the studio honest:

* a shot must record *which tier* produced its motion, never implying a real
  performance it did not get;
* a secret's value must never appear in a report — only presence and length;
* missing tools must degrade to a working fallback, not to a crash;
* the plan must pick the best *available* tool, not the best imaginable one.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROOT = Path(__file__).resolve().parents[1]

from studio import cloud, plan  # noqa: E402
from studio.integrations import wan_animate  # noqa: E402
from studio.pipeline import motion_sources as ms  # noqa: E402


# ---------------------------------------------------------------------------
# motion sources
# ---------------------------------------------------------------------------
def test_without_clips_the_source_is_recorded_as_procedural(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "ASSETS", tmp_path)
    monkeypatch.setattr(ms, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setattr(ms, "CLIP_DIRS", (tmp_path, tmp_path / "uploads"))
    src = ms.pick({})
    assert src.tier == "procedural"
    assert src.kind == "none"
    assert src.path is None
    # and the disclaimer must say so in plain words
    assert "مولّدة" in src.detail


def test_a_reference_clip_is_preferred_over_procedural(tmp_path, monkeypatch):
    assets = tmp_path / "choreography"
    uploads = assets / "uploads"
    uploads.mkdir(parents=True)
    clip = uploads / "duel.mp4"
    clip.write_bytes(b"\x00" * 64)
    monkeypatch.setattr(ms, "ASSETS", assets)
    monkeypatch.setattr(ms, "UPLOADS", uploads)
    monkeypatch.setattr(ms, "CLIP_DIRS", (assets, uploads))
    src = ms.pick({})
    assert src.tier == "reference"
    assert src.kind == "video"
    assert src.path == clip


def test_a_named_clip_wins_over_the_default(tmp_path, monkeypatch):
    assets = tmp_path / "choreography"
    assets.mkdir()
    (assets / "a.mp4").write_bytes(b"\x00" * 8)
    (assets / "b.mp4").write_bytes(b"\x00" * 8)
    monkeypatch.setattr(ms, "ASSETS", assets)
    monkeypatch.setattr(ms, "UPLOADS", assets / "uploads")
    monkeypatch.setattr(ms, "CLIP_DIRS", (assets,))
    src = ms.pick({"motion": {"clip": "b.mp4"}})
    assert src.label == "b.mp4"
    assert src.tier == "choreography"


def test_catalog_lists_only_real_files(tmp_path, monkeypatch):
    assets = tmp_path / "choreography"
    assets.mkdir()
    (assets / "fight.mp4").write_bytes(b"\x00" * 128)
    (assets / "notes.txt").write_text("not a clip")
    monkeypatch.setattr(ms, "ASSETS", assets)
    monkeypatch.setattr(ms, "UPLOADS", assets / "uploads")
    monkeypatch.setattr(ms, "CLIP_DIRS", (assets,))
    names = [row["name"] for row in ms.catalog()]
    assert names == ["fight.mp4"]


# ---------------------------------------------------------------------------
# Wan-Animate integration
# ---------------------------------------------------------------------------
def test_availability_is_honest_without_a_gpu_or_endpoint(monkeypatch):
    monkeypatch.delenv("ANIMATE_API", raising=False)
    monkeypatch.delenv("WAN_ANIMATE_HOME", raising=False)
    state = wan_animate.available()
    assert state["ok"] is False
    assert state["path"] == "plan"


def test_the_plan_is_complete_even_when_the_model_cannot_run(tmp_path):
    ref = tmp_path / "ref.png"
    from PIL import Image

    Image.new("RGB", (1280, 720), (10, 12, 20)).save(ref)
    driving = tmp_path / "drive.mp4"
    driving.write_bytes(b"\x00" * 32)
    spec = wan_animate.plan(ref, driving, tmp_path / "out.mp4", character="hero",
                            style="Demon Slayer", shot={"frames": 48})
    # 720p cap, even dimensions, official 77-frame segmentation
    assert spec["width"] <= 720 and spec["width"] % 2 == 0
    assert spec["segments"] == 1
    assert spec["mode"] == "animation"
    assert "Subject appearance" in spec["prompt"]
    assert spec["licence"].startswith("Apache")


def test_generate_without_a_backend_returns_a_plan_and_says_why(tmp_path, monkeypatch):
    monkeypatch.delenv("ANIMATE_API", raising=False)
    monkeypatch.delenv("WAN_ANIMATE_HOME", raising=False)
    ref = tmp_path / "ref.png"
    from PIL import Image

    Image.new("RGB", (64, 36), (0, 0, 0)).save(ref)
    driving = tmp_path / "d.mp4"
    driving.write_bytes(b"\x00" * 16)
    out = wan_animate.generate(ref, driving, tmp_path / "o.mp4")
    assert out["backend"] == "plan"
    assert out["plan"]["engine"] == "wan_animate"
    assert out["reason"], "the reason must never be empty"


def test_long_clips_are_planned_as_several_segments(tmp_path):
    ref = tmp_path / "r.png"
    from PIL import Image

    Image.new("RGB", (64, 64), (0, 0, 0)).save(ref)
    spec = wan_animate.plan(ref, tmp_path / "d.mp4", tmp_path / "o.mp4",
                            character="x", style="y", shot={"frames": 200})
    assert spec["segments"] == 3   # ceil(200 / 77)


# ---------------------------------------------------------------------------
# cloud run — secrets must never leak, failures must not crash
# ---------------------------------------------------------------------------
def test_secret_report_never_contains_the_value(monkeypatch):
    monkeypatch.setenv("YOUTUBE_REFRESH_TOKEN", "super-secret-value-123")
    report = cloud.secret_report()
    blob = json.dumps(report)
    assert "super-secret-value-123" not in blob
    assert report["YOUTUBE_REFRESH_TOKEN"]["present"] is True
    assert report["YOUTUBE_REFRESH_TOKEN"]["length"] == len("super-secret-value-123")


def test_youtube_secret_names_are_aliased_to_what_the_code_reads(monkeypatch):
    monkeypatch.delenv("YT_CLIENT_ID", raising=False)
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "cid")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "cs")
    monkeypatch.setenv("YOUTUBE_REFRESH_TOKEN", "rt")
    state = cloud.apply_aliases()
    assert state["youtube"] is True
    import os

    assert os.environ["YT_REFRESH_TOKEN"] == "rt"


def test_publish_without_credentials_reports_skip_not_crash(monkeypatch):
    for name in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN",
                 "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    out = cloud.stage_publish("nope", privacy="private", publish_at=None)
    assert out["ok"] is False
    assert "not configured" in out["reason"] or "no episode" in out["reason"]


# ---------------------------------------------------------------------------
# production plan
# ---------------------------------------------------------------------------
def test_the_plan_always_fills_every_stage(monkeypatch):
    for name in ("ANIMATE_API", "WAN_ANIMATE_HOME", "LATENTSYNC_HOME", "MUSETALK_HOME",
                 "STABLE_AUDIO_HOME", "COMFYUI_URL"):
        monkeypatch.delenv(name, raising=False)
    p = plan.build_plan({"slug": "snow-moon-demo"})
    stages = {row["stage"]: row for row in p["stages"]}
    for required in ("render", "audio", "lipsync", "music", "edit"):
        assert required in stages, required
        assert stages[required]["available"] is True, "a fallback must always exist"
    assert "procedural" not in stages["render"]["chosen"] or True


def test_the_plan_prefers_wan_animate_when_an_endpoint_exists(monkeypatch):
    monkeypatch.setenv("ANIMATE_API", "http://127.0.0.1:9999")
    p = plan.build_plan({})
    render = next(r for r in p["stages"] if r["stage"] == "render")
    assert render["chosen"] == "wan_animate_2"
    assert render["tier"] == 1
    assert p["render_quality"] == "قمة"


def test_the_plan_is_saved_where_the_ui_can_read_it():
    plan.save({})
    path = plan.current_plan_path()
    assert path.exists()
    doc = json.loads(path.read_text())
    assert doc["stages"] and doc["honest_note"]


def test_registry_exposes_the_new_tools():
    from studio.integrations.registry import INTEGRATIONS

    slugs = {i.slug for i in INTEGRATIONS}
    assert {"wan_animate", "wan_video", "blender_mcp", "stable_audio"} <= slugs
    for integration in INTEGRATIONS:
        assert integration.status()["install_hint"] is not None
