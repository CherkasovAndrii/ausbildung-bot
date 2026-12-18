"""Ссылка на Google Maps в карточке вакансии и на экране «Почему такой ранг»."""

from urllib.parse import parse_qs, urlparse

import api
import db
import ui
from conftest import job, settings, api_row
import matching


def query_of(url):
    parsed = urlparse(url)
    assert (parsed.scheme, parsed.netloc, parsed.path) == ("https", "www.google.com", "/maps/search/")
    params = parse_qs(parsed.query)
    assert params["api"] == ["1"]
    return params["query"][0]


def test_maps_url_uses_coordinates_when_present():
    assert query_of(ui.maps_url(job(lat=51.7563108, lon=14.3328679))) == "51.756311,14.332868"


def test_maps_url_falls_back_to_address():
    q = query_of(ui.maps_url(job(lat=None, lon=None, strasse="Karl-Marx-Straße 1", plz="03046",
                                 ort="Cottbus", region="Brandenburg")))
    assert q == "Karl-Marx-Straße 1, 03046 Cottbus, Brandenburg, Deutschland"
    q = query_of(ui.maps_url(job(lat=None, lon=None, plz="15230", ort="Frankfurt (Oder) & Umgebung", region="")))
    assert q == "15230 Frankfurt (Oder) & Umgebung, Deutschland"       # «&» закодирован и не ломает ссылку


def test_maps_url_none_without_any_place():
    assert ui.maps_url(job(lat=None, lon=None, plz="", ort="", region="", strasse="")) is None


def test_card_location_is_a_maps_link():
    a = matching.assess(job(text="Deutsch B2 erforderlich"), settings())
    card = ui.format_item(1, job(text="Deutsch B2 erforderlich", strasse="Hauptstraße 5"), [], a)
    assert '📍 <a href="https://www.google.com/maps/search/?api=1&amp;query=51.760000,14.330000">' \
           'Hauptstraße 5, 03046 Cottbus (Brandenburg)</a>' in card
    plain = ui.format_item(1, job(lat=None, lon=None, plz="", ort="", region=""), [])
    assert "📍" not in plain and "google.com/maps" not in plain


def test_rank_details_have_map_button():
    j = job(text="Deutsch B2 erforderlich")
    a = matching.assess(j, settings())
    _, kb = ui.rank_details(j, a, None, "B2", "pg:a::s:0")
    urls = [b.url for b in kb.inline_keyboard[0]]
    assert urls[1].startswith("https://www.google.com/maps/search/?api=1&query=")


def test_street_is_stored_and_optional(tmp_db):
    row = api.normalize({"refnr": "s1", "titel": "Ausbildung", "arbeitsort": {
        "plz": "3046", "ort": "Cottbus", "strasse": "Hauptstraße", "hausnummer": "5", "koordinaten": {"lat": 51.7, "lon": 14.3}}}, "X")
    assert (row["plz"], row["strasse"], row["lat"]) == ("03046", "Hauptstraße 5", 51.7)
    db.save_jobs([row, api_row("s2")], db.now_str(), initial=False)        # у s2 улицы нет вовсе
    jobs = {j["refnr"]: j for j in db.jobs_by_refnrs(["s1", "s2"])}
    assert (jobs["s1"]["strasse"], jobs["s2"]["strasse"]) == ("Hauptstraße 5", "")
