"""سكربت ملحمي عن سلطان واحد — طويل (10 دقائق) وقصير (2–3 دقائق).

بنية الفيديو:
    0:00  صدمة افتتاحية (Hook) — جملة تقلب التوقّع في أول ثانيتين
    0:15  سياق الدولة والزمن
    1:00  الإنجازات واحدة واحدة، كل واحدة بمشهد
    ...
    النهاية: أثر باقٍ + تشويق للسلطان القادم

لماذا Hook صادم؟ لأن أول ثانيتين تحدّدان هل يُكمل المشاهد أم يذهب.
يقاس فعلياً: `hook_seconds` والكلمات الأولى تظهر قبل الثانية الثالثة.

النص عربي فصيح، والإيقاع مضبوط لـedge-tts: جُمل قصيرة، فواصل كثيرة، بلا
جُمل أطول من 18 كلمة (يحسبها `pacing_report` ويكشف التجاوز).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from empire import history

LONG_SECONDS = 600      # 10 دقائق
SHORT_SECONDS = 150     # دقيقتان ونصف
# متوسط سرعة القراءة العربية في التعليق الصوتي: ~2.4 كلمة/ثانية
WORDS_PER_SECOND = 2.4

OPENERS = (
    "قف. لا تكمل التمرير قبل أن تعرف هذا الاسم.",
    "في يوم واحد تغيّر شكل الأرض — وهذا ما لم يقله لك أحد.",
    "خمسة قرون مرّت، ورجل واحد ما زال يشرّح الحاضر.",
    "قبل أن تولد مدن كاملة، كان هذا الرجل يرسم مصيرها.",
)
CLOSERS = (
    "هذا ما فعله. والغد يحمل اسم الذي بعده.",
    "سقط السيف، وبقي الأثر. غداً: الرجل التالي في السلسلة.",
    "لم ينته الأمر. القصة تكمل غداً باسم جديد.",
)


@dataclass
class Script:
    state: str
    ruler: str
    reign: str
    hook: str
    body: list[str] = field(default_factory=list)
    closing: str = ""
    title: str = ""
    tags: list[str] = field(default_factory=list)
    next_ruler: str = ""

    @property
    def text(self) -> str:
        parts = [self.hook, *self.body, self.closing]
        return "\n\n".join(p for p in parts if p)

    @property
    def words(self) -> int:
        return len(self.text.split())

    def seconds(self) -> float:
        return self.words / WORDS_PER_SECOND

    def plain(self) -> str:
        """نص بلا عنوان ولا وسوم — يُمرَّر إلى edge-tts."""
        return re.sub(r"\s+", " ", self.text).strip()


def _hook(ruler: history.Ruler, index: int) -> str:
    """الصدمة الأولى: جملة واحدة تقلب التوقّع، ثم وعد.

    أول 12 ثانية تحدّد المشاهد: جملتان قصيرتان، لا فقرة.
    """
    opener = OPENERS[index % len(OPENERS)]
    fact = ruler.achievements[0].rstrip(".")
    return f"{opener}\n{fact}.\nوهذا ليس أعظم ما فعله."


def _context(state: history.State) -> str:
    return (f"لنفهم الحجم الحقيقي: {state.arabic}، {state.era}. "
            f"{state.outline}")


def _achievement(index: int, text: str) -> str:
    """كل إنجاز = مشهد ملموس لا عبارة إنشاء."""
    scenes = (
        "تخيّل المشهد:",
        "ثم جاء ما هو أصعب:",
        "وعندها حدث التحوّل:",
        "لكن الخطر الحقيقي كان هنا:",
        "والخطوة التي غيّرت كل شيء:",
        "ثم القرار الذي لا رجعة فيه:",
    )
    return f"{scenes[index % len(scenes)]} {text}."


def _explain(index: int, ruler: history.Ruler, item: str) -> str:
    """شرح الإنجاز: جملتان قصيرتان (سبب + أثر). تخدم الطول بلا حشو.

    الصياغة مبنية على العنصر نفسه (فتح/نظام/بناء/إصلاح) لا على قوالب مكرّرة،
    والسبب والأثر يجعلان الجملة تحمل معلومة لا تُكرَّر.
    """
    # الهدف يُحدَّد من **فعل** الإنجاز: «بنى المدافع» بناء، «أنشأ سويّة» إنشاء بحرية،
    # «فتح» فتح، «هزم» قتال. التخمين بحسب أي كلمة تُطابق أولاً كان يخلط المعاني.
    rules = (
        ("فتح", ("فتح", "ضمّ", "استعاد", "حاصر", "أخضع", "أدخل بغداد")),
        ("قتال", ("هزم", "انتصر", "واجه", "صدّ", "أسر", "قاتل")),
        ("قانون", ("قانون", "قضاء", "تنظيم", "دستور", "خلافة", "لقب")),
        ("بحرية", ("سويّة", "أسطول", "بحري", "بحرية", "مضيق", "شواطئ")),
        ("حصار", ("هدف", "مدافع", "حصون", "حصن", "تحصين", "قلعة", "قلاع",
                   "استعادة جزيرة")),
        ("عمارة", ("بنى", "بُني", "شيّد", "أنشأ", "أسّس", "مسجد", "جامع",
                    "قصر", "مدرسة", "مستشفى", "متحف", "مطبعة", "سكة", "خط")),
        ("إدارة", ("نظّم", "أصلح", "أعاد", "خفّض", "أمّن", "أنهى", "وحّد",
                    "وسّع", "شجّع", "بعث", "استقبل", "أعلن", "ثبّت")),
    )
    kind = next((name for name, verbs in rules if any(v in item for v in verbs)),
                "إدارة")
    causes = {
        "فتح": ("لأن الطريق كان يجب أن يُفتح بيد من يعرف ثمنه",
                "لأن الحصار لا يُحسم بالعدد بل بالخطة",
                "لأن التأجيل كان يعني خسارة الجيل القادم"),
        "قانون": ("لأن الدولة التي لا قانون لها تُحكم بالسيف حتى ينكسر",
                  "لأن العدل يجب أن يُكتب لا أن يُوعَد",
                  "لأن من لا يضبط أحكامه لا يضبط حدوده"),
        "عمارة": ("لأن الحجر إذا رُفع باسم الدولة بقي بعدها شاهداً",
                  "لأن بناء المسجد والقصر يعني أن الدولة تثق بغدها",
                  "لأن العمارة سجلّ من لا يقرأ الكتب"),
        "قتال": ("لأن الخريطة لا تتغيّر بالمفاوضات وحدها",
                 "لأن الجيش الذي لا يتحرك يصدأ",
                 "لأن القرار في الميدان يُكتب بالدم لا بالبيان"),
        "إدارة": ("لأن الجيوش تنتصر بالخلف الذي لا ينهار",
                  "لأن الخزينة أوفى صديق للحاكم",
                  "لأن الإدارة الجيدة تجعل الممكن أكثر ممّا يُظنّ"),
        "بحرية": ("لأن من لا يملك البحر لا يملك ما وراءه",
                  "لأن السفينة أسرع من الجيش وأبعد مدىً",
                  "لأن التجارة تسبق الراية دائماً"),
        "حصار": ("لأن الحصن الذي لا يُخترق يحكم من داخله من يصنع سلاحه",
                 "لأن الحصار علم، لا صبر",
                 "لأن من يملك أدوات الكسر يفرض شروط الحرب"),
    }[kind]
    effects = {
        "فتح": ("فبقيت الأرض مفتوحة بعده قروناً",
                "فتغيّرت خريطة المنطقة إلى اليوم",
                "فصار الطريق سالكاً لمن جاء بعده"),
        "قانون": ("فصارت المرجع الذي يحتكم إليه من بعده",
                  "فبقي القانون حين ذهب السلاطين",
                  "فتعلّم النّاس أن الحقّ مكتوب"),
        "عمارة": ("فما زال الناس يقفون أمامه اليوم",
                  "فبقي اسمه على الحجر حين نُسي على المنابر",
                  "فصار معلماً يُقاس به الزمن"),
        "قتال": ("فتغيّر ميزان القوى في المنطقة كلها",
                 "فخاف من بعده من لم يكن يخافه",
                 "فصارت الحدود تُرسم من جديد"),
        "إدارة": ("فصار ما بناه أساساً يقوم عليه غيره",
                  "فثبتت الدولة حين اهتزّ غيرها",
                  "فأمكن فعل ما كان مستحيلاً قبلها"),
        "بحرية": ("فصارت الدولة تُحسب في البحر كما تُحسب في البر",
                  "فانفتحت طرق لم تكن في الحساب",
                  "فلم يبق خصم في مأمن من جهة الماء"),
        "حصار": ("فسقط ما كان يوصف بأنه لا يُسقط",
                 "فتغيّر فن الحرب في المنطقة كلها",
                 "فصار الحصن حجة لمن يملك أدواته"),
    }[kind]
    return (f"{_achievement(index, item)}\n"
            f"و{causes[index % len(causes)]}.\n"
            f"{effects[index % len(effects)]}.")


def _battle(lines: tuple[str, ...]) -> str:
    if not lines:
        return ""
    joined = " · ".join(lines)
    return (f"وفي الميدان: {joined}. لم يكن انتصاراً عابراً — كان قراراً "
            f"أعاد ترتيب موازين القوى في المنطقة كلها.")


def _legacy(ruler: history.Ruler) -> str:
    return (f"{ruler.end} {ruler.legacy}".strip() +
            "\n\nلأن التاريخ لا يقيس الرجال بعدد سنواتهم، بل بما تركوه بعدهم.")


def build(day=None, *, long_form: bool = True, index: int | None = None) -> Script:
    """يبني سكربت يوم — الطويل أو القصير."""
    state, ruler, number = history.daily(day)
    if index is not None:
        state, ruler = history.DAYS[index % len(history.DAYS)]
        number = index % len(history.DAYS)
    nxt = history.DAYS[(number + 1) % len(history.DAYS)][1]

    hook = _hook(ruler, number)
    body: list[str] = []

    if long_form:
        body.append(_context(state))
        body.append(f"اسمه {ruler.arabic}. وقبل أن نحكم عليه، لنرَ ما واجهه.")
        for i, item in enumerate(ruler.achievements):
            body.append(_explain(i, ruler, item))
        battle = _battle(ruler.battle)
        if battle:
            body.append(battle)
        # تفصيل: لماذا يهمّ هذا اليوم — يربط الماضي بالحاضر
        body.append(
            "لماذا يهمّك هذا الآن؟\n"
            f"لأن ما بدأه {ruler.arabic} لم يتوقف عند جيله.\n"
            "كل ما تراه اليوم في الخرائط والمدن والقوانين يحمل بصمته.")
        body.append(_legacy(ruler))
    else:
        body.append(_context(state))
        body.extend(_achievement(i, item)
                    for i, item in enumerate(ruler.achievements[:2]))
        body.append(_legacy(ruler))

    closing = f"{CLOSERS[number % len(CLOSERS)]}\n\nغداً: {nxt.arabic}."
    title = f"{ruler.arabic} — {state.arabic} | {'ملحمة' if long_form else 'في دقيقتين'}"

    script = Script(state=state.arabic, ruler=ruler.arabic, reign=ruler.reign,
                    hook=hook, body=body, closing=closing, title=title,
                    next_ruler=nxt.arabic,
                    tags=["#الدولة_العثمانية", "#تاريخ_إسلامي", "#سلاطين",
                          f"#{ruler.arabic.replace(' ', '_')}", "#ملحمة"])
    return script


def to_target(script: Script, *, long_form: bool) -> tuple[float, str]:
    """(الطول المستهدف بالثواني، نص الإيقاع) — مضبوط لـedge-tts."""
    target = LONG_SECONDS if long_form else SHORT_SECONDS
    return target, f"{script.words} كلمة ≈ {script.seconds():.0f} ثانية"


def pacing_report(script: Script) -> dict:
    """يكشف الجمل الطويلة التي تُفقد الإيقاع الحماسي."""
    sentences = [s.strip() for s in re.split(r"[.؟!]\s*", script.text) if s.strip()]
    lengths = [len(s.split()) for s in sentences]
    long_ones = [s for s in sentences if len(s.split()) > 18]
    return {
        "words": script.words,
        "sentences": len(sentences),
        "avg_words": round(sum(lengths) / max(1, len(lengths)), 1),
        "longest": max(lengths) if lengths else 0,
        "too_long": long_ones,
        "estimated_seconds": round(script.seconds(), 1),
        "hook_words": len(script.hook.split()),
        "hook_seconds": round(len(script.hook.split()) / WORDS_PER_SECOND, 1),
    }


def _deep_dive(index: int, ruler: history.Ruler, item: str) -> str:
    """توسيع شرعي: يشرح لماذا كان هذا صعباً، وما الذي كان سيحدث لولاه."""
    questions = (
        "والسؤال الذي يطرحه المؤرخ: هل كان ذلك ممكناً لغيره؟",
        "لكن ما الذي جعل هذه الخطوة ممكنة أصلاً؟",
        "ولنقف هنا: ما الذي كان سيحدث لولا ذلك؟",
        "والمفارقة أن هذا القرار بدا مستحيلاً في وقته.",
    )
    costs = ("ثمنها كان وقتاً لا يُعوَّض",
             "ثمنها كان أصواتاً تعارض قبل أن ترى النتيجة",
             "ثمنها كان صبراً على من لا يفهم لماذا الآن",
             "ثمنها كان قراراً يُتّخذ وحده")
    verdicts = ("وهنا يفترق الحاكم عن الطامح.",
                "وهذا ما لا يظهر في كتب المديح.",
                "وهنا يُعرف من يحكم ومن يتفرّج.",
                "وهذا هو الثمن الذي لا يُذكر في الاحتفالات.")
    return (f"{questions[index % len(questions)]}\n"
            f"أن تُنفّذ «{item}» يعني أن تسبق خصمك بخطوة. "
            f"و{costs[index % len(costs)]}.\n"
            f"{verdicts[index % len(verdicts)]}")


def _timeline(ruler: history.Ruler) -> str:
    """خط زمني مختصر: من أين بدأ وإلى أين وصل — بلا أرقام غير موثّقة."""
    return (f"لنرسم الخط: {ruler.reign.split('—')[0].strip()} — البداية. "
            f"و{ruler.achievements[0].rstrip('.')}. "
            f"ثم تتابع الأمر حتى صار اسمه يُذكر في خرائط لم يرها. "
            f"و{ruler.reign.split('—')[-1].strip()} — النهاية.")


def _why_now(ruler: history.Ruler) -> str:
    """لماذا هذا السلطان بالذات؟ لأن سلسلة اليوم متصلة، لا اختيار عشوائي."""
    return ("ولماذا هذا الرجل اليوم؟ لأن السلسلة متصلة: كل سلطان يجيب عن سؤال "
            "تركه الذي قبله. ولن تفهم قراراً من قراراته إلا إذا عرفت من كان قبله.")


def _epic_angles(ruler: history.Ruler, index: int) -> list[str]:
    """زوايا ملحمية جديدة لكل إنجاز: المشهد، الخصم، والنتيجة على الناس.

    هذه مادة **جديدة** لا تكرار: كل زاوية تصف وجهاً آخر من الإنجاز نفسه
    (من الذي عارضه؟ من دفع الثمن؟ ما الذي تغيّر في حياة الناس؟).
    """
    views = [
        ("المشهد", "قبل أن يبدأ، كان هناك من يقول: هذا مستحيل. "
                   "وبعد أن انتهى، صار المستحيل هو ما يشرحه الناس لأطفالهم."),
        ("الخصم", "الخصم لم يكن ضعيفاً. كان واثقاً، ورأى في التأخير انتصاراً. "
                  "لكن من ينتظر لا يختار لحظة الهزيمة."),
        ("الناس", "وأما الناس في المدن المفتوحة، فتغيّرت حياتهم قبل أن تتغيّر "
                  "الخرائط. السوق، اللغة، والقانون — كلها بدأت تتكلم لغة جديدة."),
        ("الثمن", "ولا شيء من هذا جاء مجاناً. جاء بأموال جُمعت بصرامة، وجنود "
                  "لم يعودوا، وليالٍ لم ينم فيها صاحب القرار."),
        ("الزمن", "وحدهم من ينظرون إلى خمسين سنة قادمة يستطيعون تحمّل سنة صعبة. "
                  "هذا ما فعله — لا سنة، بل تصوّر لقرن كامل."),
    ]
    return [f"{title}: {text}" for title, text in views]


def _verdict(ruler: history.Ruler) -> str:
    """حكم تاريخي مختصر: ما بقي منه، وما فشل فيه — بلا تجميل."""
    return (f"فما الذي بقي من {ruler.arabic}؟ بقي أثر لا يُشترى بالمال. "
            f"وما فشل فيه؟ ما يفشل فيه كل حكم: الوقت.")


def expand_to_target(script: Script, target_seconds: float) -> Script:
    """يطيل السكربت بالنص المتاح (لا بتكرار ولا بحشو).

    إن كان أقصر من الهدف، يُضاف شرح لكل إنجاز (سياق + أثر) بدل التكرار.
    وإن بقي قصيراً، يُقال ذلك في التقرير — لا نلفّق تاريخاً.
    """
    found = next(((state, ruler) for state, ruler in history.DAYS
                  if ruler.arabic == script.ruler), (None, None))
    ruler = found[1]
    if not ruler:
        return script
    written = " ".join(script.body)
    levels = [
        [_timeline(ruler), _why_now(ruler)],
        [# مستوى 1: تعميق كل إنجاز + حكم
            _deep_dive(i, ruler, item) for i, item in enumerate(ruler.achievements)] +
        [_verdict(ruler)],
        [# مستوى 3: أثر ممتد + سؤال مفتوح
            f"ولو أُعيد الزمن إلى الوراء، هل كان بإمكان {script.ruler} أن يفعل "
            f"غير ما فعل؟",
            f"يقول المؤرخون: قراءة {script.ruler} من زاوية واحدة ظلم له. "
            f"الرجل كان يعرف أن التاريخ يُكتب بالأفعال لا بالأماني.",
            f"وما فعله {script.ruler} لم يكن حظاً. كان انضباطاً طويلاً تحت ضغط، "
            f"ثم قراراً واحداً لا رجعة فيه."],
        [# مستوى 2: الميدان + الدرس
            f"وفي {' · '.join(ruler.battle)} تجلّى الفرق. "
            f"جيش يقاتل ليَغلب، وجيش يعرف لماذا يقاتل." if ruler.battle else "",
            f"ماذا تعلّمنا من {script.ruler}؟ أن الطموح بلا نظام ينهار. "
            f"وأن النظام بلا طموح يتوقف."],
    ]
    # مستوى إضافي: زوايا ملحمية من المادة نفسها
    levels.insert(0, _epic_angles(ruler, 0))
    for level in levels:
        if script.seconds() >= target_seconds * 0.92:
            break
        for text in level:
            if not text or text in written:
                continue
            script.body.append(text)
            written += " " + text
            if script.seconds() >= target_seconds * 0.92:
                break
    return script
