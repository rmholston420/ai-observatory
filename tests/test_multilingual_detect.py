"""Tests for the stdlib language detector (Step 09, increment 1, spec §13.3).

Pure unit tests: no DB, no network. The detector must separate the
supported Latin-script languages on real short prose, handle the CJK
script families (han / kana / hangul), report honest uncertainty on tiny
input, flag genuinely mixed-script text, and never crash on empty input.
"""

from __future__ import annotations

import pytest

from ai_observatory.multilingual.detect import (
    DETECTOR_NAME,
    DETECTOR_VERSION,
    LanguageDetection,
    detect_language,
    is_code_like,
)

# Real short prose samples (a few sentences each).
PROSE: dict[str, str] = {
    "en": (
        "The weather forecast for tomorrow is uncertain, so we should "
        "prepare for rain. The team will review the plan after the "
        "meeting and decide what to do next."
    ),
    "de": (
        "Das Wetter morgen ist ungewiss, also sollten wir uns auf Regen "
        "vorbereiten. Das Team wird den Plan nach dem Treffen "
        "überprüfen und entscheiden, was zu tun ist."
    ),
    "fr": (
        "La météo pour demain est incertaine, nous devrions nous "
        "préparer pour la pluie. L'équipe examinera le plan après la "
        "réunion et décidera quoi faire ensuite."
    ),
    "es": (
        "El pronóstico para mañana es incierto, así que deberíamos "
        "prepararnos para la lluvia. El equipo revisará el plan tras "
        "la reunión y decidirá qué hacer después."
    ),
    "ru": (
        "Погода завтра неопределенная, поэтому мы должны подготовиться "
        "к дождю. Команда рассмотрит план после совещания и решит, "
        "что делать дальше."
    ),
    "zh": (
        "明天的天气不确定，所以我们应该做好下雨的准备。"
        "团队将在会议结束后审查计划并决定下一步该做什么。"
    ),
    "ja": (
        "明日の天気は不確実なので、雨に備えるべきだ。"
        "チームは会議の後に計画を確認し、次の手を決めるだろう。"
    ),
    "ko": (
        "내일의 날씨가 불확실하니 비에 대비해야 한다. "
        "팀이 회의 후 계획을 검토하고 다음 단계를 결정할 것이다."
    ),
}


class TestDetectorIdentity:
    def test_constants(self) -> None:
        assert DETECTOR_NAME == "aio-script-stopword"
        assert DETECTOR_VERSION == "1.0"

    def test_result_type(self) -> None:
        assert isinstance(detect_language(PROSE["en"]), LanguageDetection)


class TestLatinScriptLanguages:
    @pytest.mark.parametrize("tag", ["en", "de", "fr", "es"])
    def test_detects_latin_language(self, tag: str) -> None:
        det = detect_language(PROSE[tag])
        assert det.tag == tag, f"expected {tag}, got {det.tag} for: {PROSE[tag][:60]}"
        assert det.script == "Latin"
        assert det.uncertainty >= 0.0
        assert det.uncertainty <= 1.0

    def test_english_is_decisive(self) -> None:
        # A long, purely-English sample should have low uncertainty.
        det = detect_language(PROSE["en"])
        assert det.uncertainty < 0.3
        assert not det.mixed


class TestCyrillic:
    def test_russian(self) -> None:
        det = detect_language(PROSE["ru"])
        assert det.tag == "ru"
        assert det.script == "Cyrillic"
        assert not det.mixed


class TestCJK:
    def test_chinese_han_without_kana(self) -> None:
        det = detect_language(PROSE["zh"])
        assert det.tag == "zh"
        assert det.script == "Han"
        assert not det.mixed

    def test_japanese_with_kana(self) -> None:
        # Kana presence disambiguates ja from zh even when Han is present.
        det = detect_language(PROSE["ja"])
        assert det.tag == "ja"
        assert det.script == "Japanese"
        assert not det.mixed

    def test_korean_hangul(self) -> None:
        det = detect_language(PROSE["ko"])
        assert det.tag == "ko"
        assert det.script == "Hangul"
        assert not det.mixed


class TestUncertaintyAndEdge:
    def test_tiny_input_high_uncertainty(self) -> None:
        det = detect_language("ok")
        # Tiny input -> high uncertainty, but no crash.
        assert det.uncertainty > 0.6
        assert det.tag in ("und", "en")

    def test_empty_text_und_no_crash(self) -> None:
        det = detect_language("")
        assert det.tag == "und"
        assert det.uncertainty == 1.0
        assert det.script is None
        assert not det.mixed

    def test_whitespace_only_und(self) -> None:
        det = detect_language("   \n\t  ")
        assert det.tag == "und"

    def test_mixed_english_german_sentence(self) -> None:
        # A sentence with a meaningful share of a second language's words.
        mixed = (
            "The team will review den Plan and also die Entscheidung "
            "after dem meeting with the team again."
        )
        det = detect_language(mixed)
        assert det.tag in ("en", "de")
        # A genuinely mixed sample should be flagged.
        assert det.mixed is True


class TestCodeExclusion:
    CODE_SNIPPET = (
        "def fetch_user(id):\n"
        "    row = db.execute('SELECT * FROM t WHERE id=%s', id)\n"
        "    return row[0]\n"
    )

    def test_code_kind_is_code_like(self) -> None:
        assert is_code_like("code", "anything at all") is True

    def test_table_kind_is_code_like(self) -> None:
        assert is_code_like("table", "a | b | c") is True

    def test_python_snippet_is_code_like(self) -> None:
        assert is_code_like("paragraph", self.CODE_SNIPPET) is True

    def test_identifier_dominated_text_is_code_like(self) -> None:
        text = "getUserById fetchUserById parseConfigValue setAuthToken"
        assert is_code_like("paragraph", text) is True

    def test_hash_line_is_code_like(self) -> None:
        assert is_code_like("paragraph", "a9f3c2b71e4d8065c2f9a1b3d4e6f809") is True

    def test_prose_is_not_code_like(self) -> None:
        assert is_code_like("paragraph", PROSE["en"]) is False

    def test_heading_is_not_code_like(self) -> None:
        assert is_code_like("heading", "Getting Started with the Platform") is False
