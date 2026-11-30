"""اختبارات الماكينة اليومية: السلسلة، السكربت، النشر، والـworkflow."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import pytest

from empire import history, publish, script as writer

ROOT = Path(__file__).resolve().parent.parent


# ── السلسلة: كل سلطان مرة واحدة، بلا فجوة ────────────────────────────────
def test_every_ruler_appears_once_in_order():
    keys = [r.key for _s, r in history.DAYS]
    assert len(keys) == len(set(keys)), "سلطان مكرر في السلسلة"
    names = [r.arabic for _s, r in history.DAYS]
    assert len(names) == len(set(names)), "اسم مكرر"


def test_daily_advances_one_ruler_per_day():
    start = dt.date(2026, 1, 1)
    a = history.daily(start)[1].key
    b = history.daily(start + dt.timedelta(days=1))[1].key
    assert a != b
    assert b == history.DAYS[1][1].key


def test_sequence_crosses_from_state_to_next():
    """آخر سلطان عثماني ثم أول سلطان سلجوقي — بلا توقف."""
    last_ottoman = len(history.OTTOMAN.rulers) - 1
    state, ruler, _ = history.sequence(last_ottoman, 2)[1]
    assert state.key == "seljuk"
    assert ruler.key == history.SELJUK.rulers[0].key


def test_no_duplicate_days_over_full_cycle():
    keys = [r.key for _s, r, _i in history.sequence(0, len(history.DAYS))]
    assert len(keys) == len(history.DAYS)


# ── السكربت: حماسي، سليم، ولا تكرار ──────────────────────────────────────
@pytest.mark.parametrize("index", [0, 6, 20, 31, 40, 45])
def test_short_script_fits_its_window(index):
    sc = writer.expand_to_target(writer.build(index=index, long_form=False),
                                 writer.SHORT_SECONDS)
    report = writer.pacing_report(sc)
    assert 90 <= report["estimated_seconds"] <= 210, report
    assert report["too_long"] == [], report["too_long"]


def test_hook_lands_in_the_first_ten_seconds():
    for index in (0, 3, 9, 30):
        sc = writer.build(index=index)
        report = writer.pacing_report(sc)
        assert report["hook_seconds"] <= 12, report["hook_seconds"]
        assert sc.hook.strip()


def test_script_has_no_repeated_sentences():
    sc = writer.expand_to_target(writer.build(index=6), writer.LONG_SECONDS)
    lines = [line for line in "\n".join(sc.body).splitlines() if len(line) > 25]
    duplicates = {line for line in lines if lines.count(line) > 1}
    assert not duplicates, duplicates


def test_script_never_exceeds_the_reading_window_by_too_much():
    sc = writer.expand_to_target(writer.build(index=6, long_form=False),
                                 writer.SHORT_SECONDS)
    assert sc.seconds() <= writer.SHORT_SECONDS * 1.5


def test_achievement_explanation_matches_its_kind():
    """«بنى المدافع» يجب أن يُشرح كحصار، لا كعمارة أو بحرية."""
    ruler = history.DAYS[6][1]
    text = writer._explain(0, ruler, "بنى المدافع العملاقة التي غيّرت فن الحصار")
    assert any(word in text for word in ("حصار", "الحصار", "الكسر"))
    sea = writer._explain(1, ruler, "أنشأ سويّة البحرية ومدّ جسراً")
    assert any(word in sea for word in ("البحر", "السفينة", "التجارة"))


def test_each_ruler_has_enough_facts_to_speak_about():
    for _state, ruler in history.DAYS:
        assert len(ruler.achievements) >= 2, ruler.name
        assert ruler.arabic and ruler.reign


def test_title_names_the_state_and_the_form():
    long_sc = writer.build(index=6, long_form=True)
    short_sc = writer.build(index=6, long_form=False)
    assert "الدولة العثمانية" in long_sc.title
    assert "ملحمة" in long_sc.title
    assert "دقيقتين" in short_sc.title


# ── النشر ────────────────────────────────────────────────────────────────
def test_publish_reports_missing_secrets_explicitly(monkeypatch):
    for name in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(publish.PublishError) as exc:
        publish.access_token()
    assert "أسرار ناقصة" in str(exc.value)


def test_publish_explains_invalid_grant(monkeypatch):
    monkeypatch.setenv("YT_CLIENT_ID", "id")
    monkeypatch.setenv("YT_CLIENT_SECRET", "secret")
    monkeypatch.setenv("YT_REFRESH_TOKEN", "token")

    def boom(*_a, **_k):
        raise publish.PublishError("Google رفض الطلب (400): invalid_grant")

    monkeypatch.setattr(publish, "_post", boom)
    with pytest.raises(publish.PublishError) as exc:
        publish.access_token()
    assert "invalid_grant" in str(exc.value)


def test_upload_rejects_missing_file(tmp_path):
    with pytest.raises(publish.PublishError):
        publish.upload(tmp_path / "nope.mp4", title="x", token="t")


# ── الـworkflow اليومي ───────────────────────────────────────────────────
def test_daily_workflow_exists_and_is_scheduled():
    text = (ROOT / ".github/workflows/empire.yml").read_text(encoding="utf-8")
    assert "schedule" in text and "cron:" in text
    for secret in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN",
                   "KAGGLE_USERNAME", "KAGGLE_API_TOKEN"):
        assert secret in text, secret


def test_kernel_metadata_requests_gpu_and_internet():
    from empire import runner

    meta = runner.kernel_meta("user", "Empire Daily")
    assert meta["enable_gpu"] is True
    assert meta["enable_internet"] is True
    slug = meta["id"].split("/")[1]
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]+", slug)
    back = re.sub(r"[^a-z0-9]+", "-", meta["title"].lower()).strip("-")
    assert back == slug, "العنوان لا يتطابق مع المعرّف (409)"


def test_plan_payload_carries_both_forms():
    from empire import runner

    data = runner.plan(index=6)
    assert data["ruler"] == "محمد الثاني — الفاتح"
    assert data["long"]["words"] > data["short"]["words"]
    assert data["next"] == "بايزيد الثاني"
    assert data["long"]["hook_seconds"] <= 12


def test_kernel_uses_moneypitterturbo_pipeline():
    """لا نكتب توليد فيديو بيدنا — نستدعي task.start من المشروع."""
    src = (ROOT / "kaggle/empire_kernel.py").read_text(encoding="utf-8")
    assert "from app.services import task" in src
    assert "tm.start(" in src
    assert "VideoParams(" in src


# ── الطول: الوعد يجب أن يُسلَّم ─────────────────────────────────────────
def test_long_form_is_really_a_ten_minute_video():
    """لا نقول «10 دقائق» ونعطي 4. كل يوم من الأيام الـ46 داخل النافذة."""
    from empire import history

    bad = []
    for index in range(len(history.DAYS)):
        sc = writer.expand_to_target(writer.build(index=index), writer.LONG_SECONDS)
        if not sc.fits(long_form=True):
            bad.append((sc.ruler, round(sc.seconds())))
    assert not bad, f"حلقات خارج نافذة 7–13 دقيقة: {bad[:5]}"


def test_short_form_is_two_to_three_minutes():
    from empire import history

    bad = []
    for index in range(len(history.DAYS)):
        sc = writer.expand_to_target(writer.build(index=index, long_form=False),
                                     writer.SHORT_SECONDS)
        if not sc.fits(long_form=False):
            bad.append((sc.ruler, round(sc.seconds())))
    assert not bad, f"فيديوهات قصيرة خارج 110–200 ثانية: {bad[:5]}"


def test_lore_never_mentions_a_later_ruler():
    """حلقة عثمان الأول لا تذكر سليمان القانوني: الفصول تُختار بالزمن."""
    from empire import history, lore

    early = writer.build(index=0)
    taken = " ".join(early.body)
    assert "سليمان" not in taken
    for state in history.STATES:
        assert state.key in lore.LORE, state.key
        for title, start, end, paras in lore.LORE[state.key]:
            assert paras, title
            assert 0.0 <= start < end <= 1.0, title


def test_chapters_are_ordered_by_closeness_to_the_reign():
    from empire import lore

    first = lore.chapters("ottoman", 0.0)
    assert first[0][0] == "الجذور", first[0][0]
    last = lore.chapters("ottoman", 1.0)[0][0]
    assert last == "الإرث", last


# ── المواد: لا Pexels، بل بطاقاتنا ─────────────────────────────────────
def test_title_card_renders_arabic_correctly(tmp_path):
    """الخطأ الذي وقع فعلاً: Pillow وحدها رسمت «محمد» حروفاً مفكّكة.

    الحل: khatt. الاختبار يقيس أن البطاقة تُنتج بكسلات عربية متصلة —
    أي كثافة حبر معقولة داخل منطقة العنوان، لا صورة فارغة.
    """
    from empire import cards

    path = tmp_path / "card.jpg"
    cards.card("ottoman", "محمد الثاني — الفاتح", "الدولة العثمانية · 1451—1481").save(
        path, quality=90)
    assert path.stat().st_size > 40_000

    from PIL import Image

    img = Image.open(path).convert("L")
    title_band = img.crop((0, 150, img.width, 420))
    dark = sum(1 for p in title_band.getdata() if p < 90)
    assert dark > 4_000, "منطقة العنوان فارغة — النص لم يُرسم"


def test_every_state_has_its_own_palette():
    from empire import cards, history

    keys = {state.key for state in history.STATES}
    assert keys <= set(cards.PALETTE), keys - set(cards.PALETTE)


def test_reign_range_is_flipped_for_rtl_display():
    from empire import cards

    assert cards.subtitle_for_rtl("الدولة · 1451—1481") == "الدولة · 1481—1451"
    assert cards.subtitle_for_rtl("بلا تواريخ") == "بلا تواريخ"


def test_kernel_uses_local_materials_not_pexels():
    src = (ROOT / "kaggle/empire_kernel.py").read_text(encoding="utf-8")
    assert 'video_source="local"' in src
    assert "video_materials=" in src
    assert 'video_source="pexels"' not in src
