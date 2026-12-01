"""الراوي: يبني الحلقة من مادة حقيقية — سرد الكاتب + فصول الدول.

درسناه عملياً: منعطف بـ50 كلمة لا يُملأ 95 ثانية إلا بحشو. وأول محاولة
للحشو أنتجت جملة واحدة مكرّرة أربع مرات — رُفضت وأُزيلت.

القاعدة الآن: كل جملة في الفيديو لها **مصدر**. إمّا:
    · سرد الكاتب في المنعطف (وقائع الحلقة)، أو
    · فصل من `empire/lore.py` يناسب زمن السلطان (جيشه، قانونها، بحرها…).

الدمج يتم بحسب المدة: لكل منعطف نضيف فصلاً جديداً لم يُستعمل بعد. فإن
فرغت المادة، نقول ذلك في التقرير بدل أن نلفّق.
"""

from __future__ import annotations

import re

from empire import lore

# زمن السلطان داخل دولته: يحدّد أي فصول تناسبه
_SERIES_STATE = {
    "سلاطين بني عثمان": "ottoman",
    "الجزائر: دولة البحر": "ottoman",   # نفس فصول الدولة: جيشها وبحرها وخصومها
}


def _words(lines) -> int:
    return len(" ".join(lines).split())


def _paragraph_lines(text: str) -> list[str]:
    """فصل الـlore مكتوب بأسطر قصيرة — نُبقيها كما هي (إيقاع التنفّس)."""
    return [line.strip() for line in text.splitlines() if line.strip()]


def _beats_words(ep) -> int:
    return sum(len(" ".join(b.says).split()) for b in ep.beats)


def state_key(ep) -> str:
    return _SERIES_STATE.get(ep.series, "ottoman")


def position(ep) -> float:
    """موقع الحلقة في عمر الدولة (0..1) — يحدّد الفصول المناسبة زمنياً."""
    # سلسلة الجزائر تغطي أواخر عمر الدولة (القرن 16–19)
    if ep.series == "الجزائر: دولة البحر":
        return 0.78 if ep.number == 1 else 0.86
    total = 46  # عدد سلاطين الدولة العثمانية في السلسلة الكاملة
    return min(max((ep.number - 1) / total, 0.0), 1.0)


def narrate(ep, *, target_words: int = 1420) -> tuple[list[tuple[str, list[str]]], dict]:
    """يعيد (منعطفات مع أسطرها، تقرير).

    التوزيع: سرد الكاتب لكل منعطف، ثم فصول دولة جديدة تُوزَّع على المنعطفات
    حتى نبلغ الهدف. لا سطر يُكرَّر، ولا جملة تُلفَّق.
    """
    chapters = lore.chapters(state_key(ep), position(ep))
    pool: list[tuple[str, list[str]]] = []
    for title, paragraphs in chapters:
        for para in paragraphs:
            pool.append((title, _paragraph_lines(para)))

    # لا نكرّر سطراً قاله السرد مسبقاً — التكرار الحرفي يُرفض بالحماية
    spoken: set[str] = {line for beat in ep.beats for line in beat.says}
    out: list[tuple[str, list[str]]] = []
    used_pool: set[int] = set()
    for beat in ep.beats:
        lines = list(beat.says)
        # أضف فصلاً جديداً حتى يقترب المنعطف من حصته
        share = target_words / max(len(ep.beats), 1)
        for idx, (_chapter, para_lines) in enumerate(pool):
            if _words(lines) >= share * 0.92:
                break
            if idx in used_pool:
                continue
            fresh = [line for line in para_lines if line not in spoken]
            if len(fresh) < len(para_lines) // 2:
                continue          # الفصل كله مكرّر عملياً — تجاوزه
            lines.extend(fresh)
            spoken.update(fresh)
            used_pool.add(idx)
        out.append((beat.title, lines))

    report = {
        "episode": ep.number,
        "words": _words([line for _t, lines in out for line in lines]),
        "target_words": target_words,
        "chapters_available": len(pool),
        "chapters_used": len(used_pool),
        "short_by": max(0, target_words - _words([line for _t, lines in out for line in lines])),
    }
    return out, report


def to_text(out) -> str:
    """نص الفيديو كما يُنطق: بلا عناوين، بلا وسوم."""
    return re.sub(r"\s+", " ", " ".join(line for _t, lines in out for line in lines)).strip()
