"""موسيقى خفيفة مبهجة — نولّدها بأنفسنا، بلا حقوق ولا مفاتيح.

لماذا لا نستخدم موسيقى جاهزة: أي ملف موسيقى من الإنترنت إما محمي بحقوق أو
غير معلوم الترخيص، ونشره على يوتيوب يعرّض القناة للحظر. والموسيقى الجاهزة
في مكتبات edge تحتاج مفاتيح.

فنولّدها رياضياً: تتابع كوردات مبهج (I–V–vi–IV)، باص ناعم، وطبقة «كلاك»
خفيفة. النتيجة: موسيقى خلفية بسيطة، قانونية 100%، ولا تُشتّت عن التعليق.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 44100


def _note(freq: float, dur: float, *, wave_type: str = "sine",
          attack: float = 0.01, release: float = 0.15) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    if wave_type == "sine":
        sig = np.sin(2 * np.pi * freq * t)
    elif wave_type == "tri":
        sig = 2 * np.abs(2 * ((t * freq) % 1) - 1) - 1
    else:                                            # soft saw
        sig = 2 * ((t * freq) % 1) - 1
        sig = 0.6 * sig + 0.4 * np.sin(2 * np.pi * freq * t)
    env = np.ones(n)
    a = int(SR * attack)
    r = int(SR * release)
    if a:
        env[:a] = np.linspace(0, 1, a)
    if r:
        env[-r:] = np.linspace(1, 0, r)
    # نسيج خفيف: اهتزاز بطيء يعطي حياة
    env *= 1 + 0.04 * np.sin(2 * np.pi * 5.2 * t)
    return sig * env


def _chord(root: float, dur: float, gain: float = 1.0) -> np.ndarray:
    """وتر ثلاثي مبهج + باص."""
    n = int(SR * dur)
    out = np.zeros(n)
    for mult, g in ((1, 0.5), (1.25, 0.35), (1.5, 0.30)):   # I, III, V
        sig = _note(root * mult, dur, wave_type="tri", release=0.25)
        out[:len(sig)] += sig[:n] * g
    bass = _note(root / 2, dur * 0.95, wave_type="sine", release=0.2)
    out[:len(bass)] += bass[:n] * 0.55 * gain
    return out


# تتابع IV–V–iii–vi مبهج، بلا حزن
PROGRESSION = (261.63, 392.00, 329.63, 349.23)      # C4 G4 E4 F4
CLICKS = True


def build(out: Path, seconds: float = 30.0, *, bpm: int = 96) -> Path:
    beat = 60.0 / bpm
    bar = beat * 4
    n = int(SR * seconds)
    mix = np.zeros(n)

    t = 0.0
    i = 0
    while t < seconds:
        root = PROGRESSION[i % len(PROGRESSION)]
        chord = _chord(root, bar)
        start = int(t * SR)
        end = min(n, start + len(chord))
        mix[start:end] += chord[:end - start] * 0.30
        # كلاك خفيف على كل نبضة
        if CLICKS:
            for b in range(4):
                at = t + b * beat
                if at >= seconds:
                    break
                click = np.random.normal(0, 1, int(SR * 0.03))
                env = np.exp(-np.arange(len(click)) / (SR * 0.006))
                idx = int(at * SR)
                stop = min(n, idx + len(click))
                mix[idx:stop] += (click * env)[:stop - idx] * 0.05
        t += bar
        i += 1

    # تسوية وحدّة
    mix = np.tanh(mix * 1.4)
    peak = np.abs(mix).max() or 1.0
    mix = mix / peak * 0.55                      # -5dB تقريباً: خلفية لا تتقدّم

    # تلاشي الدخول والخروج
    fade = int(SR * 1.2)
    mix[:fade] *= np.linspace(0, 1, fade)
    mix[-fade:] *= np.linspace(1, 0, fade)

    out.parent.mkdir(parents=True, exist_ok=True)
    stereo = np.stack([mix, mix], axis=1)
    pcm = (np.clip(stereo, -1, 1) * 32767).astype(np.int16)
    n_keep = min(len(pcm), int(SR * seconds))
    pcm = pcm[:n_keep]
    with wave.open(str(out), "w") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return out
