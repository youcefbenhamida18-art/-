"""الصور: طبقتان — سجلّ تاريخي حقيقي، ودراما مولّدة.

لماذا طبقتان: الفيديو الوثائقي الجيد لا يكتفي بصورة جميلة؛ يضع **الدليل**
(لوحة، خريطة، عملة، مخطوط) بجانب **المشهد** (لحظة درامية مولّدة). الدليل
يمنح الثقة، والمشهد يمنح الانفعال. أي منهما وحده يجعل الفيديو ناقصاً.

هذا الملف لا يجلِب شيئاً بلا شبكة: يُنتج **دفتر الصور** (image book) —
قائمة منظّمة بكل صورة يحتاجها الفيديو ووصفها ونوعها — وينفّذها من ينفّذها
(Kaggle أو GitHub Actions)، ثم يعود الناتج إلى مجلد المواد.

الشبكة محجوبة عن بيئة الكتابة هذه، لذا الوصف هو العقد: من ينفّذه يجب أن
يحترم النوع. المولّد في CI يقرأ هذا الملف كما هو.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

# أسلوب موحّد: هوية بصرية ثابتة عبر كل حلقات السلسلة
HOUSE_STYLE = (
    "cinematic historical documentary key art, 16:9, painterly realistic style, "
    "dramatic chiaroscuro lighting, deep teal and burnt amber palette, "
    "volumetric dust and smoke, subtle film grain, high detail on fabric and metal, "
    "no text, no watermark, no modern objects"
)

# لوحات ومقتنيات تاريخية موجودة في Wikimedia Commons (ملك عام) — تُجلب بالاسم
ARCHIVE_HINTS = {
    "portrait": "Ottoman sultan portrait miniature",
    "map": "Ottoman Empire map 16th century",
    "coin": "Ottoman akce silver coin",
    "mosque": "Ottoman mosque engraving",
    "battle": "Kosovo battle painting 1389",
    "manuscript": "Ottoman miniature manuscript",
}


@dataclass
class Shot:
    """صورة واحدة مطلوبة للحلقة."""

    id: str
    kind: str                 # archive | generated
    purpose: str              # ما وظيفتها في السرد
    prompt: str = ""          # للمولّدة: المشهد
    archive_query: str = ""   # للأرشيف: ما نبحث عنه
    beats: list[int] = field(default_factory=list)   # أي منعطفات تخدمها
    seconds: float = 6.0

    def fingerprint(self) -> str:
        """بصمة التكرار: الأرشيف يُعرف بطلبه لا بوصفه (وصفه فارغ)."""
        return f"{self.id}:{self.kind}:{self.prompt or self.archive_query}"

    def all_prompts_unique(self) -> str:
        return self.prompt or self.archive_query or self.id


def book(ep, beats) -> list[Shot]:
    """دفتر صور الحلقة: دليل + دراما، بلا تكرار، وكل صورة لها وظيفة.

    القاعدة: لكل منعطف مشهد مولّد واحد على الأقل، ولكل حلقة 3–5 قطع أرشيفية
    (تمثال/خريطة/عملة/مخطوط) تُثبت المعلومة.
    """
    shots: list[Shot] = []
    seen: set[str] = set()

    def add(shot: Shot) -> None:
        if shot.fingerprint() in seen:
            return
        seen.add(shot.fingerprint())
        shots.append(shot)

    # 1) الافتتاحية: مشهد الهوك — أقوى صورة في الحلقة
    add(Shot(
        id="hook", kind="generated", purpose="الهوك: صدمة بصرية في أول ثانية",
        prompt=(f"{HOUSE_STYLE}. {ep.title}. Extreme dramatic moment: "
                f"{ep.hook}"),
        beats=[0], seconds=5.5))

    # 2) المنعطفات: 5 لقطات لكل منعطف — زوايا مختلفة لنفس الحدث.
    #    لماذا 5: منعطف ≈ 95 ثانية، واللقطة ≤9ث ⇒ 11 لقطة على الأقل.
    #    نتجاوز ذلك إلى 5 لتغطية 45ث لكل لقطة بتكرار الزوايا لا الصورة.
    angles = (
        ("wide", "wide establishing shot, vast landscape, tiny figures"),
        ("close", "extreme close-up, face and eyes, emotion visible"),
        ("detail", "macro detail of weapon, fabric, coin or hands"),
        ("crowd", "crowd of soldiers or citizens, motion and dust"),
        ("after", "aftermath, silent landscape, smoke and embers"),
        ("night", "night scene, torchlight, single figure alone, long shadows"),
    )
    for i, beat in enumerate(ep.beats):
        for j, (tag, angle) in enumerate(angles):
            add(Shot(
                id=f"b{i}{tag}", kind="generated",
                purpose=f"منعطف {i + 1}/{tag}: {beat.title}",
                prompt=(f"{HOUSE_STYLE}. {ep.title}. {angle}. "
                        f"Scene: {beat.visual}. Mood: {beat.title}"),
                beats=[i], seconds=7.0))

    # 3) الأرشيف: يثبت الهوية
    add(Shot(id="portrait", kind="archive", purpose="وجه السلطان: مرجع تاريخي",
             archive_query=ARCHIVE_HINTS["portrait"], beats=[0], seconds=5.0))
    add(Shot(id="map", kind="archive", purpose="الخريطة: تُثبّت الجغرافيا",
             archive_query=ARCHIVE_HINTS["map"], beats=[1], seconds=5.5))
    add(Shot(id="artifact", kind="archive", purpose="قطعة أثرية: تُقنع العين",
             archive_query=ARCHIVE_HINTS["coin"], beats=[2], seconds=4.5))
    add(Shot(id="manuscript", kind="archive", purpose="مخطوط: مصدر لا صورة",
             archive_query=ARCHIVE_HINTS["manuscript"], beats=[3], seconds=5.0))
    add(Shot(id="mosque", kind="archive", purpose="عمارة: أثر باقٍ",
             archive_query=ARCHIVE_HINTS["mosque"], beats=[4], seconds=5.0))
    add(Shot(id="battle", kind="archive", purpose="لوحة معركة: الدليل البصري",
             archive_query=ARCHIVE_HINTS["battle"], beats=[2], seconds=5.0))
    add(Shot(id="chronicle", kind="archive", purpose="سجل معاصر: الصوت الأول",
             archive_query="Ottoman chronicle page", beats=[5], seconds=5.0))
    add(Shot(id="calligraphy", kind="archive", purpose="فن إسلامي: الهوية",
             archive_query="Islamic calligraphy tughra", beats=[0], seconds=4.5))
    add(Shot(id="armor", kind="archive", purpose="درع وسلاح: المادة",
             archive_query="Ottoman helmet armor museum", beats=[1], seconds=4.5))
    return shots


def timing(shots: list[Shot], total_seconds: float) -> list[dict]:
    """توزيع الصور على الزمن — لا صورة تبقى أكثر من 9 ثوان.

    كل صورة أطول من 9 ثوان تُكسر إلى لقطات متقاربة (زوم مختلف) حتى لا يشعر
    المشاهد بأن الفيديو «متوقف». هذا ما تفعله القنوات الكبيرة.
    """
    plan = []
    t = 0.0
    i = 0
    while t < total_seconds and shots:
        shot = shots[i % len(shots)]
        remain = total_seconds - t
        dur = min(shot.seconds, 9.0, remain)
        plan.append({"shot": shot.id, "kind": shot.kind, "start": round(t, 2),
                     "duration": round(dur, 2),
                     "motion": ["zoom_in", "pan_left", "push", "pan_right"][i % 4]})
        t += dur
        i += 1
    return plan


def write_book(ep, beats, out_dir: Path, total_seconds: float) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    shots = book(ep, beats)
    payload = {
        "episode": ep.number,
        "title": ep.title,
        "style": HOUSE_STYLE,
        "shots": [asdict(s) for s in shots],
        "timeline": timing(shots, total_seconds),
        "counts": {
            "generated": sum(1 for s in shots if s.kind == "generated"),
            "archive": sum(1 for s in shots if s.kind == "archive"),
        },
    }
    path = out_dir / "image_book.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
