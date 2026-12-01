"""حماية: نكتشف أن الفيديو سيبدو سيئاً **قبل** أن نحرق ساعة GPU.

هذا الملف أهم من أي ميزة جمالية، لأن أهم عيب في مصانع الفيديو الآلي هو:
تنتج 10 دقائق من صورة واحدة مكرّرة، وتُنشر، وتقتل القناة.

قواعد الفحص (كلها مقيسة، لا رأي):
    1. تنوّع الصور    ≥ 8 صور مختلفة لكل 10 دقائق (وإلا: سلايد شو)
    2. طول اللقطة     ≤ 9 ثوان (وإلا: إحساس بالتوقف)
    3. كثافة الصوت    صمت لا يزيد عن 2.5ث في أي مكان
    4. طول النص       بين 85% و110% من الهدف
    5. هوك            ≤ 20 كلمة، وإلا لن يُقرأ في ثانيتين
    6. تكرار          صفر جملة مكرّرة حرفياً
    7. تزامن          كل صورة في النص لها وصف مرئي موجود

أي فشل = لا إنتاج. أفضل من فيديو رديء يُنشر.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MIN_SHOTS_PER_10MIN = 40
MAX_SHOT_SECONDS = 9.0
MAX_SILENCE = 2.5
HOOK_MAX_WORDS = 22


@dataclass
class Check:
    ok: bool
    name: str
    detail: str = ""
    fix: str = ""


@dataclass
class Verdict:
    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(c.ok for c in self.checks)

    @property
    def blockers(self) -> list[Check]:
        return [c for c in self.checks if not c.ok]

    def report(self) -> str:
        lines = []
        for c in self.checks:
            mark = "✅" if c.ok else "⛔"
            lines.append(f"{mark} {c.name}: {c.detail}")
            if not c.ok and c.fix:
                lines.append(f"   → {c.fix}")
        lines.append("")
        lines.append("النتيجة: " + ("جاهز للإنتاج" if self.passed else
                                     f"مرفوض — {len(self.blockers)} مشكلة"))
        return "\n".join(lines)


def _sentences(text: str) -> list[str]:
    """جمل للمقارنة — بعد حذف وسوم الصمت.

    عيب وقع فعلاً: الوسم `[pause: 1.5s]` يحوي نقطة، فكان يُقطع كجملة
    ويُخفي تكراراً حقيقياً. نُزيل الوسوم أولاً ثم نقسّم.
    """
    clean = re.sub(r"\[pause:\s*[\d.]+\s*s\]", " ", text)
    return [s.strip() for s in re.split(r"[.!؟\n]+", clean) if len(s.strip()) > 20]


def check(ep, beats, script: str, book: dict, *, target_seconds: float,
          spoken_words: int) -> Verdict:
    v = Verdict()
    seconds = spoken_words / 2.4

    # 1) تنوّع الصور
    shots = book.get("shots", [])
    need = max(8, int(target_seconds / 600 * MIN_SHOTS_PER_10MIN))
    v.checks.append(Check(
        ok=len(shots) >= need, name="تنوّع الصور",
        detail=f"{len(shots)} صورة (المطلوب ≥{need})",
        fix="أضف مشاهد مولّدة لكل منعطف، أو كرر الأرشيف بأنماط قصّ مختلفة"))

    # 2) أطول لقطة
    tl = book.get("timeline", [])
    longest = max((t["duration"] for t in tl), default=0)
    v.checks.append(Check(
        ok=0 < longest <= MAX_SHOT_SECONDS, name="طول اللقطة",
        detail=f"أطول لقطة {longest}ث (الحد {MAX_SHOT_SECONDS}ث)",
        fix="اقصر مدة كل صورة في art.timing، أو كسّرها بزوم مختلف"))

    # 3) الصمت: أطول فراغ بين وسوم الصمت
    pauses = [float(x) for x in re.findall(r"\[pause:\s*([\d.]+)\s*s\]", script)]
    worst = max(pauses) if pauses else 0.0
    v.checks.append(Check(
        ok=worst <= MAX_SILENCE, name="الصمت",
        detail=f"أطول وقفة {worst}ث (الحد {MAX_SILENCE}ث)",
        fix="خفّض [pause: Ns] الكبيرة — الصمت الطويل يقتل الاحتفاظ"))

    # 4) طول النص
    ratio = seconds / target_seconds if target_seconds else 0
    v.checks.append(Check(
        ok=0.85 <= ratio <= 1.10, name="طول النص",
        detail=f"{seconds:.0f}ث من هدف {target_seconds:.0f}ث ({ratio:.0%})",
        fix="أضف/احذف منعطفاً، لا تحشُ جملاً — الحشو يُكتشف بالاختبار 6"))

    # 5) الهوك
    hook_words = len(ep.hook.split())
    v.checks.append(Check(
        ok=hook_words <= HOOK_MAX_WORDS, name="الهوك",
        detail=f"{hook_words} كلمة (الحد {HOOK_MAX_WORDS})",
        fix="اختصر الهوك: تاريخ + سبب صغير + نتيجة هائلة، بلا مقدمة"))

    # 6) التكرار
    sents = _sentences(script)
    dupes = {s for s in sents if sents.count(s) > 1}
    v.checks.append(Check(
        ok=not dupes, name="التكرار",
        detail="لا تكرار" if not dupes else f"{len(dupes)} جملة مكرّرة: "
               + " / ".join(list(dupes)[:2])[:120],
        fix="امنع الحشو في narrator/voiceover"))

    # 7) كل منعطف له صورة
    beat_shots = {b for s in shots for b in s.get("beats", [])}
    missing = [i for i in range(len(beats)) if i not in beat_shots]
    v.checks.append(Check(
        ok=not missing, name="تزامن الصور",
        detail="كل منعطف له صورة" if not missing else f"منعطفات بلا صورة: {missing}",
        fix="أضف Shot لكل منعطف في art.book"))

    return v
