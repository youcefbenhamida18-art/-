"""Audio department: voice, visemes (lip-sync), and a procedural score.

Backends are tried in order and the first *available* one wins:

1. ``piper``      — rhasspy/piper, offline neural TTS (Apache-2.0 engine; voice
                    models ship their own licences). Needs the ``piper`` binary
                    and an ``.onnx`` voice in ``data/voices/``.
2. ``espeak-ng``  — GPL system TTS, always intelligible, robotic but clear.
3. ``formant``    — built into AniForge: a small glottal-pulse + formant
                    synthesiser producing stylised "sakuga" vocalisations.
                    Always available, zero dependencies beyond numpy.

Lip-sync is handled two ways:

* ``visemes_from_text``  — Rhubarb-compatible A–H viseme timeline derived from
  the graphemes (works for Arabic and Latin script), used by the preview
  renderer to animate the mouth, and exported as a Rhubarb JSON for Blender.
* ``integrations.lipsync`` — optional pixel-accurate pass (LatentSync/MuseTalk)
  for final frames.
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

SR = 22050

# ---------------------------------------------------------------------------
# written text -> syllables -> visemes
# ---------------------------------------------------------------------------
AR_VOWELS = {"ا": "a", "و": "u", "ي": "i", "ى": "a", "ة": "a"}
AR_CONSONANTS = set("بتثجحخدذرزسشصضطظعغفقكلمنهـءآأإؤئ")
LATIN_VOWELS = set("aeiouy")
LATIN_CONSONANTS = set("bcdfghjklmnpqrstvwxz")

# Rhubarb viseme shapes mapped to mouth openness / width (0..1)
VISEME_SHAPES = {
    "A": (0.85, 0.55),  # M/B/P closed
    "B": (0.95, 0.65),  # wide open (AA)
    "C": (0.55, 0.80),  # E
    "D": (0.50, 0.45),  # I
    "E": (0.70, 0.40),  # O
    "F": (0.35, 0.35),  # U
    "G": (0.40, 0.70),  # F/V
    "H": (0.30, 0.60),  # L / rest
    "X": (0.06, 0.50),  # rest
}


def _graphemes(text: str) -> list[str]:
    out = []
    for raw in text:
        ch = raw.strip()
        if not ch:
            out.append(" ")
            continue
        if ch in "،,.!?؟…:;؛-–—":
            out.append("|")
            continue
        out.append(ch)
    return out


def _viseme_for(ch: str, prev_vowel: str | None) -> str:
    low = ch.lower()
    if ch in AR_VOWELS or low in LATIN_VOWELS:
        return {"a": "B", "i": "D", "u": "F", "e": "C", "o": "E", "y": "D"}[AR_VOWELS.get(ch, low if low in "aeiou" else "a")]
    if low in "mbp" or ch in "مب":
        return "A"
    if low in "fv" or ch in "ف":
        return "G"
    if low in "l" or ch in "ل":
        return "H"
    if low in "szc" or ch in "سصز":
        return "C"
    return prev_vowel or "H"


def visemes_from_text(text: str, *, wpm: float = 150.0, start: float = 0.0, language: str = "ar") -> list[dict[str, Any]]:
    """A Rhubarb-style viseme timeline: [{start, end, value, open, width}]."""
    if not text.strip():
        return []
    sec_per_char = 60.0 / (wpm * 5.0)  # ~5 chars per word
    t = start
    out: list[dict[str, Any]] = []
    prev = None
    for ch in _graphemes(text):
        if ch == " ":
            t += sec_per_char * 0.8
            continue
        if ch == "|":
            out.append({"start": round(t, 3), "end": round(t + 0.18, 3), "value": "X", "open": 0.06, "width": 0.5})
            t += 0.22
            continue
        v = _viseme_for(ch, prev)
        dur = sec_per_char * (2.1 if v in ("B", "C", "E", "F", "D") else 1.0)
        o, w = VISEME_SHAPES[v]
        out.append({"start": round(t, 3), "end": round(t + dur, 3), "value": v, "open": o, "width": w})
        t += dur
        prev = v
    return out


def mouth_at(visemes: list[dict[str, Any]], t: float) -> tuple[float, float]:
    """Mouth openness/width at time ``t`` with linear interpolation."""
    if not visemes:
        return 0.06, 0.5
    for i, v in enumerate(visemes):
        if v["start"] <= t <= v["end"]:
            nxt = visemes[i + 1] if i + 1 < len(visemes) else v
            span = max(1e-4, v["end"] - v["start"])
            k = (t - v["start"]) / span
            return (v["open"] * (1 - k) + nxt["open"] * k, v["width"] * (1 - k) + nxt["width"] * k)
    last = visemes[-1] if t > visemes[-1]["end"] else visemes[0]
    return last["open"] * 0.3, last["width"]


# ---------------------------------------------------------------------------
# formant voice synthesis (the always-available backend)
# ---------------------------------------------------------------------------
FORMANTS = {
    "a": [(730, 90, 1.0), (1090, 110, 0.55), (2440, 160, 0.30)],
    "i": [(270, 70, 1.0), (2290, 120, 0.45), (3010, 180, 0.25)],
    "u": [(300, 70, 1.0), (870, 100, 0.50), (2240, 160, 0.20)],
    "e": [(530, 80, 1.0), (1840, 110, 0.50), (2480, 170, 0.25)],
    "o": [(570, 80, 1.0), (840, 100, 0.55), (2410, 170, 0.22)],
}


def _biquad_bandpass(x: np.ndarray, f0: float, bw: float, sr: int = SR) -> np.ndarray:
    w0 = 2 * math.pi * f0 / sr
    alpha = math.sin(w0) * (bw / (2 * f0)) if f0 > 0 else 0.0
    b0, b1, b2 = alpha, 0.0, -alpha
    a0, a1, a2 = 1 + alpha, -2 * math.cos(w0), 1 - alpha
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    y = np.zeros_like(x)
    x1 = x2 = y1 = y2 = 0.0
    for i in range(len(x)):
        v = b0 * x[i] + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1 = x1, x[i]
        y2, y1 = y1, v
        y[i] = v
    return y


def _glottal(n: int, f0_start: float, f0_end: float, rng: np.random.Generator) -> np.ndarray:
    t = np.arange(n) / SR
    f0 = np.linspace(f0_start, f0_end, n) * (1 + 0.012 * np.sin(2 * np.pi * 5.2 * t))
    phase = np.cumsum(f0 / SR) % 1.0
    # pulse train with jitter + a little aspiration noise
    pulses = np.zeros(n)
    idx = np.where(np.diff(np.floor(phase)) != 0)[0]
    pulses[idx] = 1.0
    src = np.convolve(pulses, np.array([1.0, 0.6, 0.25, 0.1]), mode="same")
    src += rng.normal(0, 0.02, n)
    return src


def synthesize_voice(
    text: str,
    *,
    speaker: str = "male_hero",
    pitch: float = 0.0,
    speed: float = 1.0,
    wpm: float = 150.0,
    seed: int = 0,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Render ``text`` as a stylised vocal line; returns (samples, visemes)."""
    rng = np.random.default_rng(seed)
    base_f0 = {"male_hero": 118.0, "male_rival": 132.0, "female_hero": 208.0,
               "female_rival": 224.0, "child": 265.0, "creature": 92.0, "narrator": 124.0}.get(speaker, 130.0)
    base_f0 *= 2 ** (pitch / 12.0)
    wpm = wpm * speed

    visemes = visemes_from_text(text, wpm=wpm)
    if not visemes:
        return np.zeros(SR // 10, dtype=np.float32), []
    total = int((visemes[-1]["end"] + 0.35) * SR)
    out = np.zeros(total, dtype=np.float32)

    for v in visemes:
        i0 = int(v["start"] * SR)
        i1 = min(total, int(v["end"] * SR))
        n = max(1, i1 - i0)
        vowel = "a"
        if v["value"] == "B":
            vowel = "a"
        elif v["value"] in ("C",):
            vowel = "e"
        elif v["value"] == "D":
            vowel = "i"
        elif v["value"] == "E":
            vowel = "o"
        elif v["value"] in ("F", "G"):
            vowel = "u"
        intensity = 0.35 + 0.65 * v["open"]
        f0a = base_f0 * (1.0 + 0.10 * intensity)
        f0b = base_f0 * (1.0 - 0.12)
        src = _glottal(n, f0a, f0b, rng)
        voiced = np.zeros(n)
        for f, bw, amp in FORMANTS[vowel]:
            voiced += amp * _biquad_bandpass(src, f, bw)
        env = np.sin(np.linspace(0, np.pi, n)) ** 0.7
        env *= np.minimum(1.0, np.arange(n) / (0.012 * SR + 1))
        # consonant noise for plosives/fricatives
        if v["value"] in ("A", "G", "C") and v["open"] < 0.7:
            noise = rng.normal(0, 0.25, n) * (np.linspace(1, 0.2, n) ** 2)
            voiced = voiced * 0.55 + noise
        out[i0:i1] += (voiced * env * intensity * 0.9).astype(np.float32)

    # gentle plate reverb + soft limiter
    ir_len = int(0.5 * SR)
    ir = rng.normal(0, 1, ir_len) * np.exp(-np.arange(ir_len) / (0.12 * SR))
    wet = np.convolve(out, ir / (np.abs(ir).sum() + 1e-6), mode="full")[: len(out)]
    out = out + 0.18 * wet.astype(np.float32)
    peak = float(np.max(np.abs(out)) or 1.0)
    out = np.tanh(out / peak * 1.4) * 0.86
    return out.astype(np.float32), visemes


# ---------------------------------------------------------------------------
# procedural score (taiko + drone + stingers)
# ---------------------------------------------------------------------------
SCORE_MOODS = {
    "battle": {"root": 55.0, "taiko_bpm": 128, "bright": 0.5},
    "somber": {"root": 49.0, "taiko_bpm": 72, "bright": 0.25},
    "tension": {"root": 61.7, "taiko_bpm": 96, "bright": 0.35},
    "heroic": {"root": 65.4, "taiko_bpm": 112, "bright": 0.7},
}


def procedural_score(duration_s: float, mood: str = "battle", seed: int = 3) -> np.ndarray:
    cfg = SCORE_MOODS.get(mood, SCORE_MOODS["battle"])
    rng = np.random.default_rng(seed)
    n = int(duration_s * SR)
    t = np.arange(n) / SR
    root = cfg["root"]

    # drone: root + fifth + octave with slow beating
    drone = np.zeros(n, dtype=np.float32)
    for mult, amp in ((1, 0.5), (1.5, 0.3), (2, 0.22), (2.997, 0.12)):
        drone += amp * np.sin(2 * np.pi * root * mult * t + rng.random() * 6.28)
        drone += amp * 0.25 * np.sin(2 * np.pi * root * mult * 1.004 * t)
    drone *= 0.05 + 0.03 * np.sin(2 * np.pi * 0.13 * t)

    # taiko: decaying sine thump every beat
    beat = 60.0 / cfg["taiko_bpm"]
    score = drone.copy()
    k = 0
    while k * beat < duration_s:
        start = int(k * beat * SR)
        if k % 4 == 3:  # fill
            start = int((k * beat + beat * 0.5) * SR)
        length = min(n - start, int(0.45 * SR))
        if length > 0:
            tt = np.arange(length) / SR
            body = np.sin(2 * np.pi * (62 - 24 * tt) * tt) * np.exp(-tt * 9)
            slap = rng.normal(0, 0.3, length) * np.exp(-tt * 60)
            amp = 0.55 if k % 4 == 0 else 0.32
            score[start:start + length] += (body * amp + slap * 0.25).astype(np.float32)
        k += 1

    # shimmering pad for bright moods
    if cfg["bright"] > 0.3:
        for m in (3, 4, 5):
            score += (0.012 * cfg["bright"] * np.sin(2 * np.pi * root * m * t + 0.4 * m) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.07 * t * m))).astype(np.float32)

    # fade in/out
    fade = int(0.6 * SR)
    if n > 2 * fade:
        score[:fade] *= np.linspace(0, 1, fade)
        score[-fade:] *= np.linspace(1, 0, fade)
    peak = float(np.max(np.abs(score)) or 1.0)
    return (score / peak * 0.7).astype(np.float32)


# ---------------------------------------------------------------------------
# io
# ---------------------------------------------------------------------------
def write_wav(path: Path, samples: np.ndarray, sr: int = SR) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = np.clip(samples, -1, 1)
    pcm = (data * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(sr)
        fh.writeframes(pcm.tobytes())
    return path


def mixdown(tracks: list[tuple[np.ndarray, float, float]], total_s: float) -> np.ndarray:
    """Mix ``[(samples, start_s, gain)]`` into one buffer."""
    n = int(total_s * SR)
    out = np.zeros(n, dtype=np.float32)
    for samples, start, gain in tracks:
        i0 = max(0, int(start * SR))
        i1 = min(n, i0 + len(samples))
        if i1 > i0:
            out[i0:i1] += samples[: i1 - i0] * gain
    peak = float(np.max(np.abs(out)) or 1.0)
    if peak > 0.98:
        out = out / peak * 0.98
    return out


def available_backends() -> dict[str, bool]:
    return {
        "piper": shutil.which("piper") is not None,
        "espeak-ng": shutil.which("espeak-ng") is not None,
        "formant": True,
    }


def voice_for_text(
    text: str,
    out_wav: Path,
    *,
    speaker: str = "male_hero",
    pitch: float = 0.0,
    speed: float = 1.0,
    seed: int = 0,
    prefer: str | None = None,
) -> dict[str, Any]:
    """Render a line with the best available backend. Returns metadata + visemes."""
    text = (text or "").strip()
    out_wav = Path(out_wav)
    if not text:
        return {"backend": "none", "duration_s": 0.0, "visemes": [], "path": None}

    order = [prefer] if prefer else ["piper", "espeak-ng", "formant"]
    backends = available_backends()
    for backend in order:
        if not backend or not backends.get(backend):
            continue
        try:
            if backend == "piper":
                voice_path = out_wav.with_suffix(".wav")
                cmd = ["piper", "--output_file", str(voice_path)]
                model = Path("data/voices") / f"{speaker}.onnx"
                if model.exists():
                    cmd += ["--model", str(model)]
                cmd += ["--length_scale", f"{1.0 / max(0.3, speed):.2f}"]
                subprocess.run(cmd, input=text.encode(), check=True, capture_output=True, timeout=120)
                with wave.open(str(voice_path)) as fh:
                    dur = fh.getnframes() / fh.getframerate()
                return {"backend": "piper", "duration_s": round(dur, 3), "visemes": visemes_from_text(text, wpm=150 * speed, language="ar"), "path": str(voice_path)}
            if backend == "espeak-ng":
                cmd = ["espeak-ng", "-w", str(out_wav), "-p", str(int(50 + pitch * 8)), "-s", str(int(150 * speed))]
                cmd.append(text)
                subprocess.run(cmd, check=True, capture_output=True, timeout=120)
                with wave.open(str(out_wav)) as fh:
                    dur = fh.getnframes() / fh.getframerate()
                return {"backend": "espeak-ng", "duration_s": round(dur, 3), "visemes": visemes_from_text(text, wpm=150 * speed, language="ar"), "path": str(out_wav)}
        except Exception:  # noqa: BLE001 — fall through to the next backend
            continue

    samples, visemes = synthesize_voice(text, speaker=speaker, pitch=pitch, speed=speed, seed=seed)
    write_wav(out_wav, samples)
    return {
        "backend": "formant",
        "duration_s": round(len(samples) / SR, 3),
        "visemes": visemes,
        "path": str(out_wav),
        "samples": len(samples),
    }


def write_rhubarb_json(visemes: list[dict[str, Any]], path: Path, duration: float) -> Path:
    """Rhubarb-compatible mouth cue export for Blender / Unity lip-sync import."""
    cues = [{"start": v["start"], "end": v["end"], "value": v["value"]} for v in visemes]
    payload = {"metadata": {"soundFile": "", "duration": duration}, "mouthCues": cues}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return Path(path)
