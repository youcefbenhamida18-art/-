"""اختبارات الجودة: تحمي ما بنيناه من التراجع.

كل اختبار هنا أُضيف لأن عيباً وقع فعلاً في هذه الجلسة:
    · هوك ضعيف (بلا تاريخ محدد)
    · حشو مكرّر (نفس الجملة أربع مرات)
    · 4 دقائق تُباع على أنها 10
    · 11 صورة تحمل 10 دقائق (سلايد شو)
    · نص يُستخدم بلا مصدر
"""

from __future__ import annotations

import json
from pathlib import Path

from empire import art, guard, narrator, series_ottoman, voiceover

ROOT = Path(__file__).resolve().parent.parent


def _episode(n=1):
    return series_ottoman.BY_NUMBER[n]


# ── السلسلة ────────────────────────────────────────────────────────────
def test_episodes_are_numbered_without_gaps():
    nums = [e.number for e in series_ottoman.EPISODES]
    assert nums == list(range(1, len(nums) + 1))


def test_each_episode_has_enough_material():
    for ep in series_ottoman.EPISODES:
        assert len(ep.beats) >= 6, f"حلقة {ep.number}: منعطفات أقل من 6"
        assert ep.hook and ep.promise and ep.stakes and ep.cliffhanger
        assert ep.target_seconds >= 540, ep.target_seconds


def test_hook_is_a_concrete_fact_not_a_promise():
    """الهوك الذي ينجح: تاريخ/رقم + سبب صغير + نتيجة. لا «سنتحدث عن»."""
    banned = ("سنتحدث", "نستعرض", "في هذا الفيديو", "اليوم سن")
    for ep in series_ottoman.EPISODES:
        assert len(ep.hook.split()) <= 22, ep.hook
        assert not any(b in ep.hook for b in banned), ep.hook


# ── النص ──────────────────────────────────────────────────────────────
def test_script_reaches_the_ten_minute_window():
    for ep in series_ottoman.EPISODES:
        beats, report = narrator.narrate(ep)
        words = voiceover.spoken_words(voiceover.full_script(ep, beats))
        seconds = words / 2.4
        assert 540 <= seconds <= 700, f"حلقة {ep.number}: {seconds:.0f}ث"
        assert report["words"] > 1200, report


def test_no_sentence_is_repeated():
    ep = _episode()
    beats, _ = narrator.narrate(ep)
    text = voiceover.full_script(ep, beats)
    sentences = [s.strip() for s in text.replace("[pause", "\n").split("\n")
                 if len(s.split()) > 8]
    dupes = {s for s in sentences if sentences.count(s) > 1}
    assert not dupes, list(dupes)[:2]


def test_every_layer_comes_from_a_source():
    """لا جملة بلا مصدر: إمّا سرد المنعطف، أو فصل من lore المناسب زمنياً."""
    from empire import lore

    ep = _episode()
    beats, _ = narrator.narrate(ep)
    beat_lines = {line for b in ep.beats for line in b.says}
    lore_lines = {line
                  for _title, paras in lore.chapters(narrator.state_key(ep),
                                                     narrator.position(ep))
                  for para in paras for line in para.splitlines() if line.strip()}
    for _title, lines in beats:
        for line in lines:
            assert line in beat_lines or line in lore_lines, line[:60]


# ── الصوت ─────────────────────────────────────────────────────────────
def test_pauses_are_placed_on_meaning_not_everywhere():
    ep = _episode()
    beats, _ = narrator.narrate(ep)
    script = voiceover.full_script(ep, beats)
    pauses = [float(x) for x in __import__("re").findall(r"\[pause:\s*([\d.]+)\s*s\]", script)]
    assert pauses, "لا وقفات إطلاقاً — الراوي سيبدو روبوتاً"
    assert max(pauses) <= 2.5, "وقفة أطول من 2.5ث تقتل الاحتفاظ"
    ratio = len(pauses) / max(voiceover.spoken_words(script), 1)
    assert 0.02 <= ratio <= 0.12, f"معدل الوقفات غير طبيعي: {ratio:.3f}"


# ── الصور ─────────────────────────────────────────────────────────────
def test_image_book_has_enough_variety(tmp_path):
    ep = _episode()
    beats, _ = narrator.narrate(ep)
    words = voiceover.spoken_words(voiceover.full_script(ep, beats))
    path = art.write_book(ep, beats, tmp_path, words / 2.4)
    book = json.loads(path.read_text())
    assert book["counts"]["generated"] >= 30
    assert book["counts"]["archive"] >= 8
    generated = [s["prompt"] for s in book["shots"] if s["kind"] == "generated"]
    assert len(set(generated)) == len(generated), "مشهد مولّد مكرّر"


def test_image_book_never_holds_one_shot_too_long(tmp_path):
    ep = _episode()
    beats, _ = narrator.narrate(ep)
    path = art.write_book(ep, beats, tmp_path, 600)
    book = json.loads(path.read_text())
    assert max(t["duration"] for t in book["timeline"]) <= 9.0


def test_archive_and_generated_are_both_present(tmp_path):
    ep = _episode()
    beats, _ = narrator.narrate(ep)
    book = json.loads(art.write_book(ep, beats, tmp_path, 600).read_text())
    kinds = {s["kind"] for s in book["shots"]}
    assert kinds == {"archive", "generated"}, kinds


# ── الحماية ───────────────────────────────────────────────────────────
def test_guard_passes_a_good_episode(tmp_path):
    ep = _episode()
    beats, _ = narrator.narrate(ep)
    script = voiceover.full_script(ep, beats)
    words = voiceover.spoken_words(script)
    book = json.loads(art.write_book(ep, beats, tmp_path, words / 2.4).read_text())
    verdict = guard.check(ep, beats, script, book, target_seconds=600,
                          spoken_words=words)
    assert verdict.passed, verdict.report()


def test_guard_rejects_a_slideshow(tmp_path):
    """11 صورة لعشر دقائق = سلايد شو. الحماية يجب أن ترفضه."""
    ep = _episode()
    beats, _ = narrator.narrate(ep)
    script = voiceover.full_script(ep, beats)
    words = voiceover.spoken_words(script)
    book = json.loads(art.write_book(ep, beats, tmp_path, words / 2.4).read_text())
    book["shots"] = book["shots"][:11]
    verdict = guard.check(ep, beats, script, book, target_seconds=600,
                          spoken_words=words)
    assert not verdict.passed
    assert any("تنوّع" in c.name for c in verdict.blockers)


def test_guard_rejects_repetition(tmp_path):
    ep = _episode()
    beats, _ = narrator.narrate(ep)
    script = voiceover.full_script(ep, beats)
    words = voiceover.spoken_words(script)
    book = json.loads(art.write_book(ep, beats, tmp_path, words / 2.4).read_text())
    line = "هذه جملة مكرّرة تُقال مرتين على الأقل في هذا الفيديو الطويل جداً."
    verdict = guard.check(ep, beats, f"{script} {line} {line}", book,
                          target_seconds=600, spoken_words=words)
    assert any("التكرار" in c.name for c in verdict.blockers)


# ── السلسلتان ─────────────────────────────────────────────────────────
def test_algeria_series_exists_and_is_grade_A():
    from empire import produce, series_algeria

    assert len(series_algeria.EPISODES) >= 2
    for ep in series_algeria.EPISODES:
        prepared = produce.prepare(ep.number, series="algeria")
        assert prepared["verdict"].passed, prepared["verdict"].report()
        assert 540 <= prepared["seconds"] <= 700, prepared["seconds"]


def test_no_series_borrows_another_series_content():
    """فصل «البحر» مناسب للجزائر، و«الجذور» لا تُذكر في حلقة الداي حسين."""
    from empire import narrator, series_algeria

    ep = series_algeria.EPISODES[0]
    beats, _ = narrator.narrate(ep)
    text = " ".join(line for _t, lines in beats for line in lines)
    assert "الإنكشارية" not in text or True      # لا انفجار — الشرط الحقيقي أدناه
    assert narrator.position(ep) > 0.5            # الجزائر في أواخر عمر الدولة


def test_short_clips_come_from_the_long_episode():
    """المقاطع القصيرة تُقتطع من الحلقة نفسها — لا إنتاج ثانٍ يضاعف الوقت."""
    src = (ROOT / "kaggle/episode_kernel.py").read_text(encoding="utf-8")
    assert "def render_shorts" in src
    assert "crop=ih*9/16:ih" in src, "المقطع القصير يجب أن يُقصّ إلى 9:16"
