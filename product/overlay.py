"""لصق نص عربي على الفيديو — بالمقلوب الصحيح.

المشكلة التي تحلّها هذه الوحدة: Pillow هنا بلا `raqm`، وffmpeg المرافق بلا
libass/harfbuzz يعمل، فلا أحد يشكّل العربية (يوصل الحروف ويكتب من اليمين).
الحل: نرسم النص في Pillow **بعد** `arabic_reshaper` + `bidi`، ونستخدم خطّاً
فيه الأشكال المعروضة (Presentation Forms) — نتحقق من ذلك قبل الرسم، ونفشل
بصراحة إن كان الخط ناقصاً.

النتيجة PNG بخلفية شفافة، تُركَّب على الفيديو بـ`overlay` مع تلاشٍ.
"""

from __future__ import annotations

from pathlib import Path

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont

FONT = Path(__file__).resolve().parent.parent / "assets/fonts/NotoKufiArabic.ttf"


def shape(text: str) -> str:
    """يرتّب العربية بصرياً: وصل الحروف + عكس الاتجاه."""
    return get_display(arabic_reshaper.reshape(text))


def _cmap(font_path: Path) -> set[str]:
    from fontTools.ttLib import TTFont  # noqa: PLC0415

    return set(TTFont(str(font_path)).getBestCmap() or {})


def check_font(text: str, font_path: Path = FONT) -> list[str]:
    """يعيد المحارف المفقودة من الخط بعد التشكيل. فارغة = جاهز."""
    cmap = _cmap(font_path)
    return [f"U+{ord(ch):04X}" for ch in shape(text) if ord(ch) not in cmap]


def render(text: str, out: Path, *, size: int = 72, width: int = 1920,
           color: str = "white", stroke: str = "black",
           stroke_width: int = 3, font_path: Path = FONT) -> Path:
    """PNG شفاف بعرض الشاشة، النص متمركز. يفشل إن كان الخط لا يدعم النص."""
    missing = check_font(text, font_path)
    if missing:
        raise RuntimeError(
            f"الخط لا يدعم هذه المحارف: {missing} — النص سيظهر مربعات. "
            "استبدل assets/fonts/NotoKufiArabic.ttf بخط عربي كامل.")

    font = ImageFont.truetype(str(font_path), size)
    img = Image.new("RGBA", (width, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    left, top, right, bottom = draw.textbbox((0, 0), shape(text), font=font)
    x = (width - (right - left)) // 2 - left
    y = (200 - (bottom - top)) // 2 - top
    draw.text((x, y), shape(text), font=font, fill=color,
              stroke_width=stroke_width, stroke_fill=stroke)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def banner(text: str, out: Path, *, height: int = 300, size: int = 92,
           band: tuple[int, int, int, int] = (0, 0, 0, 120)) -> Path:
    """شريط نص سفلي جاهز للتركيب — أكثر وضوحاً من نص عائم على خلفية فوضوية."""
    from PIL import Image as _I  # noqa: PLC0415

    png = render(text, out.with_suffix(".text.png"), size=size, width=1920)
    canvas = _I.new("RGBA", (1920, height), band)
    text_img = _I.open(png)
    canvas.alpha_composite(text_img, (0, (height - 200) // 2))
    canvas.save(out)
    return out
