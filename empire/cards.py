"""بطاقات الحلقة: خلفيات ملحمية نرسمها بأنفسنا — لا مفاتيح Pexels مطلوبة.

لماذا: MoneyPrinterTurbo يجلب المواد من Pexels/Pixabay بمفتاح API، ولا مفتاح
لدينا. بديله الرسمي `video_source="local"` مع مواد محلية وتحريك الصور
(image_motion). فنصنع بطاقات 1920×1080 بألوان كل دولة، والعربية تُشكَّل
بـkhatt (HarfBuzz) لأن Pillow وحدها ترسم الحروف مفكّكة — وهذا ما وقع فعلاً
في أول محاولة فظهرت «محمد» مقلوبة الحروف.

الخط من khatt المرفقة (رخصة OFL) لا من ملفات النظام.
"""

from __future__ import annotations

import random
import shutil
from pathlib import Path

import khatt
from PIL import Image, ImageDraw, ImageFilter

FONT = Path(__file__).resolve().parent / "assets" / "fonts" / "Rakkas-Regular.ttf"
FONT_NAME = str(FONT) if FONT.exists() else "rakkas"

# لوحة لكل دولة: (سماء عليا، أفق، ذهب، حبر)
PALETTE = {
    "ottoman": ((10, 16, 32), (74, 52, 34), (196, 148, 74), (247, 240, 226)),
    "seljuk": ((12, 24, 30), (46, 62, 58), (126, 178, 156), (238, 246, 240)),
    "ayyubid": ((26, 18, 18), (78, 48, 28), (214, 166, 96), (250, 242, 228)),
}


def subtitle_for_rtl(text: str) -> str:
    """«1451—1481» يظهر معكوساً في سياق عربي (أثبتته التجربة).

    الأرقام تُرسم من اليسار والعبارة تُقرأ من اليمين، فينقلب المدى.
    نقلبه صراحةً فيظهر صحيحاً.
    """
    import re  # noqa: PLC0415

    return re.sub(r"(\d{3,4})[—–-](\d{3,4})", lambda m: f"{m.group(2)}—{m.group(1)}", text)


def _wrap(text: str, limit: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for word in words:
        trial = f"{cur} {word}".strip()
        if len(trial) <= limit:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines[:3]


def _sky(img: Image.Image, top, bottom) -> None:
    draw = ImageDraw.Draw(img)
    w, h = img.size
    for y in range(h):
        t = (y / h) ** 0.85
        draw.line([(0, y), (w, y)],
                  fill=(int(top[0] + (bottom[0] - top[0]) * t),
                        int(top[1] + (bottom[1] - top[1]) * t),
                        int(top[2] + (bottom[2] - top[2]) * t)))


def _stars(img: Image.Image, rng: random.Random, n: int = 260) -> None:
    draw = ImageDraw.Draw(img, "RGBA")
    w, h = img.size
    for _ in range(n):
        x, y = rng.randrange(w), rng.randrange(int(h * 0.62))
        r = rng.choice((1, 1, 1, 2))
        draw.ellipse((x, y, x + r, y + r),
                     fill=(255, 246, 224, rng.randrange(50, 190)))


def _silhouette(img: Image.Image, gold, seed: int) -> None:
    """أفق مدينة: قباب ومآذن — تُرسم كظلال، لا كصورة جاهزة."""
    rng = random.Random(seed)
    w, h = img.size
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    base = int(h * 0.80)
    # وهج خلف الأفق
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((w * 0.16, base - 220, w * 0.84, base + 180), fill=(*gold, 90))
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    img.alpha_composite(glow) if img.mode == "RGBA" else img.paste(
        Image.alpha_composite(img.convert("RGBA"), glow).convert(img.mode), (0, 0))

    dark = (16, 20, 28, 255)
    for cx, width, height in (
        (int(w * 0.18), 300, 150), (int(w * 0.34), 420, 210),
        (int(w * 0.50), 560, 250), (int(w * 0.68), 380, 190),
        (int(w * 0.84), 280, 130),
    ):
        cx += rng.randrange(-30, 30)
        draw.ellipse((cx - width // 2, base - height, cx + width // 2, base + height),
                     fill=dark)
        draw.rectangle((cx - width // 2, base - height // 2, cx + width // 2, base),
                       fill=dark)
    for mx in (int(w * 0.10), int(w * 0.26), int(w * 0.60), int(w * 0.76), int(w * 0.94)):
        mh = rng.randrange(210, 330)
        draw.rectangle((mx - 9, base - mh, mx + 9, base), fill=dark)
        draw.polygon([(mx - 20, base - mh), (mx, base - mh - 46), (mx + 20, base - mh)],
                     fill=dark)
        draw.rectangle((mx - 14, base - mh + 40, mx + 14, base - mh + 66), fill=dark)
    draw.rectangle((0, base, w, h), fill=dark)

    if img.mode != "RGBA":
        img = img.convert("RGBA")
    img.alpha_composite(layer)
    img.paste(Image.new("RGB", (1, 1), img.getpixel((0, 0))), (0, 0))


def _shaped_box(text: str, y: int, size: int, img_w: int,
                max_width: int | None = None, font: str | None = None):
    return khatt.text_bbox(text, xy=(img_w // 2, y), font=font or FONT_NAME, size_px=size,
                           align="center", anchor="ma",
                           max_width=max_width or int(img_w * 0.82),
                           line_spacing=1.15)


SMALL_FONT = "cairo"


def _gold_text(img: Image.Image, text: str, y: int, size: int) -> int:
    """عنوان ذهبي متدرّج: قناع نص + تدرّج + ظل.

    لا نستخدم أي «أثر» جاهز: نسخة khatt التي يثبّتها requirements.txt
    (0.4.0) لا تعرف معامل effect، وكاتبُ الأول اعتمد عليه فسقط.
    """
    w, _h = img.size
    # khatt يرسم على RGB فقط → نرسم بالأبيض على أسود ثم نأخذ القناة الرمادية قناعاً
    canvas = Image.new("RGB", (w, img.size[1]), (0, 0, 0))
    khatt.draw_text(canvas, (w // 2, y), text, font=FONT_NAME, size_px=size,
                    fill="white", anchor="ma", align="center",
                    max_width=int(w * 0.86), line_spacing=1.05)
    mask = canvas.convert("L")
    box = khatt.text_bbox(text, xy=(w // 2, y), font=FONT_NAME, size_px=size,
                          align="center", anchor="ma", max_width=int(w * 0.86),
                          line_spacing=1.05)

    # ظل ناعم
    shadow = mask.filter(ImageFilter.GaussianBlur(6))
    img.paste((0, 0, 0), (6, 8), shadow.point(lambda v: int(v * 0.55)))

    # تدرّج ذهبي: فاتح أعلى، عميق أسفل
    grad = Image.new("RGB", (w, img.size[1]))
    gd = ImageDraw.Draw(grad)
    top, bottom = box[1], max(box[3], box[1] + 1)
    for yy in range(img.size[1]):
        t = min(max((yy - top) / max(bottom - top, 1), 0.0), 1.0)
        gd.line([(0, yy), (w, yy)],
                fill=(int(255 - 60 * t), int(232 - 92 * t), int(168 - 110 * t)))
    img.paste(grad, (0, 0), mask)
    # حدّ داخلي يمنح الإحساس بالمعْدن
    edge = mask.filter(ImageFilter.FIND_EDGES).point(lambda v: min(255, v * 3))
    img.paste((255, 245, 210), (0, 0), edge)
    return box[3]


def _draw_shaped(img: Image.Image, text: str, y: int, size: int, *, fill="white",
                 max_width: int | None = None,
                 font: str | None = None) -> int:
    """يرسم نصاً عربياً مشكّلاً بالوسط، ويعيد ارتفاع النص المرسوم فعلاً.

    الارتفاع يُقاس بـtext_bbox لا يُخمَّن: التخمين جعل سطر الدولة يركب على
    العنوان في أول بطاقة.
    """
    w, _h = img.size
    khatt.draw_text(img, (w // 2, y), text, font=font or FONT_NAME, size_px=size,
                    fill=fill, anchor="ma", align="center",
                    max_width=max_width or int(w * 0.82),
                    line_spacing=1.15)
    box = _shaped_box(text, y, size, w, max_width)
    return box[3]


def card(state_key: str, title: str, subtitle: str, *, seed: int = 0,
         w: int = 1920, h: int = 1080) -> Image.Image:
    sky, horizon, gold, ink = PALETTE.get(state_key, PALETTE["ottoman"])
    rng = random.Random(seed)
    img = Image.new("RGBA", (w, h), (*sky, 255))
    _sky(img, sky, horizon)
    _stars(img, rng, 220 + seed % 90)
    _silhouette(img, gold, seed)

    # إطار ذهبي مزدوج
    draw = ImageDraw.Draw(img, "RGBA")
    draw.rectangle((38, 38, w - 38, h - 38), outline=(*gold, 170), width=3)
    draw.rectangle((52, 52, w - 52, h - 52), outline=(*gold, 70), width=1)

    # العنوان: حجم يناسب الطول، والذهب أثر لا لون فقط
    size = 150 if len(title) <= 14 else 116 if len(title) <= 22 else 96
    lines = _wrap(title, 14 if len(title) <= 14 else 20)
    y = int(h * 0.17)
    bottom = y
    for line in lines:
        bottom = _gold_text(img, line, y, size)
        y = bottom + 12

    # سطر الدولة والعصر — يبدأ بعد نهاية العنوان المقيسة
    bottom = _draw_shaped(img, subtitle_for_rtl(subtitle), bottom + 34, 56,
                          fill=(*ink, 240), max_width=int(w * 0.7), font=SMALL_FONT)

    # فاصل زخرفي وشريط الهوية
    ry = bottom + 34
    draw.line((w // 2 - 210, ry, w // 2 + 210, ry), fill=(*gold, 150), width=2)
    draw.ellipse((w // 2 - 7, ry - 7, w // 2 + 7, ry + 7), fill=(*gold, 220))
    # شريط هوية: تدرّج شفاف يُقرأ فوق أي ظلال، بلا مستطيل أسود
    band = Image.new("RGBA", (w, 210), (0, 0, 0, 0))
    bd = ImageDraw.Draw(band)
    for i in range(210):
        bd.line([(0, i), (w, i)], fill=(0, 0, 0, int(120 * (i / 210) ** 0.7)))
    img.alpha_composite(band, (0, h - 210))
    draw.line((w // 2 - 300, h - 168, w // 2 + 300, h - 168), fill=(*gold, 110), width=1)
    _draw_shaped(img, "سلسلة السلاطين", h - 152, 46, fill=(*ink, 235), font=SMALL_FONT)
    _draw_shaped(img, "حلقة يومية · دولة إسلامية كل يوم", h - 100, 32,
                 fill=(*gold, 220), font=SMALL_FONT)
    return img.convert("RGB")


def build(state_key: str, title: str, subtitle: str, out_dir: Path,
          count: int = 8) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    for i in range(count):
        path = out_dir / f"card_{i:02d}.jpg"
        card(state_key, title, subtitle, seed=i * 977).save(path, quality=93)
        made.append(path)
    return made


def stage(local_videos_dir: Path, state_key: str, title: str, subtitle: str,
          count: int = 8) -> list[str]:
    """يبني البطاقات داخل `storage/local_videos` ويعيد أسماءها فقط.

    MoneyPrinterTurbo يرفض المسارات خارج هذا المجلد ويقبل الاسم المجرّد.
    """
    local_videos_dir.mkdir(parents=True, exist_ok=True)
    for old in local_videos_dir.glob("card_*.jpg"):
        old.unlink()
    files = build(state_key, title, subtitle, local_videos_dir, count=count)
    return [p.name for p in files]


def clear(local_videos_dir: Path) -> None:
    for old in local_videos_dir.glob("card_*.jpg"):
        old.unlink()


__all__ = ["PALETTE", "build", "card", "clear", "stage", "shutil"]
