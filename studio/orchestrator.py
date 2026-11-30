"""The line — خط الإنتاج الذي يربط الأدوات ولا يستبدلها.

لكل مرحلة: الأدوات التي **يجب** أن تعمل، والدالة التي تنفّذها.
إن نقصت أداة، المرحلة تُرفض تماماً برسالة تسمّي الأداة والأمر الذي يثبّتها.
القرار المتخذ: **لا بديل مكتوب بيدي** — لأنك طلبت ذلك صراحة.

    python -m studio.orchestrator --plan                 # ما سيجري ولماذا
    python -m studio.orchestrator --stage render         # مرحلة واحدة
    python -m studio.orchestrator --run                  # الخط كاملاً
    python -m studio.orchestrator --plan --project X
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from studio import tools
from studio.bus import comfy, media

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


@dataclass
class StageResult:
    stage: str
    ok: bool
    detail: str
    artifacts: list[str] = field(default_factory=list)
    blocked_by: list[str] = field(default_factory=list)
    seconds: float = 0.0


def _stage_requirements() -> dict[str, dict]:
    """ما تحتاجه كل مرحلة فعلاً — يُقرأ من السجل الحقيقي للأدوات."""
    return {
        "story": {
            "tools": ["crewai"],
            "why": "وكلاء يكتبون القصة والسيناريو (crewaAI يعمل بلا GPU في السحابة)",
            "runner": "_run_story",
        },
        "render": {
            "tools": ["comfyui", "wan21"],
            "why": "ComfyUI يشغّل عقود Wan/LTX على GPU — لا رندر بدونه",
            "runner": "_run_render",
        },
        "audio": {
            "tools": ["piper"],
            "why": "تعليق صوتي حقيقي، لا نغمة مُصنّعة",
            "runner": "_run_audio",
        },
        "lipsync": {
            "tools": ["rhubarb"],
            "why": "بيانات حركة الفم من الصوت الفعلي",
            "runner": "_run_lipsync",
        },
        "edit": {
            "tools": ["ffmpeg"],
            "why": "الدمج والقص والـmux — ffmpeg هو الوحيد الذي يقوم بذلك",
            "runner": "_run_edit",
        },
        "publish": {
            "tools": ["google_api"],
            "why": "YouTube Data API v3 للرفع",
            "runner": "_run_publish",
        },
    }


def plan(project: str | None = None) -> list[dict]:
    out = []
    for name, spec in _stage_requirements().items():
        blocked = tools.ensure(spec["tools"])
        out.append({
            "stage": name, "why": spec["why"], "needs": spec["tools"],
            "ready": not blocked, "blocked_by": blocked,
            "next": ("جاهزة" if not blocked else
                     " / ".join(bug.split(":")[0] for bug in blocked)),
        })
    return out


def _run_story(ctx: dict) -> StageResult:
    try:
        from crewai import Agent, Crew, Task  # type: ignore
    except ImportError as exc:
        raise media.ToolMissing("crewai", "الحزمة غير مثبّتة",
                                "pip install crewai") from exc
    idea = ctx.get("idea") or "قصة أنمي قصيرة عن صيّاد في ليلة قمر ثلجي"
    agent = Agent(role="كاتب سيناريو أنمي", goal="كتابة سيناريو مشاهد قتال",
                  backstory="خبير في كتابة أنمي الحركة", llm=os.environ.get("STUDIO_LLM", "gpt-4o-mini"))
    task = Task(description=f"اكتب 6 مشاهد قصيرة لـ: {idea}. أعد JSON فقط: "
                            '[{"code":"SH001","desc":"...","seconds":4}]',
                expected_output="JSON list", agent=agent)
    result = Crew(agents=[agent], tasks=[task]).kickoff()
    raw = str(result)
    out = DATA / "story.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(raw, encoding="utf-8")
    return StageResult("story", True, f"سيناريو مكتوب ({len(raw)} حرف)", [str(out)])


def _run_render(ctx: dict) -> StageResult:
    if not comfy.available() and os.environ.get("KAGGLE_USERNAME"):
        # ComfyUI على T4 في Kaggle: نفس رسوم comfy.py تُرسل هناك
        from studio import cloud

        shots = ctx.get("shots") or [{"code": "SH001",
                                      "prompt": "two samurai face each other in snow, anime"}]
        res = cloud.render_remote(shots, frames=int(ctx.get("frames", 49)),
                                  steps=int(ctx.get("steps", 25)))
        if not res["ok"]:
            return StageResult("render", False,
                               f"Kaggle: {res.get('status')} {res.get('failure') or ''}".strip())
        return StageResult("render", True, f"Kaggle T4: {len(res['files'])} مشهد", res["files"])
    if not comfy.available():
        raise ConnectionError(
            f"ComfyUI غير مشغّل على {comfy.base_url()} — الرندر يحدث هناك، لا هنا.\n"
            "  محلياً: python main.py --listen 0.0.0.0  |  Kaggle: انظر kaggle/studio_kernel")
    shots = ctx.get("shots") or [{"code": "SH001", "prompt": "two samurai face each other in snow, anime"}]
    out_dir = DATA / "renders"
    art, notes = [], []
    for shot in shots:
        prompt = shot.get("prompt") or shot.get("desc") or ""
        graph = comfy.wan_t2v_graph(prompt)
        try:
            res = comfy.submit(graph, required=comfy.REQUIRED["wan_t2v"], timeout=float(os.environ.get("RENDER_TIMEOUT", 3600)))
        except LookupError as exc:
            return StageResult("render", False, str(exc), blocked_by=["comfyui-nodes"])
        saved = comfy.save_outputs(res, out_dir)
        art += [str(p) for p in saved]
        notes.append(f"{shot['code']}: {len(res.get('files', []))} ملف")
    return StageResult("render", bool(art), "؛ ".join(notes), art)


def _run_audio(ctx: dict) -> StageResult:
    script = ctx.get("narration") or "في ليلة القمر الثلجي، يلتقي سيفان لا يعرفان الرحمة."
    wav = media.piper_say(script, DATA / "audio" / "narration.wav",
                          models_dir=Path(os.environ.get("PIPER_MODELS", ROOT / "assets/voices")),
                          language=os.environ.get("PIPER_LANG", "ar"))
    return StageResult("audio", True, f"صوت: {media.probe_duration(wav):.1f} ثانية", [str(wav)])


def _run_lipsync(ctx: dict) -> StageResult:
    wav = Path(ctx.get("audio") or DATA / "audio" / "narration.wav")
    if not wav.exists():
        raise FileNotFoundError(f"لا صوت في {wav} — نفّذ مرحلة audio أولاً")
    cues = media.rhubarb_cues(wav)
    visemes = media.rhubarb_to_visemes(cues)
    out = DATA / "audio" / "visemes.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(visemes, ensure_ascii=False, indent=2), encoding="utf-8")
    return StageResult("lipsync", True, f"{len(visemes)} حركة فم", [str(out)])


def _run_edit(ctx: dict) -> StageResult:
    clips = sorted((DATA / "renders").glob("*.webp")) + sorted((DATA / "renders").glob("*.mp4"))
    if not clips:
        raise FileNotFoundError("لا مشاهد لدمجها — مرحلة render لم تنتج شيئاً")
    # webp المتحرك → mp4 بـffmpeg أولاً، ثم الدمج
    mp4s = []
    for clip in clips:
        if clip.suffix == ".webp":
            target = clip.with_suffix(".mp4")
            media.run(["ffmpeg", "-y", "-i", str(clip), "-c:v", "libx264",
                       "-pix_fmt", "yuv420p", str(target)], timeout=1800)
            mp4s.append(target)
        else:
            mp4s.append(clip)
    silent = DATA / "renders" / "_silent.mp4"
    media.concat(mp4s, silent)
    audio = Path(ctx.get("audio") or DATA / "audio" / "narration.wav")
    final = DATA / "episode.mp4"
    if audio.exists():
        media.mux_audio(silent, audio, final)
    else:
        final = silent
    return StageResult("edit", True, f"حلقة {media.probe_duration(final):.1f} ثانية", [str(final)])


def _run_publish(ctx: dict) -> StageResult:
    try:
        from googleapiclient.discovery import build  # type: ignore
    except ImportError as exc:
        raise media.ToolMissing("google_api", "الحزمة غير مثبّتة",
                                "pip install google-api-python-client google-auth") from exc
    supplied = ctx.get("episode") or os.environ.get("STUDIO_VIDEO") or DATA / "episode.mp4"
    episode = Path(supplied)
    if not episode.exists():
        raise FileNotFoundError(f"لا فيديو في {episode}")
    from studio.publish import youtube_upload

    res = youtube_upload(episode, title=ctx.get("title") or "AniForge — مقطع تجريبي",
                         description=ctx.get("description") or "",
                         privacy=ctx.get("privacy") or "private")
    return StageResult("publish", True, f"يوتيوب: {res}", [res.get("url", "")])


RUNNERS = {name: spec["runner"] for name, spec in _stage_requirements().items()}


def run_stage(name: str, ctx: dict) -> StageResult:
    spec = _stage_requirements().get(name)
    if spec is None:
        return StageResult(name, False, f"مرحلة غير معروفة: {name}")
    blocked = tools.ensure(spec["tools"])
    if blocked:
        return StageResult(name, False,
                           "مرحلة مرفوضة — أدوات ناقصة:\n  " + "\n  ".join(blocked),
                           blocked_by=spec["tools"])
    t0 = time.time()
    try:
        result = globals()[spec["runner"]](ctx)
    except media.ToolMissing as exc:
        result = StageResult(name, False, str(exc), blocked_by=[exc.tool])
    except Exception as exc:  # noqa: BLE001
        result = StageResult(name, False, f"{type(exc).__name__}: {exc}")
    result.seconds = round(time.time() - t0, 1)
    return result


def run(stages: list[str] | None = None, ctx: dict | None = None) -> list[StageResult]:
    ctx = dict(ctx or {})
    chosen = stages or list(_stage_requirements())
    results = []
    for name in chosen:
        print(f"\n▶ {name}")
        res = run_stage(name, ctx)
        icon = "✅" if res.ok else "✖"
        print(f"  {icon} {res.detail}")
        if res.artifacts:
            ctx.setdefault("artifacts", []).extend(res.artifacts)
            if name == "audio":
                ctx["audio"] = res.artifacts[0]
            if name == "edit":
                ctx["episode"] = res.artifacts[0]
        results.append(res)
        if not res.ok:
            print(f"\n⛔ توقف عند {name}. لا انتقال صامت إلى بديل.")
            break
    return results


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if "--plan" in argv or not argv:
        rows = plan()
        for row in rows:
            icon = "✅" if row["ready"] else "⬜"
            print(f"{icon} {row['stage']:<9} يحتاج: {', '.join(row['needs'])}")
            print(f"    {row['why']}")
            if not row["ready"]:
                for bug in row["blocked_by"]:
                    print(f"    ↳ {bug}")
        ready = sum(1 for r in rows if r["ready"])
        print(f"\n{ready}/{len(rows)} مراحل جاهزة على هذا الجهاز")
        return 0
    stages = None
    if "--stage" in argv:
        stages = [argv[argv.index("--stage") + 1]]
    results = run(stages)
    ok = all(r.ok for r in results)
    manifest = DATA / "run_manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps([r.__dict__ for r in results], ensure_ascii=False, indent=2),
                        encoding="utf-8")
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
