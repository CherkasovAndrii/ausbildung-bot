"""Фильтры вакансий и ранг A–D по немецкому (сами требования разбирает german.py)."""

import json
import math
import re
from datetime import date, timedelta
from functools import lru_cache

from german import LEVELS

LAENDER = [
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen", "Hamburg",
    "Hessen", "Mecklenburg-Vorpommern", "Niedersachsen", "Nordrhein-Westfalen",
    "Rheinland-Pfalz", "Saarland", "Sachsen", "Sachsen-Anhalt", "Schleswig-Holstein",
    "Thüringen",
]

# --------------------------------------------------------------- фильтры


def distance_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def is_dual(job: dict) -> bool:
    text = f"{job.get('titel') or ''} {job.get('beruf') or ''}".lower()
    return "DUAL" in (job.get("art") or "").upper() or "duales studium" in text or "dual studieren" in text


def city_distance(job: dict, city: dict) -> float | None:
    if job.get("lat") is None or job.get("lon") is None:
        return None
    return distance_km(job["lat"], job["lon"], city["lat"], city["lon"])


def in_city(job: dict, city: dict, only: bool) -> bool:
    """Вакансия в радиусе города или (only=True) в самом городе.

    «В самом городе»: название места начинается с названия города, а если есть
    координаты — ещё и не дальше 25 км (чтобы Frankfurt (Oder) не попал во Frankfurt am Main).
    """
    dist = city_distance(job, city)
    if not only:
        return dist is not None and dist <= city["radius"]
    key = re.split(r"[\s,/(-]", city["name"].strip().lower())[0]
    if not key or not (job.get("ort") or "").lower().startswith(key):
        return False
    return dist is None or dist <= 25


def nearest_city(job: dict, cities: list[dict]) -> tuple[dict, float] | None:
    if job.get("lat") is None or job.get("lon") is None or not cities:
        return None
    return min(
        ((c, distance_km(job["lat"], job["lon"], c["lat"], c["lon"])) for c in cities),
        key=lambda x: x[1],
    )


def prefilter(job: dict, s: dict) -> bool:
    """Фильтры, для которых не нужно описание вакансии."""
    if not s["terms"] or not any(f"|{t}|" in (job.get("begriffe") or "") for t in s["terms"]):
        return False
    if not s["dual"] and is_dual(job):
        return False
    start = job.get("eintrittsdatum") or ""
    if s["min_start"] and start and start < s["min_start"]:
        return False
    if s["exclude"]:
        text = f"{job.get('titel') or ''} {job.get('beruf') or ''} {job.get('arbeitgeber') or ''}".lower()
        if any(word.lower() in text for word in s["exclude"]):
            return False
    if s["laender"] or s["cities"]:
        in_land = (job.get("region") or "") in s["laender"]
        near = nearest_city(job, s["cities"])
        in_city = near is not None and near[1] <= near[0]["radius"]
        if not (in_land or in_city):
            return False
    return True


# ======================================================== ранг по немецкому
#
# Ранг оценивает только соответствие уровня немецкого из настроек требованиям вакансии,
# а не шансы получить место. Личный ранг не хранится в базе: сменил B1 на B2 —
# всё пересчитывается сразу.
#
#   🟢 A — явный текущий минимум выполнен или немецкий явно не нужен
#   🔵 B — только пожелание или обычная словесная формулировка без уровня
#   🟡 C — нужна проверка: нет данных, противоречие, сильная формулировка
#          («sehr gut», «fließend», «verhandlungssicher», «Muttersprache»), условие,
#          альтернатива, будущий порог выше текущего уровня
#   🔴 D — надёжный, безусловный, действующий сейчас обязательный уровень выше твоего

RANKS = "ABCD"
RANK_EMOJI = {"A": "🟢", "B": "🔵", "C": "🟡", "D": "🔴"}
C_FOUND, C_EMPTY, C_NOT_LOADED = 0, 1, 2   # порядок внутри C
TIMING_RU = {"application": "при подаче", "start": "к началу обучения", "during": "во время обучения"}
SKILL_RU = {"oral": "устно", "written": "письменно"}
HIDE_REASONS = {
    "level": "нужен уровень выше твоего",
    "strict": "«sehr gute / fließend» при уровне ниже C1",
    "unknown": "в описании нет требований к немецкому",
}


@lru_cache(maxsize=50000)
def _parse_summary(raw: str):
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def job_summary(job: dict) -> dict | None:
    """Сводка разбора (jobs.de_summary) — dict; не изменять, она кешируется."""
    raw = job.get("de_summary")
    if isinstance(raw, dict):
        return raw
    return _parse_summary(raw) if raw else None


def _idx(level: str) -> int:
    return LEVELS.index(level)


def _meets(user: int, f: dict):
    """True — уровень достаточен, False — нет, None — нельзя сказать (диапазон, «B2+»)."""
    lo = _idx(f["level"])
    if f.get("level_max"):
        hi = _idx(f["level_max"])
        return True if user > hi else (False if user < lo else None)
    if user != lo:
        return user > lo
    return None if (f.get("modifier") or "").endswith(("+", ".2")) else True


def fact_label(f: dict) -> str:
    """«B2», «C1 письменно», «B2 к началу обучения», «C1 или английский B2»."""
    parts = [f.get("raw") or f.get("level") or ""]
    if f.get("skill"):
        parts.append(SKILL_RU[f["skill"]])
    if f.get("timing"):
        parts.append(TIMING_RU[f["timing"]])
    if f.get("condition"):
        parts.append("при условии")
    if f.get("alternative"):
        parts.append(f"или {f['alternative']}")
    return " ".join(p for p in parts if p)


def _verdict(f: dict, user: int, ulv: str):
    """Ранг и причина по одному обязательному (или неясному) факту."""
    if f["role"] not in ("required", "sufficient", "unclear"):
        return None
    if f.get("level"):
        raw = f.get("raw") or f["level"]
        met = _meets(user, f)
        if met:
            if user == _idx(f["level"]) and not f.get("level_max"):
                return "A", f"Твой {ulv} соответствует " + (
                    "минимуму" if f["role"] != "unclear" else f"указанному {raw}")
            return "A", f"Твой {ulv} выше требуемого {raw}"
        if met is None:
            return "C", f"Указан {raw} — уточни, хватит ли твоего {ulv}"
        if f.get("condition"):
            return "C", f"{raw} нужен только при условии: «{f['condition']}»"
        if f.get("alternative"):
            return "C", f"{raw} или {f['alternative']} — проверь второй вариант"
        if f.get("timing") in ("start", "during"):
            return "C", f"{raw} нужен {TIMING_RU[f['timing']]}, у тебя пока {ulv}"
        if f["role"] == "sufficient":
            return "C", f"«{raw} достаточно», а у тебя {ulv} — проверь"
        if f["role"] == "unclear" or not f.get("explicit"):
            return "C", f"{raw} указан без слова «обязательно», у тебя {ulv}"
        skill = f" {SKILL_RU[f['skill']]}" if f.get("skill") else ""
        return "D", f"Нужен {raw}{skill}, у тебя {ulv}"
    phrase = f.get("phrase") or "Deutschkenntnisse"
    if f.get("verbal") == "strong":
        if user >= _idx("C2" if f.get("native") else "C1"):
            return "B", f"«{phrase}» — твой {ulv} обычно подходит"
        return "C", f"«{phrase}» — часто это C1 и выше, проверь"
    if f.get("verbal") == "basic":
        if user >= _idx("B1"):
            return "A", f"Нужны базовые знания — твоего {ulv} хватает"
        return "B", "Нужны базовые знания, уровень CEFR не указан"
    return "B", "Уровень CEFR не указан, обычная формулировка"


def german_line(facts: list[dict]) -> str:
    """Одна строка карточки: «🇩🇪 B2 обязательно · C1 желательно»."""
    parts = []
    for role, word in (("required", "обязательно"), ("sufficient", "достаточно"), ("unclear", ""),
                       ("not_required", "не обязателен"), ("preferred", "желательно")):
        items = []
        for f in facts:
            if f.get("level") and f["role"] == role and fact_label(f) not in items:
                items.append(fact_label(f))
        if items:
            text = ", ".join(items)
            parts.append(f"уровень {text}" if role == "unclear" else f"{text} {word}")
    for f in facts:
        if f.get("level"):
            continue
        if f["role"] == "not_required":
            parts.append("Немецкий не требуется")
        elif f["role"] == "preferred":
            parts.append("Немецкий желателен · уровень не указан")
        elif f["role"] in ("required", "unclear"):
            if f["role"] == "required" and f.get("verbal") == "normal":
                parts.append("Немецкий обязателен · уровень не указан")
            else:
                parts.append(f"«{f.get('phrase') or 'Deutschkenntnisse'}» · уровень не указан")
    if not parts:
        offer = any(f["role"] == "offer" for f in facts)
        parts.append("В описании требование не найдено" + (" · есть курс немецкого" if offer else ""))
    line = " · ".join(dict.fromkeys(parts))
    return "🇩🇪 " + (line if len(line) <= 110 else line[:109] + "…")


def _bonus(job: dict) -> int:
    """Бонусы сортировки (на ранг не влияют): помощь иностранцам и свежая публикация."""
    bonus = 1 if (job.get("positive") or job.get("fluechtlinge")) else 0
    published = job.get("veroeffentlicht") or ""
    if published and published >= (date.today() - timedelta(days=7)).isoformat():
        bonus += 1
    return bonus


def assess(job: dict, s: dict) -> dict:
    """Ранг A–D, причина, причина скрытия и строка для карточки — одна функция для всего бота.

    Используется в /list, /city, уведомлениях и /stats. Возвращает
    {"rank", "reason", "hide", "group", "line", "bonus"}; hide: None / level / strict / unknown.
    """
    ulv = s.get("de_level") or "B2"
    user = _idx(ulv)
    state = job.get("fetch_state")
    summ = job_summary(job)
    facts = (summ or {}).get("f") or []
    res = {"rank": "C", "group": C_NOT_LOADED, "reason": "", "hide": None, "line": "",
           "bonus": _bonus(job), "state": state or "pending"}

    def done(rank, group, reason, line):
        res.update(rank=rank, group=group, reason=reason, line=line)
        if rank == "D":
            res["hide"] = "level"
        elif s.get("strict") and user < _idx("C1") and any(
                f.get("verbal") == "strong" and f["role"] in ("required", "unclear") for f in facts):
            res["hide"] = "strict"
        elif s.get("hide_unknown") and state == "ok" and summ and summ.get("cov") == "full" \
                and not summ.get("req") and summ.get("st") != "conflict":
            res["hide"] = "unknown"
        return res

    if state is None or (state == "ok" and not summ):
        return done("C", C_NOT_LOADED, "Требования ещё проверяются", "🇩🇪 ⏳ Проверяем требования")
    if state != "ok" or summ.get("cov") != "full":
        title = [f for f in facts if f.get("level") and f.get("src") == "t"]
        if title:
            return done("C", C_FOUND, "Уровень есть только в заголовке, описание недоступно — проверь вручную",
                        f"🇩🇪 {title[0].get('raw') or title[0]['level']} в заголовке · описание недоступно")
        if state == "error":
            return done("C", C_NOT_LOADED, "Описание не загрузилось — бот повторит попытку",
                        "🇩🇪 Описание не загрузилось · повторим позже")
        if state == "failed":
            return done("C", C_NOT_LOADED, "Описание так и не загрузилось — проверь вручную",
                        "🇩🇪 Описание не загрузилось · проверь вручную")
        return done("C", C_NOT_LOADED, "В ответе Arbeitsagentur нет описания — проверь вручную",
                    "🇩🇪 В ответе нет описания")

    if summ.get("st") == "conflict":
        cf = summ.get("cf") or "требования расходятся"
        return done("C", C_FOUND, f"Требования противоречат друг другу ({cf}) — проверь",
                    f"🇩🇪 Противоречие: {cf}")
    line = german_line(facts)
    verdicts = [v for f in facts if (v := _verdict(f, user, ulv))]
    if verdicts:
        rank, reason = max(verdicts, key=lambda v: RANKS.index(v[0]))
        return done(rank, C_FOUND, reason, line)
    if any(f["role"] == "not_required" and not f.get("level") for f in facts):
        return done("A", C_FOUND, "Немецкий явно не требуется", line)
    negated = [f for f in facts if f["role"] == "not_required" and f.get("level")]
    if negated:
        f = max(negated, key=lambda x: _idx(x["level"]))
        if user >= _idx(f["level"]):
            return done("A", C_FOUND, f"{f.get('raw') or f['level']} не обязателен — твоего {ulv} хватает", line)
        return done("B", C_FOUND, f"{f.get('raw') or f['level']} не обязателен, точный минимум не указан", line)
    preferred = [f for f in facts if f["role"] == "preferred"]
    if preferred:
        labels = [fact_label(f) for f in preferred if f.get("level")]
        return done("B", C_FOUND, "Только пожелание" + (f": {', '.join(labels)} желательно" if labels else ""), line)
    if any(f["role"] == "offer" for f in facts):
        return done("C", C_EMPTY, "Упомянут только курс немецкого, требования в тексте нет — проверь", line)
    return done("C", C_EMPTY, "Требование к немецкому в описании не найдено — проверь", line)


def rank_line(a: dict) -> str:
    return f"{RANK_EMOJI[a['rank']]} {a['rank']} · {a['reason']}"


def other_filters(job: dict, s: dict) -> bool:
    """Отрасль и Zeitarbeit — отдельные от немецкого фильтры, бонусов к рангу не дают."""
    if s["branchen"] and (job.get("branchengruppe") or "") not in s["branchen"]:
        return False
    if s.get("no_zeitarbeit") and job.get("zeitarbeit"):
        return False
    return True


def extra_badges(job: dict, s: dict | None = None, zeitarbeit: bool = False) -> list[str]:
    badges = []
    if job.get("positive") or job.get("fluechtlinge"):
        badges.append("🤝 " + (job.get("positive") or "для беженцев"))
    if zeitarbeit and job.get("zeitarbeit"):
        badges.append("🏭 Zeitarbeit")
    near = nearest_city(job, s["cities"]) if s else None
    if near:
        badges.append(f"📏 {near[1]:.0f} км от {near[0]['name']}")
    return badges


def sort_key(item) -> tuple:
    a = item[1]
    return RANKS.index(a["rank"]), (a["group"] if a["rank"] == "C" else 0), -a["bonus"]


def _sorted(items: list) -> list:
    """A→B→C→D; внутри C: найдено → прочитано без упоминания → не загружено;
    потом бонусы, дата публикации (новые выше), refnr."""
    items = sorted(items, key=lambda r: r[0].get("refnr") or "")
    items.sort(key=lambda r: r[0].get("veroeffentlicht") or "", reverse=True)
    items.sort(key=sort_key)
    return items


def classify(jobs: list[dict], s: dict) -> tuple[list, list]:
    """(видимые, скрытые) — списки (вакансия, оценка, значки) после всех фильтров."""
    visible, hidden = [], []
    for job in jobs:
        if not prefilter(job, s) or not other_filters(job, s):
            continue
        a = assess(job, s)
        (hidden if a["hide"] else visible).append((job, a, extra_badges(job, s)))
    return _sorted(visible), _sorted(hidden)


def match_jobs(jobs: list[dict], s: dict) -> list[tuple[dict, dict, list[str]]]:
    """Подходящие вакансии, по подходящести: A → B → C, без скрытых."""
    return classify(jobs, s)[0]


def evaluate(job: dict, s: dict) -> tuple[dict, list[str]] | None:
    """Оценка одной вакансии: None — отфильтрована или скрыта, иначе (оценка, значки)."""
    if not other_filters(job, s):
        return None
    a = assess(job, s)
    return None if a["hide"] else (a, extra_badges(job, s))


def requirement_badges(job: dict, s: dict) -> tuple[dict, list[str]]:
    """Оценка без скрытия (обзор города показывает все ранги, включая D)."""
    return assess(job, s), extra_badges(job, None, zeitarbeit=True)


def language_stats(jobs: list[dict], s: dict) -> dict:
    """Счётчики для /stats по вакансиям под фильтры пользователя."""
    c = {k: 0 for k in ("base", "pending", "unavailable", "no_mention", "verbal", "cefr",
                        "conflict", "visible", "A", "B", "C", "D", "hidden_level",
                        "hidden_strict", "hidden_unknown")}
    for job in jobs:
        if not prefilter(job, s) or not other_filters(job, s):
            continue
        c["base"] += 1
        state, summ = job.get("fetch_state"), job_summary(job)
        if state is None or (state == "ok" and not summ):
            c["pending"] += 1
        elif state != "ok" or summ.get("cov") != "full":
            c["unavailable"] += 1
        else:
            facts = summ.get("f") or []
            if summ.get("st") == "conflict":
                c["conflict"] += 1
            if not summ.get("req"):
                c["no_mention"] += 1
            if any(f.get("verbal") and f["role"] in ("required", "unclear", "preferred") for f in facts):
                c["verbal"] += 1
            if any(f.get("level") and f["role"] not in ("offer", "note") for f in facts):
                c["cefr"] += 1
        a = assess(job, s)
        c[a["rank"]] += 1
        if a["hide"]:
            c[f"hidden_{a['hide']}"] += 1
        else:
            c["visible"] += 1
    return c
