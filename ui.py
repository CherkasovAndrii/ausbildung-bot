"""Общие функции отображения: кнопки, даты, карточка вакансии, «Почему такой ранг?»."""

import hashlib
import html
import re
from datetime import datetime
from urllib.parse import quote

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest

import matching

esc = html.escape
JOB_URL = "https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
MAPS_URL = "https://www.google.com/maps/search/?api=1&query={query}"
MAX_TEXT = 3900          # лимит Telegram — 4096 символов видимого текста
MAX_CALLBACK = 64        # лимит Telegram на callback_data, байт


def B(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def de_date(iso: str) -> str:
    """2027-08-01 -> 01.08.2027"""
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return iso


def money(value: str) -> str:
    """'1100' -> '1 100 €'"""
    return f"{int(value):,}".replace(",", " ") + " €" if value.isdigit() else value


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def visible_len(text: str) -> int:
    """Длина текста так, как её считает Telegram: без HTML-разметки, в UTF-16."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    return len(plain.encode("utf-16-le")) // 2


def place_text(job: dict) -> str:
    """«Straße, 03046 Cottbus (Brandenburg)» — как показываем в карточке."""
    where = " ".join(x for x in (job.get("plz"), job.get("ort")) if x)
    region = job.get("region") or ""
    if region and region.lower() not in (job.get("ort") or "").lower():
        where += f" ({region})"
    street = job.get("strasse") or ""
    return f"{street}, {where}" if street and where.strip() else where.strip()


def maps_url(job: dict) -> str | None:
    """Ссылка на Google Maps: точка по координатам Arbeitsagentur, иначе поиск по адресу."""
    lat, lon = job.get("lat"), job.get("lon")
    try:
        if lat not in (None, "") and lon not in (None, ""):
            return MAPS_URL.format(query=f"{float(lat):.6f},{float(lon):.6f}")
    except (TypeError, ValueError):
        pass
    parts = [job.get("strasse"), " ".join(x for x in (job.get("plz"), job.get("ort")) if x), job.get("region")]
    place = ", ".join(p for p in parts if p)
    if not place:
        return None
    return MAPS_URL.format(query=quote(f"{place}, Deutschland", safe=","))


def format_item(n: int, job: dict, badges: list[str], a: dict | None = None, compact: bool = False) -> str:
    """Карточка вакансии в списке. Весь текст экранируется здесь и только здесь."""
    title = job.get("titel") or job.get("beruf") or "Ausbildung"
    lines = [f"<b>{n}. {esc(_cut(title, 70) if compact else title)}</b>"]
    where = place_text(job)
    if compact:
        where = _cut(where, 45)
    url = maps_url(job)
    if where:
        place = f'<a href="{esc(url)}">{esc(where)}</a>' if url else esc(where)
    else:
        place = f'<a href="{esc(url)}">на карте</a>' if url else ""
    firm = job.get("arbeitgeber") or ""
    sub = [f"🏢 {esc(_cut(firm, 40) if compact else firm)}" if firm else "",
           f"📍 {place}" if place else ""]
    lines.append(" · ".join(x for x in sub if x))
    info = [f"🗓 начало {de_date(job['eintrittsdatum'])}" if job.get("eintrittsdatum") else ""]
    pay = (job.get("verguetung") or "").split("/")
    if pay[0]:
        info.append(f"💶 {money(pay[0])} в 1-й год")
    info += [esc(_cut(b, 40) if compact else b) for b in badges]
    lines.append(" · ".join(x for x in info if x))
    if a:
        flag, _, rest = a["line"].partition(" ")
        lines.append(f"{flag} <b>{esc(rest)}</b>")
        reason = a["reason"]
        lines.append(f"{matching.RANK_EMOJI[a['rank']]} {a['rank']} · {esc(_cut(reason, 70) if compact else reason)}")
    links = [f'<a href="{esc(JOB_URL.format(refnr=job["refnr"]))}">Открыть</a>']
    if job.get("externe_url"):
        links.append(f'<a href="{esc(job["externe_url"])}">сайт фирмы</a>')
    if job.get("veroeffentlicht"):
        links.append(f"опубл. {de_date(job['veroeffentlicht'])}")
    lines.append(" · ".join(links))
    return "\n".join(line for line in lines if line)


def join_cards(head: list[str], cards: list, build) -> str:
    """Склеивает шапку и карточки; если не влезает в сообщение — карточки покороче."""
    text = "\n\n".join(head + [build(c, False) for c in cards])
    if visible_len(text) > MAX_TEXT:
        text = "\n\n".join(head + [build(c, True) for c in cards])
    return text


# ===================================================== «Почему такой ранг?»

_RANK_TOKENS: dict[str, str] = {}


def rank_cb(refnr: str, back: str) -> str:
    """callback_data кнопки «почему такой ранг»: вакансия + куда вернуться."""
    data = f"rk:{refnr}|{back}"
    if len(data.encode()) <= MAX_CALLBACK:
        return data
    key = hashlib.sha1(refnr.encode()).hexdigest()[:10]
    _RANK_TOKENS[key] = refnr
    while len(_RANK_TOKENS) > 5000:
        _RANK_TOKENS.pop(next(iter(_RANK_TOKENS)))
    data = f"rk:~{key}|{back}"
    return data if len(data.encode()) <= MAX_CALLBACK else f"rk:~{key}|ls"


def parse_rank_cb(data: str) -> tuple[str | None, str]:
    """'rk:<refnr>|<back>' -> (refnr или None, если кнопка устарела, back)."""
    ref, _, back = data[3:].partition("|")
    if ref.startswith("~"):
        ref = _RANK_TOKENS.get(ref[1:])
    return ref, back or "ls"


def rank_buttons(numbered: list[tuple[int, str]], back: str) -> list[list[InlineKeyboardButton]]:
    """Ряд кнопок «❔ N» для карточек на странице."""
    buttons = [B(f"❔ {n}", rank_cb(refnr, back)) for n, refnr in numbered]
    return [buttons[k:k + 5] for k in range(0, len(buttons), 5)]


ROLE_RU = {
    "required": "обязательно", "sufficient": "достаточно", "unclear": "обязательность не указана",
    "preferred": "желательно", "not_required": "не обязателен", "offer": "курс от работодателя",
    "note": "только про сертификат",
}
SOURCE_RU = {"titel": "заголовок вакансии", "beschreibung": "описание вакансии"}
STATE_RU = {
    None: "⏳ Описание ещё не загружено — бот проверит его в ближайшее время.",
    "error": "⚠️ Описание не загрузилось (временная ошибка Arbeitsagentur). Бот повторит попытку.",
    "failed": "⚠️ Описание так и не загрузилось после нескольких попыток — проверь вакансию вручную.",
    "empty": "📭 Arbeitsagentur отдаёт эту вакансию без текста описания — проверь её вручную.",
}


def _fact_text(f: dict) -> str:
    if f.get("level"):
        text = f"{matching.fact_label(f)} — {ROLE_RU.get(f['role'], f['role'])}"
        if f.get("operator") == "gte":
            text += " (минимум)"
        if f.get("certificate") == "not_required":
            text += ", сертификат не нужен"
        elif f.get("certificate") == "required":
            text += ", нужен сертификат"
        if f.get("condition"):
            text += f"; условие: «{f['condition']}»"
        return text
    if f["role"] == "not_required":
        return "немецкий не требуется"
    if f["role"] == "offer":
        return "курс немецкого от работодателя"
    strength = {"strong": "сильная формулировка", "basic": "базовые знания"}.get(f.get("verbal"), "")
    role = ROLE_RU.get(f["role"], f["role"])
    return "уровень CEFR не указан" + (f", {strength}" if strength else "") + f" — {role}"


def rank_details(job: dict, a: dict, analysis: dict | None, user_level: str, back: str):
    """Экран «Почему такой ранг?»: цитаты, источник, объяснение и возврат на ту же страницу."""
    title = job.get("titel") or job.get("beruf") or "Ausbildung"
    lines = ["❔ <b>Почему такой ранг</b>", f"<b>{esc(title)}</b>"]
    if job.get("arbeitgeber"):
        lines[-1] += f" · {esc(job['arbeitgeber'])}"
    lines += ["", f"{matching.RANK_EMOJI[a['rank']]} <b>{a['rank']}</b> · {esc(a['reason'])}", esc(a["line"])]
    state = job.get("fetch_state")
    evidence = (analysis or {}).get("evidence") or []
    facts = (analysis or {}).get("facts") or []
    if evidence:
        lines += ["", "<b>Что написано в вакансии:</b>"]
        for i, ev in enumerate(evidence):
            lines.append(f"«{esc(ev['quote'])}»")
            lines.append(f"<i>— {SOURCE_RU.get(ev['source'], ev['source'])}</i>")
            for f in facts:
                if f.get("evidence_id") == i:
                    lines.append(f"→ {esc(_fact_text(f))}")
    elif state == "ok":
        lines += ["", "В тексте вакансии нет требований к немецкому."]
    if (analysis or {}).get("conflict"):
        lines += ["", f"⚖️ Противоречие: {esc(analysis['conflict'])}. Показаны обе цитаты."]
    if state != "ok":
        lines += ["", STATE_RU.get(state, STATE_RU["error"])]
        if facts:
            lines.append("Уровень выше взят только из заголовка.")
    elif analysis and analysis.get("coverage") == "full":
        lines += ["", "Источник: заголовок и полное описание вакансии."]
    if job.get("stale"):
        lines.append("⚠️ Последнее обновление описания не удалось — показан прошлый разбор.")
    lines += ["", f"<i>Ранг оценивает только соответствие твоего немецкого ({user_level}) требованиям "
                  "вакансии, а не шансы получить место.</i>"]
    text = "\n".join(lines)
    if visible_len(text) > MAX_TEXT:
        text = text[:MAX_TEXT]
        text = text[:text.rfind("\n")] + "\n…"
    links = [InlineKeyboardButton("🔗 Открыть вакансию", url=JOB_URL.format(refnr=job["refnr"]))]
    if maps_url(job):
        links.append(InlineKeyboardButton("🗺 На карте", url=maps_url(job)))
    kb = InlineKeyboardMarkup([links, [B("⬅️ Назад к списку", back)]])
    return text, kb


def expired_view(back: str):
    text = ("⌛ Эта кнопка устарела: вакансии уже нет в этом списке (или бот перезапускался). "
            "Открой список заново.")
    return text, InlineKeyboardMarkup([[B("⬅️ К списку", back)]])


async def edit(query, text: str, kb) -> None:
    """Редактирует сообщение с кнопками; «не изменилось» — не ошибка."""
    try:
        await query.edit_message_text(text, reply_markup=kb)
    except BadRequest as err:
        if "not modified" not in str(err).lower():
            raise
