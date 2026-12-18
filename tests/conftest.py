"""Общие фабрики для тестов: настройки, вакансии, временная база, фейковый Telegram-бот.

Все тексты вакансий в тестах — синтетические обезличенные фрагменты.
"""

import copy

import pytest

import db
import german
from db import DEFAULT_SETTINGS

TERM = "Fachinformatiker Systemintegration"


def settings(**kw):
    s = copy.deepcopy(DEFAULT_SETTINGS)
    s.update(terms=[TERM], **kw)
    return s


def job(**kw):
    """Строка вакансии как из базы. text= — описание (разбирается), state= — состояние загрузки."""
    text = kw.pop("text", None)
    state = kw.pop("state", "ok" if text is not None else None)
    j = {
        "refnr": "1", "titel": "Ausbildung FISI", "beruf": "Fachinformatiker/in", "arbeitgeber": "ACME",
        "region": "Brandenburg", "ort": "Cottbus", "plz": "03046", "lat": 51.76, "lon": 14.33,
        "eintrittsdatum": "2027-08-01", "veroeffentlicht": "2026-11-01", "begriffe": f"|{TERM}|",
        "art": "AUSBILDUNG", "positive": "", "fluechtlinge": 0, "zeitarbeit": 0, "verguetung": "",
        "branchengruppe": "IT, Computer, Telekommunikation", "fetch_state": state, "de_summary": "",
        "externe_url": "", "first_seen": "2026-11-01 10:00:00", "is_initial": 0,
    }
    j.update(kw)
    if state is not None and not j["de_summary"]:
        analysis = german.analyze(j["titel"], text if state == "ok" else "")
        j["de_summary"] = german.dumps(german.summary(analysis))
        j["de_facts"] = german.dumps(analysis)
        j["positive"] = j["positive"] or analysis["positive"]   # как db._store_analysis
    return j


def api_row(refnr, titel="Ausbildung FISI", **kw):
    """Вакансия как из поиска API (для db.save_jobs)."""
    row = {
        "refnr": refnr, "titel": titel, "beruf": "Fachinformatiker/in", "arbeitgeber": f"Firma {refnr}",
        "plz": "03046", "ort": "Cottbus", "region": "Brandenburg", "eintrittsdatum": "2027-08-01",
        "veroeffentlicht": "2026-12-01", "externe_url": "", "lat": 51.76, "lon": 14.33,
        "art": "AUSBILDUNG", "suchbegriff": TERM,
    }
    row.update(kw)
    return row


class FakeBot:
    """send_message без Telegram. fail=N — первые N отправок падают сетевой ошибкой."""

    def __init__(self, fail: int = 0, error=None):
        self.sent, self.fail, self.error = [], fail, error

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        if self.fail:
            self.fail -= 1
            from telegram.error import NetworkError
            raise self.error or NetworkError("temporary network problem")
        self.sent.append((chat_id, text, reply_markup))


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    return tmp_path / "test.db"


@pytest.fixture
def no_sleep(monkeypatch):
    import asyncio

    async def instant(*_a, **_k):
        return None
    monkeypatch.setattr(asyncio, "sleep", instant)
