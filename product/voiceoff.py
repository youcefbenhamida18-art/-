"""تعليق عربي بلهجة جزائرية — نصّاً وصوتاً.

قاعدة ذهبية: **لا نقول جزائري إن لم يكن جزائرياً**. الملف يسجّل دائماً أي
مزوّد أنتج الصوت، ويضع `algerian: false` بصراحة إن اضطرّ للاحتياطي.

الترتيب:
    1. `AZURE_SPEECH_KEY` + `AZURE_SPEECH_REGION` → `ar-DZ-IsmaelNeural`
       (أعلى تحكّم في النبرة والسرعة).
    2. `ELEVENLABS_API_KEY` + `ELEVENLABS_VOICE_ID` → استنساخ صوتك أنت من
       تسجيل 30 ثانية — هذا «صوت بشري حقيقي» حرفياً.
    3. edge-tts بلا مفاتيح → نفس أصوات Azure العصبية، ومنها `ar-DZ`
       (جزائري فعلاً، لكنه صوت عصبي لا تسجيل بشري).
    4. لا شيء → نفشل. لا نضع صوتاً مغربياً ونقول عنه جزائري.

**تمييز صريح**: الخيار 3 جزائري اللهجة وصناعي المصدر؛ الخيار 2 هو الوحيد
الذي يعطي «صوت بشري» بالمعنى الحرفي.

نصّ التعليق مكتوب بدارجة جزائرية حقيقية، لا بفصحى معرَّبة.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

AZURE_MALE = "ar-DZ-IsmaelNeural"
AZURE_FEMALE = "ar-DZ-AminaNeural"
ELEVEN_MODEL = "eleven_multilingual_v2"

# --- النص: دارجة جزائرية، 30 ثانية، إيقاع إعلاني -------------------------
# 72 كلمة تقريباً = 30 ثانية عند 2.4 كلمة/ثانية.
SCRIPT = (
    "واش راك تشوف في هاد الصورة؟ "
    "{product}. "
    "{hook} "
    "شوف مليح: {f1}، و{f2}، و{f3}. "
    "ماشي غير منتوج، هادي حاجة راح تبدّل يومك كامل. "
    "خفيف، نظيف، ويخدم معاك وين ما رحت. "
    "الجودة اللي راك تشوفها، بالسوم اللي راح يعجبك. "
    "{product}، جرّبو برك، وما راح تندم. "
    "اطلبو اليوم، والفرق بانو من أول استعمال."
)

HOOKS = [
    "راك تشوف في حاجة جديدة، وخلاص.",
    "هاد الحاجة، ما شفتش كيماها قبل.",
    "خليك معايا ثانية، راح تفهم علاش.",
]


# الذروة الحقيقية للصوت العصبي العربي: ~2.3 كلمة/ثانية. كنا نكتب 34 ثانية
# في 30 فتُقصّ الجملة الأخيرة («اطلبو اليوم») وهي أهم جملة في الإعلان.
WORDS_PER_SECOND = 2.3


def script_for(info: dict, *, product: str | None = None,
               seconds: float = 30.0) -> str:
    """يبني نص الدارجة بحيث يُنطق في المدة المطلوبة (±10%)."""
    product = product or info.get("product") or "هاد المنتوج"
    feats = [f for f in info.get("key_features", []) if f] or []
    while len(feats) < 3:
        feats.append(["جودة عالية", "صنعة نظيفة", "سعر معقول"][len(feats)])
    hook = HOOKS[len(product) % len(HOOKS)]
    full = SCRIPT.format(product=product, hook=hook,
                         f1=feats[0], f2=feats[1], f3=feats[2])
    words = full.split()
    # اترك ~0.6 ثانية صمتاً في النهاية لتنفّس الإعلان
    budget = int((seconds - 0.6) * WORDS_PER_SECOND)
    if len(words) <= budget:
        return " ".join(words)
    # اقتطع من المنتصف فقط (لا تحذف الافتتاح ولا الدعوة للطلب)
    tail = 9                      # «{product}، جرّبو برك … اطلبو اليوم …»
    head = max(6, budget - tail)
    return " ".join(words[:head] + words[-tail:])


# --- المزوّدون ---------------------------------------------------------------
def edge_algerian(text: str, out: Path, *, voice: str = "",
                  rate: str = "+4%") -> dict:
    """edge-tts: نفس أصوات Azure العصبية مجاناً — ومنها ar-DZ الجزائرية.

    لا نفترض وجود الصوت: نسأل الخدمة عن قائمة أصواتها أولاً، ونفشل بصراحة
    إن اختفى ar-DZ. هذا ما يجعل «جزائري» ادّعاءً قابلاً للفحص لا شعاراً.
    """
    import asyncio  # noqa: PLC0415

    import edge_tts  # noqa: PLC0415

    async def run() -> dict:
        voices = await edge_tts.list_voices()
        dz = [v["ShortName"] for v in voices
              if v.get("Locale", "").lower() == "ar-dz"]
        if not dz:
            raise RuntimeError("edge-tts لا يعرض أي صوت ar-DZ الآن")
        picked = voice if voice in dz else (
            "ar-DZ-IsmaelNeural" if "ar-DZ-IsmaelNeural" in dz else dz[0])
        comm = edge_tts.Communicate(text, picked, rate=rate)
        await comm.save(str(out))
        return {"source": f"edge:{picked}", "algerian": True,
                "note": f"صوت جزائري عصبي (Azure ar-DZ عبر edge) — {picked}",
                "voices_ar_dz": dz}

    result = asyncio.run(run())
    if not out.exists() or out.stat().st_size < 20_000:
        raise RuntimeError("edge-tts لم ينتج ملفاً صالحاً")
    return result


def _az_ssml(text: str, voice: str, *, rate: str = "+4%") -> bytes:
    esc = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    return (
        f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        f'xml:lang="ar-DZ"><voice name="{voice}">'
        f'<prosody rate="{rate}" pitch="+1%">{esc}</prosody>'
        f'</voice></speak>'
    ).encode("utf-8")


def azure(text: str, out: Path, *, key: str, region: str,
          voice: str = AZURE_MALE) -> dict:
    """Azure Speech — ar-DZ أصلي. يعيد بيانات المصدر."""
    import urllib.request  # noqa: PLC0415

    tok_url = f"https://{region}.api.cognitive.microsoft.com/sts/v1.0/issueToken"
    req = urllib.request.Request(
        tok_url, data=b"", method="POST",
        headers={"Ocp-Apim-Subscription-Key": key, "Content-Length": "0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        token = r.read().decode().strip()
    if len(token) < 40:
        raise RuntimeError("Azure: لم يرجع توكن صالح")

    tts = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    req = urllib.request.Request(tts, data=_az_ssml(text, voice), method="POST",
                                 headers={
                                     "Authorization": f"Bearer {token}",
                                     "Content-Type": "application/ssml+xml",
                                     "X-Microsoft-OutputFormat":
                                         "audio-24khz-96kbitrate-mono-mp3",
                                     "User-Agent": "product-ad"})
    with urllib.request.urlopen(req, timeout=180) as r:
        audio = r.read()
    if len(audio) < 20_000:
        raise RuntimeError(f"Azure: ملف صوتي صغير جداً ({len(audio)} بايت)")
    out.write_bytes(audio)
    return {"source": f"azure:{voice}", "algerian": True,
            "note": f"صوت جزائري أصلي (ar-DZ) — {voice}"}


def elevenlabs(text: str, out: Path, *, key: str, voice_id: str) -> dict:
    """ElevenLabs — استنساخ صوت جزائري حقيقي من تسجيل."""
    import urllib.request  # noqa: PLC0415

    body = json.dumps({
        "text": text, "model_id": ELEVEN_MODEL,
        "voice_settings": {"stability": 0.45, "similarity_boost": 0.85,
                           "style": 0.3, "use_speaker_boost": True},
    }).encode()
    url = (f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
           "?output_format=mp3_44100_128")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "xi-api-key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        audio = r.read()
    if len(audio) < 20_000:
        raise RuntimeError(f"ElevenLabs: ملف صوتي صغير ({len(audio)} بايت)")
    out.write_bytes(audio)
    return {"source": f"elevenlabs:{voice_id}", "algerian": True,
            "note": "استنساخ صوت حقيقي عبر ElevenLabs"}


def speak(text: str, out: Path, *, errors: list[str] | None = None) -> dict:
    """ينتج الصوت. يرفع RuntimeError إذا لم يوجد مزوّد جزائري — لا احتياطي كاذب."""
    errors = errors if errors is not None else []
    out.parent.mkdir(parents=True, exist_ok=True)

    az_key = os.environ.get("AZURE_SPEECH_KEY", "").strip()
    az_reg = os.environ.get("AZURE_SPEECH_REGION", "").strip()
    voice = os.environ.get("AZURE_VOICE", "").strip() or AZURE_MALE
    if az_key and az_reg:
        try:
            return azure(text, out, key=az_key, region=az_reg, voice=voice)
        except Exception as exc:                      # noqa: BLE001
            errors.append(f"azure: {type(exc).__name__}: {exc}"[:200])

    el_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    el_voice = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    if el_key and el_voice:
        try:
            return elevenlabs(text, out, key=el_key, voice_id=el_voice)
        except Exception as exc:                      # noqa: BLE001
            errors.append(f"elevenlabs: {type(exc).__name__}: {exc}"[:200])

    try:
        return edge_algerian(text, out,
                             voice=os.environ.get("EDGE_VOICE", "").strip())
    except Exception as exc:                          # noqa: BLE001
        errors.append(f"edge: {type(exc).__name__}: {exc}"[:200])

    raise RuntimeError(
        "لا يوجد مزوّد صوت جزائري. المطلوب واحد من:\n"
        "  • EDGE (بلا مفاتيح) صوت ar-DZ — فشل: راجع الأسباب\n"
        "  • AZURE_SPEECH_KEY + AZURE_SPEECH_REGION (ar-DZ-IsmaelNeural)\n"
        "  • ELEVENLABS_API_KEY + ELEVENLABS_VOICE_ID (استنساخ صوتك)\n"
        "التفاصيل: " + (" | ".join(errors) if errors else "لا شيء حاول"))


def duration(path: Path) -> float:
    """مدة الصوت الحقيقية عبر ffprobe/ffmpeg (لا تقدير)."""
    from . import media  # noqa: PLC0415

    return media.duration(path)


def report(result: dict) -> str:
    return (f"الصوت: `{result['source']}`\n"
            f"جزائري: {'✅ نعم' if result['algerian'] else '❌ لا'}\n"
            f"ملاحظة: {result['note']}")


if __name__ == "__main__":  # pragma: no cover
    import argparse  # noqa: PLC0415

    ap = argparse.ArgumentParser()
    ap.add_argument("--brief", default="products/brief.json")
    ap.add_argument("--out", default="outputs/voice.mp3")
    a = ap.parse_args()
    info = json.loads(Path(a.brief).read_text(encoding="utf-8"))["product"] \
        if Path(a.brief).exists() else {}
    text = script_for(info)
    Path("outputs").mkdir(exist_ok=True)
    Path("outputs/script.txt").write_text(text, encoding="utf-8")
    res = speak(text, Path(a.out))
    print(report(res))
    subprocess.run(["true"], check=False)
