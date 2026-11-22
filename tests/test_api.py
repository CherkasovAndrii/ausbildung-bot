import api
import explore


def test_euro_parsing():
    assert api._euro(1100) == "1100"
    assert api._euro("1.250,00 €") == "1250"
    assert api._euro(None) == "" and api._euro(0) == ""


def test_facet_counts():
    facets = {"berufsfeld": {"counts": {"Informatik": 12, "Handel": 3}, "maxCount": 15}}
    assert api.facet_counts(facets, "berufsfeld") == {"Informatik": 12, "Handel": 3}
    assert api.facet_counts({}, "berufsfeld") == {}


def test_normalize_v6_item():
    item = {"stellenangebotsTitel": "Fachinformatiker*in", "hauptberuf": "Fachinformatiker/in - Systemintegration",
            "firma": "ACME GmbH", "referenznummer": "10001-1-S", "eintrittszeitraum": {"von": "2027-08-01"},
            "stellenlokationen": [{"adresse": {"plz": "99425", "ort": "Weimar, Thüringen", "region": "THUERINGEN"},
                                   "breite": 50.97, "laenge": 11.33}],
            "veroeffentlichungszeitraum": {"von": "2026-11-11"}}
    row = api.normalize(item, "")
    assert (row["refnr"], row["arbeitgeber"], row["region"]) == ("10001-1-S", "ACME GmbH", "Thüringen")
    assert (row["eintrittsdatum"], row["veroeffentlicht"], row["lat"]) == ("2027-08-01", "2026-11-11", 50.97)


def test_group_list_by_profession_and_company():
    entry = {"facets": {"berufsfeld": {"counts": {"Informatik": 2}}}, "rows": [
        {"beruf": "FISI", "arbeitgeber": "A"}, {"beruf": "FISI", "arbeitgeber": "B"}, {"beruf": "FIAE", "arbeitgeber": "A"}]}
    assert explore.group_list(entry, "pr") == [("FISI", 2), ("FIAE", 1)]
    assert explore.group_list(entry, "ag") == [("A", 2), ("B", 1)]
    assert explore.group_list(entry, "bf") == [("Informatik", 2)]
