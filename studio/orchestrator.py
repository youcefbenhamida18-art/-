"""المايسترو — يربط الأدوات، ولا يستبدل أياً منها.

قاعدة صارمة (أمر المالك): إن نقصت أداة في مرحلة، المرحلة **تُرفض** ويُسمَّى
المطلوب. لا موسيقى مُصنّعة، لا محرك بديل، لا فيديو وهمي.

    python -m studio.orchestrator --plan
    python -m studio.orchestrator --stage render
    python -m studio.orchestrator --run
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from studio import cloud, quality, tools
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


def _kaggle_ready() -> list[str]:
    """بديل حقيقي للرندر المحلي: نواة T4 على Kaggle. ليست بديلاً «مكتوباً بيدي»،
    بل نفس ComfyUI ونفس الرسوم، تُنفَّذ على عتاد Kaggle."""
    missing = []
    for name in ("KAGGLE_USERNAME", "KAGGLE_API_TOKEN"):
        if not (os.environ.get(name) or "").strip():
            missing.append(f"{name} غير مضبوط")
    if not tools.check(tools.BY_KEY["kaggle_docker"])["available"]:
        missing.append("حزمة kaggle غير مثبّتة")
    return missing


REQUIRES = {
    "reference": (["ffmpeg"], "استخراج اللون والإضاءة والإيقاع من حلقاتك المرجعية"),
    "status": ([], "حالة نواة Kaggle فقط — لا تدفع شيئاً"),
    "fetch": ([], "سحب ناتج نواة انتهت — يستخدم kaggle-api مباشرة"),
    "story": (["crewai"], "وكلاء يكتبون السيناريو (يعملون بلا GPU مع نموذج سحابي)"),
    # الرندر يقبل أحد مسارين: ComfyUI محلياً، أو نواة Kaggle T4 بنفس الكود
    "render": (["comfyui|kaggle"], "ComfyUI على GPU — محلياً أو على T4 في Kaggle"),
    "audio": (["piper"], "تعليق صوتي حقيقي من piper"),
    "lipsync": (["rhubarb"], "بيانات حركة الفم من الصوت الفعلي"),
    "edit": (["ffmpeg"], "الدمج والقص والـmux — ffmpeg وحده"),
    "publish": (["google_api"], "YouTube Data API v3"),
}


def blocked_by(keys: list[str]) -> list[str]:
    """يفهم «أ|ب»: يكفي أن ينجح أحد المسارين."""
    if len(keys) == 1 and "|" in keys[0]:
        first, second = keys[0].split("|", 1)
        problems_first = tools.ensure([first])
        problems_second = (_kaggle_ready() if second == "kaggle"
                           else tools.ensure([second]))
        if not problems_first or not problems_second:
            return []
        return ([f"محلياً: {p}" for p in problems_first]
                + [f"سحابياً: {p}" for p in problems_second])
    return tools.ensure(keys)


def plan() -> list[dict]:
    rows = []
    for stage, (keys, why) in REQUIRES.items():
        blocked = blocked_by(keys)
        rows.append({"stage": stage, "needs": keys, "why": why,
                     "ready": not blocked, "blocked_by": blocked})
    return rows


def _reference(ctx: dict) -> StageResult:
    """يستخرج المرجعيات من الحلقات في reference/source — قياس لا تخمين."""
    from studio import reference  # noqa: PLC0415

    result = reference.build()
    if not result.get("ok"):
        return StageResult("reference", False, str(result.get("reason")) +
                           " · " + str(result.get("hint", "")))
    look, motion = result["look"], result["motion"]
    detail = (f"{result['frames']} لقطة · {result['characters']} شخصية · "
              f"تشبّع {look['saturation']:.2f} · تباين {look['contrast']:.2f} · "
              f"قطع {motion.get('cuts_per_second')}/ث · "
              f"لقطة {motion.get('avg_shot_seconds')}ث")
    return StageResult("reference", True, detail,
                       [str(reference.LOOK), str(reference.MOTION)])


def _kernel_status(ctx: dict) -> StageResult:
    """حالة نواة Kaggle كما هي — بلا دفع ولا انتظار. دقيقة واحدة."""
    info = cloud.raw_status()
    info["active"] = cloud.active_kernels()
    info["kernels"] = cloud.list_kernels()
    state = cloud.norm_state(info.get("status", "unknown"))
    DATA.mkdir(exist_ok=True)
    (DATA / "kaggle_status.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    busy = [a for a in info["active"] if not a.get("error")]
    detail = f"Kaggle: {state} (النواة {cloud.SLUG}) · نوى نشِطة: {len(busy)}"
    for item in busy:
        detail += f"\n  · نشِطة: {item['ref']} = {item['state']}"
    others = [k for k in info["kernels"] if "ref" in k]
    if others:
        detail += f"\n  نواك ({len(others)}):"
        for kernel in others[:10]:
            detail += f"\n    - {kernel['ref']} = {kernel.get('state', '?')}"
    if info.get("detail"):
        detail += f"\n  ملاحظة: {info['detail']}"
    if state in ("queued", "running"):
        detail += "\n→ النواة تعمل فعلاً: انتظر انتهاءها في Kaggle ثم شغّل stage=fetch."
    return StageResult("status", True, detail)


def _kernel_fetch(ctx: dict) -> StageResult:
    """يسحب ناتج نواة انتهت بالفعل على Kaggle — بلا دفع جديد."""
    out = cloud.fetch()
    files = [p for p in out.rglob("*")
             if p.suffix.lower() in (".mp4", ".webp", ".gif", ".png")]
    if not files:
        return StageResult("fetch", False,
                           f"لا ملفات وسائط في {out} — النواة ربما لم تنتهِ أو فشلت")
    biggest = cloud.pick_episode(files) or max(files, key=lambda p: p.stat().st_size)
    target = DATA / "episode.mp4"
    if biggest.resolve() != target.resolve():
        try:
            shutil.copyfile(biggest, target)
            biggest = target
        except OSError:
            pass
    pub = _publish_if_asked(ctx, biggest)
    return StageResult("fetch", True,
                       f"{len(files)} ملفاً · {biggest.name} "
                       f"({biggest.stat().st_size / 1e6:.1f}MB) · {pub}",
                       [str(biggest)])


def _story(ctx: dict) -> StageResult:
    try:
        from crewai import Agent, Crew, Task  # type: ignore
    except ImportError as exc:
        raise media.ToolMissing("crewai", "crewai غير مثبّتة", "pip install crewai") from exc
    idea = ctx.get("idea") or "قصة قتال أنمي في ليلة قمر ثلجي"
    writer = Agent(role="كاتب سيناريو أنمي", goal="سيناريو مشاهد قتال موجزة",
                   backstory="خبير أنمي حركة", llm=os.environ.get("STUDIO_LLM", "gpt-4o-mini"))
    task = Task(description=(
        f"اكتب 6 لقطات لـ: {idea}. أعد JSON فقط بالشكل: "
        '[{"code":"SH001","prompt":"وصف بصري بالإنجليزية","seconds":4}]'), agent=writer,
        expected_output="JSON array")
    raw = str(Crew(agents=[writer], tasks=[task]).kickoff())
    out = DATA / "story.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(raw, encoding="utf-8")
    return StageResult("story", True, f"سيناريو ({len(raw)} حرف)", [str(out)])


def _render(ctx: dict) -> StageResult:
    shots = ctx.get("shots") or [{"code": "SH001", "prompt": "two swordsmen in snow, anime"}]
    if not comfy.available():
        from studio import cloud

        if not os.environ.get("KAGGLE_USERNAME"):
            raise ConnectionError(
                f"ComfyUI غير مشغّل على {comfy.base_url()}، ولا KAGGLE_USERNAME للنواة السحابية")
        res = cloud.render(shots)
        if not res["ok"]:
            parts = [f"Kaggle: {res.get('status')}",
                     f"النواة: {res.get('slug')}",
                     f"جُرّبت: {res.get('tried')}"]
            if res.get("failure"):
                parts.append(f"رسالة Kaggle: {str(res['failure'])[:400]}")
            if res.get("hint"):
                parts.append(str(res["hint"])[:600])
            bare = [a for a in (res.get("active") or []) if isinstance(a, dict)
                    and a.get("state")]
            if bare:
                parts.append("نوى نشِطة: " + ", ".join(
                    f"{a['ref']}={a['state']}" for a in bare)[:400])
            logs = (res.get("logs") or "").strip()
            if logs:
                parts.append("سجلّ Kaggle: " + logs[-700:])
            tr = res.get("trace") or {}
            if tr.get("found") and tr.get("steps"):
                bad = [x for x in tr["steps"]
                       if "fail" in str(x.get("step")) or x.get("step") in
                       ("comfy_died", "command_failed")]
                parts.append("آخر خطوة: " + json.dumps(
                    (bad[-1] if bad else tr["steps"][-1]), ensure_ascii=False)[:700])
            return StageResult("render", False, "\n  ".join(parts))
        episode = res.get("episode")
        detail = f"Kaggle T4: {len(res['files'])} ملف"
        if episode:
            detail += f" · الحلقة: {Path(episode).name} " \
                      f"({Path(episode).stat().st_size / 1e6:.1f}MB)"
        return StageResult("render", True, detail,
                           [episode] if episode else res["files"])

    out_dir = DATA / "renders"
    files, notes = [], []
    for shot in shots:
        graph = comfy.wan_t2v(shot["prompt"], frames=int(shot.get("frames", 49)),
                              steps=int(shot.get("steps", 25)))
        try:
            res = comfy.submit(graph, required=comfy.REQUIRED["wan_t2v"])
        except LookupError as exc:
            return StageResult("render", False, str(exc), blocked_by=["comfyui-nodes"])
        saved = comfy.save(res, out_dir)
        files += [str(p) for p in saved]
        notes.append(f"{shot['code']}: {len(saved)}")
    return StageResult("render", bool(files), "؛ ".join(notes) or "لا مخرجات", files)


def _publish_if_asked(ctx: dict, episode: Path) -> str:
    """رفع تلقائي عند STUDIO_AUTOPUBLISH=1 — الفيديو لا يبقى في مكان لا يراه أحد."""
    if os.environ.get("STUDIO_AUTOPUBLISH", "0") != "1":
        return "الرفع التلقائي معطّل (STUDIO_AUTOPUBLISH=0)"
    try:
        from studio import publish  # noqa: PLC0415

        res = publish.upload(episode, title=ctx.get("title") or "AniForge — مشهد",
                             description=ctx.get("description") or "",
                             privacy=os.environ.get("STUDIO_PRIVACY", "private"))
        return f"يوتيوب: {res['url']}"
    except Exception as exc:  # noqa: BLE001
        return f"تعذّر الرفع: {type(exc).__name__}: {exc}"[:300]


def _quality_gate(files: list[str]) -> tuple[bool, str]:
    """لا يمر مشهد دون عتبة Demon Slayer المقيسة."""
    verdicts = []
    for path in files:
        if Path(path).suffix.lower() not in (".mp4", ".webp", ".mkv"):
            continue
        try:
            audit = quality.audit_video(Path(path))
        except Exception as exc:  # noqa: BLE001
            return False, f"تعذّر القياس بـffmpeg: {exc}"
        g = audit["grade"]
        verdicts.append(f"{Path(path).name}: {g['passed']}/{g['total']}")
        if not g["ok"]:
            return False, ("دون العتبة — " + " | ".join(quality.fix_plan(g)[:2]) +
                           f" [{verdicts[-1]}]")
    return bool(verdicts), "؛ ".join(verdicts) or "لا فيديو للقياس"


def _audio(ctx: dict) -> StageResult:
    text = ctx.get("narration") or "في ليلة القمر الثلجي، يلتقي سيفان لا يعرفان الرحمة."
    wav = media.piper_say(text, DATA / "audio" / "narration.wav",
                          models_dir=Path(os.environ.get("PIPER_MODELS", ROOT / "assets/voices")),
                          lang=os.environ.get("PIPER_LANG", "ar"))
    return StageResult("audio", True, f"{media.duration(wav):.1f} ثانية", [str(wav)])


def _lipsync(ctx: dict) -> StageResult:
    wav = Path(ctx.get("audio") or DATA / "audio" / "narration.wav")
    if not wav.exists():
        raise FileNotFoundError(f"لا صوت في {wav} — نفّذ audio أولاً")
    cues = media.rhubarb(wav)
    visemes = media.cues_to_visemes(cues)
    out = DATA / "audio" / "visemes.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(visemes, ensure_ascii=False, indent=2), encoding="utf-8")
    return StageResult("lipsync", True, f"{len(visemes)} حركة فم", [str(out)])


def _edit(ctx: dict) -> StageResult:
    clips = sorted((DATA / "renders").glob("*.mp4")) or sorted((DATA / "renders").glob("*.webp"))
    if not clips:
        raise FileNotFoundError("لا مشاهد — مرحلة render لم تنتج شيئاً")
    mp4s = []
    for clip in clips:
        if clip.suffix == ".webp":
            target = clip.with_suffix(".mp4")
            media.ffmpeg("-i", str(clip), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(target))
            mp4s.append(target)
        else:
            mp4s.append(clip)
    silent = DATA / "renders" / "_silent.mp4"
    media.concat(mp4s, silent, reencode=True)
    audio = Path(ctx.get("audio") or DATA / "audio" / "narration.wav")
    final = DATA / "episode.mp4"
    media.mux(silent, audio, final) if audio.exists() else silent.replace(final)
    pub = _publish_if_asked(ctx, final)
    return StageResult("edit", True,
                       f"{media.duration(final):.1f} ثانية · {pub}", [str(final)])


def _publish(ctx: dict) -> StageResult:
    from studio import publish

    supplied = ctx.get("episode") or os.environ.get("STUDIO_VIDEO") or DATA / "episode.mp4"
    episode = Path(supplied)
    if not episode.exists():
        raise FileNotFoundError(f"لا فيديو في {episode}")

    # بوابة الجودة قبل النشر — لا نرفع ما هو دون العتبة
    ok, verdict = _quality_gate([str(episode)])
    if not ok:
        return StageResult("publish", False, f"رُفض النشر: {verdict}", blocked_by=["quality"])

    res = publish.upload(episode, title=ctx.get("title") or "AniForge — مشهد",
                         description=ctx.get("description") or "",
                         privacy=os.environ.get("STUDIO_PRIVACY", "private"))
    return StageResult("publish", True, f"{res['url']} (جودة: {verdict})", [res["url"]])


RUNNERS = {"reference": _reference, "status": _kernel_status, "fetch": _kernel_fetch, "story": _story, "render": _render, "audio": _audio,
           "lipsync": _lipsync, "edit": _edit, "publish": _publish}


def run_stage(stage: str, ctx: dict) -> StageResult:
    if stage not in REQUIRES:
        return StageResult(stage, False, f"مرحلة غير معروفة: {stage}")
    keys, why = REQUIRES[stage]
    blocked = blocked_by(keys)
    if blocked:
        return StageResult(stage, False, f"مرفوضة ({why}):\n  " + "\n  ".join(blocked),
                           blocked_by=keys)
    t0 = time.time()
    try:
        res = RUNNERS[stage](ctx)
    except media.ToolMissing as exc:
        res = StageResult(stage, False, str(exc), blocked_by=[exc.key])
    except Exception as exc:  # noqa: BLE001
        res = StageResult(stage, False, f"{type(exc).__name__}: {exc}")
    res.seconds = round(time.time() - t0, 1)
    return res


def run(stages: list[str] | None = None, ctx: dict | None = None) -> list[StageResult]:
    ctx = dict(ctx or {})
    order = stages or list(REQUIRES)
    results: list[StageResult] = []
    for stage in order:
        print(f"\n▶ {stage}", flush=True)
        res = run_stage(stage, ctx)
        print(("✅ " if res.ok else "✖ ") + res.detail, flush=True)
        if res.artifacts:
            if stage == "audio":
                ctx["audio"] = res.artifacts[0]
            if stage == "edit":
                ctx["episode"] = res.artifacts[0]
        results.append(res)
        if not res.ok:
            print(f"⛔ توقف عند {stage} — لا انتقال صامت إلى بديل.", flush=True)
            break
    DATA.mkdir(exist_ok=True)
    (DATA / "run_manifest.json").write_text(
        json.dumps([r.__dict__ for r in results], ensure_ascii=False, indent=2), encoding="utf-8")
    return results


def failure_report(results: list[StageResult]) -> str:
    """يبني سبباً مقروءاً من نتيجة المرحلة، ويضمّ سجلّات Kaggle إن وُجدت."""
    lines = []
    for res in results:
        if res.ok:
            continue
        lines.append(f"المرحلة {res.stage}: {res.detail}")
        if res.blocked_by:
            lines.append("الأدوات المسؤولة: " + ", ".join(res.blocked_by))
    out = ROOT / "data" / "kaggle_out"
    for name in ("kernel_trace.json",):
        for path in sorted(out.rglob(name)) if out.exists() else []:
            try:
                steps = json.loads(path.read_text(encoding="utf-8"))
                bad = [s for s in steps if "fail" in s["step"] or s["step"] in
                       ("comfy_died", "comfy_timeout", "command_failed")]
                if bad:
                    lines.append("آخر خطوة ساقطة في نواة Kaggle: " +
                                 json.dumps(bad[-1], ensure_ascii=False)[:900])
                else:
                    lines.append("آخر خطوات النواة: " +
                                 json.dumps(steps[-3:], ensure_ascii=False)[:900])
            except Exception as exc:  # noqa: BLE001
                lines.append(f"تعذّر قراءة {path.name}: {exc}")
    for log in (ROOT / "data" / "kaggle_logs").rglob("*.log") if (ROOT / "data" / "kaggle_logs").exists() else []:
        text = log.read_text(errors="replace").strip()
        if text:
            lines.append(f"سجل {log.name}: " + text[-700:])
    return " | ".join(lines)[:1800] or "فشل بلا سبب مسجّل"


def main(argv: list[str] | None = None) -> int:
    import sys

    argv = argv if argv is not None else sys.argv[1:]
    if "--plan" in argv or not argv:
        for row in plan():
            print(("✅ " if row["ready"] else "⬜ ") + row["stage"] +
                  f" — يحتاج {', '.join(row['needs'])}: {row['why']}")
            for bug in row["blocked_by"]:
                print(f"    ↳ {bug}")
        return 0
    stages = [argv[argv.index("--stage") + 1]] if "--stage" in argv else None
    results = run(stages)
    ok = all(r.ok for r in results)
    if not ok:
        report = failure_report(results)
        print(f"::error title=سبب التوقف::{report}")
        (ROOT / "data").mkdir(exist_ok=True)
        (ROOT / "data" / "failure_report.txt").write_text(report, encoding="utf-8")
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
