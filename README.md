# Ausbildung-Bot

Ein Telegram-Bot, der Ausbildungsplätze aus der Jobsuche-API der Bundesagentur für Arbeit
abruft, neue Angebote meldet und zu jeder Stelle zeigt, welches Deutsch verlangt wird, ab wann
und woher der Bot das weiß. Stellen, die verbindlich ein höheres Niveau als das eigene
verlangen, werden ausgeblendet, bleiben aber in einer eigenen Liste abrufbar.

Entstanden als persönliches Projekt für die eigene Ausbildungssuche (Fachinformatiker/in,
Kaufmann/-frau für Digitalisierungsmanagement). Der Bot läuft dauerhaft auf Railway und wird
direkt aus diesem Repository deployt.

## Funktionen

- **Einstellungen direkt im Bot** (`/settings`): Berufe, Bundesländer, Städte mit Umkreis,
  Ausschlusswörter, frühester Ausbildungsbeginn, Duales Studium ein/aus,
  Zeitarbeit und private Arbeitsvermittlung ausblenden.
- **Stadtübersicht** (`/city`): alle Ausbildungsplätze einer beliebigen Stadt über alle Berufe
  hinweg, gruppiert nach Berufsfeldern, Berufen und Unternehmen, mit wählbarem Umkreis und
  Sortierung. Einen interessanten Beruf kann man von dort direkt abonnieren.
- **Stellenliste mit Blättern** (`/list`): 5 Angebote pro Seite, Navigation über Buttons.
  Über der Liste lassen sich gespeicherte Städte auswählen („nur in der Stadt“ oder „im
  Umkreis“), dazu Sortierung nach Eignung, Entfernung oder Aktualität.
- **Übersicht nach Orten**: Anzahl passender Stellen je gespeicherter Stadt und die Orte mit
  den meisten Angeboten, jeweils per Button aufrufbar.
- **Benachrichtigungen**: Neue passende Stellen kommen gesammelt in einer Nachricht statt
  als einzelne Meldungen.
- **Ausbildungsvergütung**: Ist sie in der Anzeige angegeben, zeigt die Stellenkarte die
  Vergütung im ersten Ausbildungsjahr.
- **Ort auf der Karte**: Der Ort in jeder Stellenkarte („📍“) ist ein Link zu Google Maps —
  genau auf die Koordinaten aus der Anzeige, ohne Koordinaten per Adresssuche (Straße, PLZ,
  Ort). So sieht man sofort, in welchem Stadtteil der Betrieb liegt.
- **Bewertung nach Anforderungen**: Der Bot lädt die Stellenbeschreibung jeder passenden
  Stelle, wertet Titel und Beschreibung aus und vergibt einen Rang A–D für das eigene
  Sprachniveau (siehe unten). Unter jeder Liste erklärt „❔ N“, warum eine Stelle diesen
  Rang hat — mit dem Originalsatz aus der Anzeige und seiner Quelle.
- **Historie**: Jede Stelle wird mit erstem und letztem Sichtungsdatum gespeichert, daraus
  ergeben sich Statistiken wie die durchschnittliche Laufzeit von Angeboten (`/stats`).

## Erkennung der Deutschanforderungen

Die Beschreibungen sind Freitext. `german.py` ist eine reine Funktion (ohne Telegram, Netz,
Datenbank und ohne das Niveau des Nutzers): Sie liest Titel und Beschreibung und liefert
**Fakten mit Belegzitat** — Sprache, Niveau, Rolle (verpflichtend, ausreichend, erwünscht,
nicht erforderlich, Kursangebot), Zeitpunkt (bei Bewerbung / bis Ausbildungsbeginn),
mündlich/schriftlich, Bedingungen, Alternativen („Deutsch C1 oder Englisch B2“) und
Zertifikatshinweise.

- HTML, Entitäten, geschützte Leerzeichen, weiche Trennstriche und Gedankenstriche werden
  normalisiert; Absätze, Listenpunkte und Tabellenzellen bleiben als Grenzen erhalten, damit
  „Englisch“ aus dem Nachbarpunkt kein Niveau „stiehlt“.
- Eine direkte Zuordnung („Deutsch: B2“, „B2-Deutschkenntnisse“) schlägt bloße Nähe.
  „jeweils“, gemeinsame Zusätze und „oder“ werden berücksichtigt.
- Führerscheinklassen, Gebäudenummern, „B2B“, Firmennamen und Schulnoten („gute Note in
  Deutsch“) gelten nicht als Sprachniveau.
- Spannen und Zusätze bleiben wörtlich erhalten („B1–B2“, „B2.1 / B2+“).
- Formulierungen ohne GER-Niveau („sehr gute Deutschkenntnisse“, „verhandlungssicher“,
  „Muttersprache“) erhalten **kein** künstliches C1/C2, sondern bleiben Wortlaut.
- Widersprüche zwischen Titel und Beschreibung werden mit beiden Zitaten gemeldet.

`matching.assess()` vergleicht diese Fakten mit dem eingestellten Niveau (A1–C2). Der Rang
bewertet nur die sprachliche Passung, nicht die Chancen auf den Platz:

| Rang | Bedeutung | Beispiel bei Niveau B2 |
|---|---|---|
| 🟢 A | verbindliches Mindestniveau erfüllt oder Deutsch ausdrücklich nicht nötig | „Deutsch mindestens B2, idealerweise C1“ |
| 🔵 B | nur Wunsch oder übliche Formulierung ohne Niveau | „Deutsch C1 wäre von Vorteil“, „Deutschkenntnisse in Wort und Schrift“ |
| 🟡 C | bitte prüfen: keine Daten, Widerspruch, starke Formulierung, Bedingung, Alternative, späteres höheres Niveau | „sehr gute Deutschkenntnisse“, „Deutsch C1 oder Englisch B2“ |
| 🔴 D | verbindlich, bedingungslos, jetzt geltend und höher als das eigene Niveau | „Deutsch C1 erforderlich“ |

Normale Liste und Benachrichtigungen blenden nur D aus; diese Stellen stehen unter
„🔴 Выше моего уровня“. `/city` zeigt alle Ränge. Sortierung „nach Eignung“: A → B → C → D,
innerhalb von C erst gefundene Anforderungen, dann „gelesen ohne Angabe“, dann „noch nicht
geladen“; danach Boni (Sprachkurs, internationale Bewerber, frische Anzeige), Datum, refnr.

**Bewusste Änderung gegenüber früher:** „verhandlungssicher“ und „Muttersprache“ wurden
früher als C1/C2 gewertet und ausgeblendet. Jetzt sind starke Formulierungen ohne Niveau
standardmäßig sichtbar (Rang C). Die Einstellung „sehr gute / fließend ausblenden“ blendet sie
wie bisher aus, wenn das eigene Niveau unter C1 liegt. „Ohne Angabe ausblenden“ wirkt nur auf
erfolgreich gelesene Beschreibungen ohne jede Deutschanforderung — nie auf Ladefehler.

Ladezustand und Textinhalt werden getrennt geführt (`fetch_state`: noch nicht geladen, ok,
Antwort ohne Text, vorübergehender Fehler, endgültig fehlgeschlagen). Ein Ladefehler wird nie
als „keine Anforderung“ angezeigt; vorübergehende Fehler werden mit Pausen wiederholt, danach
erscheint „manuell prüfen“.

Hinweise wie „Sprachkurs“, „Deutschkurs“ oder „internationale Bewerber“ werden erkannt und
verbessern die Sortierung, senken aber nie die verlangte Schwelle.

## Zugriffsschutz

Der Bot ist nicht öffentlich: Nutzen dürfen ihn nur Personen auf einer Whitelist
(Telegram-ID).

- Der Inhaber wird über die Variable `OWNER_ID` festgelegt. Ist sie nicht gesetzt, wird der
  einzige bestehende Abonnent Inhaber, ansonsten erscheint beim Start ein einmaliger Code im
  Log, der mit `/claim <Code>` eingelöst wird.
- Weitere Personen lädt der Inhaber per Einmal-Link ein (`/invite`, 24 Stunden gültig) oder
  fügt sie per ID hinzu (`/allow <ID>`).
- Unbekannte Nutzer erhalten keinen Zugriff; der Inhaber bekommt eine Anfrage mit den Buttons
  „Zulassen / Ablehnen“.
- Der Bot reagiert nur in privaten Chats.

## Befehle

| Befehl | Funktion |
|---|---|
| `/start` | Abonnieren |
| `/list` | Passende Stellen anzeigen |
| `/city` | Alle Ausbildungsplätze in einer Stadt nach Berufsfeldern, Berufen und Unternehmen |
| `/settings` | Suchfilter einstellen |
| `/check` | Sofort nach neuen Stellen suchen |
| `/stats` | Statistik: Ladezustand, Art der Deutschangabe, Ränge, Ausblendungen je Grund, Top-Orte und -Arbeitgeber |
| `/stop` | Abo beenden |
| `/users`, `/invite`, `/allow`, `/deny` | Zugriffsverwaltung (nur Inhaber) |
| `/diag <refnr>` | Diagnose der Auswertung einer Stelle aus der Datenbank (nur Inhaber) |

## Architektur

| Datei | Inhalt |
|---|---|
| `bot.py` | Telegram-Oberfläche, Zugriffsschutz, Zeitplanung, Benachrichtigungen |
| `explore.py` | Stadtübersicht: Abfrage nach Ort, Gruppierung, Zwischenspeicher |
| `ui.py` | Gemeinsame Darstellung (Buttons, Stellenkarte, „Warum dieser Rang?“) |
| `api.py` | Anfragen an die Jobsuche-API (Suche, Stellendetails) und Geokodierung von Städten |
| `german.py` | Reine Auswertung der Deutschanforderungen: Fakten mit Belegzitaten |
| `matching.py` | Filter, Rang A–D für das eigene Niveau, Sortierung, Statistik |
| `db.py` | SQLite: Stellen, Ladezustand und Auswertung, Nutzer, Einladungen, Benachrichtigungen, Migrationen |
| `diagnose.py` | Lokale Diagnose per refnr, Fixture oder Text |
| `config.py` | Konfiguration über Umgebungsvariablen |
| `tests/` | Unit-Tests mit `pytest` |

Ablauf:

1. Alle `CHECK_INTERVAL_HOURS` Stunden ruft der Bot die Angebote (`angebotsart=4`: Ausbildung
   und Duales Studium) für alle Berufe der Nutzer deutschlandweit ab und speichert sie in
   SQLite. Geografische und sonstige Filter werden lokal angewendet.
2. Im Hintergrund lädt er die Stellenbeschreibungen in Paketen (`ENRICH_BATCH` alle
   `ENRICH_INTERVAL_MIN` Minuten): neue Stellen zuerst, dann Wiederholungen nach Fehlern,
   zuletzt die Auffrischung länger bekannter Stellen (`REFRESH_DAYS`). Ein fehlgeschlagenes
   Auffrischen überschreibt nie die letzte gute Auswertung.
3. Neue Stellen, die zu den Filtern eines Nutzers passen, werden ihm als Liste geschickt —
   erst wenn ihre Beschreibung geladen ist (oder alle Versuche erschöpft sind), und als
   gesendet markiert erst nach erfolgreicher Zustellung.

Die Stadtübersicht fragt die API live nach Ort und Umkreis ab, ohne Berufsfilter. Die
Berufsfelder stammen aus den Facetten der API-Antwort, Berufe und Unternehmen werden aus den
geladenen Stellen gezählt. Ergebnisse werden einige Stunden im Speicher gehalten;
Deutschanforderungen und Vergütung werden nur für die gerade angezeigten Stellen nachgeladen.

Die API liefert je nach Endpunkt unterschiedliche Formate (v4 und v6). `api.py` probiert die
bekannten Endpunkte der Reihe nach durch, merkt sich den funktionierenden und normalisiert
beide Formate. Datenbankänderungen laufen über versionierte Migrationen beim Start, sodass
Updates die bestehenden Daten und Einstellungen erhalten.

### Migration auf Schema 6

Beim ersten Start legt der Bot neben der Datenbank eine Sicherung an
(`jobs.db.bak-schema5-<Datum>`). Bereits gespeicherte Beschreibungen werden lokal und in
kleinen, wiederaufnehmbaren Paketen neu ausgewertet (ohne Netzabfragen); frühere künstliche
C1/C2-Werte gelten nicht als bestätigt. Leere Beschreibungen kommen in eine begrenzte
Wiederholungsschlange. Erstsichtung, letzte Sichtung, Abos und Benachrichtigungshistorie
bleiben unverändert, und alte Stellen werden nicht erneut gemeldet. Eine neue Parser-Version
(`german.PARSER_VERSION`) löst denselben lokalen Neuauswertungslauf aus.

Rückweg: Den vorherigen Commit deployen. Die alte Version läuft mit der neuen Datenbank
weiter (neue Spalten ignoriert sie, `details_status` wird weiter gepflegt); für Stellen, die
erst nach der Migration ausgewertet wurden, zeigt sie dann allerdings „nicht angegeben“. Für
den exakten Vorzustand die Sicherungsdatei auf dem Volume zurück nach `jobs.db` kopieren
(bei gestopptem Dienst).

### Diagnose

```
python diagnose.py --text "Deutsch mindestens B2, idealerweise C1" --level B1
python diagnose.py --fixture detail.json        # Antwort von /jobdetails oder {"titel", "beschreibung"}
python diagnose.py --refnr 10000-1234567890-S   # aus der lokalen Datenbank
```

Ausgegeben werden gewählte Felder, Ladezustand, Textstellen, Regel und Begründung — keine
vollständigen API-Antworten, Tokens oder Kontaktdaten.

## Technologien

- Python 3.13, `python-telegram-bot` 21 (asyncio, JobQueue), `httpx`
- SQLite
- Jobsuche-API der Bundesagentur für Arbeit (inoffiziell, dokumentiert von
  [bundesAPI/jobsuche-api](https://github.com/bundesAPI/jobsuche-api))
- OpenStreetMap Nominatim für die Koordinaten von Städten
- `pytest`
- Railway (Deployment aus GitHub, persistentes Volume für die Datenbank)

## Tests

Die Tests decken die fachlich kritischen Teile ab:

- **28 Kontrollfälle** (`tests/test_german.py`): Fakten, Kurzanzeige und Sichtbarkeit,
  z. B. Wunsch vs. Pflicht, Kursangebot, Spannen, Bedingungen, Alternativen, Führerschein
  „Klasse C1“, Schulnoten, Widerspruch Titel/Beschreibung. Jedes erkannte Niveau muss durch
  ein Zitat belegt sein.
- **Laden der Details** (`tests/test_fetch.py`, gemockte API): vier mögliche Felder, leeres
  erstes Feld, Antwort nur mit Vergütung, Fehler und Wiederholung, keine „nicht angegeben“
  bei Ladefehlern.
- **Migration** (`tests/test_storage.py`): Datenbank im alten Schema, doppelte Migration,
  unterbrochene Neuauswertung, keine Netzabfragen für vorhandene Texte, Titeländerung,
  keine Benachrichtigungsflut.
- **Ende-zu-Ende** (`tests/test_e2e.py`): zwei Nutzer mit B1/C1 und verlangtem B2 → D/A
  gleichermaßen in `/list`, `/city`, `/stats` und Benachrichtigungen; „Warum dieser Rang?“
  mit Rückkehr auf dieselbe Seite; Telegram-Fehler mit Wiederholung; Nachrichtenlänge und
  Größe der Button-Daten.
- **Filter, API-Daten, Zugriffsschutz** wie bisher.

Alle Beispieltexte sind synthetisch; die Tests prüfen das Verhalten der Regeln, nicht die
Trefferquote auf echten Anzeigen.

```
pip install -r requirements-dev.txt
pytest
```

## Lokale Installation

Voraussetzung: Python 3.10 oder neuer und ein Bot-Token von [@BotFather](https://t.me/BotFather).

```
pip install -r requirements.txt
cp .env.example .env   # BOT_TOKEN eintragen
python bot.py
```

Wichtige Umgebungsvariablen (vollständig in `.env.example`):

| Variable | Bedeutung |
|---|---|
| `BOT_TOKEN` | Token des Telegram-Bots |
| `OWNER_ID` | Telegram-ID des Inhabers (optional) |
| `SEARCH_TERMS` | Standardberufe für neue Nutzer, getrennt durch `;` |
| `CHECK_INTERVAL_HOURS` | Abstand zwischen den Abrufen in Stunden (Standard: 6) |
| `ENRICH_BATCH`, `ENRICH_INTERVAL_MIN` | Paketgröße und Intervall für Stellenbeschreibungen |
| `FETCH_RETRY_MIN` | Pausen zwischen Wiederholungen nach Ladefehlern in Minuten (Standard: `10;30;120`) |
| `REFRESH_DAYS` | Nach wie vielen Tagen bekannte Beschreibungen aufgefrischt werden (Standard: 14) |

## Deployment auf Railway

- Railway baut den Dienst bei jedem Push auf `main` aus diesem Repository neu.
- Umgebungsvariablen werden im Dienst unter **Variables** gesetzt; die Suchfilter stellt jeder
  Nutzer im Bot selbst ein.
- Die Datenbank `jobs.db` liegt auf einem Volume unter `/data` und bleibt bei Redeploys
  erhalten.

## Hinweise

- Die Jobsuche-API ist nicht offiziell veröffentlicht; Endpunkte und Formate können sich
  ändern. Der Bot fragt sie in moderatem Tempo ab.
- Die Oberfläche des Bots ist derzeit auf Russisch.
