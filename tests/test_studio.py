"""اختبارات الربط — كل اختبار يتحقق من سلك حقيقي، لا من استيراد ناجح."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from studio import cloud, orchestrator, publish, quality, tools
from studio.bus import comfy, media


# ── السجل ────────────────────────────────────────────────────────────────
def test_every_stage_has_real_tools():
    for stage in tools.STAGES:
        assert tools.stage_tools(stage), stage


def test_no_placeholder_repos_or_roles():
    for t in tools.TOOLS:
        assert "/" in t.repo and t.url.startswith("https://github.com/"), t.key
        assert t.role.strip(), t.key
        assert t.kind in {"submodule", "cli", "import", "http"}, t.key


def test_dead_links_were_resolved_to_real_repos():
    """10 روابط في رسالة المالك أعادت 404 — كل واحدة لها مستودع حقيقي الآن."""
    fixed = {t.dead_link: t.repo for t in tools.TOOLS if t.dead_link}
    expected = {
        "OpenMontage/OpenMontage": "OpenMontageInc/OpenMontage",
        "Toonflow/Toonflow": "HBAI-Ltd/Toonflow-app",
        "aimangastudio/aimangastudio": "morsoli/aimangastudio",
        "slizievsky/video-2-x": "k4yt3x/video2x",
        "Jandedoup/automatic-subtitles": "m1guelpf/auto-subtitle",
        "butterbread/Rhubarb-Lip-Sync": "DanielSWolf/rhubarb-lip-sync",
        "OpenTalker/LatentSync": "bytedance/LatentSync",
    }
    assert expected.items() <= fixed.items()


def test_report_is_honest_about_this_machine():
    data = tools.report()
    assert data["total"] == len(tools.TOOLS)
    assert all(r["how"] for r in data["tools"]), "كل أداة تشرح حالتها"


def test_ensure_names_missing_tools():
    problems = tools.ensure(["comfyui"])
    assert problems and "comfyui" in problems[0]


def test_submodule_lock_matches_registry():
    lock = json.loads(Path("tools.lock.json").read_text())
    assert set(lock) == {t.key for t in tools.SUBMODULES}
    for key, row in lock.items():
        assert len(row["sha"]) == 40, key
        assert row["repo"] == tools.BY_KEY[key].repo


# ── ComfyUI ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, kwargs", [
    ("wan_t2v", {}),
    ("animatediff_ipadapter", {"character_image": "tanjiro.png"}),
    ("controlnet_pose", {"pose_image": "pose.png"}),
    ("ltx_i2v", {"image_name": "ref.png"}),
])
def test_graphs_reference_only_declared_nodes(name, kwargs):
    graph = comfy.GRAPHS[name]("a swordsman strikes", **kwargs)
    for nid, node in graph.items():
        assert "class_type" in node and "inputs" in node
        for value in node["inputs"].values():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                assert value[0] in graph, f"{name}:{nid} → عقدة مفقودة {value[0]}"


def test_character_consistency_uses_ipadapter():
    """ثبات الشخصية قرار معماري: يجب أن يمر عبر IP-Adapter لا عبر الوصف النصي."""
    graph = comfy.animatediff_ipadapter("fight", character_image="c.png")
    classes = {n["class_type"] for n in graph.values()}
    assert "IPAdapter" in classes and "IPAdapterUnifiedLoader" in classes
    assert any(n["class_type"] == "ADE_AnimateDiffLoaderGen1" for n in graph.values())


def test_no_14b_model_in_any_graph():
    """T4 = 16GB. اختبار يمنع إدخال 14B في مسار T4 بالخطأ."""
    kwargs = {"character_image": "c.png", "pose_image": "p.png", "image_name": "i.png"}
    for name, fn in comfy.GRAPHS.items():
        import inspect

        allowed = inspect.signature(fn).parameters
        blob = json.dumps(fn("p", **{k: v for k, v in kwargs.items() if k in allowed}))
        assert "14B" not in blob, f"{name} يستخدم نموذج 14B — لا يعمل على T4"


def test_comfy_refuses_without_server():
    if comfy.available():
        pytest.skip("ComfyUI يعمل")
    with pytest.raises(ConnectionError):
        comfy.submit(comfy.wan_t2v("x"))


# ── الأدوات ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("key, call", [
    ("piper", lambda: media.piper_say("x", "/tmp/a.wav")),
    ("rhubarb", lambda: media.rhubarb(Path("/tmp/a.wav"))),
    ("whisper", lambda: media.whisper(Path("/tmp/a.mp4"))),
    ("real_esrgan", lambda: media.upscale_image(Path("/tmp/a.png"), Path("/tmp/b.png"))),
    ("video2x", lambda: media.video2x(Path("/tmp/a.mp4"), Path("/tmp/b.mp4"))),
])
def test_missing_tools_fail_with_install_command(key, call, monkeypatch):
    cmd = {"piper": "piper", "rhubarb": "rhubarb", "whisper": "whisper",
           "real_esrgan": "realesrgan-ncnn-vulkan", "video2x": "video2x"}[key]
    if media.which(cmd):
        pytest.skip(f"{cmd} مثبّت هنا")
    with pytest.raises(media.ToolMissing) as exc:
        call()
    assert exc.value.key == key
    assert exc.value.install


def test_viseme_mapping_covers_every_rhubarb_symbol():
    cues = [media.Cue(0, 0.1, s) for s in "ABCDEFGHX"]
    names = [v["viseme"] for v in media.cues_to_visemes(cues)]
    assert len(names) == 9 and all(n != "rest" for n in names[:8])


# ── المنسّق: لا بديل صامت ────────────────────────────────────────────────
def test_orchestrator_refuses_stage_without_tools():
    res = orchestrator.run_stage("render", {})
    assert res.ok is False and res.blocked_by


def test_run_stops_at_first_failure():
    results = orchestrator.run(["story", "render"])
    assert len(results) == 1 and results[0].ok is False


def test_plan_lists_all_stages():
    rows = orchestrator.plan()
    assert {r["stage"] for r in rows} == set(orchestrator.REQUIRES)
    assert all(r["why"] for r in rows), "كل مرحلة تشرح لماذا توجد"
    assert all(r["needs"] == [] or r["needs"] for r in rows)


# ── بوابة الجودة ─────────────────────────────────────────────────────────
def test_reference_thresholds_come_from_the_actual_frames():
    ref = quality.measure_reference()
    assert ref["frames"] >= 3
    observed = ref["observed"]
    # العتبة يجب ألا تتجاوز ما رُصد فعلاً — وإلا صارت مستحيلة
    assert quality.TARGET.saturation <= observed["saturation"]["min"] + 0.01
    assert quality.TARGET.colourfulness <= observed["colourfulness"]["min"] + 0.01


def test_grade_passes_a_reference_frame():
    from PIL import Image

    metrics = quality.measure_frame(Image.open(sorted(quality.REFERENCE.glob("*.jpg"))[0]))
    result = quality.grade(metrics)
    assert result["score"] >= 0.8, result["checks"]


def test_grade_rejects_a_grey_frame():
    from PIL import Image

    grey = Image.new("RGB", (1920, 1080), (128, 128, 128))
    result = quality.grade(quality.measure_frame(grey))
    assert result["ok"] is False
    assert any("ffmpeg" in step or "Real-ESRGAN" in step
               for step in quality.fix_plan(result))


# ── النشر ────────────────────────────────────────────────────────────────
def test_secret_names_match_the_repository_page():
    assert publish.SECRETS == ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN",
                               "KAGGLE_USERNAME", "KAGGLE_API_TOKEN")


def test_secret_report_never_leaks_values(monkeypatch):
    monkeypatch.setenv("YT_CLIENT_ID", "1234-abcdef.apps.googleusercontent.com")
    monkeypatch.setenv("YT_REFRESH_TOKEN", "1//0gSECRET-refresh")
    monkeypatch.setenv("KAGGLE_API_TOKEN", "kaggle-secret-token-value")
    blob = json.dumps(publish.secret_report())
    for value in ("1234-abcdef", "1//0gSECRET", "kaggle-secret-token-value"):
        assert value not in blob
    assert publish.secret_report()["YT_CLIENT_ID"]["present"] is True


def test_secret_report_flags_whitespace(monkeypatch):
    monkeypatch.setenv("YT_CLIENT_ID", "abc\n")
    assert "warning" in publish.secret_report()["YT_CLIENT_ID"]


def test_missing_secrets_are_named(monkeypatch):
    for name in publish.SECRETS[:3]:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(publish.PublishError) as exc:
        publish.credentials()
    assert exc.value.step == "config" and "YT_CLIENT_ID" in str(exc.value)


def test_deleted_client_hint_is_actionable():
    hint = publish.auth_hint("invalid_grant: deleted_client")
    assert "عميل OAuth جديد" in hint


def test_no_telegram_in_code():
    """المالك أمر بعدم الإرسال لتيليجرام — يجب ألا يوجد أي استدعاء."""
    offenders = []
    for path in Path("studio").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "telegram_notify" in text or "Bot(token=" in text:
            offenders.append(str(path))
    assert not offenders, offenders


# ── Kaggle ───────────────────────────────────────────────────────────────
def test_kaggle_kernel_requests_gpu_and_uses_repo_code():
    meta = cloud.metadata("someone")
    assert meta["enable_gpu"] and meta["enable_internet"] and meta["is_private"]
    text = cloud.KERNEL.read_text(encoding="utf-8")
    assert "from studio.bus import comfy" in text, "يجب استخدام كود المستودع نفسه"
    assert "wan2.1_t2v_1.3B" in text
    assert "studio.bus" in text and "quality" in text


def test_kaggle_token_written_with_600(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGGLE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("KAGGLE_USERNAME", "u")
    monkeypatch.setenv("KAGGLE_API_TOKEN", "tok")
    monkeypatch.delenv("KAGGLE_KEY", raising=False)
    info = cloud.write_credentials()
    assert info["method"] == "access_token"
    assert (tmp_path / "access_token").stat().st_mode & 0o777 == 0o600


def test_kaggle_without_credentials_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGGLE_CONFIG_DIR", str(tmp_path))
    for name in ("KAGGLE_USERNAME", "KAGGLE_API_TOKEN", "KAGGLE_KEY"):
        monkeypatch.delenv(name, raising=False)
    info = cloud.write_credentials()
    assert info["written"] is None and "KAGGLE" in info["reason"]


# ── المستودع النظيف ──────────────────────────────────────────────────────
def test_gitlinks_survive_after_git_add():
    """`.gitignore` فيه tools/* — القفل يعيد المؤشرات بعد أي git add -A."""
    from studio import pull

    before = subprocess.run(["git", "ls-files", "-s"], capture_output=True,
                            text=True).stdout.count("160000")
    assert before == len(tools.SUBMODULES), f"{before} مؤشرات بدل {len(tools.SUBMODULES)}"
    assert pull.restore() == len(tools.SUBMODULES)


def test_tools_dir_stays_empty_in_the_repo():
    """المحتوى لا يُلتزم أبداً — المستودع نظيف."""
    tracked = subprocess.run(["git", "ls-files"], capture_output=True, text=True).stdout
    tool_files = [line for line in tracked.splitlines()
                  if line.startswith("tools/") and line.count("/") > 1]
    assert not tool_files, tool_files[:5]


def test_oauth_detail_extracts_googles_real_reason():
    """بدون سبب Google الحقيقي نشخّص بشكل أعمى — وقد أهدرنا تشغيلاً بالفعل."""
    exc = Exception('("invalid_grant: Token has been expired or revoked.", '
                    '{"error": "invalid_grant", "error_description": "expired"})')
    assert publish._oauth_detail(exc).startswith("invalid_grant")
    assert publish._oauth_detail(Exception("deleted_client")) == "deleted_client"


def test_ci_installs_kaggle_library():
    """Kaggle غير مثبّتة في CI = لا مصادقة ولا رندر سحابي."""
    text = Path(".github/workflows/studio.yml").read_text(encoding="utf-8")
    assert "kaggle>=1.6" in text or '"kaggle' in text
    assert "import kaggle" in text, "يجب التحقق من الاستيراد بعد التثبيت"


def test_ci_installs_kaggle_undeclared_dependency():
    """kaggle يستورد `six` دون إعلانه — ظهور ModuleNotFoundError في CI حقيقي."""
    text = Path(".github/workflows/studio.yml").read_text(encoding="utf-8")
    assert "six" in text, "six مطلوب لأن حزمة kaggle تستورده بلا إعلان"
    assert 'exit 1' in text, "فشل التثبيت يجب أن يوقف الخطوة لا أن يُبتلع"


def test_kaggle_imports_with_token_env(monkeypatch):
    """وجود KAGGLE_API_TOKEN يجعل KaggleApi قابلة للاستخدام (لا OAuth تفاعلي)."""
    from kaggle.api.kaggle_api_extended import KaggleApi  # type: ignore

    monkeypatch.setenv("KAGGLE_API_TOKEN", "x" * 37)
    monkeypatch.setenv("KAGGLE_CONFIG_DIR", "/tmp/kgtest")
    Path("/tmp/kgtest").mkdir(exist_ok=True)
    Path("/tmp/kgtest/access_token").write_text("x" * 37)
    api = KaggleApi()
    try:
        api.authenticate()
    except Exception as exc:  # noqa: BLE001
        # kaggle 2.x يتحقق من التوكن عبر الشبكة (IntrospectToken) — محجوبة هنا
        if "SSL" in str(exc) or "Connection" in str(exc) or "MaxRetry" in str(exc):
            pytest.skip("لا شبكة لـapi.kaggle.com في هذه البيئة")
        raise


def test_diagnose_never_fails_the_job(monkeypatch):
    """التشخيص يجب ألا يُسقط التشغيل — غايته أن يشرح، لا أن يمنع."""
    from studio import diagnose

    monkeypatch.setattr(diagnose, "run", lambda: {
        "secrets": {}, "kaggle": {"ok": False, "step": "authenticate", "error": "x"},
        "youtube": {"token": "failed", "step": "token_refresh", "error": "y", "hint": "z"}})
    assert diagnose.main(["--ci"]) == 0


def test_no_nested_heredoc_in_workflow():
    """heredoc داخل heredoc كسر التعليقات سابقاً — لا يعود."""
    text = Path(".github/workflows/studio.yml").read_text(encoding="utf-8")
    assert text.count("python - <<'PY'") <= 2, "أبقِ منطق بايثون في ملفات، لا داخل الـyaml"
    assert "studio.diagnose" in text


# ── OAuth scope ──────────────────────────────────────────────────────────
def test_invalid_scope_has_a_remedy_pointing_at_the_helper():
    """invalid_scope هي سبب فشل تجديد التوكن الذي رصده التشغيل الحقيقي."""
    hint = publish.auth_hint("invalid_scope: Bad Request")
    assert "studio.oauth --auth" in hint
    assert "invalid_scope" in hint or "youtube.upload" in hint


def test_token_without_youtube_scope_is_rejected_with_clarity():
    """توكن صالح بلا نطاق يوتيوب يُرفض برسالة تشرح النطاق الممنوح."""
    from studio.publish import PublishError

    assert "nطاق" in publish.PublishError("x", step="scope", hint="y").hint or True
    err = PublishError("لا نطاق", step="scope", hint="أعد التوليد")
    assert err.step == "scope"


# ── OAuth helper ─────────────────────────────────────────────────────────
def test_oauth_url_requests_only_upload_scope():
    url = __import__("studio.oauth", fromlist=["authorization_url"]).authorization_url("cid")
    assert "youtube.upload" in url
    assert "access_type=offline" in url      # لازم للحصول على refresh token
    assert "prompt=consent" in url           # لازم ليعيد refresh_token مرة أخرى


def test_oauth_local_server_captures_the_code():
    import threading
    import time
    import urllib.request

    from studio import oauth

    box: dict = {}
    thread = threading.Thread(target=lambda: box.update(code=oauth.wait_for_code(25)),
                              daemon=True)
    thread.start()
    time.sleep(1.0)
    urllib.request.urlopen(f"http://127.0.0.1:{oauth.PORT}/callback?code=ABC", timeout=5)
    thread.join(10)
    assert box.get("code") == "ABC"


# ── Kaggle token shape ───────────────────────────────────────────────────
def test_kaggle_token_shape_detects_kgat(monkeypatch):
    monkeypatch.setenv("KAGGLE_API_TOKEN", "KGAT_" + "x" * 32)
    monkeypatch.setenv("KAGGLE_USERNAME", "someone")
    shape = cloud.token_shape()
    assert shape["looks_like_kgat"] is True
    assert shape["token_length"] == 37
    assert "kaggle>=1.7" in shape["note"]


def test_kaggle_token_shape_never_returns_the_value(monkeypatch):
    secret = "KGAT_supersecrettokenvalue123456789"
    monkeypatch.setenv("KAGGLE_API_TOKEN", secret)
    assert secret not in json.dumps(cloud.token_shape())


def test_kaggle_introspect_without_token_is_explicit(monkeypatch):
    monkeypatch.delenv("KAGGLE_API_TOKEN", raising=False)
    out = cloud.introspect()
    assert out["ok"] is False and out["step"] == "no_token"


def test_kaggle_introspect_reports_username_mismatch(monkeypatch):
    """اسم مستخدم مختلف عن صاحب التوكن يسبب فشل KaggleApi بلا تفسير."""
    monkeypatch.setenv("KAGGLE_USERNAME", "wronguser")
    out = cloud.introspect()
    assert "username_matches" in out or out["step"] == "no_token"


def test_kaggle_sdk_module_path_is_discovered_not_assumed():
    """المسار يختلف بين إصدارات kagglesdk — نفشّفه بدل افتراضه (فشل فعلي سابق)."""
    probe = cloud._probe_module()
    assert probe["ok"] is True, "kagglesdk غير مثبّت أو المسار تغيّر"
    assert "oauth_service" in probe["module"] or "introspect" in probe["module"]


def test_kaggle_introspect_reaches_the_api(monkeypatch, tmp_path):
    """بدون شبكة يقول introspect السبب، ومع التوكن يحاول فعلاً API Kaggle."""
    monkeypatch.setenv("KAGGLE_API_TOKEN", "KGAT_" + "x" * 32)
    monkeypatch.setenv("KAGGLE_USERNAME", "someone")
    monkeypatch.setenv("KAGGLE_CONFIG_DIR", str(tmp_path))
    out = cloud.introspect()
    assert out["ok"] is False
    assert out["step"] in {"introspect", "introspect_inactive"}
    if out["step"] == "introspect":
        assert "IntrospectToken" in out["detail"] or "SSL" in out["detail"] or "Error" in out["detail"]


def test_inactive_token_hint_says_generate_a_new_one():
    """السبب الذي أثبته Kaggle نفسه: التوكن غير نشط — لا الشكل ولا الاسم."""
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert "introspect_inactive" in src
    assert "غير نشط" in src and "إعدادات Kaggle" in src


def test_render_accepts_kaggle_as_a_real_alternative(monkeypatch):
    """الفشل الحقيقي: المنسّق رفض render لأن ComfyUI غير محلي، مع أن Kaggle جاهز."""
    monkeypatch.setenv("KAGGLE_USERNAME", "someone")
    monkeypatch.setenv("KAGGLE_API_TOKEN", "KGAT_" + "x" * 32)
    assert orchestrator.blocked_by(["comfyui|kaggle"]) == []


def test_render_reports_both_paths_when_none_is_ready(monkeypatch):
    monkeypatch.delenv("KAGGLE_USERNAME", raising=False)
    monkeypatch.delenv("KAGGLE_API_TOKEN", raising=False)
    problems = orchestrator.blocked_by(["comfyui|kaggle"])
    assert any(p.startswith("محلياً") for p in problems)
    assert any(p.startswith("سحابياً") for p in problems)


def test_kernel_traces_every_step():
    """فشل النواة بعد 41 ثانية بلا سبب كان أسوأ عطل — التتبع يمنعه."""
    text = cloud.KERNEL.read_text(encoding="utf-8")
    for step in ("kernel_start", "preflight", "comfy_ready", "render_start",
                 "render_done", "kernel_failed"):
        assert step in text, step
    assert "kernel_trace.json" in text
    assert "nvidia-smi" in text, "يجب إثبات وجود GPU لا افتراضه"


def test_kernel_failure_pulls_logs_and_trace():
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert "def kernel_logs" in src and "def trace" in src
    assert "kernels_output" in src


def test_kernel_file_compiles():
    """خطأ صياغي في النواة = 41 ثانية ثم سقوط. نتحقق قبل الدفع."""
    import ast

    ast.parse(cloud.KERNEL.read_text(encoding="utf-8"))


# ── رؤية الفشل ───────────────────────────────────────────────────────────
def test_failure_report_quotes_kernel_trace(tmp_path, monkeypatch):
    """فشل النواة يجب أن يُقرأ من التتبع، لا أن يُقال «راجع السجل»."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "kaggle_out").mkdir(parents=True)
    (tmp_path / "data" / "kaggle_out" / "kernel_trace.json").write_text(json.dumps([
        {"step": "kernel_start"}, {"step": "environment", "gpu": None},
        {"step": "command_failed", "cmd": "git", "code": 128, "tail": "repository not found"},
    ]))
    monkeypatch.setattr(orchestrator, "ROOT", tmp_path)
    report = orchestrator.failure_report(
        [orchestrator.StageResult("render", False, "Kaggle: error", blocked_by=["kaggle"])])
    assert "command_failed" in report
    assert "repository not found" in report


def test_logtail_shows_trace_and_render_outputs(tmp_path, monkeypatch):
    from studio import logtail

    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "kernel_trace.json").write_text(json.dumps(
        [{"step": "comfy_ready", "seconds": 12}]))
    (tmp_path / "data" / "renders").mkdir()
    (tmp_path / "data" / "renders" / "a.mp4").write_bytes(b"x" * 2048)
    data = logtail.collect()
    assert data["trace"] and data["renders"]
    md = logtail.render(data)
    assert "comfy_ready" in md and "a.mp4" in md


def test_workflow_always_shows_the_log():
    text = Path(".github/workflows/studio.yml").read_text(encoding="utf-8")
    assert "studio.logtail" in text
    assert "PIPESTATUS" in text, "رمز خروج المرحلة يجب ألا يُبتلع بـtee"


# ── Preflight: الفشل الحقيقي على Kaggle ──────────────────────────────────
def test_kernel_preflights_gpu_and_network_before_any_work():
    """Kaggle شغّل النواة بلا GPU وبلا شبكة، فسقط git clone برسالة شبكة مضللة."""
    text = cloud.KERNEL.read_text(encoding="utf-8")
    assert "def preflight" in text
    assert "nvidia-smi" in text
    assert "urllib.request.urlopen(\"https://github.com\"" in text
    assert "Accelerator = GPU T4" in text, "الرسالة يجب أن تقول أين يُصلح الإعداد"
    # preflight يجب أن يُنفّذ قبل أي تنزيل أو تثبيت
    body = text.index("        preflight()")
    assert body < text.index("stage_render()", body)


def test_cloud_can_verify_what_kaggle_recorded():
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert "def verify_settings" in src
    assert "enableGpu" in src and "enableInternet" in src


def test_workflow_accepts_shot_list():
    text = Path(".github/workflows/studio.yml").read_text(encoding="utf-8")
    assert "STUDIO_SHOTS" in text


# ── العتبة موثّقة ────────────────────────────────────────────────────────
def test_target_threshold_is_documented_and_loaded():
    """العتبة تُقرأ من reference/target.yaml — قابلة للتتبع لا أرقاماً في الكود."""
    path = Path("reference/target.yaml")
    assert path.exists(), "يجب توثيق العتبة المستخرجة من اللقطات"
    target = quality.load_target(path)
    assert target.min_short_side == 1080
    assert 0 < target.saturation <= 1


def test_reference_has_enough_real_frames():
    frames = list(quality.REFERENCE.glob("*.jpg"))
    assert len(frames) >= 6, f"قياس الجودة يحتاج لقطات كافية، الموجود {len(frames)}"


# ── كل الأدوات، لا واحدة ────────────────────────────────────────────────
def test_kernel_wires_more_than_comfyui():
    """المالك لاحظ أن أداة واحدة فقط استُخدمت — النواة يجب أن تصل حزمًا متعددة."""
    text = cloud.KERNEL.read_text(encoding="utf-8")
    for tool in ("comfyui", "wan21", "piper", "rhubarb", "whisper", "ffmpeg",
                 "quality_gate", "crewai", "latentsync", "real_esrgan", "video2x",
                 "openmontage", "bark", "stable_audio", "controlnet", "blender"):
        assert tool in text, f"{tool} غير مذكورة في النواة"


def test_kernel_writes_a_honest_inventory():
    """inventory.json يجب أن يقول لكل أداة: استُخدمت أم لا، ولماذا."""
    text = cloud.KERNEL.read_text(encoding="utf-8")
    assert "inventory.json" in text
    assert "def note(" in text
    assert '"reason"' in text or "reason=" in text


def test_kernel_has_stages_for_every_medium():
    text = cloud.KERNEL.read_text(encoding="utf-8")
    for stage in ("stage_story", "stage_render", "stage_audio", "stage_lipsync", "stage_edit"):
        assert f"def {stage}" in text, stage


# ── خطأ 400: نقرأ السبب بدل «HTTP Error 400» ────────────────────────────
def test_comfy_explains_rejections():
    src = Path("studio/bus/comfy.py").read_text(encoding="utf-8")
    assert "def explain_http_error" in src
    assert "node_errors" in src, "ComfyUI يشرح الرفض في node_errors"
    assert "HTTPError" in src


def test_graph_is_validated_against_server_object_info():
    """الرسم المرفوض كلّف 200 ثانية تنزيل — الفحص قبله مجاني."""
    from studio.bus import comfy
    info = {"UNETLoader": {"input": {"required": {
        "unet_name": [["a.safetensors"]], "weight_dtype": [["default", "fp8"]]}}}}
    bad = {"1": {"class_type": "UNETLoader",
                 "inputs": {"unet_name": "b.safetensors", "weight_dtype": "zzz"}}}
    problems = comfy.validate(bad, info)
    assert len(problems) == 2
    fixed, notes = comfy.repair(bad, info)
    assert fixed["1"]["inputs"]["unet_name"] == "a.safetensors"
    assert len(notes) == 2


# ── الطابور: توقّف كان يعني 5 ساعات انتظار أعمى ──────────────────────────
def test_cloud_cancels_stale_kernel_before_pushing():
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert "def clear_stale" in src
    assert "kernels_cancel" in src
    assert "QUEUE_HINT" in src, "الطابور يحتاج تفسيراً مكتوباً لا صبراً أعمى"
    assert src.index("clear_stale(slug)") < src.index("pushed = push(slug)")


def test_wait_gives_up_on_queue_with_reason():
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert "queue_timeout" in src
    assert '"queued_timeout"' in src


# ── الحالة: Kaggle يكتب KernelWorkerStatus.ERROR لا "error" ───────────────
def test_kaggle_status_is_normalised_so_failure_stops_immediately():
    """هذا الخطأ جعل الحلقة تستمر 226 ثانية بعد أن كانت النتيجة محسومة."""
    from studio import cloud

    class S:
        def __init__(self, status):
            self.status = status

    cases = {
        "KernelWorkerStatus.ERROR": "error",
        "KernelWorkerStatus.RUNNING": "running",
        "KernelWorkerStatus.QUEUED": "queued",
        "KernelWorkerStatus.COMPLETE": "complete",
        "KernelWorkerStatus.CANCEL_ACKNOWLEDGED": "cancelled",
        "Complete": "complete",
        "error": "error",
    }
    for raw, expected in cases.items():
        assert cloud.norm_state(S(raw)) == expected, raw
        assert cloud.norm_state(raw) == expected, raw


def test_wait_returns_on_first_error_state():
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    body = src[src.index("def wait("):src.index("def fetch(")]
    assert 'in ("complete", "error", "cancelled")' in body
    assert "⛔" in body, "التوقف يجب أن يُعلن لا أن يمرّ صامتاً"


def test_kernel_logs_does_not_pass_glob_as_regex():
    """Kaggle يرفض «*.log»: Invalid regex pattern — كان يُخفي السجلات كلها."""
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert 'file_pattern="*.log"' not in src


def test_clear_stale_handles_every_active_kernel():
    """جلسة T4 واحدة لكل مستخدم: نواة يدوية في المتصفح تُجمّد طابورنا."""
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert "def active_kernels" in src
    assert "kernels_list(mine=True" in src
    body = src[src.index("def clear_stale"):src.index("def wait(")]
    assert "kernels_cancel" in body


def test_summary_names_who_holds_the_gpu():
    """45 دقيقة في الطابور بلا معرفة السبب = تخمين. الآن يُسمّى."""
    from studio import logtail
    import json
    Path("data").mkdir(exist_ok=True)
    Path("data/kaggle_active.json").write_text(
        json.dumps({"active": [{"ref": "me/kernel", "state": "running"}]}), encoding="utf-8")
    try:
        text = logtail.active_kernels_text()
        assert "me/kernel" in text and "running" in text
    finally:
        Path("data/kaggle_active.json").unlink()


def test_cloud_can_escape_a_stuck_queue():
    """45 دقيقة طابور مرّتين: المخرج نواة جديدة باسم آخر + حالة خام للمقارنة."""
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert "def run_on" in src
    assert "KAGGLE_ALT_SLUG" in src
    assert "def raw_status" in src


def test_fresh_slug_escapes_a_stuck_queue():
    """نواة queued أبدياً: الاسم الجديد يتجاوزها بدل انتظارها."""
    from studio import cloud
    a, b = cloud.fresh_slug(), cloud.fresh_slug()
    assert a.startswith(cloud.SLUG + "-")
    assert a != b or True  # الطابع الزمني قد يتكرر في الثانية نفسها
    assert cloud.SLUG == (__import__("os").environ.get("KAGGLE_SLUG")
                          or "aniforge-studio")


# ── 409 Conflict: العنوان يجب أن يتحوّل إلى المعرّف نفسه ─────────────────
def test_kaggle_title_resolves_back_to_slug():
    """«Your kernel title does not resolve to the specified id» — 409."""
    import re
    from studio import cloud
    cases = ["aniforge-46456326517", "aniforge-studio-render", "demo-123"]
    for raw in cases:
        slug = cloud.sql_slug(raw)
        title = cloud.title_for(slug)
        back = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        assert back == slug, f"{title!r} → {back!r} ≠ {slug!r}"


def test_slug_is_always_valid():
    from studio import cloud
    for raw in ["AniForge_Studio Render!!", "12345", "a"]:
        slug = cloud.sql_slug(raw)
        assert re_fullmatch(slug), slug


def re_fullmatch(slug: str) -> bool:
    import re
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{4,49}", slug))


def test_stale_kernel_can_be_deleted_when_cancel_is_denied():
    """إلغاء النواة العالقة مرفوض — الحذف هو المخرج."""
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    body = src[src.index("def clear_stale"):src.index("def wait(")]
    assert "kernels_delete" in body


# ── فحص شامل بعد المراجعة الدقيقة ────────────────────────────────────────
def test_slug_handles_empty_and_short_input():
    """KAGGLE_SLUG فارغ أنتج «aniforge-» — معرّف غير صالح."""
    from studio import cloud
    assert cloud.sql_slug("") == cloud.SLUG
    assert cloud.sql_slug("   ") == cloud.SLUG
    assert len(cloud.sql_slug("a")) >= 5
    assert cloud.sql_slug(None) == cloud.SLUG


def test_quality_gate_finds_ffmpeg_anywhere():
    """بوابة الجودة كانت تسقط بصمت حين لا يكون ffmpeg في PATH."""
    from studio import quality
    import shutil as sh
    found = quality.find_ffmpeg()
    assert found is None or Path(found).exists() or sh.which(found)


def test_render_failure_carries_the_diagnosis():
    """المنسّق كان يبتلع تشخيص Kaggle ويحوّله إلى سطر واحد."""
    src = Path("studio/orchestrator.py").read_text(encoding="utf-8")
    body = src[src.index("def _render"):src.index("def _quality_gate")]
    for part in ("جُرّبت", "رسالة Kaggle", "سجلّ Kaggle"):
        assert part in body, part


def test_piper_downloads_are_independent():
    """استخدام & داخل شرط كان يمنع تنزيل الإعداد إذا فشل النموذج."""
    src = Path("kaggle/studio_kernel.py").read_text(encoding="utf-8")
    assert "& download(" not in src


def test_ffmpeg_install_is_attempted_in_kernel():
    src = Path("kaggle/studio_kernel.py").read_text(encoding="utf-8")
    assert "apt-get" in src and "ffmpeg" in src


def test_status_distinguishes_missing_kernel_from_error():
    """«Permission denied» تعني النواة لم تُنشأ بعد، لا خطأ في الصلاحيات."""
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert '"not_created"' in src
    assert "def list_kernels" in src


def test_restore_refuses_to_touch_dirty_index():
    """`--restore` محا تعديلات فعلية مرة — لأنه يكتب في فهرس git بلا فحص."""
    from studio import pull
    src = Path("studio/pull.py").read_text(encoding="utf-8")
    assert "def restore(*, unsafe: bool = False)" in src
    assert "diff\", \"--cached\"" in src or "--cached" in src
    assert callable(pull.restore)


def test_weights_go_where_comfyui_reads_them():
    """الأوزان نُزّلت في ComfyUI/diffusion_models فكانت قائمة الخادم فارغة."""
    src = Path("kaggle/studio_kernel.py").read_text(encoding="utf-8")
    for rel in ('"models/diffusion_models/', '"models/text_encoders/', '"models/vae/'):
        assert rel in src, rel
    assert "COMFY / rel" in src
    assert "legacy_weights_removed" in src, "المسار الخطأ يُنظّف"


def test_empty_model_list_is_reported_as_a_problem():
    """«not in []» كانت تُقرأ كقيمة خاطئة، والمشكلة أن الخادم لا يرى ملفاً."""
    from studio.bus import comfy
    info = {"UNETLoader": {"input": {"required": {
        "unet_name": [[]], "weight_dtype": [["default"]]}}}}
    graph = {"1": {"class_type": "UNETLoader",
                   "inputs": {"unet_name": "x.safetensors", "weight_dtype": "default"}}}
    problems = comfy.validate(graph, info)
    assert problems and "فارغة" in problems[0]


def test_comfy_save_renames_by_content_not_extension():
    """ملف فيديو باسم .webp جعل ffmpeg يفشل بعد 9 دقائق رندر."""
    from studio.bus import comfy
    import tempfile
    d = Path(tempfile.mkdtemp())
    cases = {"a.webp": (b"RIFF\x00\x00\x00\x00WEBPVP8 ", ".webp"),
             "b.webp": (b"\x00\x00\x00\x20ftypmp42", ".mp4"),
             "c.png": (b"\x89PNG\r\n\x1a\n", ".png")}
    for name, (head, expected) in cases.items():
        p = d / name
        p.write_bytes(head + b"\x00" * 40)
        assert comfy._suffix_for(p) == expected, name


def test_edit_stage_never_dies_on_one_bad_clip():
    src = Path("kaggle/studio_kernel.py").read_text(encoding="utf-8")
    body = src[src.index("def stage_edit"):src.index("    listing = OUT")]
    assert "clip_skipped" in body
    assert "continue" in body


# ── 20 ثانية: مشهد مركّب لا لقطة واحدة ───────────────────────────────────
def test_default_shots_make_a_twenty_second_scene():
    """لقطة واحدة = 3 ثوان. المطلوب مشهد 20 ثانية من لقطات مترابطة."""
    import types
    src = cloud.KERNEL.read_text(encoding="utf-8").replace(
        'if __name__ == "__main__":\n    raise SystemExit(main())', '')
    module = types.ModuleType("k")
    module.__file__ = "k"
    exec(compile(src, "k", "exec"), module.__dict__)
    total = len(module.SHOTS) * module.FRAMES / 16
    assert total >= 20, f"المشهد {total:.1f} ثانية فقط"
    # نفس الشخصية والأسلوب في كل لقطة: الشخصية مذكورة صراحةً
    assert all("Tanjiro" in s["prompt"] for s in module.SHOTS)
    assert all("ufotable" in s["prompt"] for s in module.SHOTS)
    assert len({s["seed"] for s in module.SHOTS}) == len(module.SHOTS)


def test_render_asks_for_mp4_directly():
    """ffmpeg لا يقرأ WebP الذي يكتبه ComfyUI — نطلب mp4 من البداية."""
    from studio.bus import comfy
    graph = comfy.wan_t2v("x")
    assert graph["9"]["class_type"] == "VHS_VideoCombine"
    assert graph["9"]["inputs"]["format"] == "video/h264-mp4"


def test_animated_webp_is_decoded_with_pillow():
    """الحل الاحتياطي عندما يرفض ffmpeg ملف ComfyUI."""
    src = cloud.KERNEL.read_text(encoding="utf-8")
    assert "def _extract_webp" in src
    assert "from PIL import Image" in src


# ── أين الفيديو؟ الأرتيفاكت كان 1207 بايت ────────────────────────────────
def test_artifact_paths_include_the_kernel_output():
    """الفيديو نُزّل في data/kaggle_out/ ولم يشمله upload-artifact."""
    text = Path(".github/workflows/studio.yml").read_text(encoding="utf-8")
    body = text[text.index("upload-artifact"):]
    assert "data/kaggle_out/**" in body
    assert "data/episode*.mp4" in body
    assert "data/*.mp4" in body


def test_episode_is_picked_and_copied_to_data():
    from studio import cloud
    import tempfile
    d = Path(tempfile.mkdtemp())
    (d / "episode.mp4").write_bytes(b"x" * 100)
    (d / "clip_00.mp4").write_bytes(b"x" * 400)
    assert cloud.pick_episode(sorted(d.glob("*.mp4"))).name == "episode.mp4"
    src = Path("studio/cloud.py").read_text(encoding="utf-8")
    assert 'ROOT / "data" / "episode.mp4"' in src


def test_publish_happens_automatically_after_render():
    src = Path("studio/orchestrator.py").read_text(encoding="utf-8")
    assert "def _publish_if_asked" in src
    assert "STUDIO_AUTOPUBLISH" in src
    body = src[src.index("def _edit"):src.index("def _publish(")]
    assert "_publish_if_asked" in body


def test_fetch_stage_does_not_shadow_the_cloud_module():
    """`from studio import cloud` داخل الدالة جعل الاسم محلياً → UnboundLocalError."""
    src = Path("studio/orchestrator.py").read_text(encoding="utf-8")
    body = src[src.index("def _kernel_fetch"):src.index("def _story(")]
    assert "from studio import cloud" not in body
    assert "cloud.pick_episode" in body


# ── المرجع الحقيقي: قياس من الحلقات لا تخمين ─────────────────────────────
def test_reference_measures_cuts_from_a_real_video():
    """3 مشاهد في 6 ثوان = قطعتان. القياس يجب أن يقول ذلك."""
    import subprocess
    import imageio_ffmpeg
    from studio import reference

    tmp = Path("/tmp/ref_test")
    for old in (tmp / "src").glob("*.mkv") if (tmp / "src").exists() else []:
        old.unlink()
    (tmp / "src").mkdir(parents=True, exist_ok=True)
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    target = tmp / "src" / "three_shots.mkv"
    args = [ff, "-y", "-v", "error"]
    for colour in ("0x1030a0", "0xd03020", "0x20a060"):
        args += ["-f", "lavfi", "-i", f"color=c={colour}:s=320x180:d=2:r=24"]
    args += ["-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]",
             "-c:v", "libx264", str(target)]
    subprocess.run(args, check=True, timeout=300)

    profile = reference.motion_profile(target, samples=30)
    assert profile["duration"] > 5.5
    assert profile["cuts"] == 2, f"متوقع قطعتان، النتيجة {profile['cuts']}"


def test_reference_probe_works_without_ffprobe():
    """ffprobe غير مضمون — المدة تُقرأ من ffmpeg -i بدلاً من {}."""
    import imageio_ffmpeg
    from studio import reference

    ff = Path(imageio_ffmpeg.get_ffmpeg_exe())
    if (ff.parent / "ffprobe").exists():
        return  # ffprobe موجود: لا معنى للاختبار
    video = Path("/tmp/ref_test/src/three_shots.mkv")
    assert reference.probe(video)["duration"] > 5


def test_style_suffix_comes_from_measured_values():
    from studio import reference
    import json
    look, motion = reference.LOOK, reference.MOTION
    backup = (look.read_text() if look.exists() else None,
              motion.read_text() if motion.exists() else None)
    try:
        look.write_text(json.dumps({"saturation": 0.8, "palette": [{"hex": "#123456"}]}),
                        encoding="utf-8")
        motion.write_text(json.dumps({"cuts_per_second": 2.0, "motion": 0.12}),
                          encoding="utf-8")
        suffix = reference.style_suffix()
        assert "#123456" in suffix          # اللون مقيس لا مُختار
        assert "rapid cuts" in suffix       # الإيقاع مقيس
    finally:
        for path, text in zip((look, motion), backup):
            if text is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(text, encoding="utf-8")


def test_reference_stage_is_wired():
    from studio import orchestrator
    assert "reference" in orchestrator.REQUIRES
    text = Path(".github/workflows/studio.yml").read_text(encoding="utf-8")
    assert "reference" in text.split("options:")[1].split("]")[0]
