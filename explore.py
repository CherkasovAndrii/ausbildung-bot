"""Обзор Ausbildung в городе: все места обучения по всем профессиям,
сгруппированные по сферам (Berufsfeld), профессиям и компаниям.

Данные берутся из Jobsuche API запросом по городу (wo + umkreis) и кешируются
в памяти на несколько часов. Требования к немецкому и зарплата подгружаются
только для вакансий, которые видны на текущей странице. Обзор показывает все ранги,
включая D, и не сортирует весь город по одной загруженной странице.
"""

import asyncio
import json
import logging
import time

import httpx
from telegram import InlineKeyboardMarkup

import api
import db
import german
import matching
import ui
from ui import B, edit, esc, format_item

log = logging.getLogger("ausbildung-bot")

CACHE_TTL = 3 * 3600
CACHE_MAX = 10
PAGE_SIZE = 5
GROUP_PAGE = 10
RADII = (0, 10, 25, 50)
POPULAR = ("Berlin", "Hamburg", "München", "Leipzig", "Dresden", "Potsdam")
GROUPS = {"bf": ("🧭", "Сферы"), "pr": ("🎓", "Профессии"), "ag": ("🏢", "Компании")}
SORTS = {"n": "🆕 Новые", "a": "🏢 По компании", "p": "🎓 По профессии"}

_cache: dict[tuple, dict] = {}     # (город, радиус, сфера) -> {"rows", "total", "facets", "at"}
_details: dict[str, dict] = {}     # refnr -> разбор и зарплата для вакансий не из базы (общий для всех чатов)
ERROR_RETRY_SEC = 600              # после ошибки загрузки описания — повтор не раньше чем через 10 минут
CARD_KEYS = ("fetch_state", "de_summary", "verguetung", "zeitarbeit", "positive", "fluechtlinge", "stale")


def _check(on: bool) -> str:
    return "✅ " if on else ""


# =================================================================== данные


def _key(city: str, r: int, berufsfeld: str = "") -> tuple:
    return city.strip().lower(), r, berufsfeld


def is_cached(city: str, r: int, berufsfeld: str = "") -> bool:
    hit = _cache.get(_key(city, r, berufsfeld))
    return bool(hit and time.time() - hit["at"] < CACHE_TTL)


async def load(city: str, r: int, berufsfeld: str = "") -> dict:
    key = _key(city, r, berufsfeld)
    if is_cached(city, r, berufsfeld):
        return _cache[key]
    async with api.client() as http:
        data = await api.search_city(http, city, r, berufsfeld)
    data["at"] = time.time()
    _cache[key] = data
    while len(_cache) > CACHE_MAX:
        _cache.pop(min(_cache, key=lambda k: _cache[k]["at"]))
    log.info("Обзор города %s (радиус %s%s): всего %s, загружено %s", city, r,
             f", berufsfeld={berufsfeld}" if berufsfeld else "", data["total"], len(data["rows"]))
    return data


def _name(row: dict, kind: str) -> str:
    if kind == "pr":
        return row.get("beruf") or row.get("titel") or ""
    return row.get("arbeitgeber") or ""


def group_list(entry: dict, kind: str) -> list[tuple[str, int]]:
    """Группы со счётчиками: сферы — из фасетов API, профессии и компании — по загруженным местам."""
    if kind == "bf":
        counts = api.facet_counts(entry["facets"], "berufsfeld")
    else:
        counts: dict[str, int] = {}
        for row in entry["rows"]:
            name = _name(row, kind)
            if name:
                counts[name] = counts.get(name, 0) + 1
    return sorted(counts.items(), key=lambda x: (-x[1], x[0].lower()))


def forget(refnr: str) -> None:
    """Описание обновилось в базе — кеш обзора больше не нужен."""
    _details.pop(refnr, None)


def _entry(info: dict, titel: str) -> dict:
    """Запись кеша из ответа API: разбор заголовка и описания."""
    text = (info.get("beschreibung") or "")[:30000]
    analysis = german.analyze(titel, text if info.get("state") == "ok" else "")
    return {
        "fetch_state": info.get("state") or "empty", "text": text, "titel": titel, "at": time.time(),
        "parser": german.PARSER_VERSION, "analysis": analysis,
        "de_summary": german.dumps(german.summary(analysis)),
        "verguetung": info.get("verguetung") or "", "zeitarbeit": info.get("zeitarbeit") or 0,
        "positive": analysis.get("positive") or "", "fluechtlinge": info.get("fluechtlinge") or 0,
    }


async def details_for(jobs: list[dict]) -> dict[str, dict]:
    """Разбор требований и зарплата: из базы, из общего кеша или загрузкой (только видимые).

    Ошибка загрузки не прячет строку про немецкий: вакансия получает состояние error
    («Описание не загрузилось · повторим позже») и повтор через ERROR_RETRY_SEC.
    """
    result: dict[str, dict] = {}
    known = {j["refnr"]: j for j in db.jobs_by_refnrs([j["refnr"] for j in jobs])
             if j.get("fetch_state") and not (j["fetch_state"] == "ok" and not j.get("de_summary"))}
    missing = []
    for job in jobs:
        ref = job["refnr"]
        if ref in known:
            result[ref] = {k: known[ref].get(k) for k in CARD_KEYS}
            continue
        entry = _details.get(ref)
        if entry and entry["fetch_state"] == "error" and time.time() - entry["at"] > ERROR_RETRY_SEC:
            entry = None
        if entry and entry["fetch_state"] != "error" and entry.get("parser") != german.PARSER_VERSION:
            entry = _entry({"state": entry["fetch_state"], "beschreibung": entry["text"], **entry},
                           entry.get("titel") or job.get("titel") or "")
            _details[ref] = entry
        if entry:
            result[ref] = entry
        else:
            missing.append(job)
    if missing:
        async with api.client() as http:
            infos = await asyncio.gather(*(api.fetch_details(http, j["refnr"]) for j in missing),
                                         return_exceptions=True)
        for job, info in zip(missing, infos):
            if isinstance(info, dict):
                entry = _entry(info, job.get("titel") or "")
            else:
                analysis = german.analyze(job.get("titel") or "", "")
                entry = {"fetch_state": "error", "at": time.time(), "parser": german.PARSER_VERSION,
                         "analysis": analysis, "de_summary": german.dumps(german.summary(analysis))}
            _details[job["refnr"]] = result[job["refnr"]] = entry
        while len(_details) > 3000:
            _details.pop(next(iter(_details)))
    return result


# ================================================================== экраны


def state(s: dict) -> tuple[str, int]:
    ex = s.get("explore") or {}
    return ex.get("city") or "", int(ex.get("r") or 0)


def set_city(s: dict, city: str, r: int = 0) -> None:
    s["explore"] = {"city": city, "r": r}
    recent = [city] + [c for c in s.get("explore_recent", []) if c.lower() != city.lower()]
    s["explore_recent"] = recent[:6]


def picker(s: dict, context) -> tuple[str, InlineKeyboardMarkup]:
    options: list[str] = []
    for name in s.get("explore_recent", []) + [c["name"] for c in s["cities"]] + list(POPULAR):
        if name.lower() not in (o.lower() for o in options):
            options.append(name)
    options = options[:9]
    context.chat_data["ex_cities"] = options
    buttons = [B(name[:20], f"ex:c:{i}") for i, name in enumerate(options)]
    rows = [buttons[k:k + 3] for k in range(0, len(buttons), 3)]
    rows.append([B("✏️ Написать город", "ex:typ")])
    text = ("🔭 <b>Обзор Ausbildung по городу</b>\n"
            "Все места обучения в городе по всем профессиям — по сферам, профессиям и компаниям.\n\n"
            "Выбери город или напиши его название.")
    return text, InlineKeyboardMarkup(rows)


async def overview(s: dict) -> tuple[str, InlineKeyboardMarkup]:
    city, r = state(s)
    entry = await load(city, r)
    total, loaded = entry["total"], len(entry["rows"])
    place = "весь город" if r == 0 else f"{r} км от центра"
    lines = [f"🔭 <b>{esc(city)}</b> · {place}", f"Мест обучения (Ausbildung): <b>{total}</b>"]
    if total > loaded:
        lines.append(f"<i>Профессии и компании посчитаны по первым {loaded} местам.</i>")
    if not total:
        lines.append("\nНичего не нашлось. Попробуй радиус побольше или проверь название города.")
    elif r:
        lines.append("<i>Радиус считается от центра: для большого города «10 км» может быть меньше, "
                     "чем «весь город».</i>")
    counts_row = []
    for kind, (emoji, title) in GROUPS.items():
        groups = group_list(entry, kind)
        if not groups:
            continue
        lines.append(f"\n{emoji} <b>{title}:</b>")
        lines += [f"• {esc(n)} — {c}" for n, c in groups[:5]]
        if len(groups) > 5:
            lines.append(f"• … и ещё {len(groups) - 5}")
        counts_row.append(B(f"{emoji} {title} ({len(groups)})", f"ex:g:{kind}:0"))

    rows = [counts_row] if counts_row else []
    if total:
        rows.append([B(f"📋 Все места ({total})", "ex:l:all:0:n:0")])
    rows.append([B(_check(r == x) + ("Весь город" if x == 0 else f"{x} км"), f"ex:r:{x}") for x in RADII])
    last = [B("🔄 Другой город", "ex:pick")]
    if not any(c["name"].lower() == city.lower() for c in s["cities"]):
        last.insert(0, B("📍 В мои города", "ex:add"))
    rows.append(last)
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def group_screen(s: dict, kind: str, page: int, context) -> tuple[str, InlineKeyboardMarkup]:
    city, r = state(s)
    entry = await load(city, r)
    groups = group_list(entry, kind)
    context.chat_data[f"ex_{kind}"] = [n for n, _ in groups]
    emoji, title = GROUPS[kind]
    pages = max(1, (len(groups) + GROUP_PAGE - 1) // GROUP_PAGE)
    page = max(0, min(page, pages - 1))
    chunk = list(enumerate(groups))[page * GROUP_PAGE:(page + 1) * GROUP_PAGE]
    lines = [f"{emoji} <b>{title}: {esc(city)}</b> — {len(groups)}", "Нажми, чтобы открыть места обучения."]
    if kind == "bf":
        lines.append("<i>Сферы — классификация профессий Arbeitsagentur (Berufsfeld).</i>")
    rows = [[B(f"{name[:45]} ({count})", f"ex:l:{kind}:{i}:n:0")] for i, (name, count) in chunk]
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(B("◀️", f"ex:g:{kind}:{page - 1}"))
        nav.append(B(f"{page + 1}/{pages}", "noop"))
        if page < pages - 1:
            nav.append(B("▶️", f"ex:g:{kind}:{page + 1}"))
        rows.append(nav)
    rows.append([B("⬅️ К обзору города", "ex:o")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def _sorted(rows: list[dict], sort: str) -> list[dict]:
    if sort == "a":
        return sorted(rows, key=lambda x: ((x.get("arbeitgeber") or "~").lower(), x.get("titel") or ""))
    if sort == "p":
        return sorted(rows, key=lambda x: ((x.get("beruf") or "~").lower(), (x.get("arbeitgeber") or "").lower()))
    return sorted(rows, key=lambda x: x.get("veroeffentlicht") or "", reverse=True)


async def list_screen(s: dict, kind: str, idx: int, sort: str, page: int,
                      context) -> tuple[str, InlineKeyboardMarkup]:
    city, r = state(s)
    entry = await load(city, r)
    label, note = "", ""
    if kind == "all":
        rows = entry["rows"]
        if entry["total"] > len(rows):
            note = f"Показаны первые {len(rows)} из {entry['total']}. Для полного списка выбери сферу или профессию."
    else:
        names = context.chat_data.get(f"ex_{kind}") or [n for n, _ in group_list(entry, kind)]
        if idx >= len(names):
            return await overview(s)
        label = names[idx]
        if kind == "bf":
            sub = await load(city, r, label)
            expected = api.facet_counts(entry["facets"], "berufsfeld").get(label, 0)
            rows = sub["rows"]
            if expected and sub["total"] > expected * 1.2 + 2:
                log.warning("Фильтр berufsfeld=%s не сработал: %s мест вместо %s", label, sub["total"], expected)
                note = "⚠️ Arbeitsagentur не отфильтровала по сфере — показаны все места города."
            elif sub["total"] > len(rows):
                note = f"Показаны первые {len(rows)} из {sub['total']}."
        else:
            rows = [x for x in entry["rows"] if _name(x, kind) == label]

    if sort not in SORTS:
        sort = "n"
    rows = _sorted(rows, sort)
    pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * PAGE_SIZE
    chunk = rows[start:start + PAGE_SIZE]
    infos = await details_for(chunk)

    head = f"🔭 <b>{esc(city)}</b> · " + (f"{GROUPS[kind][0]} {esc(label)}" if label else "все места")
    parts = [head + (f"\n<i>{start + 1}–{start + len(chunk)} из {len(rows)}</i>" if rows else "\n\nМест не найдено.")]
    if note:
        parts.append(f"<i>{esc(note)}</i>")
    cards = []
    for i, job in enumerate(chunk):
        info = infos.get(job["refnr"]) or {"fetch_state": None}
        card = {**job, **{k: info.get(k) for k in CARD_KEYS}}
        a, badges = matching.requirement_badges(card, s)
        cards.append((start + i + 1, card, a, badges))
    text = ui.join_cards(parts, cards, lambda c, compact: format_item(c[0], c[1], c[3], c[2], compact))
    here = f"ex:l:{kind}:{idx}:{sort}:{page}"
    kb = []
    if cards:
        text += "\n\n<i>Здесь видны все ранги, включая 🔴 D. ❔ N — почему такой ранг</i>"
        kb += ui.rank_buttons([(n, card["refnr"]) for n, card, _, _ in cards], here)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(B("◀️", f"ex:l:{kind}:{idx}:{sort}:{page - 1}"))
        nav.append(B(f"{page + 1}/{pages}", "noop"))
        if page < pages - 1:
            nav.append(B("▶️", f"ex:l:{kind}:{idx}:{sort}:{page + 1}"))
        kb.append(nav)
    kb.append([B(_check(sort == k) + name, f"ex:l:{kind}:{idx}:{k}:0") for k, name in SORTS.items()])
    if kind == "pr" and label not in s["terms"]:
        kb.append([B("🔔 Следить за этой профессией", f"ex:term:{idx}")])
    back = "ex:o" if kind == "all" else f"ex:g:{kind}:0"
    kb.append([B("⬅️ Назад", back), B("🔭 Обзор города", "ex:o")])
    return text, InlineKeyboardMarkup(kb)


def _find_row(refnr: str) -> dict | None:
    for entry in _cache.values():
        for row in entry["rows"]:
            if row["refnr"] == refnr:
                return row
    return None


async def on_rank(query, context, refnr: str | None, back: str) -> None:
    """«Почему такой ранг?» из обзора города; «Назад» возвращает на ту же страницу.
    (query.answer() уже вызван в bot.on_callback.)"""
    s = db.get_settings(query.message.chat.id)
    full = db.job_full(refnr) if refnr else None
    if full and full.get("fetch_state") and full.get("de_summary"):
        try:
            analysis = json.loads(full["de_facts"]) if full.get("de_facts") else None
        except ValueError:
            analysis = None
        text, kb = ui.rank_details(full, matching.assess(full, s), analysis, s["de_level"], back)
        return await edit(query, text, kb)
    row = _find_row(refnr) if refnr else None
    entry = _details.get(refnr or "")
    if not row or not entry:
        text, kb = ui.expired_view(back)
        return await edit(query, text, kb)
    card = {**row, **{k: entry.get(k) for k in CARD_KEYS}}
    text, kb = ui.rank_details(card, matching.assess(card, s), entry.get("analysis"), s["de_level"], back)
    await edit(query, text, kb)


# ============================================================ обработчики


async def _show_loading(query, city: str, r: int, berufsfeld: str = "") -> None:
    if not is_cached(city, r, berufsfeld):
        await edit(query, f"⏳ Загружаю места обучения: {esc(city)}…", None)


async def on_callback(query, context, on_new_term) -> None:
    """Кнопки ex:*. on_new_term(app, chat_id, term) — загрузка новой профессии из bot.py."""
    data = query.data
    chat_id = query.message.chat.id
    await query.answer()
    context.chat_data.pop("await", None)
    s = db.get_settings(chat_id)
    parts = data.split(":")
    action = parts[1]
    city, r = state(s)
    if not city and action not in ("pick", "typ", "c"):
        action = "pick"
    try:
        if action == "pick":
            text, kb = picker(s, context)
        elif action == "typ":
            context.chat_data["await"] = "explore"
            text = "✏️ Напиши название города, например <code>Cottbus</code> или <code>Frankfurt (Oder)</code>."
            kb = InlineKeyboardMarkup([[B("Отмена", "ex:pick")]])
        elif action == "c":
            options = context.chat_data.get("ex_cities") or []
            idx = int(parts[2])
            if idx >= len(options):
                text, kb = picker(s, context)
            else:
                set_city(s, options[idx])
                db.save_settings(chat_id, s)
                await _show_loading(query, options[idx], 0)
                text, kb = await overview(s)
        elif action == "r":
            set_city(s, city, int(parts[2]))
            db.save_settings(chat_id, s)
            await _show_loading(query, city, int(parts[2]))
            text, kb = await overview(s)
        elif action == "o":
            await _show_loading(query, city, r)
            text, kb = await overview(s)
        elif action == "g":
            text, kb = await group_screen(s, parts[2], int(parts[3]), context)
        elif action == "l":
            kind, idx, sort, page = parts[2], int(parts[3]), parts[4], int(parts[5])
            text, kb = await list_screen(s, kind, idx, sort, page, context)
        elif action == "add":
            place = None
            try:
                place = await api.geocode(city)
            except httpx.HTTPError as err:
                log.warning("Геокодер: %s", err)
            place = place or db.city_coords(city)
            note = "⚠️ Не нашёл координаты города, добавь его вручную в /settings → Города.\n\n"
            if place:
                s["cities"].append({"name": place["name"], "lat": place["lat"], "lon": place["lon"],
                                    "radius": r or 25})
                db.save_settings(chat_id, s)
                note = f"📍 {esc(place['name'])} добавлен в твои города (радиус {r or 25} км).\n\n"
            text, kb = await overview(s)
            text = note + text
        elif action == "term":
            names = context.chat_data.get("ex_pr") or []
            idx = int(parts[2])
            if idx < len(names) and names[idx] not in s["terms"]:
                s["terms"].append(names[idx])
                db.save_settings(chat_id, s)
                context.application.create_task(on_new_term(context.application, chat_id, names[idx]))
                await context.bot.send_message(
                    chat_id, f"🔔 Добавил «{esc(names[idx])}» в твои профессии — новые вакансии по ней "
                             "будут приходить в уведомлениях по всей Германии с твоими фильтрами.")
            text, kb = await list_screen(s, "pr", idx, "n", 0, context)
        else:
            text, kb = picker(s, context)
    except (httpx.HTTPError, api.ApiError) as err:
        log.warning("Обзор города: %s", err)
        text = "⚠️ Не получилось загрузить данные Arbeitsagentur. Попробуй ещё раз чуть позже."
        kb = InlineKeyboardMarkup([[B("🔄 Повторить", data)], [B("🔭 Другой город", "ex:pick")]])
    await edit(query, text, kb)


async def open_city(message, chat_id: int, city: str) -> None:
    """Открыть обзор города из текста (/city Berlin или ответ на «Написать город»)."""
    s = db.get_settings(chat_id)
    set_city(s, city.strip()[:60])
    db.save_settings(chat_id, s)
    msg = await message.reply_text(f"⏳ Загружаю места обучения: {esc(city)}…")
    try:
        text, kb = await overview(s)
    except (httpx.HTTPError, api.ApiError) as err:
        log.warning("Обзор города: %s", err)
        text = "⚠️ Не получилось загрузить данные Arbeitsagentur. Попробуй ещё раз чуть позже."
        kb = InlineKeyboardMarkup([[B("🔄 Повторить", "ex:o")]])
    await msg.edit_text(text, reply_markup=kb)


async def self_check(context) -> None:
    """Самопроверка при запуске: как API реагирует на радиус и фильтр по сфере (пишет в лог)."""
    try:
        async with api.client() as http:
            base = await api.search_city(http, "Berlin", 0, max_pages=1)
            wide = await api.search_city(http, "Berlin", 10, max_pages=1)
            spheres = api.facet_counts(base["facets"], "berufsfeld")
            top = max(spheres, key=spheres.get) if spheres else ""
            sub = await api.search_city(http, "Berlin", 0, top, max_pages=1) if top else {"total": 0}
        log.info("Самопроверка обзора города: Berlin радиус 0 = %s, радиус 10 = %s, сфер = %s, "
                 "сфера «%s»: фасет %s, фильтр API %s", base["total"], wide["total"], len(spheres),
                 top, spheres.get(top), sub["total"])
    except Exception as err:  # только диагностика
        log.warning("Самопроверка обзора города не удалась: %s", err)


async def cmd_city(update, context) -> None:
    """/city — выбор города, /city Berlin — сразу обзор."""
    chat_id = update.effective_chat.id
    if context.args:
        await open_city(update.message, chat_id, " ".join(context.args))
        return
    text, kb = picker(db.get_settings(chat_id), context)
    await update.message.reply_text(text, reply_markup=kb)
