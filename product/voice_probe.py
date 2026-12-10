"""عيّنة صوت للتحقق من اللهجة — بلا رندر ولا GPU ولا مفاتيح.

الغرض: أن تسمع بعينك (أذنك) أن النبرة جزائرية قبل أن نحرق حصة GPU.
يُنتج ملف mp3 في `previews/` مع تفاصيل المصدر، ويسجّل قائمة أصوات ar-DZ
التي تعرضها الخدمة فعلاً — فلا ندّعي لهجة لم نسمعها.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import voiceoff

SAMPLE = (
    "واش راك تشوف؟ هادي حاجة جديدة، خلاص. "
    "خفيفة، نظيفة، وتخدم معاك وين ما رحت. "
    "اطلبو اليوم، والفرق بانو من أول استعمال."
)


def main() -> int:
    out_dir = Path("previews")
    out_dir.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    result = voiceoff.speak(SAMPLE, out_dir / "voice_sample.mp3", errors=errors)
    seconds = voiceoff.duration(out_dir / "voice_sample.mp3")
    payload = {**result, "seconds": seconds, "text": SAMPLE}
    (out_dir / "voice_sample.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
