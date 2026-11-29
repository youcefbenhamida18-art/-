"""Phase-2 tests: render farm, asset gate, YouTube publishing, demo-vid bridge.

No network is used: the farm is exercised in-process, YouTube through a stubbed
urlopen, and the MCP transport through a fake JSON-RPC pipe.
"""
from __future__ import annotations

import io
import json
import os
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROOT = Path(__file__).resolve().parents[1]

from studio.assets import library as asset_lib          # noqa: E402
from studio.integrations import demo_vid_mcp, youtube  # noqa: E402


# ---------------------------------------------------------------------------
# asset library gates
# ---------------------------------------------------------------------------
def test_catalogue_passes_its_own_quality_gate():
    assert asset_lib.validate_catalogue() == []


def test_every_entry_is_at_least_9_of_10_and_documented():
    for e in asset_lib.CATALOGUE:
        assert e.quality >= 9, e.slug
        assert e.url.startswith("https://"), e.slug
        assert e.role.strip() and e.install.strip(), e.slug
        assert e.commercial_ok in {"yes", "yes_with_conditions", "no"}


def test_non_commercial_assets_are_never_offered_as_commercial():
    commercial = {e["slug"] for e in asset_lib.query(commercial_only=True)}
    for e in asset_lib.CATALOGUE:
        if e.commercial_ok == "no":
            assert e.slug not in commercial


def test_validate_catches_a_bad_entry():
    bad = asset_lib.AssetEntry(
        slug="bad", name="Bad", kind="character", url="http://insecure", license="none",
        commercial_ok="maybe", quality=5, format="x", stage=["character"], role="", install="",
    )
    problems = asset_lib.validate_catalogue([bad])
    assert len(problems) >= 4


def test_scan_indexes_real_files_and_reports_coverage(tmp_path):
    (tmp_path / "hero.vrm").write_bytes(b"x" * 1000)
    (tmp_path / "sky.exr").write_bytes(b"x" * 5000)
    (tmp_path / "notes.txt").write_text("ignored")
    report = asset_lib.scan(tmp_path)
    assert report["files"] == 2
    assert set(report["by_kind"]) == {"character", "hdri"}
    cov = asset_lib.coverage(report)
    assert cov["readiness"] > 0
    assert any(m["kind"] == "weights" for m in cov["missing"])


# ---------------------------------------------------------------------------
# render farm protocol
# ---------------------------------------------------------------------------
@pytest.fixture()
def hub(tmp_path, monkeypatch):
    from studio.farm import hub as hub_mod

    monkeypatch.setattr(hub_mod, "STATE", tmp_path / "state.json")
    monkeypatch.setenv("ANIFORGE_FARM_TOKEN", "s3cret")
    return hub_mod.FarmHUB()


def test_farm_requires_a_token(hub):
    from studio.farm.hub import auth_ok

    assert auth_ok("Bearer s3cret") is True
    assert auth_ok("Bearer nope") is False
    assert auth_ok(None) is False


def test_farm_is_disabled_without_token(hub, monkeypatch):
    monkeypatch.delenv("ANIFORGE_FARM_TOKEN")
    assert hub.snapshot()["enabled"] is False


def test_worker_claims_queued_job_and_reports_back(hub):
    hub.register({"name": "kaggle-t4", "capabilities": ["aniforge_preview", "blender"], "gpu": "T4"})
    job = hub.enqueue("demo", "shot-1", "SH001")
    hb = hub.heartbeat("wkr_x", {}) if "wkr_x" in hub.workers else None
    wid = next(iter(hub.workers))
    hb = hub.heartbeat(wid, {})
    assert hb["job"]["id"] == job.id
    assert hub.jobs[job.id].status == "claimed"
    hub.progress(job.id, 0.5, "halfway")
    hub.complete(job.id, ok=True, result={"renderer": "blender"})
    assert hub.jobs[job.id].status == "done"
    assert hub.workers[wid].jobs_done == 1
    assert hub.workers[wid].status == "idle"


def test_job_is_requeued_when_its_worker_disappears(hub, monkeypatch):
    hub.register({"name": "flaky"})
    wid = next(iter(hub.workers))
    job = hub.enqueue("demo", "shot-2", "SH002")
    hub.heartbeat(wid, {})
    hub.workers[wid].status = "offline"
    hub.workers[wid].last_seen = 0
    hub._sweep()
    assert hub.jobs[job.id].status == "queued"
    assert hub.jobs[job.id].message.startswith("requeued")


def test_enqueue_is_idempotent(hub):
    a = hub.enqueue("demo", "shot-3", "SH003")
    b = hub.enqueue("demo", "shot-3", "SH003")
    assert a.id == b.id
    assert hub.queue_depth()["queued"] == 1


def test_worker_only_gets_jobs_it_advertised(hub):
    hub.register({"name": "cpu-worker", "capabilities": ["aniforge_preview"]})
    wid = next(iter(hub.workers))
    hub.enqueue("demo", "shot-4", "SH004", renderer="anisora")
    assert hub.heartbeat(wid, {})["job"] is None


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------
def test_youtube_status_helpers_report_missing_credentials(monkeypatch):
    for var in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    assert youtube.available() is False
    with pytest.raises(RuntimeError):
        youtube.access_token()


def test_youtube_metadata_is_within_api_limits():
    project = {
        "title": "Blade of the Snow Moon", "logline": "مبارزة أخيرة على قمة جليدية.",
        "style": {"preset": "demon_slayer_night"}, "characters": [{"name": "رين"}, {"name": "كاجي"}],
        "shots": [{"frames": 24}] * 8, "engine": {"fps": 24},
    }
    meta = youtube.build_metadata(project, Path("episode.mp4"))
    assert len(meta["title"]) <= 100
    assert len(meta["description"]) <= 5000
    assert len(meta["tags"]) <= 35
    assert "رين" in meta["description"]


def test_resumable_upload_handles_308_and_returns_video(monkeypatch, tmp_path):
    """A 308 means 'keep uploading' — the client must not raise."""
    import urllib.error

    video = tmp_path / "episode.mp4"
    video.write_bytes(b"0" * (600 * 1024))
    calls = {"put": 0, "thumbnail": 0}

    class Resp(io.BytesIO):
        def __init__(self, body=b"", status=200, headers=None):
            super().__init__(body)
            self.status = status
            self.headers = headers or {}

        def read(self, *a):
            return super().read(*a)

    monkeypatch.setenv("YT_CLIENT_ID", "cid")
    monkeypatch.setenv("YT_CLIENT_SECRET", "sec")
    monkeypatch.setenv("YT_REFRESH_TOKEN", "rt")
    monkeypatch.setattr(youtube, "access_token", lambda: "token")

    def fake_urlopen(req, timeout=60):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url == youtube.TOKEN_URL:
            return Resp(json.dumps({"access_token": "token"}).encode())
        if "uploadType=resumable" in url:
            return Resp(b"", 200, {"Location": "https://upload.example/session"})
        if "session" in url:
            calls["put"] += 1
            if calls["put"] == 1:
                raise urllib.error.HTTPError(url, 308, "Resume Incomplete", {}, io.BytesIO(b""))
            return Resp(json.dumps({"id": "vid123", "status": {"privacyStatus": "unlisted"}}).encode())
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr(youtube.urllib.request, "urlopen", fake_urlopen)
    info = youtube.upload(video, title="t", description="d", privacy="unlisted")
    assert info["video_id"] == "vid123"
    assert info["url"].endswith("vid123")
    assert calls["put"] == 2


# ---------------------------------------------------------------------------
# demo-vid-mcp
# ---------------------------------------------------------------------------
def test_srt_parser_returns_timed_cues():
    cues = demo_vid_mcp.parse_srt(
        "1\n00:00:01,000 --> 00:00:03,500\nمرحباً\n\n2\n00:00:04,000 --> 00:00:06,250\nالنهاية\n"
    )
    assert [round(c["start"], 2) for c in cues] == [1.0, 4.0]
    assert cues[1]["text"] == "النهاية"


def test_trailer_script_targets_the_studio_ui():
    project = {"slug": "snow-moon-demo", "title": "أغنية القمر"}
    script = demo_vid_mcp.script_for_project(project, "http://localhost:8000")
    assert "scenes:" in script and "narration" in script
    assert "snow-moon-demo" in script


def test_mcp_client_speaks_jsonrpc_over_stdio(monkeypatch):
    """Drive the real StdioMCP class with a fake MCP server script."""
    fake = (
        "import sys, json\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    if 'id' not in msg:\n"
        "        continue\n"
        "    m = msg['method']\n"
        "    if m == 'initialize':\n"
        "        out = {'jsonrpc':'2.0','id':msg['id'],'result':{'protocolVersion':'2024-11-05','tools':[]}}\n"
        "    elif m == 'tools/list':\n"
        "        out = {'jsonrpc':'2.0','id':msg['id'],'result':{'tools':[{'name':'demo_vid_list'},{'name':'demo_vid_generate'}]}}\n"
        "    elif m == 'tools/call':\n"
        "        args = msg['params']['arguments']\n"
        "        text = json.dumps({'ok': True, 'tool': msg['params']['name'], 'repo': args.get('repo')})\n"
        "        out = {'jsonrpc':'2.0','id':msg['id'],'result':{'content':[{'type':'text','text':text}]}}\n"
        "    else:\n"
        "        out = {'jsonrpc':'2.0','id':msg['id'],'error':{'message':'nope'}}\n"
        "    print(json.dumps(out), flush=True)\n"
    )
    client = demo_vid_mcp.StdioMCP([sys.executable, "-c", fake])
    try:
        assert client.list_tools()[0]["name"] in {"demo_vid_list", "demo_vid_generate"}
        # _unwrap parses the JSON text payload
        result = demo_vid_mcp._unwrap(client.request("tools/call", {
            "name": "demo_vid_generate", "arguments": {"repo": "youcef/studio"}}))
        assert result["repo"] == "youcef/studio"
    finally:
        client.close()


def test_demo_vid_available_detects_configured_url(monkeypatch):
    monkeypatch.delenv("DEMO_VID_MCP_CMD", raising=False)
    monkeypatch.setenv("DEMO_VID_MCP_URL", "http://127.0.0.1:11134/mcp")
    assert demo_vid_mcp.available() is True


# ---------------------------------------------------------------------------
# enhancement stage (the "does it look drawn" layer)
# ---------------------------------------------------------------------------
def _flat_frame(w=160, h=90, sky=(0.05, 0.09, 0.14), glow=None):
    import numpy as np
    from PIL import Image

    arr = np.zeros((h, w, 3), dtype=np.float32)
    arr[:, :] = sky
    arr[int(h * 0.55):int(h * 0.62), :] = (0.85, 0.85, 0.9)   # a hard horizon line
    if glow:
        yy, xx = np.mgrid[0:h, 0:w]
        r = np.sqrt((xx - w * 0.6) ** 2 + (yy - h * 0.4) ** 2)
        mask = np.clip(1 - r / (w * 0.12), 0, 1)[..., None]
        arr = np.clip(arr + mask * np.array(glow, dtype=np.float32), 0, 1)
    return Image.fromarray((arr * 255).astype("uint8"), "RGB")


def test_enhance_never_clips_the_flame_to_white():
    """Regression: the bloom pass used to blow a bright core to a flat white blob."""
    import numpy as np

    from studio.pipeline.enhance import EnhanceSettings, enhance

    img = _flat_frame(glow=(0.9, 0.75, 0.5))
    out = np.asarray(enhance(img, EnhanceSettings.from_config({"preset": "cinematic_anime"})), dtype=np.float32)
    blown = (out.min(axis=2) > 250).mean()
    assert blown < 0.02, f"{blown:.1%} of the frame is clipped white"

    raw = np.asarray(img, dtype=np.float32)
    # structure must survive: the bright core keeps variation, not a flat plate
    core = out[:, :, 1] > out[:, :, 1].max() * 0.9
    assert out[:, :, 1][core].std() > 1.0
    assert raw[:, :, 1].max() > 0


def test_enhance_keeps_dark_skies_clean():
    import numpy as np

    from studio.pipeline.enhance import EnhanceSettings, enhance

    img = _flat_frame()
    out = np.asarray(enhance(img, EnhanceSettings.from_config({"preset": "cinematic_anime"})), dtype=np.float32)
    sky = out[: int(out.shape[0] * 0.35)]
    assert sky.mean() > 4, "enhancement crushed the night sky to black"
    assert sky.std() < 24, "grain/noise is visible in the sky (dirty shadows)"


def test_enhancement_presets_are_ordered_by_strength():
    from studio.pipeline.enhance import EnhanceSettings

    subtle = EnhanceSettings.from_config({"preset": "subtle"})
    cine = EnhanceSettings.from_config({"preset": "cinematic_anime"})
    for field in ("ink", "bloom", "flare", "grain", "vignette"):
        assert getattr(subtle, field) < getattr(cine, field), field


# ---------------------------------------------------------------------------
# Kaggle Blender export
# ---------------------------------------------------------------------------
def test_kaggle_export_writes_a_runnable_blender_job(tmp_path):
    import ast

    from studio.core.store import STORE
    from studio.pipeline.kaggle_export import build_job

    project = STORE.load("snow-moon-demo")
    shot = project["shots"][0]
    cfg = build_job(project, shot, tmp_path)

    for name in ("scene.py", "render_frames.py", "render.sh", "job.json", "materials.json"):
        assert (tmp_path / name).exists(), name
    ast.parse((tmp_path / "scene.py").read_text())          # generated code must parse
    ast.parse((tmp_path / "render_frames.py").read_text())
    assert (tmp_path / "render.sh").stat().st_mode & 0o111

    assert cfg["frames"] == shot["frames"]
    assert cfg["resolution"] == list(shot["resolution"])
    assert cfg["shot"]["lens"] == float(shot["camera"]["focal_mm"])
    assert cfg["cast"], "no cast exported"
    scene = (tmp_path / "scene.py").read_text()
    assert "BLENDER_EEVEE_NEXT" in scene and "ShaderNodeShaderToRGB" in scene


def test_kaggle_dataset_slug_is_valid():
    from studio.integrations import kaggle_run

    slug = kaggle_run.dataset_slug("snow-moon-demo")
    assert "/" in slug
    assert slug == slug.lower()
    assert " " not in slug and "_" not in slug


# ---------------------------------------------------------------------------
# production QA metrics
# ---------------------------------------------------------------------------
def test_qa_report_scores_the_real_episode():
    from pathlib import Path

    from scripts.produce_episode import qa_report

    episode = Path("data/projects/snow-moon-demo/renders/episode.mp4")
    if not episode.exists():
        pytest.skip("no rendered episode in this checkout")
    report = qa_report("snow-moon-demo")
    assert report["ok"] is True
    assert report["score"] >= 70
    assert len(report["checks"]) == 7
    assert (Path("data/projects/snow-moon-demo/renders") / "qa_sheet.png").exists()
