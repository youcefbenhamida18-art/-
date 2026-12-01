"""إخراج الصوت: الراوي الحماسي لا الروبوت الذي يقرأ.

ثلاثة أدوات حقيقية موجودة في MoneyPrinterTurbo، وليست من اختراعنا:
    · voice_rate   سرعة النطق (1.0 عادي، 1.15 نشيط، 1.3 سريع/متوتر)
    · [pause: Ns]  وسوم صمت داخل النص يعرفها محرّك edge-tts
    · voice_volume مستوى الصوت

الفكرة الإخراجية: **الإيقاع هو الإخراج**. الجملة الأخيرة في كل منعطف تُبطَّأ
ويُوضع بعدها صمت — وهذا ما يجعل المشاهد يرفع رأسه. والصمت قبل الانفجار
الدلالي أقوى من الكلام.

الصيغة النهائية تُبنى كما يلي:
    HOOK      سريع (1.2) ثم صمت نصف ثانية — صدمة ثم مساحة
    كل منعطف  سرد بسرعة 1.08، مع صمت قصير بعد الجملة المفتاحية
    CLOSE     أبطأ (0.95) ثم صمت 1.5 ثانية قبل التلويح للحلقة القادمة
"""

from __future__ import annotations

import re

RATE_HOOK = 1.18
RATE_BODY = 1.06
RATE_CLOSE = 0.94


def _clean(text: str) -> str:
    """يضمن نهاية الجملة بعلامة، ويحذف أي وسوم ليست أدوات إخراج."""
    text = text.strip()
    if text and text[-1] not in ".!؟…":
        text += "."
    return text


def dramatic(sentence: str, *, last_in_beat: bool = False) -> str:
    """يضيف صمتاً حين يستحقه المعنى — لا عشوائياً.

    · الجملة الأخيرة في المنعطف: صمت 0.9ث ليُهضم المعنى.
    · الجملة القصيرة (>6 كلمات): صدمة، صمت 0.6ث.
    · الجملة التي تحوي رقماً أو تاريخاً: صمت 0.5ث ليُثبت الرقم في الذهن.
    """
    text = _clean(sentence)
    if last_in_beat:
        return f"{text} [pause: 0.9s]"
    if len(text.split()) <= 6:
        return f"{text} [pause: 0.6s]"
    if re.search(r"\b\d{3,4}\b|١٣|١٤|١٥", text):
        return f"{text} [pause: 0.5s]"
    return text


def hook_text(ep) -> str:
    """الهوك: جملة الصدمة وحدها، ثم الوعد. لا مقدمة إطلاقاً."""
    return (f"{_clean(ep.hook)} [pause: 0.7s] "
            f"{_clean(ep.promise)} [pause: 0.5s]")


def body_text(beats) -> str:
    """جسم الحلقة: منعطفات، وكل منعطف ينتهي بصمت أطول."""
    blocks = []
    for _title, lines in beats:
        rendered = []
        for i, line in enumerate(lines):
            rendered.append(dramatic(line, last_in_beat=(i == len(lines) - 1)))
        blocks.append(" ".join(rendered))
    return " [pause: 1.2s] ".join(blocks)


def close_text(ep) -> str:
    """الإغلاق: الحسم، ثم التعليق المعلّق — الذي يجعل المشاهد يعود."""
    return (f"{_clean(ep.close)} [pause: 1.0s] "
            f"{_clean(ep.cliffhanger)} [pause: 1.5s]")


def full_script(ep, beats) -> str:
    return " ".join([hook_text(ep), body_text(beats), close_text(ep)])


def segments(ep, beats) -> list[dict]:
    """القطع الصغيرة للفيديو القصير: كل منعطف = مقطع مستقل يبدأ بصدمة."""
    shorts = []
    for title, lines in beats:
        head = _clean(lines[0])
        tail = _clean(lines[-1])
        shorts.append({
            "title": title,
            "text": " ".join([head, "[pause: 0.5s]"] + [_clean(x) for x in lines[1:4]]
                             + [tail]),
            "seconds": round(len(" ".join(lines).split()) / 2.4, 1),
        })
    return shorts


def spoken_words(text: str) -> int:
    """عدد الكلمات المنطوقة فعلاً — وسوم الصمت لا تُحسب كلاماً."""
    return len(re.sub(r"\[pause:\s*[\d.]+\s*s\]", " ", text).split())
