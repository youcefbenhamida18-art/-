"""عقد حلقة: الفكرة التي تُبنى عليها الحلقة كلها — لا نصّ عائم.

لماذا هذا الملف قبل غيره: الهوك الذي ينجح ليس «هل تعلم أن…»، بل
**تاريخ محدد + سبب صغير + نتيجة هائلة** (هذا ما تُجمع عليه مصادر دراسة
الهوك في التاريخ، وقد بحثناه فعلاً قبل البناء).

فكل حلقة تُعرَّف بـ:
    hook     جملة واحدة: تاريخ/رقم + سبب صغير + عاقبة ضخمة
    promise  ما الذي سيحصل عليه المشاهد إن بقي (الوعد الصريح)
    stakes   لماذا يهمّ — الثمن إن ضاع
    turns    منعطفات: كل ~3 دقائق منعطف يعيد الانتباه (مبدأ إعادة التشغيل)
    close    العقدة التي تُغلق + السؤال الذي يُفتح للحلقة القادمة

هذه البنية نفسها هي ما يجعل الفيديو الطويل يبقى: كل 3 دقائق يتغيّر شيء.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Beat:
    """منعطف داخل الحلقة: عنوان قصير + مادة تُقال + صورة تُرى."""

    title: str
    says: tuple[str, ...]
    visual: str = ""          # وصف مشهد للصور
    seconds: float = 95.0     # ~95ث لكل منعطف: 6 منعطفات ≈ 10 دقائق


@dataclass
class Episode:
    """حلقة كاملة معرَّفة قبل كتابة أي جملة."""

    number: int
    series: str
    title: str
    subject: str
    period: str
    hook: str
    promise: str
    stakes: str
    beats: list[Beat] = field(default_factory=list)
    close: str = ""
    cliffhanger: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def target_seconds(self) -> float:
        return sum(b.seconds for b in self.beats)

    def outline(self) -> str:
        lines = [f"#{self.number} · {self.title}",
                 f"الهوك: {self.hook}",
                 f"الوعد: {self.promise}",
                 f"الرهان: {self.stakes}",
                 f"المنعطفات ({len(self.beats)} × ~3 دقائق):"]
        for i, beat in enumerate(self.beats, 1):
            lines.append(f"  {i}. {beat.title} — {beat.seconds:.0f}ث"
                         + (f" | صورة: {beat.visual}" if beat.visual else ""))
        lines.append(f"الإغلاق: {self.close}")
        lines.append(f"التعليق المعلّق: {self.cliffhanger}")
        lines.append(f"المجموع: {self.target_seconds / 60:.1f} دقيقة")
        return "\n".join(lines)
