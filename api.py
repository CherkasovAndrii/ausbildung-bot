"""Работа с Jobsuche API Bundesagentur für Arbeit и геокодером для городов."""

import asyncio
import base64
import json
import logging
import re

import httpx

import german
from config import MAX_PAGES

log = logging.getLogger("ausbildung-bot")

API_BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
HEADERS = {"X-API-Key": "jobboerse-jobsuche", "User-Agent": "ausbildung-bot/2.0"}

# Эндпоинты в порядке предпочтения; первый рабочий переезжает в начало списка.
SEARCH_URLS = [
    f"{API_BASE}/pc/v6/jobs",
    f"{API_BASE}/pc/v4/app/jobs",
    f"{API_BASE}/pc/v4/jobs",
]
DETAIL_URLS = [
    f"{API_BASE}/pc/v4/jobdetails/{{code}}",
    f"{API_BASE}/pc/v3/jobdetails/{{code}}",
    f"{API_BASE}/pc/v6/jobdetails/{{code}}",
]
ANGEBOTSART_AUSBILDUNG = 4  # Ausbildung / Duales Studium
PAGE_SIZE = 100

_logged_samples: set[str] = set()
DETAIL_KEYS: set[str] = set()  # все поля, встреченные в описаниях (для диагностики)


class ApiError(Exception):
    """Все известные эндпоинты ответили 403/404."""


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(headers=HEADERS, timeout=30)


async def _get(http: httpx.AsyncClient, urls: list[str], params=None, code=None):
    """GET по первому рабочему адресу из urls.

    403/404 -> пробует следующий адрес; сетевые ошибки и 5xx повторяет до трёх раз.
    Возвращает JSON или None, если все адреса ответили 403/404.
    """
    network_error: Exception | None = None
    for url in list(urls):
        full = url.format(code=code) if code else url
        for attempt in range(3):
            try:
                resp = await http.get(full, params=params)
                if resp.status_code in (403, 404):
                    log.debug("%s -> %s", full, resp.status_code)
                    break  # к следующему адресу
                resp.raise_for_status()
                data = resp.json()
                if url != urls[0]:
                    urls.remove(url)
                    urls.insert(0, url)
                    log.info("Рабочий эндпоинт: %s", url)
                return data
            except (httpx.TransportError, httpx.HTTPStatusError, ValueError) as err:
                network_error = err
                if attempt < 2:
                    await asyncio.sleep(2 * (attempt + 1))
    if network_error:
        raise network_error
    return None


# ------------------------------------------------------------ разбор полей


def _first(item: dict, *keys: str):
    """Первое непустое поле из списка возможных названий (v4 и v6 называют их по-разному)."""
    for key in keys:
        if item.get(key):
            return item[key]
    return None


def _text(value) -> str:
    """Строка из значения, которое бывает str, dict или list."""
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = _first(value, "bezeichnung", "name", "titel", "kurzBezeichnung") or ""
    return str(value or "").strip()


def _datum(value) -> str:
    """Дата ГГГГ-ММ-ДД из строки или из периода вида {"von": "..."} (v6)."""
    if isinstance(value, dict):
        value = value.get("von") or ""
    return str(value or "")[:10]


def region_name(value: str) -> str:
    """THUERINGEN / BADEN_WUERTTEMBERG (v6) -> Thüringen / Baden-Württemberg."""
    if not value.isupper():
        return value
    name = value.replace("_", "-").title()
    return name.replace("Wuerttemberg", "Württemberg").replace("Thueringen", "Thüringen")


def _sample(kind: str, data: dict) -> None:
    """Один раз за запуск пишет в лог названия полей и их типы — без значений:
    в ответах бывают контакты, целиком их не логируем."""
    if kind not in _logged_samples:
        _logged_samples.add(kind)
        shape = {k: type(v).__name__ for k, v in data.items()} if isinstance(data, dict) else type(data).__name__
        log.info("Поля %s: %s", kind, json.dumps(shape, ensure_ascii=False)[:2000])


def normalize(item: dict, term: str) -> dict | None:
    """Вакансия из результатов поиска (v4 или v6) -> строка для таблицы jobs."""
    _sample("вакансии", item)
    refnr = _text(_first(item, "refnr", "referenznummer"))
    if not refnr:
        return None
    loc = _first(item, "arbeitsort", "arbeitsorte", "stellenlokationen") or {}
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    if not isinstance(loc, dict):
        loc = {"ort": str(loc)}
    coords = loc.get("koordinaten") or {}
    lat = loc.get("breite") or coords.get("lat")
    lon = loc.get("laenge") or coords.get("lon")
    addr = loc["adresse"] if isinstance(loc.get("adresse"), dict) else loc
    _sample("адреса", addr)
    return {
        "refnr": refnr,
        "titel": _text(_first(item, "titel", "stellenangebotsTitel", "stellenbezeichnung")),
        "beruf": _text(_first(item, "beruf", "hauptberuf", "berufsbezeichnung")),
        "arbeitgeber": _text(_first(item, "arbeitgeber", "arbeitgeberName", "firma", "unternehmen")),
        "plz": str(addr["plz"]).zfill(5) if addr.get("plz") else "",
        "ort": _text(addr.get("ort")),
        "region": region_name(_text(addr.get("region"))),
        # в ответе v6: strasse и hausnummer отдельно; бывают не у всех вакансий
        "strasse": " ".join(x for x in (_text(addr.get("strasse")), _text(addr.get("hausnummer"))) if x),
        "eintrittsdatum": _datum(_first(item, "eintrittsdatum", "eintrittszeitraum")),
        "veroeffentlicht": _datum(_first(
            item, "aktuelleVeroeffentlichungsdatum", "veroeffentlichungszeitraum",
            "datumErsteVeroeffentlichung", "ersteVeroeffentlichungsdatum",
        )),
        "externe_url": _text(_first(item, "externeUrl", "externeURL")),
        "lat": float(lat) if lat else None,
        "lon": float(lon) if lon else None,
        "art": _text(_first(item, "ausbildungsart", "stellenangebotsart")),
        "suchbegriff": term,
    }


# ------------------------------------------------------------------ поиск


async def fetch_term(http: httpx.AsyncClient, term: str) -> list[dict]:
    """Все вакансии Ausbildung по одной профессии по всей Германии."""
    rows: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        params = {"angebotsart": ANGEBOTSART_AUSBILDUNG, "was": term, "page": page, "size": PAGE_SIZE}
        data = await _get(http, SEARCH_URLS, params=params)
        if data is None:
            raise ApiError("все эндпоинты поиска ответили 403/404")
        items = data.get("stellenangebote") or data.get("ergebnisliste") or []
        if data.get("facetten"):
            _sample("фасетов поиска", data["facetten"])
        rows += [r for r in (normalize(i, term) for i in items) if r]
        total = int(data.get("maxErgebnisse") or 0)
        if len(items) < PAGE_SIZE or (total and page * PAGE_SIZE >= total):
            break
        await asyncio.sleep(0.5)
    return rows


async def search_city(http: httpx.AsyncClient, wo: str, umkreis: int, berufsfeld: str = "",
                      max_pages: int = 15) -> dict:
    """Все места Ausbildung в городе (по всем профессиям): строки, всего, фасеты."""
    rows: list[dict] = []
    total, facets = 0, {}
    for page in range(1, max_pages + 1):
        params = {"angebotsart": ANGEBOTSART_AUSBILDUNG, "wo": wo, "umkreis": umkreis,
                  "page": page, "size": PAGE_SIZE}
        if berufsfeld:
            params["berufsfeld"] = berufsfeld
        data = await _get(http, SEARCH_URLS, params=params)
        if data is None:
            raise ApiError("все эндпоинты поиска ответили 403/404")
        items = data.get("stellenangebote") or data.get("ergebnisliste") or []
        if page == 1:
            total = int(data.get("maxErgebnisse") or 0)
            facets = data.get("facetten") or {}
        rows += [r for r in (normalize(i, "") for i in items) if r]
        if len(items) < PAGE_SIZE or page * PAGE_SIZE >= total:
            break
        await asyncio.sleep(0.3)
    return {"rows": rows, "total": total, "facets": facets}


def facet_counts(facets: dict, name: str) -> dict[str, int]:
    """Счётчики фасета: {"Informatik": 12, ...}."""
    counts = (facets.get(name) or {}).get("counts") or {}
    return {str(k): int(v) for k, v in counts.items() if str(v).isdigit()}


def _euro(value) -> str:
    """1100 / '1.100,00' / '1100 €' -> '1100'"""
    if isinstance(value, (int, float)):
        return str(int(value)) if value > 0 else ""
    m = re.search(r"\d[\d.\s]*", str(value or ""))
    return re.sub(r"\D", "", m.group(0)) if m else ""


# ------------------------------------------------------------------ детали


DESCRIPTION_KEYS = ("stellenangebotsBeschreibung", "stellenbeschreibung", "beschreibung",
                    "stellenangebotsbeschreibung")


def description_of(data: dict) -> tuple[str, list[str]]:
    """Текст описания из ответа деталей: (текст, использованные поля).

    Поля проверяются по содержимому после очистки: пробелы и пустой HTML в первом поле
    не мешают прочитать следующее. Одинаковые блоки не дублируются. Берутся только
    строки — произвольный JSON в текст не превращается.
    """
    blocks, keys, seen = [], [], set()
    for key in DESCRIPTION_KEYS:
        value = data.get(key)
        if not isinstance(value, str):
            continue
        clean = german.normalize(value)
        if not clean or clean in seen:
            continue
        seen.add(clean)
        blocks.append(value.strip())
        keys.append(key)
    return "\n\n".join(blocks), keys


def parse_details(data: dict) -> dict:
    """Ответ /jobdetails -> поля для таблицы jobs. state: ok — текст есть, empty — нет."""
    text, keys = description_of(data)
    pay = [_euro(data.get(f"ausbildungsverguetungJahr{y}")) for y in range(1, 5)]
    return {
        "state": "ok" if text else "empty",
        "beschreibung": text,
        "source_keys": keys,
        "verguetung": "/".join(p for p in pay if p),  # «1100/1200/1300» по годам
        "branchengruppe": _text(_first(data, "branchengruppe", "branchenGruppe", "wirtschaftszweig")),
        "branche": _text(_first(data, "branche", "branchenbezeichnung")),
        "fluechtlinge": 1 if data.get("fuerFluechtlingeGeeignet") else 0,
        "zeitarbeit": 1 if data.get("istArbeitnehmerUeberlassung") or data.get("istPrivateArbeitsvermittlung") else 0,
    }


async def fetch_details(http: httpx.AsyncClient, refnr: str) -> dict | None:
    """Детали вакансии (см. parse_details). None — все адреса ответили 403/404;
    сетевые ошибки и 5xx — исключение httpx.HTTPError (это временные сбои)."""
    code = base64.b64encode(refnr.encode()).decode()
    data = await _get(http, DETAIL_URLS, code=code)
    if not isinstance(data, dict) or not data:
        return None
    _sample("деталей", data)
    DETAIL_KEYS.update(data)
    return parse_details(data)


# --------------------------------------------------------------- геокодер


async def geocode(query: str) -> dict | None:
    """Координаты города в Германии через OpenStreetMap Nominatim."""
    headers = {"User-Agent": "ausbildung-bot/2.0 (Telegram bot, github.com/CherkasovAndrii/ausbildung-bot)"}
    params = {"q": query, "countrycodes": "de", "format": "jsonv2", "limit": 1, "accept-language": "de"}
    async with httpx.AsyncClient(headers=headers, timeout=15) as http:
        resp = await http.get("https://nominatim.openstreetmap.org/search", params=params)
        resp.raise_for_status()
        data = resp.json()
    if not data:
        return None
    hit = data[0]
    return {"name": hit.get("name") or query, "lat": float(hit["lat"]), "lon": float(hit["lon"])}
