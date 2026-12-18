"""Фильтры, ранги и сортировка.

Старые примеры (до схемы 6) сохранены; ожидания заменены там, где поведение изменилось
намеренно — причина указана рядом. Главное: уровни CEFR больше не придумываются из
словесных формулировок («Muttersprache» ≠ C2, «sehr gute» ≠ C1), а вместо скрытия по
«придуманному» уровню вакансия получает ранг A–D с причиной.
"""

import pytest

import german
from conftest import job, settings
from matching import assess, classify, evaluate, in_city, match_jobs, prefilter


def facts(text):
    return [(f["level"], f["role"], f.get("verbal")) for f in german.analyze("", text)["facts"]]


@pytest.mark.parametrize(
    "text, expected, why",
    [
        ("Du verfügst über Deutschkenntnisse auf B2-Niveau.", [("B2", "required", None)],
         "как раньше B2; «Du verfügst» теперь делает его обязательным"),
        ("Deutsch C1 erforderlich", [("C1", "required", None)], "как раньше"),
        ("Deutschkenntnisse mindestens B2, idealerweise C1", [("B2", "required", None), ("C1", "preferred", None)],
         "раньше min() оставлял только B2 и терял пожелание C1"),
        ("Deutsch auf Muttersprachniveau", [(None, "unclear", "strong")],
         "раньше искусственный C2 (hard) и скрытие; теперь словесное требование без уровня, ранг C"),
        ("Deutsch als Muttersprache", [(None, "unclear", "strong")], "то же, без искусственного C2"),
        ("verhandlungssichere Deutschkenntnisse", [(None, "unclear", "strong")],
         "раньше искусственный C1 (hard); теперь без уровня, ранг C"),
        ("Sehr gute Deutschkenntnisse in Wort und Schrift", [(None, "unclear", "strong")],
         "раньше C1 (soft); теперь без уровня"),
        ("Du sprichst fließend Deutsch", [(None, "required", "strong")],
         "раньше C1 (soft); теперь без уровня, «Du sprichst» — обязательно"),
        ("Gute Deutsch- und Englischkenntnisse", [(None, "unclear", "normal")],
         "раньше искусственный B2 (ok); теперь обычная формулировка без уровня, ранг B"),
        ("Englischkenntnisse (B2) und gute Deutschkenntnisse", [(None, "unclear", "normal")],
         "B2 относится к английскому; «gute» больше не превращается в B2"),
        ("Englisch C1 wünschenswert", [], "как раньше: про немецкий ничего"),
        ("Wir sind ein B2B-Unternehmen mit Standorten in ganz Deutschland.", [], "как раньше"),
        ("Ausbildung bei der Deutschen Bahn, Gebäude B1", [], "как раньше"),
        ("Spaß an Technik und Teamfähigkeit", [], "как раньше"),
    ],
)
def test_german_facts(text, expected, why):
    assert facts(text) == expected, why


def test_html_and_positive_signals():
    res = german.analyze("", "<p>Wir bieten einen <b>Deutschkurs</b> und freuen uns über internationale Bewerber.</p>")
    assert "Sprachkurs" in res["positive"]
    assert "international" in res["positive"]


def test_hint_is_short_quote():
    # раньше подсказка была в нижнем регистре («sehr gute deutschkenntnisse»);
    # теперь цитата — как у работодателя, с исходным регистром
    res = german.analyze("", "Voraussetzungen: sehr gute Deutschkenntnisse und Teamgeist")
    assert res["evidence"][0]["quote"] == "Voraussetzungen: sehr gute Deutschkenntnisse und Teamgeist"
    assert res["facts"][0]["phrase"].startswith("Voraussetzungen: sehr gute Deutschkenntnisse")


def test_prefilter_location_and_terms():
    assert prefilter(job(), settings())
    assert not prefilter(job(begriffe="|Mechatroniker|"), settings())
    assert prefilter(job(), settings(laender=["Brandenburg"]))
    assert not prefilter(job(), settings(laender=["Bayern"]))
    berlin = {"name": "Berlin", "lat": 52.52, "lon": 13.40, "radius": 50}
    assert not prefilter(job(), settings(cities=[berlin]))           # Cottbus ~ 110 км
    assert prefilter(job(), settings(cities=[dict(berlin, radius=150)]))
    assert prefilter(job(), settings(laender=["Brandenburg"], cities=[berlin]))  # земля ИЛИ город


def test_prefilter_exclude_start_dual():
    assert not prefilter(job(arbeitgeber="Zeitarbeit GmbH"), settings(exclude=["zeitarbeit"]))
    assert not prefilter(job(eintrittsdatum="2026-09-01"), settings(min_start="2027-01-01"))
    assert not prefilter(job(art="DUALES_STUDIUM"), settings(dual=False))


def test_evaluate_german_levels():
    # нужен C1, у меня B2 — скрыто (ранг D), как и раньше
    assert evaluate(job(text="Deutsch C1 erforderlich"), settings()) is None
    # «Muttersprache» раньше скрывалась как C2; теперь видна с рангом C (намеренное изменение)
    native = evaluate(job(text="Deutsch als Muttersprache"), settings())
    assert native is not None and native[0]["rank"] == "C"
    assert evaluate(job(text="Deutsch B2 erforderlich"), settings())[0]["rank"] == "A"
    assert evaluate(job(text="Deutsch C1 erforderlich"), settings(de_level="C1"))[0]["rank"] == "A"
    soft = job(text="Sehr gute Deutschkenntnisse")
    assert evaluate(soft, settings()) is not None
    assert evaluate(soft, settings(strict=True)) is None              # strict — прежний смысл
    assert evaluate(soft, settings(strict=True, de_level="C1")) is not None
    # hide_unknown: только для прочитанного описания без требований
    assert evaluate(job(text="Spaß an Technik"), settings(hide_unknown=True)) is None
    assert evaluate(job(), settings(hide_unknown=True)) is not None                    # ещё грузится
    assert evaluate(job(state="error"), settings(hide_unknown=True)) is not None       # ошибка загрузки
    assert evaluate(job(state="empty"), settings(hide_unknown=True)) is not None       # нет текста


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("hide_unknown", [False, True])
@pytest.mark.parametrize("level", ["B1", "C1"])
def test_strict_and_hide_unknown_combinations(strict, hide_unknown, level):
    jobs = [
        job(refnr="strong", text="Sehr gute Deutschkenntnisse"),
        job(refnr="none", text="Wir suchen motivierte Auszubildende."),
        job(refnr="b2", text="Deutsch B2 erforderlich"),
        job(refnr="title", titel="Deutsch C1 erforderlich", state="error"),
        job(refnr="pending"),
    ]
    s = settings(strict=strict, hide_unknown=hide_unknown, de_level=level)
    _, hidden = classify(jobs, s)
    reasons = {j["refnr"]: a["hide"] for j, a, _ in hidden}
    expected = {}
    if level == "B1":
        expected["b2"] = "level"
        if strict:
            expected["strong"] = "strict"
    if hide_unknown:
        expected["none"] = "unknown"
    assert reasons == expected


def test_branch_filter_and_ranking():
    assert evaluate(job(), settings(branchen=["Handel"])) is None
    jobs = [
        job(refnr="a", text="Spaß an Technik"),                         # C: прочитано, ничего
        job(refnr="b", text="Deutsch B1 erforderlich"),                 # A
        job(refnr="c", text="Du sprichst fließend Deutsch"),            # C: сильная формулировка
        job(refnr="d", text="Deutsch C1 erforderlich"),                 # D — скрыта
        job(refnr="e", text="Deutsch C1 wäre von Vorteil"),             # B
        job(refnr="f"),                                                 # C: не загружено
    ]
    # раньше: ["b", "a", "c"]; теперь A → B → C (найдено → без упоминания → не загружено)
    assert [j["refnr"] for j, _, _ in match_jobs(jobs, settings())] == ["b", "e", "c", "a", "f"]


def test_order_is_stable_by_date_then_refnr():
    jobs = [job(refnr=r, veroeffentlicht=d, text="Deutsch B2 erforderlich")
            for r, d in (("3", "2026-11-01"), ("1", "2026-11-02"), ("2", "2026-11-01"))]
    order = [j["refnr"] for j, _, _ in match_jobs(jobs, settings())]
    assert order == ["1", "2", "3"]
    assert order == [j["refnr"] for j, _, _ in match_jobs(list(reversed(jobs)), settings())]


def test_bonus_does_not_change_rank():
    plain = job(refnr="p", text="Deutsch B2 erforderlich")
    helped = job(refnr="h", text="Sehr gute Deutschkenntnisse. Wir bieten einen Deutschkurs.")
    a = assess(helped, settings())
    assert a["rank"] == "C" and a["bonus"] >= 1
    assert [j["refnr"] for j, _, _ in match_jobs([helped, plain], settings())] == ["p", "h"]


@pytest.mark.parametrize(
    "text, level",
    [
        ("B2-Deutschkenntnisse sind Voraussetzung", "B2"),
        ("Englisch C1. Deutsch B2.", "B2"),
        ("Gute Englisch- und Deutschkenntnisse (B1)", "B1"),
        ("Deutsch (Niveau C 1)", "C1"),
    ],
)
def test_level_attached_to_right_language(text, level):
    assert [f["level"] for f in german.analyze("", text)["facts"]] == [level]


def test_zeitarbeit_filter():
    assert evaluate(job(zeitarbeit=1), settings()) is not None
    assert evaluate(job(zeitarbeit=1), settings(no_zeitarbeit=True)) is None
    assert evaluate(job(zeitarbeit=0), settings(no_zeitarbeit=True)) is not None


def test_in_city_radius_and_only_city():
    cottbus = {"name": "Cottbus", "lat": 51.76, "lon": 14.33, "radius": 50}
    assert in_city(job(), cottbus, only=True)
    assert in_city(job(ort="Spremberg", lat=51.57, lon=14.37), cottbus, only=False)       # 21 км
    assert not in_city(job(ort="Spremberg", lat=51.57, lon=14.37), cottbus, only=True)
    assert not in_city(job(ort="Berlin", lat=52.52, lon=13.40), cottbus, only=False)      # ~110 км
    ffm = {"name": "Frankfurt am Main", "lat": 50.11, "lon": 8.68, "radius": 50}
    assert not in_city(job(ort="Frankfurt (Oder)", lat=52.34, lon=14.55), ffm, only=True)


def test_requirement_badges_show_everything():
    # раньше: «🇩🇪 C1 ❌ выше твоего», «🇩🇪 не указан»; теперь ранг + строка, D не скрывается
    from matching import requirement_badges
    a, badges = requirement_badges(job(text="Deutsch C1 erforderlich"), settings())
    assert (a["rank"], a["line"]) == ("D", "🇩🇪 C1 обязательно")
    a, _ = requirement_badges(job(text="Deutsch B1 erforderlich"), settings())
    assert (a["rank"], a["line"]) == ("A", "🇩🇪 B1 обязательно")
    a, badges = requirement_badges(job(text="Spaß an Technik", zeitarbeit=1), settings())
    assert a["line"] == "🇩🇪 В описании требование не найдено" and badges == ["🏭 Zeitarbeit"]
    # ошибка загрузки и пустой ответ — никогда не «уровень не указан»
    for state in ("error", "failed", "empty", None):
        a, _ = requirement_badges(job(state=state), settings())
        assert "не указан" not in a["line"] and a["rank"] == "C"


def test_profile_change_takes_effect_immediately():
    j = job(text="Deutsch B2 erforderlich")
    assert assess(j, settings(de_level="B1"))["rank"] == "D"
    assert assess(j, settings(de_level="B2"))["rank"] == "A"
    assert "rank" not in j                     # личный ранг не хранится в строке вакансии
