"""Общие функции отображения: кнопки, даты, карточка вакансии."""

import html
from datetime import datetime

from telegram import InlineKeyboardButton
from telegram.error import BadRequest

esc = html.escape
JOB_URL = "https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"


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


def format_item(n: int, job: dict, badges: list[str]) -> str:
    """Карточка вакансии в списке."""
    title = job.get("titel") or job.get("beruf") or "Ausbildung"
    lines = [f"<b>{n}. {esc(title)}</b>"]
    where = " ".join(x for x in (job.get("plz"), job.get("ort")) if x)
    region = job.get("region") or ""
    if region and region.lower() not in (job.get("ort") or "").lower():
        where += f" ({region})"
    sub = [f"🏢 {esc(job['arbeitgeber'])}" if job.get("arbeitgeber") else "",
           f"📍 {esc(where)}" if where.strip() else ""]
    lines.append(" · ".join(x for x in sub if x))
    info = [f"🗓 с {de_date(job['eintrittsdatum'])}" if job.get("eintrittsdatum") else ""]
    pay = (job.get("verguetung") or "").split("/")
    if pay[0]:
        info.append(f"💶 {money(pay[0])} в 1-й год")
    info += [esc(b) for b in badges]
    lines.append(" · ".join(x for x in info if x))
    links = [f'<a href="{esc(JOB_URL.format(refnr=job["refnr"]))}">Открыть</a>']
    if job.get("externe_url"):
        links.append(f'<a href="{esc(job["externe_url"])}">сайт фирмы</a>')
    if job.get("veroeffentlicht"):
        links.append(f"опубл. {de_date(job['veroeffentlicht'])}")
    lines.append(" · ".join(links))
    return "\n".join(line for line in lines if line)


async def edit(query, text: str, kb) -> None:
    """Редактирует сообщение с кнопками; «не изменилось» — не ошибка."""
    try:
        await query.edit_message_text(text, reply_markup=kb)
    except BadRequest as err:
        if "not modified" not in str(err).lower():
            raise
