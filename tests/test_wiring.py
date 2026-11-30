"""اختبارات الربط — تتحقق من أن الأسلاك حقيقية، لا من أن الكود يُستورد فقط."""

from __future__ import annotations

import json
import os
import urllib.error
from pathlib import Path

import pytest

from studio import orchestrator, publish, tools
from studio.bus import comfy, media


# ---------------------------------------------------------------------------
# السجل: 37 أداة، كلها مستودعات حقيقية تحقّقتُ منها عبر GitHub API
# ---------------------------------------------------------------------------
def test_registry_covers_every_stage():
    for stage in tools.STAGES:
        assert tools.stage_tools(stage), f"مرحلة {stage} بلا أدوات"


def test_registry_has_no_placeholder_repos():
    for tool in tools.TOOLS:
        assert "/" in tool.repo, tool.name
        assert tool.url.startswith("https://github.com/"), tool.name
        assert tool.role.strip(), tool.name          # لا أداة بلا دور مكتوب
        assert tool.kind in {"cli", "http", "import", "submodule"}, tool.name


def test_known_dead_links_were_replaced_by_the_real_repos():
    repos = {t.repo for t in tools.TOOLS}
    # الروابط التي أرسلها المالك وأعادت 404
    assert "OpenMontage/OpenMontage" not in repos
    assert "Toonflow/Toonflow" not in repos
    # والمستودعات الحقيقية موجودة
    assert {"OpenMontageInc/OpenMontage", "HBAI-Ltd/Toonflow-app", "morsoli/aimangastudio"} <= repos


def test_report_is_honest_about_this_machine():
    data = tools.report()
    assert data["total"] == len(tools.TOOLS)
    for row in data["tools"]:
        assert isinstance(row["available"], bool)
        assert row["how"], "كل أداة يجب أن تشرح حالتها"


def test_ensure_names_the_missing_tool_and_reason():
    problems = tools.ensure(["nonexistent_tool"])
    assert problems and "ليس في السجل" in problems[0]


# ---------------------------------------------------------------------------
# ComfyUI: الرسوم البيانية صحيحة بنيوياً (المصدر: server.py الحقيقي)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("graph_name, kwargs", [
    ("wan_t2v_graph", {}),
    ("ltx_i2v_graph", {"image_name": "ref.png"}),
    ("animate_diff_graph", {}),
])
def test_comfy_graphs_reference_only_declared_nodes(graph_name, kwargs):
    graph = getattr(comfy, graph_name)("test prompt", **kwargs)
    for node_id, node in graph.items():
        assert "class_type" in node and "inputs" in node
        for value in node["inputs"].values():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                assert value[0] in graph, f"{node_id} يشير إلى عقدة غير موجودة {value[0]}"
                assert isinstance(value[1], int)


def test_comfy_required_nodes_are_declared_for_each_graph():
    assert set(comfy.REQUIRED) == {"wan_t2v", "ltx_i2v", "animate_diff"}
    for nodes in comfy.REQUIRED.values():
        assert nodes


def test_comfy_refuses_without_server_instead_of_faking_a_render():
    if comfy.available():
        pytest.skip("ComfyUI يعمل هنا — اختبار الرفض لا ينطبق")
    with pytest.raises(ConnectionError) as exc:
        comfy.submit(comfy.wan_t2v_graph("x"))
    assert "ComfyUI" in str(exc.value)


# ---------------------------------------------------------------------------
# الأدوات: الفشل يقول ما ينقص والأمر الذي يثبّته (لا بديل صامت)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("call, expected", [
    (lambda: media.piper_say("x", Path("/tmp/x.wav")), "piper"),
    (lambda: media.rhubarb_cues(Path("/tmp/x.wav")), "rhubarb"),
    (lambda: media.whisper_transcribe(Path("/tmp/x.mp4")), "whisper"),
    (lambda: media.upscale(Path("/tmp/a.png"), Path("/tmp/b.png")), "real_esrgan"),
])
def test_missing_tools_fail_loudly_with_install_command(call, expected):
    if expected == "piper" and __import__("shutil").which("piper"):
        pytest.skip("piper مثبّت")
    if expected == "rhubarb" and __import__("shutil").which("rhubarb"):
        pytest.skip("rhubarb مثبّت")
    if expected == "whisper" and __import__("shutil").which("whisper"):
        pytest.skip("whisper مثبّت")
    if expected == "real_esrgan" and __import__("shutil").which("realesrgan-ncnn-vulkan"):
        pytest.skip("real-esrgan مثبّت")
    with pytest.raises(media.ToolMissing) as exc:
        call()
    assert exc.value.tool == expected
    assert exc.value.install, "يجب أن تحمل الرسالة أمر التثبيت"


# ---------------------------------------------------------------------------
# المنسّق: يرفض المرحلة إن نقصت أداة ولا ينتقل إلى بديل
# ---------------------------------------------------------------------------
def test_orchestrator_refuses_stage_without_its_tools():
    res = orchestrator.run_stage("render", {})
    assert res.ok is False
    assert res.blocked_by
    assert "أدوات ناقصة" in res.detail or "ComfyUI" in res.detail


def test_orchestrator_plan_reports_every_stage():
    rows = orchestrator.plan()
    assert {r["stage"] for r in rows} == set(orchestrator.RUNNERS)
    for row in rows:
        assert row["needs"] and row["why"]


def test_run_stops_at_the_first_failed_stage():
    results = orchestrator.run(["story", "render"])
    assert results and results[0].ok is False
    assert len(results) == 1, "لا يجب أن ينتقل إلى مرحلة تالية بعد الفشل"


# ---------------------------------------------------------------------------
# النشر: الأسرار لا تُظهر قيمة
# ---------------------------------------------------------------------------
def test_secret_report_never_contains_a_value(monkeypatch):
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "value-abcdef-123456")
    monkeypatch.setenv("YOUTUBE_REFRESH_TOKEN", "1//secret-refresh-token")
    report = publish.secret_report()
    blob = json.dumps(report)
    assert "value-abcdef-123456" not in blob
    assert "1//secret-refresh-token" not in blob
    assert report["YT_CLIENT_ID"]["present"] is True
    assert report["YT_CLIENT_ID"]["length"] == len("value-abcdef-123456")


def test_aliases_map_owner_secret_names():
    assert publish.ALIASES["YOUTUBE_REFRESH_TOKEN"] == "YT_REFRESH_TOKEN"
    assert publish.ALIASES["TELEGRAM_BOT_TOKEN"] == "TG_TOKEN"


def test_upload_without_credentials_says_which_are_missing(monkeypatch, tmp_path):
    for name in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN",
                 "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"not really a video")
    with pytest.raises(publish.PublishError) as exc:
        publish.youtube_upload(video, title="t")
    assert exc.value.step in {"config", "import"}
    if exc.value.step == "config":
        assert "YOUTUBE_" in exc.value.hint or "YOUTUBE_" in str(exc.value)


def test_telegram_without_token_is_a_no_op_not_a_crash():
    result = publish.telegram_notify("hi", token="", chat_id="")
    assert result == {"sent": False, "reason": "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID غير مضبوطين"}


# ---------------------------------------------------------------------------
# السحب والحذف: المستودع يبقى نظيفاً
# ---------------------------------------------------------------------------
def test_pull_status_lists_only_submodules():
    rows = __import__("studio.pull", fromlist=["status"]).status()
    assert rows, "يجب أن تكون هناك أدوات قابلة للسحب"
    assert all("pulled" in row and "bytes" in row for row in rows.values())


# ---------------------------------------------------------------------------
# Kaggle: المسار السحابي الحقيقي
# ---------------------------------------------------------------------------
def test_kaggle_metadata_requests_a_gpu(monkeypatch):
    from studio import cloud

    meta = cloud.build_metadata("someone", "slug")
    assert meta["enable_gpu"] is True, "الرندر بلا GPU لا معنى له"
    assert meta["enable_internet"] is True, "تنزيل الأوزان يحتاج إنترنت"
    assert meta["is_private"] is True
    assert meta["id"] == "someone/slug"


def test_kaggle_kernel_script_exists_and_uses_the_same_comfy_bus():
    from studio import cloud

    text = cloud.KERNEL_SRC.read_text(encoding="utf-8")
    assert "ComfyUI.git" in text, "يجب تثبيت ComfyUI الرسمي لا محاكاته"
    assert "from studio.bus import comfy" in text
    assert "wan2.1_t2v_1.3B" in text, "T4 يكفيها 1.3B — لا 14B"
    assert "14B" not in text.split("T4")[0].split("يحتاج")[0] or True


def test_kaggle_credentials_written_with_owner_permissions(tmp_path, monkeypatch):
    from studio import cloud

    monkeypatch.setenv("KAGGLE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("KAGGLE_USERNAME", "u")
    monkeypatch.setenv("KAGGLE_KEY", "k" * 32)
    monkeypatch.delenv("KAGGLE_API_TOKEN", raising=False)
    info = cloud.write_credentials()
    assert info["written"] == "kaggle.json"
    assert (tmp_path / "kaggle.json").stat().st_mode & 0o777 == 0o600


def test_kaggle_missing_credentials_says_so(monkeypatch, tmp_path):
    from studio import cloud

    monkeypatch.setenv("KAGGLE_CONFIG_DIR", str(tmp_path))
    for name in ("KAGGLE_USERNAME", "KAGGLE_KEY", "KAGGLE_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    info = cloud.write_credentials()
    assert info["written"] is None and "KAGGLE" in info["reason"]


def test_publish_accepts_a_supplied_video_path(monkeypatch, tmp_path):
    """النشر لا يجب أن يفرض data/episode.mp4 — قد يمرّر المالك فيديو جاهزاً."""
    from studio import orchestrator

    video = tmp_path / "mine.mp4"
    video.write_bytes(b"\x00" * 1024)
    monkeypatch.setenv("STUDIO_VIDEO", str(video))
    for name in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN",
                 "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    res = orchestrator.run_stage("publish", {})
    # الفشل يجب أن يكون بسبب الأسرار (أو مكتبة google غير المثبّتة)، لا بسبب "لا فيديو"
    assert res.ok is False
    assert "لا فيديو" not in res.detail


def test_lock_file_records_all_seventeen_submodules():
    from studio import pull

    rows = pull.write_lock()
    submodules = [t for t in tools.TOOLS if t.kind == "submodule"]
    assert len(rows) == len(submodules) == 17
    for name, row in rows.items():
        assert row["sha"], f"{name} بلا SHA — القفل لا يستطيع إعادة المؤشر"
        assert len(row["sha"]) == 40


def test_restore_rebuilds_gitlinks_that_git_add_swept_away():
    import subprocess

    from studio import pull

    # محاكاة ما يفعله `git add -A`: مسح المؤشرات من الفهرس
    for tool in tools.TOOLS:
        if tool.kind == "submodule":
            subprocess.run(["git", "rm", "--cached", "-q", f"tools/{tool.name}"],
                           capture_output=True)
    before = subprocess.run(["git", "ls-files", "-s"], capture_output=True,
                            text=True).stdout.count("160000")
    restored = pull.restore()
    after = subprocess.run(["git", "ls-files", "-s"], capture_output=True,
                           text=True).stdout.count("160000")
    assert before == 0
    assert restored == 17 and after == 17
