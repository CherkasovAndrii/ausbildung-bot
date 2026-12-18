"""Миграция со схемы 5 на 6, локальный переразбор порциями, смена заголовка.

Старая база строится вручную — как её оставила версия до схемы 6.
"""

import asyncio
import glob
import json
import sqlite3
from datetime import datetime, timedelta

import pytest

import api
import bot
import db
import german
from conftest import FakeBot, TERM, settings

NEW_COLUMNS = {"fetch_state", "fetch_attempts", "next_fetch_at", "fetch_error", "stale", "parser_version",
               "input_hash", "needs_parse", "de_status", "de_summary", "de_facts"}


def ago(**delta) -> str:
    return (datetime.now() - timedelta(**delta)).strftime(db.FMT)


OLD_ROWS = [
    # refnr, details_status, beschreibung, старые de_level/de_kind, first_seen
    ("r1", "ok", "Deutsch mindestens B2, idealerweise C1.", "B2", "exact", ago(days=20)),
    ("r2", "ok", "Verhandlungssichere Deutschkenntnisse.", "C1", "hard", ago(days=20)),   # искусственный C1
    ("r3", "ok", "   ", "", "", ago(days=20)),                                            # «ok» без текста
    ("r4", "fail", "", "", "", ago(days=20)),
    ("r5", None, "", "", "", ago(days=20)),
    ("r6", "ok", "Deutsch auf Muttersprachniveau.", "C2", "hard", ago(days=2)),            # свежая, не отправлена
]


@pytest.fixture
def old_db(tmp_path, monkeypatch):
    path = str(tmp_path / "jobs.db")
    monkeypatch.setattr(db, "DB_PATH", path)
    con = sqlite3.connect(path)
    cols = [(c, t) for c, t in db.JOB_COLUMNS if c not in NEW_COLUMNS]
    con.execute(f"CREATE TABLE jobs ({', '.join(f'{c} {t}' for c, t in cols)})")
    con.execute(f"CREATE TABLE chats ({', '.join(f'{c} {t}' for c, t in db.CHAT_COLUMNS)})")
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE notified (chat_id INTEGER, refnr TEXT, batch INTEGER, PRIMARY KEY (chat_id, refnr))")
    con.execute(f"CREATE TABLE users ({', '.join(f'{c} {t}' for c, t in db.USER_COLUMNS)})")
    con.execute("INSERT INTO meta VALUES ('schema', '5')")
    now = db.now_str()
    for refnr, status, text, level, kind, first_seen in OLD_ROWS:
        con.execute(
            "INSERT INTO jobs (refnr, titel, beruf, arbeitgeber, ort, region, lat, lon, begriffe, suchbegriff, "
            "first_seen, last_seen, is_initial, details_status, details_at, beschreibung, de_level, de_kind, "
            "verguetung, eintrittsdatum) VALUES (?, 'Ausbildung FISI', 'FISI', 'ACME', 'Cottbus', 'Brandenburg', "
            "51.76, 14.33, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, '1000', '2027-08-01')",
            (refnr, f"|{TERM}|", TERM, first_seen, now, status, ago(days=1), text, level, kind),
        )
    s = settings(de_level="B2")
    con.execute("INSERT INTO chats VALUES (1, ?, ?, ?)", (now, json.dumps(s), ago(days=30)))
    con.execute("INSERT INTO users (user_id, name, role) VALUES (1, 'Me', 'owner')")
    for refnr in ("r1", "r2", "r3", "r4", "r6"):   # старая версия их уже рассмотрела
        con.execute("INSERT INTO notified VALUES (1, ?, 0)", (refnr,))
    con.commit()
    con.close()
    return path


def snapshot(path):
    con = sqlite3.connect(path)
    jobs = con.execute("SELECT refnr, first_seen, last_seen, is_initial FROM jobs ORDER BY refnr").fetchall()
    notified = con.execute("SELECT * FROM notified ORDER BY refnr").fetchall()
    chats = con.execute("SELECT * FROM chats").fetchall()
    con.close()
    return jobs, notified, chats


def test_migration_twice_backup_and_untouched_history(old_db):
    before = snapshot(old_db)
    db.init_db()
    db.init_db()                                   # повторный запуск ничего не ломает
    assert db.get_meta("schema") == "6"
    assert len(glob.glob(old_db + ".bak-schema5-*")) == 1
    assert snapshot(old_db) == before              # first_seen, last_seen, is_initial, подписки, история
    con = sqlite3.connect(old_db)
    con.row_factory = sqlite3.Row
    states = {r["refnr"]: (r["fetch_state"], r["needs_parse"]) for r in con.execute(
        "SELECT refnr, fetch_state, needs_parse FROM jobs")}
    con.close()
    assert states == {"r1": ("ok", 1), "r2": ("ok", 1), "r3": ("ok", 1), "r4": ("error", 1),
                      "r5": (None, 0), "r6": ("ok", 1)}    # не все статусы сброшены в NULL


def test_reparse_is_local_resumable_and_drops_artificial_levels(old_db, monkeypatch):
    db.init_db()

    async def no_network(*_a, **_k):
        raise AssertionError("переразбор не должен ходить в сеть")
    monkeypatch.setattr(api, "fetch_details", no_network)

    # прерывание посреди порции: порция откатывается целиком, флаги остаются
    real = german.analyze
    calls = {"n": 0}

    def flaky(titel, text):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("прервано")
        return real(titel, text)
    monkeypatch.setattr(german, "analyze", flaky)
    with pytest.raises(RuntimeError):
        db.reparse_batch(3)
    assert db.reparse_pending() == 5
    monkeypatch.setattr(german, "analyze", real)

    assert db.reparse_batch(2) == 2
    assert db.reparse_pending() == 3
    while db.reparse_batch(2):
        pass
    assert db.reparse_pending() == 0

    r1, r2, r3, r4 = (db.job_full(r) for r in ("r1", "r2", "r3", "r4"))
    assert json.loads(r1["de_summary"])["f"][0]["level"] == "B2"
    assert r1["parser_version"] == german.PARSER_VERSION and r1["input_hash"]
    facts = json.loads(r2["de_facts"])["facts"]
    assert [f["level"] for f in facts] == [None] and facts[0]["verbal"] == "strong"   # C1 не подтверждён
    assert (r3["fetch_state"], r3["verguetung"]) == ("empty", "1000")                 # пустой -> перезапрос
    assert r3["next_fetch_at"] and r4["fetch_state"] == "error"
    queue = {j["refnr"] for j in db.fetch_queue(db.now_str())}
    assert queue == {"r3", "r4", "r5"}             # свежий полный текст (r1, r2, r6) — без сети


def test_parser_version_change_requeues_reparse(old_db):
    db.init_db()
    while db.reparse_batch(100):
        pass
    db.set_meta("parser_version", "old")
    db.init_db()
    assert db.reparse_pending() == 5


def test_title_change_for_same_refnr(tmp_db):
    row = {"refnr": "x1", "titel": "Ausbildung FISI", "beruf": "", "arbeitgeber": "A", "plz": "", "ort": "Cottbus",
           "region": "", "eintrittsdatum": "", "veroeffentlicht": "", "externe_url": "", "lat": None, "lon": None,
           "art": "", "suchbegriff": TERM}
    db.save_jobs([row], db.now_str(), initial=False)
    db.save_fetch_result("x1", {"state": "ok", "beschreibung": "Deutsch B1 reicht aus"}, db.now_str())
    assert db.job_full("x1")["de_status"] == "found"
    db.save_jobs([dict(row, titel="Ausbildung FISI – Deutsch C1 zwingend")], db.now_str(), initial=False)
    assert db.job_full("x1")["needs_parse"] == 1
    db.save_jobs([dict(row, titel="Ausbildung FISI – Deutsch C1 zwingend")], db.now_str(), initial=False)
    db.reparse_batch()
    job = db.job_full("x1")
    assert job["de_status"] == "conflict" and job["needs_parse"] == 0


def test_migration_sends_no_archive_messages(old_db, monkeypatch, no_sleep):
    db.init_db()
    while db.reparse_batch(100):
        pass
    before = db.notified_set(1)

    async def ok(http, refnr):
        return api.parse_details({"beschreibung": "Deutsch B2 erforderlich"})
    monkeypatch.setattr(api, "fetch_details", ok)
    asyncio.run(bot.enrich(None, ["r3", "r4", "r5"]))   # всё, что стояло в очереди, загружено
    fake = FakeBot()
    asyncio.run(bot.notify_all(fake))
    asyncio.run(bot.notify_all(fake))
    # r1–r4 и r6 старая версия уже рассмотрела (даже если теперь «Muttersprache» видна как C),
    # r5 старше недели — никаких «архивных» сообщений после миграции
    assert fake.sent == []
    assert db.notified_set(1) == before


def test_new_vacancy_after_migration_is_notified_once(old_db, monkeypatch, no_sleep):
    db.init_db()
    db.save_jobs([{"refnr": "n1", "titel": "Ausbildung FISI", "beruf": "", "arbeitgeber": "A", "plz": "",
                   "ort": "Cottbus", "region": "Brandenburg", "eintrittsdatum": "", "veroeffentlicht": "",
                   "externe_url": "", "lat": 51.76, "lon": 14.33, "art": "", "suchbegriff": TERM}],
                 db.now_str(), initial=False)

    async def ok(http, refnr):
        return api.parse_details({"beschreibung": "Deutsch B2 erforderlich"})
    monkeypatch.setattr(api, "fetch_details", ok)
    asyncio.run(bot.enrich(None, ["n1"]))
    fake = FakeBot()
    asyncio.run(bot.notify_all(fake))
    asyncio.run(bot.notify_all(fake))
    assert len(fake.sent) == 1 and "🟢 A" in fake.sent[0][1]
