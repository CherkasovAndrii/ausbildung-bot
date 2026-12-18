"""Загрузка деталей вакансии: выбор поля описания, пустые ответы, ошибки, повторы.

Ответы API — синтетические (httpx.MockTransport), сеть не используется.
"""

import asyncio

import httpx
import pytest

import api
import bot
import db
import matching
from conftest import api_row, settings

DESC_KEYS = ["stellenangebotsBeschreibung", "stellenbeschreibung", "beschreibung", "stellenangebotsbeschreibung"]


def run(coro):
    return asyncio.run(coro)


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=api.HEADERS)


def fetch(payload_or_handler):
    handler = payload_or_handler if callable(payload_or_handler) else \
        (lambda request: httpx.Response(200, json=payload_or_handler))

    async def go():
        async with client(handler) as http:
            return await api.fetch_details(http, "10000-1-S")
    return run(go())


@pytest.mark.parametrize("key", DESC_KEYS)
def test_each_of_four_keys_is_read(key):
    info = fetch({key: "<p>Deutsch mindestens B2</p>"})
    assert info["state"] == "ok" and info["source_keys"] == [key]
    assert "Deutsch mindestens B2" in info["beschreibung"]


def test_whitespace_and_empty_html_do_not_block_next_key():
    info = fetch({
        "stellenangebotsBeschreibung": "   \n  ",
        "stellenbeschreibung": "<p>&nbsp;</p><br/>",
        "beschreibung": "Deutsch mindestens B2",
        "stellenangebotsbeschreibung": "Deutsch mindestens B2",   # тот же блок — без дубля
    })
    assert info["state"] == "ok"
    assert info["source_keys"] == ["beschreibung"]
    assert info["beschreibung"] == "Deutsch mindestens B2"


def test_two_different_blocks_are_joined():
    info = fetch({"stellenangebotsBeschreibung": "Wir bieten viel.", "beschreibung": "Deutsch B2 erforderlich."})
    assert info["source_keys"] == ["stellenangebotsBeschreibung", "beschreibung"]
    assert "Wir bieten viel." in info["beschreibung"] and "Deutsch B2" in info["beschreibung"]


def test_json_is_never_stringified():
    info = fetch({"stellenangebotsBeschreibung": {"text": "Deutsch C1"}, "beschreibung": ["Deutsch C1"]})
    assert info["state"] == "empty" and info["beschreibung"] == ""


def test_salary_only_response_is_empty_but_keeps_fields():
    info = fetch({"ausbildungsverguetungJahr1": 1100, "ausbildungsverguetungJahr2": "1.200,00",
                  "branchengruppe": "IT", "istArbeitnehmerUeberlassung": True})
    assert info["state"] == "empty"
    assert (info["verguetung"], info["branchengruppe"], info["zeitarbeit"]) == ("1100/1200", "IT", 1)


def test_all_endpoints_404_means_none():
    assert fetch(lambda request: httpx.Response(404)) is None


def test_server_error_raises_after_retries(no_sleep):
    with pytest.raises(httpx.HTTPError):
        fetch(lambda request: httpx.Response(503))


def test_error_then_success_inside_retries(no_sleep):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"beschreibung": "Deutsch B2 erforderlich"})
    info = fetch(handler)
    assert info["state"] == "ok" and len(calls) == 2


# ------------------------------------------------- сохранение и состояния в базе


def _store_job(refnr="10000-1-S", titel="Ausbildung FISI"):
    db.save_jobs([api_row(refnr, titel)], db.now_str(), initial=False)


def _enrich(monkeypatch, responses):
    """responses: список значений/исключений по очереди для api.fetch_details."""
    queue = list(responses)

    async def fake(http, refnr):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return api.parse_details(item) if isinstance(item, dict) else item
    monkeypatch.setattr(api, "fetch_details", fake)
    return run(bot.enrich(None, ["10000-1-S"]))


def test_empty_text_keeps_branch_and_salary_and_is_not_unknown(tmp_db, monkeypatch, no_sleep):
    _store_job()
    _enrich(monkeypatch, [{"ausbildungsverguetungJahr1": 1000, "branchengruppe": "IT"}])
    job = db.job_full("10000-1-S")
    assert (job["fetch_state"], job["verguetung"], job["branchengruppe"]) == ("empty", "1000", "IT")
    assert job["next_fetch_at"]                    # ограниченный повтор пустого ответа
    a = matching.assess(job, settings())
    assert a["line"] == "🇩🇪 В ответе нет описания" and "не указан" not in a["line"]


def test_temporary_error_then_success(tmp_db, monkeypatch, no_sleep):
    _store_job()
    _enrich(monkeypatch, [httpx.ConnectError("down")])
    job = db.job_full("10000-1-S")
    assert (job["fetch_state"], job["fetch_attempts"]) == ("error", 1)
    a = matching.assess(job, settings())
    assert a["line"] == "🇩🇪 Описание не загрузилось · повторим позже" and "не указан" not in a["line"]
    _enrich(monkeypatch, [{"beschreibung": "Deutsch B2 erforderlich", "ausbildungsverguetungJahr1": 900}])
    job = db.job_full("10000-1-S")
    assert (job["fetch_state"], job["fetch_attempts"], job["verguetung"]) == ("ok", 0, "900")
    assert matching.assess(job, settings())["rank"] == "A"


def test_retries_are_bounded_then_failed(tmp_db, monkeypatch, no_sleep):
    from config import FETCH_MAX_ATTEMPTS
    _store_job()
    for _ in range(FETCH_MAX_ATTEMPTS):
        _enrich(monkeypatch, [None])                       # 403/404 на всех адресах
    job = db.job_full("10000-1-S")
    assert job["fetch_state"] == "failed" and job["next_fetch_at"] == ""
    assert matching.assess(job, settings())["line"] == "🇩🇪 Описание не загрузилось · проверь вручную"
    assert "10000-1-S" not in [j["refnr"] for j in db.fetch_queue(db.now_str())]


def test_failed_refresh_keeps_last_good_parse(tmp_db, monkeypatch, no_sleep):
    _store_job()
    _enrich(monkeypatch, [{"beschreibung": "Deutsch B2 erforderlich"}])
    _enrich(monkeypatch, [httpx.ReadTimeout("slow")])
    _enrich(monkeypatch, [{"ausbildungsverguetungJahr1": 1000}])          # пустой ответ при обновлении
    job = db.job_full("10000-1-S")
    assert (job["fetch_state"], job["stale"]) == ("ok", 1)
    assert "Deutsch B2" in job["beschreibung"]
    assert matching.assess(job, settings())["line"] == "🇩🇪 B2 обязательно"


def test_retry_queue_respects_delay_and_priority(tmp_db, monkeypatch, no_sleep):
    db.add_chat(1)
    db.add_user(1, "Me", "owner")
    db.save_jobs([api_row("old")], db.now_str(), initial=True)
    db.save_jobs([api_row("new"), api_row("err")], db.now_str(), initial=False)
    db.save_fetch_error("err", db.now_str(), "ConnectError")
    order = bot.jobs_needing_details(10)
    assert order == ["new", "old"]                            # ошибка ждёт паузу
    with db.db() as con:
        con.execute("UPDATE jobs SET next_fetch_at='2000-01-01 00:00:00' WHERE refnr='err'")
    assert bot.jobs_needing_details(10) == ["new", "err", "old"]
