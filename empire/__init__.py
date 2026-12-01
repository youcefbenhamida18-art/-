"""ماكينة الحلقة اليومية: بحث → عقدة → نص → صور → حماية → رندر على Kaggle → يوتيوب.

الوحدات:
    episode          عقد الحلقة (هوك، وعد، رهان، منعطفات، تعليق معلّق)
    series_ottoman   سلاطين بني عثمان — 3 حلقات مكتوبة بمنعطفات كاملة
    series_algeria   الجزائر: دولة البحر — الفجوة التي لا يغطيها أحد
    narrator         يبني نص الحلقة من السرد + فصول الدولة المناسبة زمنياً
    voiceover        الإخراج الصوتي: سرعة، ووقفات [pause: Ns] موزّعة بالمعنى
    art              دفتر الصور: أرشيف حر + مشاهد مولّدة، وخط زمني ≤9ث للقطة
    guard            يرفض الحلقة قبل حرق GPU إن كانت سلايد شو أو مكرّرة
    produce          يربط كل ما سبق ويشغّل MoneyPrinterTurbo
    kaggle_cloud     عميل Kaggle الحقيقي (push/wait/fetch بلا polling أبدي)
    publish          رفع يوتيوب بـrefresh token
    runner           CLI: --plan --check --episode --push --wait --fetch

القاعدة الحاكمة: **لا إنتاج قبل اجتياز الحماية**.
"""

__all__ = [
    "art", "episode", "guard", "kaggle_cloud", "narrator", "produce",
    "publish", "runner", "series_algeria", "series_ottoman", "voiceover",
]
