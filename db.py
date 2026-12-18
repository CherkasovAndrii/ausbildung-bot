"""SQLite-хранилище: вакансии, подписчики с их настройками, отправленные уведомления."""

import copy
import json
import logging
import os
import secrets
import sqlite3
from datetime import datetime, timedelta

import german
from config import (
    ACTIVE_WINDOW_HOURS,
    DB_PATH,
    DEFAULT_TERMS,
    EMPTY_MAX_ATTEMPTS,
    EMPTY_RETRY_HOURS,
    FETCH_MAX_ATTEMPTS,
    FETCH_RETRY_MIN,
    REFRESH_DAYS,
)

log = logging.getLogger("ausbildung-bot")

FMT = "%Y-%m-%d %H:%M:%S"
SCHEMA_VERSION = "6"

DEFAULT_SETTINGS = {
    "terms": [],          # профессии (заполняется DEFAULT_TERMS)
    "laender": [],        # федеральные земли; пусто = все
    "cities": [],         # [{"name", "lat", "lon", "radius"}]
    "branchen": [],       # отрасли работодателя; пусто = все
    "exclude": [],        # слова-исключения в названии, профессии, фирме
    "min_start": "",      # начало не раньше ГГГГ-ММ-ДД
    "de_level": "B2",     # мой уровень немецкого
    "strict": False,      # скрывать «sehr gute / fließend», если мой уровень ниже C1
    "hide_unknown": False,  # скрывать, если в прочитанном описании нет требований к немецкому
    "dual": True,         # показывать Duales Studium
    "no_zeitarbeit": False,  # скрывать Zeitarbeit и частные кадровые агентства
    "notify": True,       # присылать уведомления о новых
    "explore": {"city": "", "r": 0},  # последний открытый обзор города
    "explore_recent": [],             # недавно просмотренные города
}

JOB_COLUMNS = [
    ("refnr", "TEXT PRIMARY KEY"),
    ("titel", "TEXT DEFAULT ''"),
    ("beruf", "TEXT DEFAULT ''"),
    ("arbeitgeber", "TEXT DEFAULT ''"),
    ("plz", "TEXT DEFAULT ''"),
    ("ort", "TEXT DEFAULT ''"),
    ("region", "TEXT DEFAULT ''"),
    ("eintrittsdatum", "TEXT DEFAULT ''"),
    ("veroeffentlicht", "TEXT DEFAULT ''"),
    ("externe_url", "TEXT DEFAULT ''"),
    ("strasse", "TEXT DEFAULT ''"),         # улица из адреса места работы, если есть
    ("suchbegriff", "TEXT DEFAULT ''"),
    ("first_seen", "TEXT NOT NULL DEFAULT ''"),
    ("last_seen", "TEXT NOT NULL DEFAULT ''"),
    ("begriffe", "TEXT DEFAULT ''"),        # все профессии, по которым нашлась: |A|B|
    ("lat", "REAL"),
    ("lon", "REAL"),
    ("art", "TEXT DEFAULT ''"),
    ("is_initial", "INTEGER DEFAULT 0"),    # пришла при первой загрузке профессии — не «новая»
    ("details_status", "TEXT"),             # устаревшее (схема ≤5): ok / fail — для отката
    ("details_at", "TEXT DEFAULT ''"),
    ("beschreibung", "TEXT DEFAULT ''"),
    ("branchengruppe", "TEXT DEFAULT ''"),
    ("branche", "TEXT DEFAULT ''"),
    ("fluechtlinge", "INTEGER DEFAULT 0"),
    ("de_level", "TEXT DEFAULT ''"),        # устаревшее (схема ≤5), не используется
    ("de_kind", "TEXT DEFAULT ''"),         # устаревшее (схема ≤5), не используется
    ("de_hint", "TEXT DEFAULT ''"),         # устаревшее (схема ≤5), не используется
    ("positive", "TEXT DEFAULT ''"),        # Sprachkurs, für Geflüchtete, international
    ("zeitarbeit", "INTEGER DEFAULT 0"),    # Arbeitnehmerüberlassung или частное агентство
    ("verguetung", "TEXT DEFAULT ''"),      # зарплата по годам обучения: 1100/1200/1300
    # --- схема 6: состояние загрузки отдельно от смысла текста
    ("fetch_state", "TEXT"),                # NULL — не запрашивали; ok / empty / error / failed
    ("fetch_attempts", "INTEGER DEFAULT 0"),
    ("next_fetch_at", "TEXT DEFAULT ''"),   # когда повторить (error, empty)
    ("fetch_error", "TEXT DEFAULT ''"),     # класс последней ошибки, без содержимого ответа
    ("stale", "INTEGER DEFAULT 0"),         # обновление не удалось, показан прошлый разбор
    ("parser_version", "TEXT DEFAULT ''"),
    ("input_hash", "TEXT DEFAULT ''"),      # отпечаток заголовка и описания
    ("needs_parse", "INTEGER DEFAULT 0"),   # очередь локального переразбора
    ("de_status", "TEXT DEFAULT ''"),       # found / not_found / conflict
    ("de_summary", "TEXT DEFAULT ''"),      # компактная сводка для списков (JSON)
    ("de_facts", "TEXT DEFAULT ''"),        # факты и цитаты (JSON) — грузится только по refnr
]
CHAT_COLUMNS = [
    ("chat_id", "INTEGER PRIMARY KEY"),
    ("added_at", "TEXT NOT NULL DEFAULT ''"),
    ("settings", "TEXT DEFAULT ''"),
    ("notify_since", "TEXT DEFAULT ''"),
]
USER_COLUMNS = [                            # whitelist: кто может пользоваться ботом
    ("user_id", "INTEGER PRIMARY KEY"),
    ("name", "TEXT DEFAULT ''"),
    ("role", "TEXT DEFAULT 'user'"),        # owner / user
    ("added_at", "TEXT DEFAULT ''"),
    ("added_by", "INTEGER"),
]
INVITE_COLUMNS = [                          # одноразовые ссылки-приглашения
    ("token", "TEXT PRIMARY KEY"),
    ("created_by", "INTEGER"),
    ("created_at", "TEXT DEFAULT ''"),
    ("expires_at", "TEXT DEFAULT ''"),
    ("used_by", "INTEGER"),
]
HEAVY_FIELDS = ("beschreibung", "de_facts")
LIST_FIELDS = ", ".join(c for c, _ in JOB_COLUMNS if c not in HEAVY_FIELDS)


def now_str() -> str:
    return datetime.now().strftime(FMT)


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def _create(con, table: str, columns: list[tuple[str, str]]) -> None:
    con.execute(f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(f'{c} {t}' for c, t in columns)})")
    have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    for col, decl in columns:
        if col not in have:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def backup(tag: str) -> str | None:
    """Копия базы рядом с ней (sqlite backup API — безопасно для открытой базы)."""
    if not os.path.exists(DB_PATH) or not os.path.getsize(DB_PATH):
        return None
    path = f"{DB_PATH}.bak-{tag}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    src, dst = sqlite3.connect(DB_PATH), sqlite3.connect(path)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    return path


def init_db() -> None:
    schema = None
    if os.path.exists(DB_PATH):
        with db() as con:
            has_meta = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
            if has_meta:
                row = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
                schema = row[0] if row else None
    if schema not in (None, SCHEMA_VERSION):
        path = backup(f"schema{schema}")
        if path:
            log.info("Резервная копия базы перед миграцией %s -> %s: %s", schema, SCHEMA_VERSION, path)
    with db() as con:
        _create(con, "jobs", JOB_COLUMNS)
        _create(con, "chats", CHAT_COLUMNS)
        con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute(
            "CREATE TABLE IF NOT EXISTS notified (chat_id INTEGER, refnr TEXT, batch INTEGER, "
            "PRIMARY KEY (chat_id, refnr))"
        )
        _create(con, "users", USER_COLUMNS)
        _create(con, "invites", INVITE_COLUMNS)
        con.execute("CREATE INDEX IF NOT EXISTS jobs_needs_parse ON jobs (needs_parse) WHERE needs_parse=1")
    now = now_str()
    with db() as con:
        if schema in (None, "1"):
            # вакансии из версии до поддержки формата v6 были без дат и мест
            con.execute("DELETE FROM jobs")
            con.execute("DELETE FROM meta WHERE key='last_check'")
        elif schema == "2":
            # уже загруженное не считаем «новым», чтобы не прислать тысячи уведомлений
            con.execute(
                "UPDATE jobs SET is_initial=1, begriffe='|' || suchbegriff || '|' WHERE begriffe=''"
            )
        elif schema in ("3", "4"):
            # в схемах 3–4 не сохранялись Zeitarbeit и зарплата — перезагрузим описания
            con.execute("UPDATE jobs SET details_status=NULL WHERE details_status='ok'")
        if schema in ("2", "3", "4", "5"):
            # схема 6: состояние загрузки отдельно от разбора. Тексты уже в базе — разбираем
            # их локально (без сети); «ok» без текста станет empty и уйдёт на перезапрос.
            # first_seen, last_seen, is_initial, подписки и история уведомлений не меняются.
            con.execute("UPDATE jobs SET fetch_state='ok', needs_parse=1 "
                        "WHERE fetch_state IS NULL AND details_status='ok'")
            con.execute("UPDATE jobs SET fetch_state='error', fetch_attempts=1, next_fetch_at=?, "
                        "needs_parse=1 WHERE fetch_state IS NULL AND details_status='fail'", (now,))
        con.execute("UPDATE chats SET notify_since=? WHERE notify_since=''", (now,))
    set_meta("schema", SCHEMA_VERSION)
    if get_meta("parser_version") != german.PARSER_VERSION:
        # новая версия разбора: всё загруженное переразбирается локально, порциями
        with db() as con:
            con.execute("UPDATE jobs SET needs_parse=1 WHERE fetch_state IS NOT NULL")
        set_meta("parser_version", german.PARSER_VERSION)


# ------------------------------------------------------------------- meta


def get_meta(key: str) -> str | None:
    with db() as con:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(key: str, value: str) -> None:
    with db() as con:
        con.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


# ------------------------------------------------------- чаты и настройки


def _load_settings(raw: str) -> dict:
    s = copy.deepcopy(DEFAULT_SETTINGS)
    stored = json.loads(raw) if raw else {}
    s.update(stored)
    if "terms" not in stored:
        s["terms"] = list(DEFAULT_TERMS)
    return s


def add_chat(chat_id: int) -> bool:
    """Подписывает чат. True, если он новый."""
    now = now_str()
    s = _load_settings("")
    with db() as con:
        cur = con.execute(
            "INSERT OR IGNORE INTO chats (chat_id, added_at, settings, notify_since) VALUES (?, ?, ?, ?)",
            (chat_id, now, json.dumps(s, ensure_ascii=False), now),
        )
    return cur.rowcount > 0


def remove_chat(chat_id: int) -> None:
    with db() as con:
        con.execute("DELETE FROM chats WHERE chat_id=?", (chat_id,))


def get_chats() -> list[dict]:
    """Подписчики, у которых есть доступ (есть в whitelist)."""
    with db() as con:
        rows = con.execute(
            "SELECT chat_id, settings, notify_since FROM chats "
            "WHERE chat_id IN (SELECT user_id FROM users)"
        ).fetchall()
    return [
        {"chat_id": r["chat_id"], "settings": _load_settings(r["settings"]), "notify_since": r["notify_since"]}
        for r in rows
    ]


def is_subscribed(chat_id: int) -> bool:
    with db() as con:
        return con.execute("SELECT 1 FROM chats WHERE chat_id=?", (chat_id,)).fetchone() is not None


def get_settings(chat_id: int) -> dict:
    with db() as con:
        row = con.execute("SELECT settings FROM chats WHERE chat_id=?", (chat_id,)).fetchone()
    return _load_settings(row["settings"] if row else "")


def save_settings(chat_id: int, settings: dict) -> None:
    with db() as con:
        con.execute(
            "UPDATE chats SET settings=? WHERE chat_id=?",
            (json.dumps(settings, ensure_ascii=False), chat_id),
        )


# ----------------------------------------------------- доступ (whitelist)


def owner_ids() -> set[int]:
    with db() as con:
        return {r[0] for r in con.execute("SELECT user_id FROM users WHERE role='owner'")}


def is_allowed(user_id: int) -> bool:
    with db() as con:
        return con.execute("SELECT 1 FROM users WHERE user_id=?", (user_id,)).fetchone() is not None


def is_owner(user_id: int) -> bool:
    return user_id in owner_ids()


def add_user(user_id: int, name: str = "", role: str = "user", added_by: int | None = None) -> None:
    """Добавляет в whitelist. Владелец остаётся владельцем, имя обновляется, если передано."""
    with db() as con:
        con.execute(
            "INSERT INTO users (user_id, name, role, added_at, added_by) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "role = CASE WHEN users.role='owner' THEN 'owner' ELSE excluded.role END, "
            "name = CASE WHEN excluded.name != '' THEN excluded.name ELSE users.name END",
            (user_id, name, role, now_str(), added_by),
        )


def set_user_name(user_id: int, name: str) -> None:
    with db() as con:
        con.execute("UPDATE users SET name=? WHERE user_id=? AND name != ?", (name, user_id, name))


def remove_user(user_id: int) -> bool:
    """Убирает из whitelist и отписывает. Владельца убрать нельзя."""
    with db() as con:
        cur = con.execute("DELETE FROM users WHERE user_id=? AND role != 'owner'", (user_id,))
        if cur.rowcount:
            con.execute("DELETE FROM chats WHERE chat_id=?", (user_id,))
        return cur.rowcount > 0


def list_users() -> list[dict]:
    with db() as con:
        rows = con.execute("SELECT * FROM users ORDER BY role='owner' DESC, added_at")
        return [dict(r) for r in rows]


def private_subscribers() -> list[int]:
    with db() as con:
        return [r[0] for r in con.execute("SELECT chat_id FROM chats WHERE chat_id > 0")]


def create_invite(created_by: int, hours: int = 24) -> str:
    token = secrets.token_urlsafe(12)
    expires = (datetime.now() + timedelta(hours=hours)).strftime(FMT)
    with db() as con:
        con.execute(
            "INSERT INTO invites (token, created_by, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, created_by, now_str(), expires),
        )
    return token


def use_invite(token: str, user_id: int) -> int | None:
    """Погашает приглашение. Возвращает ID того, кто пригласил, или None."""
    with db() as con:
        row = con.execute(
            "SELECT created_by FROM invites WHERE token=? AND used_by IS NULL AND expires_at > ?",
            (token, now_str()),
        ).fetchone()
        if not row:
            return None
        con.execute("UPDATE invites SET used_by=? WHERE token=?", (user_id, token))
        return row[0]


# --------------------------------------------------------------- вакансии


def job_count() -> int:
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]


def save_jobs(rows: list[dict], now: str, initial: bool) -> list[dict]:
    """Добавляет новые вакансии, у известных обновляет данные и last_seen. Возвращает новые."""
    new = []
    with db() as con:
        for row in rows:
            params = {"strasse": "", **row, "now": now, "tok": f"|{row['suchbegriff']}|",
                      "initial": 1 if initial else 0}
            cur = con.execute(
                "UPDATE jobs SET needs_parse = CASE WHEN titel != :titel AND fetch_state IS NOT NULL "
                "  THEN 1 ELSE needs_parse END, "
                "titel=:titel, beruf=:beruf, arbeitgeber=:arbeitgeber, plz=:plz, "
                "ort=:ort, region=:region, strasse=:strasse, eintrittsdatum=:eintrittsdatum, "
                "veroeffentlicht=:veroeffentlicht, externe_url=:externe_url, lat=:lat, lon=:lon, "
                "art=:art, last_seen=:now, begriffe = CASE "
                "  WHEN instr(begriffe, :tok) > 0 THEN begriffe "
                "  WHEN begriffe = '' THEN :tok "
                "  ELSE begriffe || :suchbegriff || '|' END "
                "WHERE refnr=:refnr",
                params,
            )
            if cur.rowcount == 0:
                con.execute(
                    "INSERT INTO jobs (refnr, titel, beruf, arbeitgeber, plz, ort, region, strasse, "
                    "eintrittsdatum, veroeffentlicht, externe_url, suchbegriff, begriffe, lat, lon, "
                    "art, is_initial, first_seen, last_seen) VALUES (:refnr, :titel, :beruf, "
                    ":arbeitgeber, :plz, :ort, :region, :strasse, :eintrittsdatum, :veroeffentlicht, "
                    ":externe_url, :suchbegriff, :tok, :lat, :lon, :art, :initial, :now, :now)",
                    params,
                )
                new.append(row)
    return new


def _active_cutoff(con) -> str:
    latest = con.execute("SELECT MAX(last_seen) FROM jobs").fetchone()[0]
    if not latest:
        return ""
    return (datetime.strptime(latest, FMT) - timedelta(hours=ACTIVE_WINDOW_HOURS)).strftime(FMT)


def active_jobs() -> list[dict]:
    """Вакансии, которые API отдавал в последних проверках (без текста описания)."""
    with db() as con:
        cutoff = _active_cutoff(con)
        rows = con.execute(f"SELECT {LIST_FIELDS} FROM jobs WHERE last_seen >= ?", (cutoff,))
        return [dict(r) for r in rows]


def jobs_by_refnrs(refnrs: list[str]) -> list[dict]:
    if not refnrs:
        return []
    with db() as con:
        marks = ",".join("?" * len(refnrs))
        rows = con.execute(f"SELECT {LIST_FIELDS} FROM jobs WHERE refnr IN ({marks})", refnrs)
        return [dict(r) for r in rows]


def job_full(refnr: str) -> dict | None:
    """Вакансия со всеми полями, включая описание и факты с цитатами."""
    with db() as con:
        row = con.execute("SELECT * FROM jobs WHERE refnr=?", (refnr,)).fetchone()
    return dict(row) if row else None


def _store_analysis(con, refnr: str, titel: str, text: str, analysis: dict) -> None:
    con.execute(
        "UPDATE jobs SET parser_version=?, input_hash=?, needs_parse=0, de_status=?, de_summary=?, "
        "de_facts=?, positive=? WHERE refnr=?",
        (german.PARSER_VERSION, german.fingerprint(titel, text), analysis["status"],
         german.dumps(german.summary(analysis)), german.dumps(analysis), analysis.get("positive") or "",
         refnr),
    )


def _later(now: str, **delta) -> str:
    return (datetime.strptime(now, FMT) + timedelta(**delta)).strftime(FMT)


def save_fetch_result(refnr: str, info: dict, now: str) -> str:
    """Ответ API получен (info["state"]: ok — есть текст, empty — текста нет).

    Зарплата, отрасль и прочие поля сохраняются и при пустом тексте. Если раньше текст
    был, а теперь пришёл пустой ответ, прошлый разбор остаётся (stale=1).
    Возвращает итоговое состояние загрузки.
    """
    with db() as con:
        row = con.execute(
            "SELECT titel, beschreibung, fetch_state, fetch_attempts FROM jobs WHERE refnr=?", (refnr,)
        ).fetchone()
        if not row:
            return ""
        fields = {
            "verguetung": info.get("verguetung") or "", "branchengruppe": info.get("branchengruppe") or "",
            "branche": info.get("branche") or "", "fluechtlinge": info.get("fluechtlinge") or 0,
            "zeitarbeit": info.get("zeitarbeit") or 0, "now": now, "refnr": refnr,
        }
        con.execute(
            "UPDATE jobs SET verguetung=:verguetung, branchengruppe=:branchengruppe, branche=:branche, "
            "fluechtlinge=:fluechtlinge, zeitarbeit=:zeitarbeit, details_at=:now, details_status='ok', "
            "fetch_error='' WHERE refnr=:refnr",
            fields,
        )
        text = info.get("beschreibung") or ""
        if info.get("state") == "ok" and text:
            con.execute("UPDATE jobs SET fetch_state='ok', fetch_attempts=0, next_fetch_at='', stale=0, "
                        "beschreibung=? WHERE refnr=?", (text, refnr))
            _store_analysis(con, refnr, row["titel"], text, german.analyze(row["titel"], text))
            return "ok"
        if row["fetch_state"] == "ok" and german.normalize(row["beschreibung"] or ""):
            con.execute("UPDATE jobs SET stale=1 WHERE refnr=?", (refnr,))
            return "ok"
        attempts = (row["fetch_attempts"] or 0) + 1 if row["fetch_state"] == "empty" else 1
        retry = _later(now, hours=EMPTY_RETRY_HOURS) if attempts < EMPTY_MAX_ATTEMPTS else ""
        con.execute("UPDATE jobs SET fetch_state='empty', fetch_attempts=?, next_fetch_at=?, beschreibung='' "
                    "WHERE refnr=?", (attempts, retry, refnr))
        _store_analysis(con, refnr, row["titel"], "", german.analyze(row["titel"], ""))
        return "empty"


def save_fetch_error(refnr: str, now: str, error: str) -> str:
    """Временная ошибка API. Повторы с паузами, потом failed («проверить вручную»).

    Удачный прошлый разбор не затирается — только помечается stale.
    """
    with db() as con:
        row = con.execute(
            "SELECT titel, beschreibung, fetch_state, fetch_attempts FROM jobs WHERE refnr=?", (refnr,)
        ).fetchone()
        if not row:
            return ""
        if row["fetch_state"] == "ok":
            con.execute("UPDATE jobs SET stale=1, fetch_error=?, details_at=? WHERE refnr=?",
                        (error[:60], now, refnr))
            return "ok"
        attempts = (row["fetch_attempts"] or 0) + 1
        if row["fetch_state"] == "empty":
            retry = _later(now, hours=EMPTY_RETRY_HOURS) if attempts < EMPTY_MAX_ATTEMPTS else ""
            con.execute("UPDATE jobs SET fetch_attempts=?, next_fetch_at=?, fetch_error=? WHERE refnr=?",
                        (attempts, retry, error[:60], refnr))
            return "empty"
        if attempts >= FETCH_MAX_ATTEMPTS:
            state, retry = "failed", ""
        else:
            state, retry = "error", _later(now, minutes=FETCH_RETRY_MIN[attempts - 1])
        con.execute(
            "UPDATE jobs SET fetch_state=?, fetch_attempts=?, next_fetch_at=?, fetch_error=?, "
            "details_status='fail', details_at=? WHERE refnr=?",
            (state, attempts, retry, error[:60], now, refnr),
        )
        # уровень из заголовка всё равно покажем: «B2 в заголовке · описание недоступно»
        _store_analysis(con, refnr, row["titel"], "", german.analyze(row["titel"], ""))
        return state


def fetch_queue(now: str) -> list[dict]:
    """Активные вакансии, которым нужно (пере)загрузить описание."""
    refresh_before = (datetime.strptime(now, FMT) - timedelta(days=REFRESH_DAYS)).strftime(FMT)
    with db() as con:
        cutoff = _active_cutoff(con)
        rows = con.execute(
            f"SELECT {LIST_FIELDS} FROM jobs WHERE last_seen >= ? AND ("
            "  fetch_state IS NULL"
            "  OR (fetch_state IN ('error', 'empty') AND next_fetch_at != '' AND next_fetch_at <= ?)"
            "  OR (fetch_state = 'ok' AND details_at < ?))",
            (cutoff, now, refresh_before),
        )
        return [dict(r) for r in rows]


def reparse_batch(limit: int = 300) -> int:
    """Локальный переразбор порцией (без сети). Порция — одна транзакция: прерывание
    откатывает только её, флаг needs_parse остаётся, и следующий запуск продолжит."""
    now = now_str()
    with db() as con:
        rows = con.execute(
            "SELECT refnr, titel, beschreibung, fetch_state FROM jobs WHERE needs_parse=1 LIMIT ?", (limit,)
        ).fetchall()
        for r in rows:
            text = r["beschreibung"] or ""
            state = r["fetch_state"]
            if state is None:
                con.execute("UPDATE jobs SET needs_parse=0 WHERE refnr=?", (r["refnr"],))
                continue
            if state == "ok" and not german.normalize(text):
                # старые версии сохраняли «ok» и без текста — это пустой ответ, перезапросим
                con.execute("UPDATE jobs SET fetch_state='empty', fetch_attempts=0, next_fetch_at=? "
                            "WHERE refnr=?", (now, r["refnr"]))
                text = ""
            elif state != "ok":
                text = ""
            _store_analysis(con, r["refnr"], r["titel"], text, german.analyze(r["titel"], text))
    return len(rows)


def reparse_pending() -> int:
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM jobs WHERE needs_parse=1").fetchone()[0]


def branch_counts(limit: int = 24) -> list[tuple[str, int]]:
    with db() as con:
        cutoff = _active_cutoff(con)
        rows = con.execute(
            "SELECT branchengruppe, COUNT(*) n FROM jobs WHERE last_seen >= ? AND branchengruppe != '' "
            "GROUP BY branchengruppe ORDER BY n DESC LIMIT ?",
            (cutoff, limit),
        )
        return [(r[0], r[1]) for r in rows]


def city_coords(name: str) -> dict | None:
    """Запасной геокодер: средние координаты вакансий в городе с таким названием."""
    with db() as con:
        row = con.execute(
            "SELECT AVG(lat), AVG(lon), COUNT(*) FROM jobs WHERE lat IS NOT NULL AND lower(ort) LIKE ?",
            (name.lower() + "%",),
        ).fetchone()
    if not row or not row[2]:
        return None
    return {"name": name, "lat": row[0], "lon": row[1]}


# ------------------------------------------------------------ уведомления


def notified_set(chat_id: int) -> set[str]:
    with db() as con:
        return {r[0] for r in con.execute("SELECT refnr FROM notified WHERE chat_id=?", (chat_id,))}


def mark_notified(chat_id: int, refnrs: list[str], batch: int) -> None:
    with db() as con:
        con.executemany(
            "INSERT OR IGNORE INTO notified (chat_id, refnr, batch) VALUES (?, ?, ?)",
            [(chat_id, r, batch) for r in refnrs],
        )


def batch_refnrs(chat_id: int, batch: int) -> list[str]:
    with db() as con:
        rows = con.execute("SELECT refnr FROM notified WHERE chat_id=? AND batch=?", (chat_id, batch))
        return [r[0] for r in rows]


# ------------------------------------------------------------- статистика


def stats() -> dict:
    with db() as con:
        cutoff = _active_cutoff(con)
        week_ago = (datetime.now() - timedelta(days=7)).strftime(FMT)
        one = lambda sql, *p: con.execute(sql, p).fetchone()[0]  # noqa: E731
        return {
            "total": one("SELECT COUNT(*) FROM jobs"),
            "active": one("SELECT COUNT(*) FROM jobs WHERE last_seen >= ?", cutoff),
            "week": one("SELECT COUNT(*) FROM jobs WHERE first_seen >= ? AND is_initial=0", week_ago),
            "with_details": one(
                "SELECT COUNT(*) FROM jobs WHERE last_seen >= ? AND fetch_state='ok'", cutoff
            ),
            "unavailable": one(
                "SELECT COUNT(*) FROM jobs WHERE last_seen >= ? AND fetch_state IN ('empty', 'error', 'failed')",
                cutoff,
            ),
            "lifetime": one(
                "SELECT AVG(julianday(last_seen) - julianday(COALESCE(NULLIF(veroeffentlicht, ''), "
                "first_seen))) FROM jobs WHERE last_seen < ?",
                cutoff,
            ),
        }
