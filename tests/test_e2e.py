"""Сквозные сценарии: ответ деталей → разбор → SQLite → /list, /city, /stats, уведомления.

Два чата с B1 и C1 и вакансия «Deutsch B2 erforderlich» → D / A одинаково везде.
Telegram и API заменены заглушками; реальным пользователям ничего не отправляется.
"""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

import api
import bot
import db
import explore
import matching
import ui
from conftest import TERM, FakeBot, api_row, settings


def run(coro):
    return asyncio.run(coro)


def add_chat(chat_id, **kw):
    db.add_user(chat_id, f"user{chat_id}", "owner" if chat_id == 1 else "user")
    db.add_chat(chat_id)
    db.save_settings(chat_id, settings(**kw))
    with db.db() as con:  # подписка раньше вакансий
        con.execute("UPDATE chats SET notify_since='2000-01-01 00:00:00' WHERE chat_id=?", (chat_id,))


def fake_details(monkeypatch, texts: dict):
    """refnr -> текст описания, исключение или None (403/404)."""
    async def fetch(http, refnr):
        item = texts[refnr]
        if isinstance(item, list):
            item = item.pop(0)
        if isinstance(item, Exception):
            raise item
        if item is None:
            return None
        return api.parse_details({"beschreibung": item, "ausbildungsverguetungJahr1": 1000})
    monkeypatch.setattr(api, "fetch_details", fetch)


@pytest.fixture
def two_chats(tmp_db, monkeypatch, no_sleep):
    add_chat(1, de_level="B1")
    add_chat(2, de_level="C1")
    db.save_jobs([api_row("b2job"), api_row("plain")], db.now_str(), initial=False)
    fake_details(monkeypatch, {"b2job": "Deutsch B2 erforderlich.", "plain": "Deutsch C1 wäre von Vorteil."})
    run(bot.enrich(None, ["b2job", "plain"]))


def city_text(chat_id, monkeypatch):
    rows = [dict(j) for j in db.active_jobs()]
    entry = {"rows": rows, "total": len(rows), "facets": {}}

    async def load(city, r, berufsfeld=""):
        return entry
    monkeypatch.setattr(explore, "load", load)
    s = db.get_settings(chat_id)
    s["explore"] = {"city": "Cottbus", "r": 0}
    ctx = SimpleNamespace(chat_data={})
    return run(explore.list_screen(s, "all", 0, "n", 0, ctx))


def test_two_profiles_consistent_everywhere(two_chats, monkeypatch):
    b1, c1 = db.get_settings(1), db.get_settings(2)
    job = db.jobs_by_refnrs(["b2job"])[0]
    assert matching.assess(job, b1)["rank"] == "D"
    assert matching.assess(job, c1)["rank"] == "A"

    # /list: у B1 скрыта и видна в «Выше моего уровня», у C1 — в списке
    text, kb = bot.list_for(1, "a")
    assert "Firma b2job" not in text
    assert any("Выше моего уровня (1)" in b.text for row in kb.inline_keyboard for b in row)
    text, _ = bot.list_for(1, "h")
    assert "Firma b2job" in text and "🔴 D · Нужен B2, у тебя B1" in text
    text, _ = bot.list_for(2, "a")
    assert "Firma b2job" in text and "🟢 A" in text

    # /city: все ранги видны, включая D
    text, _ = city_text(1, monkeypatch)
    assert "Firma b2job" in text and "🔴 D" in text
    text, _ = city_text(2, monkeypatch)
    assert "🟢 A · Твой C1 выше требуемого B2" in text

    # /stats
    ls1 = matching.language_stats(db.active_jobs(), b1)
    assert (ls1["D"], ls1["hidden_level"], ls1["visible"], ls1["cefr"]) == (1, 1, 1, 2)
    assert "🔴 D 1" in bot.stats_text(1) and "выше твоего уровня — 1" in bot.stats_text(1)
    ls2 = matching.language_stats(db.active_jobs(), c1)
    assert (ls2["D"], ls2["hidden_level"], ls2["visible"]) == (0, 0, 2)

    # уведомления: B1 получает только «plain», C1 — обе
    fake = FakeBot()
    run(bot.notify_all(fake))
    by_chat = {chat: text for chat, text, _ in fake.sent}
    assert "Firma b2job" not in by_chat[1] and "Firma plain" in by_chat[1]
    assert "Firma b2job" in by_chat[2] and "Firma plain" in by_chat[2]


def test_profile_change_applies_immediately(two_chats):
    s = db.get_settings(1)
    s["de_level"] = "B2"
    db.save_settings(1, s)
    text, _ = bot.list_for(1, "a")
    assert "Firma b2job" in text and "Твой B2 соответствует минимуму" in text


def test_rank_details_and_return_to_same_page(two_chats):
    s = db.get_settings(2)
    s["cities"] = [{"name": "Cottbus", "lat": 51.76, "lon": 14.33, "radius": 50}]
    db.save_settings(2, s)
    text, kb = bot.list_for(2, "a", page=0, flt="c0", sort="d")
    buttons = [b for row in kb.inline_keyboard for b in row if b.callback_data and b.callback_data.startswith("rk:")]
    assert [b.text for b in buttons] == ["❔ 1", "❔ 2"]
    refnr, back = ui.parse_rank_cb(buttons[0].callback_data)
    assert back == "pg:a:c0:d:0"                    # страница, сортировка и фильтр сохраняются
    text, kb = bot.rank_view(2, refnr, back)
    assert "Почему такой ранг" in text and "«Deutsch B2 erforderlich.»" in text
    assert "описание вакансии" in text and "не шансы получить место" in text
    assert kb.inline_keyboard[-1][0].callback_data == back
    # устаревшая кнопка — понятное сообщение
    text, kb = bot.rank_view(2, "gone-refnr", back)
    assert "устарела" in text and kb.inline_keyboard[0][0].callback_data == back
    refnr, back = ui.parse_rank_cb("rk:~deadbeef00|pg:a::s:0")
    assert refnr is None


def test_verbal_rank_details_show_phrase_and_no_cefr(tmp_db, monkeypatch, no_sleep):
    add_chat(1, de_level="B2")
    db.save_jobs([api_row("v1")], db.now_str(), initial=False)
    fake_details(monkeypatch, {"v1": "Du beherrschst Deutsch sicher in Wort und Schrift"})
    run(bot.enrich(None, ["v1"]))
    text, _ = bot.rank_view(1, "v1", "pg:a::s:0")
    assert "«Du beherrschst Deutsch sicher in Wort und Schrift»" in text
    assert "уровень CEFR не указан" in text and "B2 —" not in text and "C1" not in text


def test_temporary_failure_then_success_gives_one_notification(tmp_db, monkeypatch, no_sleep):
    add_chat(1, de_level="B2")
    db.save_jobs([api_row("t1")], db.now_str(), initial=False)
    fake_details(monkeypatch, {"t1": [httpx.ConnectError("down"), "Deutsch B2 erforderlich"]})
    fake = FakeBot()
    run(bot.enrich(None, ["t1"]))
    run(bot.notify_all(fake))
    assert fake.sent == [] and db.notified_set(1) == set()        # отложено, не помечено
    run(bot.enrich(None, ["t1"]))
    run(bot.notify_all(fake))
    run(bot.notify_all(fake))
    assert len(fake.sent) == 1 and "🟢 A" in fake.sent[0][1]


def test_exhausted_retries_give_one_c_card(tmp_db, monkeypatch, no_sleep):
    from config import FETCH_MAX_ATTEMPTS
    add_chat(1, de_level="B2")
    db.save_jobs([api_row("f1")], db.now_str(), initial=False)
    fake_details(monkeypatch, {"f1": [None] * FETCH_MAX_ATTEMPTS})
    fake = FakeBot()
    for _ in range(FETCH_MAX_ATTEMPTS):
        run(bot.enrich(None, ["f1"]))
        run(bot.notify_all(fake))
    assert len(fake.sent) == 1
    assert "🟡 C" in fake.sent[0][1] and "Описание не загрузилось · проверь вручную" in fake.sent[0][1]


def test_telegram_error_is_retried(tmp_db, monkeypatch, no_sleep):
    add_chat(1, de_level="B2")
    db.save_jobs([api_row("m1")], db.now_str(), initial=False)
    fake_details(monkeypatch, {"m1": "Deutsch B1 erforderlich"})
    run(bot.enrich(None, ["m1"]))
    fake = FakeBot(fail=1)
    run(bot.notify_all(fake))
    assert fake.sent == [] and db.notified_set(1) == set()        # не помечено — будет повтор
    run(bot.notify_all(fake))
    run(bot.notify_all(fake))
    assert len(fake.sent) == 1


def test_parallel_broadcasts_do_not_duplicate(tmp_db, monkeypatch, no_sleep):
    add_chat(1, de_level="B2")
    db.save_jobs([api_row("p1")], db.now_str(), initial=False)
    fake_details(monkeypatch, {"p1": "Deutsch B1 erforderlich"})
    run(bot.enrich(None, ["p1"]))
    fake = FakeBot()

    async def both():
        await asyncio.gather(bot.notify_all(fake), bot.notify_all(fake))
    run(both())
    assert len(fake.sent) == 1


def test_message_length_and_callback_size_with_long_cards(tmp_db):
    s = settings(cities=[{"name": "Frankfurt (Oder) und Umgebung", "lat": 52.34, "lon": 14.55, "radius": 300}])
    long = "Ausbildung zur Kauffrau / zum Kaufmann für Digitalisierungsmanagement (m/w/d) " * 4
    jobs = []
    for i in range(5):
        j = {
            "refnr": f"12265-430006_JB441739{i}-S", "titel": long, "beruf": long, "arbeitgeber": "Sehr lange Firma GmbH & Co. KG " * 4,
            "plz": "15230", "ort": "Frankfurt (Oder)", "region": "Brandenburg", "lat": 52.34, "lon": 14.55,
            "eintrittsdatum": "2027-08-01", "veroeffentlicht": "2026-12-01", "begriffe": f"|{TERM}|",
            "art": "AUSBILDUNG", "positive": "Sprachkurs, für Geflüchtete, international", "fluechtlinge": 1,
            "zeitarbeit": 0, "verguetung": "1100/1200/1300", "branchengruppe": "",
            "externe_url": "https://karriere.example.org/stellen/" + "x" * 300, "first_seen": db.now_str(),
            "is_initial": 0, "fetch_state": "ok",
        }
        import german
        analysis = german.analyze(long, "Sehr gute Deutsch- und Englischkenntnisse in Wort und Schrift, "
                                        "verhandlungssicher, idealerweise C1, mindestens B2 bei Bewerbung " * 3)
        j["de_summary"] = german.dumps(german.summary(analysis))
        jobs.append(j)
    matched = matching.match_jobs(jobs, s)
    text, kb = bot.render_list(matched, s, "n1734567890", "🆕 Новых подходящих вакансий: 5", flt="co0", sort="d")
    assert ui.visible_len(text) <= 4096
    datas = [b.callback_data for row in kb.inline_keyboard for b in row if b.callback_data]
    assert all(len(d.encode()) <= 64 for d in datas), max(datas, key=len)
    rank = [d for d in datas if d.startswith("rk:")]
    assert len(rank) == 5 and all(ui.parse_rank_cb(d)[0] for d in rank)
    assert text.count("<b>") == text.count("</b>") and "&amp;amp;" not in text   # HTML экранирован один раз


def test_access_checks_are_kept(two_chats):
    assert [c["chat_id"] for c in db.get_chats()] == [1, 2]
    db.remove_user(2)
    assert [c["chat_id"] for c in db.get_chats()] == [1]


def test_city_rank_details_answer_once_and_return(two_chats, monkeypatch):
    text, kb = city_text(1, monkeypatch)
    data = next(b.callback_data for row in kb.inline_keyboard for b in row
                if b.callback_data and b.callback_data.startswith("rk:"))
    refnr, back = ui.parse_rank_cb(data)
    assert back == "ex:l:all:0:n:0"

    class Query:
        def __init__(self, data):
            self.data, self.answers, self.out = data, 0, None
            self.message = SimpleNamespace(chat=SimpleNamespace(id=1))
            self.from_user = SimpleNamespace(id=1)

        async def answer(self, *a, **k):
            self.answers += 1

        async def edit_message_text(self, text, reply_markup=None):
            self.out = (text, reply_markup)

    q = Query(data)
    run(bot.on_callback(SimpleNamespace(callback_query=q), SimpleNamespace(chat_data={}, bot_data={})))
    assert q.answers == 1
    text, kb = q.out
    assert "Почему такой ранг" in text and kb.inline_keyboard[-1][0].callback_data == back
