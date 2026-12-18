"""Контрольные случаи 01–28 из ТЗ: профиль B2, полный текст, strict=False, hide_unknown=False.

Проверяются факты (что именно найдено), короткий вывод (строка карточки) и видимость.
D проверяется отдельно: в обычном списке скрыт, в /city виден (см. test_e2e.py).
"""

import re

import pytest

import german
import matching
from conftest import job, settings

# (id, заголовок, описание, ожидаемые факты по порядку, ранг для B2, строка карточки)
CASES = [
    ("01", "", "Englisch ist von Vorteil. B2-Deutschkenntnisse sind erforderlich.",
     [dict(level="B2", role="required")], "A", "🇩🇪 B2 обязательно"),
    ("02", "", "Deutsch C1 erforderlich. Wir bieten einen Deutschkurs ab B1.",
     [dict(level="C1", role="required"), dict(level="B1", role="offer")], "D", "🇩🇪 C1 обязательно"),
    ("03", "", "Deutsch mindestens B2, idealerweise C1.",
     [dict(level="B2", role="required", operator="gte"), dict(level="C1", role="preferred")],
     "A", "🇩🇪 B2 обязательно · C1 желательно"),
    ("04", "", "Deutsch C1 wäre von Vorteil.",
     [dict(level="C1", role="preferred")], "B", "🇩🇪 C1 желательно"),
    ("05", "", "Deutsch B2 ist nicht erforderlich.",
     [dict(level="B2", role="not_required")], "A", "🇩🇪 B2 не обязателен"),
    ("06", "", "Keine Deutschkenntnisse erforderlich.",
     [dict(level=None, role="not_required")], "A", "🇩🇪 Немецкий не требуется"),
    ("07", "", "Deutschkenntnisse in Wort und Schrift erforderlich.",
     [dict(level=None, role="required", verbal="normal")], "B", "🇩🇪 Немецкий обязателен · уровень не указан"),
    ("08", "", "Du beherrschst die deutsche Sprache sicher.",
     [dict(level=None, role="required", verbal="normal", phrase="Du beherrschst die deutsche Sprache sicher")],
     "B", "🇩🇪 Немецкий обязателен · уровень не указан"),
    ("09", "", "Verhandlungssichere Deutschkenntnisse.",
     [dict(level=None, verbal="strong")], "C", "🇩🇪 «Verhandlungssichere Deutschkenntnisse» · уровень не указан"),
    ("10", "", "Deutsch auf Muttersprachniveau.",
     [dict(level=None, verbal="strong", native=True)], "C", "🇩🇪 «Deutsch auf Muttersprachniveau» · уровень не указан"),
    ("11", "", "Sehr gute Deutschkenntnisse. Englisch mindestens C1.",
     [dict(level=None, verbal="strong")], "C", "🇩🇪 «Sehr gute Deutschkenntnisse» · уровень не указан"),
    ("12", "", "Englisch C1, Deutsch mindestens B1.",
     [dict(level="B1", role="required")], "A", "🇩🇪 B1 обязательно"),
    ("13", "", "Deutsch und Englisch jeweils mindestens B2.",
     [dict(level="B2", role="required")], "A", "🇩🇪 B2 обязательно"),
    ("14", "", "Deutsch C1 oder Englisch B2 erforderlich.",
     [dict(level="C1", role="required", alternative="английский B2")], "C", "🇩🇪 C1 или английский B2 обязательно"),
    ("15", "", "Deutsch mündlich B2 und schriftlich C1 erforderlich.",
     [dict(level="B2", role="required", skill="oral"), dict(level="C1", role="required", skill="written")],
     "D", "🇩🇪 B2 устно, C1 письменно обязательно"),
    ("16", "", "Deutsch B1 bei Bewerbung, B2 bis Ausbildungsbeginn erforderlich.",
     [dict(level="B1", role="required", timing="application"), dict(level="B2", role="required", timing="start")],
     "A", "🇩🇪 B1 при подаче, B2 к началу обучения обязательно"),
    ("17", "", "Nur bei ausländischem Schulabschluss ist Deutsch C1 erforderlich.",
     [dict(level="C1", role="required", condition="Nur bei ausländischem Schulabschluss")],
     "C", "🇩🇪 C1 при условии обязательно"),
    ("18", "", "Deutschkenntnisse. Führerschein Klasse C1 erforderlich.",
     [dict(level=None, verbal="normal")], "B", "🇩🇪 «Deutschkenntnisse» · уровень не указан"),
    ("19", "", "Deutsche Bahn · B2B · Gebäude B1 · gute Note in Deutsch",
     [], "C", "🇩🇪 В описании требование не найдено"),
    ("20", "", "German language skills at B2 level required.",
     [dict(level="B2", role="required")], "A", "🇩🇪 B2 обязательно"),
    ("21", "", "<li>Deutsch: mind. <b>B&nbsp;2</b></li><li>Englisch: C1</li>",
     [dict(level="B2", role="required", operator="gte")], "A", "🇩🇪 B2 обязательно"),
    ("22", "", "Sprachkenntnisse — Deutsch: B1–B2",
     [dict(level="B1", level_max="B2", raw="B1–B2")], "C", "🇩🇪 B1–B2 обязательно"),
    ("23", "", "Deutsch B2.1 / B2+",
     [dict(level="B2", raw="B2.1 / B2+", role="unclear")], "C", "🇩🇪 уровень B2.1 / B2+"),
    ("24", "", "Deutsch mindestens B2. Ein B2-Zertifikat ist nicht nötig.",
     [dict(level="B2", role="required"), dict(level="B2", role="note", certificate="not_required")],
     "A", "🇩🇪 B2 обязательно"),
    ("25", "", "Wir bieten einen Deutschkurs bis C1 an.",
     [dict(level="C1", role="offer")], "C", "🇩🇪 В описании требование не найдено · есть курс немецкого"),
    ("26", "", "Deutsch C1 ist kein Muss, B2 reicht aus.",
     [dict(level="C1", role="not_required"), dict(level="B2", role="sufficient")],
     "A", "🇩🇪 B2 достаточно · C1 не обязателен"),
    ("27", "", "Wir suchen motivierte Auszubildende.",
     [], "C", "🇩🇪 В описании требование не найдено"),
    ("28", "Deutsch C1 zwingend", "Deutsch B1 reicht aus",
     [dict(level="C1", role="required", source="titel"), dict(level="B1", role="sufficient", source="beschreibung")],
     "C", "🇩🇪 Противоречие: C1 в заголовке, B1 в описании"),
]


def _analyze(title, text):
    return german.analyze(title or "Ausbildung", text)


@pytest.mark.parametrize("cid, title, text, facts, rank, line", CASES, ids=[c[0] for c in CASES])
def test_control_case(cid, title, text, facts, rank, line):
    analysis = _analyze(title, text)
    got = analysis["facts"]
    assert len(got) == len(facts), got
    for want, fact in zip(facts, got):
        for key, value in want.items():
            assert fact.get(key) == value, (key, fact)
        assert fact["language"] == "de"
    # каждый точный уровень подтверждён цитатой из текста
    for fact in got:
        if fact.get("level"):
            quote = analysis["evidence"][fact["evidence_id"]]["quote"]
            assert fact["raw"].replace(" ", "") in re.sub(r"\s", "", quote)

    a = matching.assess(job(titel=title or "Ausbildung", text=text), settings(de_level="B2"))
    assert a["rank"] == rank, a
    assert a["line"] == line
    assert a["hide"] == ("level" if rank == "D" else None)   # скрыт только D
    assert a["reason"]


def test_05_does_not_claim_german_is_not_needed():
    a = matching.assess(job(text="Deutsch B2 ist nicht erforderlich."), settings(de_level="B1"))
    assert "Немецкий не требуется" not in a["line"]
    assert a["rank"] == "B"            # B2 не нужен, но и минимум не назван — не A для B1


def test_16_future_threshold_depends_on_profile():
    text = "Deutsch B1 bei Bewerbung, B2 bis Ausbildungsbeginn erforderlich."
    assert matching.assess(job(text=text), settings(de_level="B2"))["rank"] == "A"
    a = matching.assess(job(text=text), settings(de_level="B1"))
    assert a["rank"] == "C" and "к началу обучения" in a["reason"]


def test_28_conflict_keeps_both_quotes_and_stays_visible():
    analysis = _analyze("Deutsch C1 zwingend", "Deutsch B1 reicht aus")
    assert analysis["status"] == "conflict"
    assert [e["source"] for e in analysis["evidence"]] == ["titel", "beschreibung"]
    a = matching.assess(job(titel="Deutsch C1 zwingend", text="Deutsch B1 reicht aus"), settings(de_level="A2"))
    assert a["rank"] == "C" and a["hide"] is None


def test_verbal_requirement_never_gets_a_cefr_level():
    analysis = _analyze("", "Du beherrschst Deutsch sicher in Wort und Schrift")
    (fact,) = analysis["facts"]
    assert fact["level"] is None and "B2" not in str(fact) and "C1" not in str(fact)
    assert analysis["evidence"][0]["quote"] == "Du beherrschst Deutsch sicher in Wort und Schrift"


def test_example_output_shape():
    analysis = _analyze("", "Deutsch mindestens B2, idealerweise C1")
    assert analysis["coverage"] == "full" and analysis["status"] == "found"
    assert analysis["required_level"] == "B2" and analysis["preferred_level"] == "C1"
    assert analysis["evidence"] == [{"source": "beschreibung", "quote": "Deutsch mindestens B2, idealerweise C1"}]


@pytest.mark.parametrize("text, expected", [
    ("Deutsch&nbsp;B2 erforderlich", "B2"),                       # HTML-сущность
    ("Deutsch\u00a0B\u00a02 erforderlich", "B2"),                  # неразрывные пробелы
    ("Deutsch\u00adkenntnisse B2 erforderlich", "B2"),             # мягкий перенос
    ("Deutsch-Kenntnisse \u2013 B-2 erforderlich", "B2"),          # тире и «B-2»
    ("Kenntnisse der deutschen Sprache auf B2-Niveau (GER)", "B2"),
    ("DEUTSCHKENNTNISSE: B2", "B2"),
    ("Deutsch-Kenntnisse (B2) setzen wir voraus", "B2"),
])
def test_normalization_variants(text, expected):
    levels = [f["level"] for f in _analyze("", text)["facts"]]
    assert levels == [expected]


def test_item_boundaries_are_kept():
    # «Englisch» из соседнего пункта не перебивает прямую привязку
    analysis = _analyze("", "<ul><li>Deutsch: B2</li><li>Englisch C1 von Vorteil</li></ul>")
    assert [(f["level"], f["role"]) for f in analysis["facts"]] == [("B2", "unclear")]


def test_heading_section_and_language():
    text = "Das bringst du mit:\n- Realschulabschluss\n- Gute Deutschkenntnisse (mind. B2)\nWir bieten:\n- Deutschkurs bis C1"
    facts = _analyze("", text)["facts"]
    assert [(f["level"], f["role"]) for f in facts] == [("B2", "required"), ("C1", "offer")]


def test_title_only_is_partial_and_never_hidden():
    analysis = _analyze("Ausbildung Pflege – Deutsch C1 erforderlich", "")
    assert analysis["coverage"] == "partial"
    a = matching.assess(job(titel="Ausbildung Pflege – Deutsch C1 erforderlich", state="empty"),
                        settings(de_level="B1"))
    assert a["rank"] == "C" and a["hide"] is None
    assert a["line"] == "🇩🇪 C1 в заголовке · описание недоступно"


def test_school_subject_driving_licence_and_company_are_not_language():
    for text in ("Gute Noten in Mathe und Deutsch", "Führerschein Klasse C1 erforderlich",
                 "Ausbildung bei der Deutschen Bahn, Gebäude B1", "Wir sind ein B2B-Unternehmen",
                 "Wir arbeiten im gesamten deutschsprachigen Raum."):
        assert _analyze("", text)["facts"] == [], text
