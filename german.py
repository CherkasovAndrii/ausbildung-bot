"""Требования к немецкому языку в тексте вакансии.

Чистые функции: без Telegram, сети, SQLite и без уровня пользователя.

    analyze(titel, beschreibung) -> {
        "coverage": "full" | "partial",       # partial — описания нет, разобран только заголовок
        "status": "found" | "not_found" | "conflict",
        "facts": [{"language": "de", "level": "B2", "role": "required", "operator": "gte",
                   "source": "beschreibung", "evidence_id": 0, ...}],
        "evidence": [{"source": "beschreibung", "quote": "Deutsch mindestens B2, idealerweise C1"}],
        "required_level": "B2", "preferred_level": "C1", ...
    }

Роли фактов: required — обязательно; sufficient — «B2 reicht aus»; preferred — пожелание;
not_required — «не требуется» (без уровня — немецкий вообще, с уровнем — только этот порог);
unclear — уровень указан, обязательность нет; offer — курс от работодателя; note — про
сертификат. Уровни CEFR берутся только из текста; словесные формулировки
(«sehr gute Deutschkenntnisse») остаются без уровня (level=None, verbal=strong/normal/basic).
Решение «подходит ли мне» принимает matching.assess() по уровню из настроек.
"""

import hashlib
import html
import json
import re

PARSER_VERSION = "g1"
LEVELS = ["A1", "A2", "B1", "B2", "C1", "C2"]

# ============================================================ нормализация

_BLOCK_TAG = re.compile(
    r"<\s*/?\s*(?:p|div|li|ul|ol|tr|table|thead|tbody|h[1-6]|section|article|dd|dt|dl|"
    r"blockquote|header|footer|hr)\b[^<>]{0,300}>|<\s*br\s*/?\s*>",
    re.I,
)
_CELL_TAG = re.compile(r"<\s*t[dh]\b[^<>]{0,300}>", re.I)
_ANY_TAG = re.compile(r"<\s*/?\s*[a-zA-Z][^<>]{0,300}>")
_INVISIBLE = re.compile("[\u00ad\u200b\u200c\u200d\u2060\ufeff]")
_SPACES = re.compile("[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000\t\r\f\v]")
_HYPHENS = re.compile("[\u2010\u2011]")
_DASHES = re.compile("[\u2012-\u2015\u2212\ufe58\ufe63\uff0d]")


def normalize(text) -> str:
    """HTML и типографика -> обычный текст. Границы абзацев, пунктов и ячеек — переводы строк."""
    if not isinstance(text, str) or not text:
        return ""
    t = text
    for _ in range(2):  # бывает дважды экранированный HTML: &amp;nbsp;
        u = html.unescape(t)
        if u == t:
            break
        t = u
    t = t.replace("\u2028", "\n").replace("\u2029", "\n")
    t = _BLOCK_TAG.sub("\n", t)
    t = _CELL_TAG.sub(" : ", t)
    t = _ANY_TAG.sub(" ", t)
    t = _INVISIBLE.sub("", t)
    t = _SPACES.sub(" ", t)
    t = _HYPHENS.sub("-", t)
    t = _DASHES.sub("–", t)
    lines = (re.sub(r" {2,}", " ", line).strip() for line in t.split("\n"))
    return "\n".join(line for line in lines if line)


def _lower(text: str) -> str:
    """Нижний регистр той же длины (позиции совпадают с исходным текстом)."""
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text)


def fingerprint(titel: str, beschreibung: str) -> str:
    raw = f"{titel or ''}\x00{beschreibung or ''}".encode("utf-8", "replace")
    return hashlib.sha1(raw).hexdigest()[:16]


# ================================================================ разбиение

_ABBR = {
    "mind", "min", "max", "ca", "bzw", "ggf", "ggfs", "evtl", "inkl", "zzgl", "usw", "etc", "nr",
    "kl", "str", "tel", "vgl", "bspw", "dt", "engl", "gem", "lt", "sog", "insb", "allg", "mtl",
    "std", "abs", "ausb", "bzgl", "dipl", "ing", "kfm", "techn", "fa", "hr", "fr", "mio", "tsd",
    "co", "ff", "jh", "uvm", "od", "zt", "zb", "ua", "dh", "sa", "so", "mo", "di", "mi", "do",
}
_BULLET_SPLIT = re.compile(r"\s+[·•▪●◦■□✓✔➢►▶|]\s+")
_SENT_END = re.compile(r"([.!?;])\s+")
_EDGE = " \t·•▪●◦■□✓✔➢►▶|*->–:,"


def _pieces(line: str, base: int):
    """Пункты и предложения строки: [(start, end)] в координатах всего текста."""
    chunks, last = [], 0
    for m in _BULLET_SPLIT.finditer(line):
        chunks.append((last, m.start()))
        last = m.end()
    chunks.append((last, len(line)))
    for cs, ce in chunks:
        chunk, start = line[cs:ce], 0
        for m in _SENT_END.finditer(chunk):
            i, nxt = m.start(), chunk[m.end():m.end() + 1]
            if m.group(1) == ".":
                if nxt.islower():
                    continue
                word = re.search(r"([A-Za-zÄÖÜäöüß]+)$", chunk[:i])
                if word and (len(word.group(1)) == 1 or word.group(1).lower() in _ABBR):
                    continue
                if chunk[:i][-1:].isdigit() and nxt.isdigit():
                    continue
            yield _trim(line, base, cs + start, cs + i + 1)
            start = m.end()
        yield _trim(line, base, cs + start, ce)


def _trim(line: str, base: int, s: int, e: int):
    while s < e and line[s] in _EDGE:
        s += 1
    while e > s and line[e - 1] in " \t":
        e -= 1
    return base + s, base + e


# ================================================================== словари

_LVL = re.compile(
    r"(?<![A-Za-zÄÖÜäöüß0-9])([ABCabc])(\s?[-–]?\s?)([12])(?:\.([12]))?(\+)?(?![A-Za-zÄÖÜäöüß0-9])"
)
_RANGE_JOIN = re.compile(r"\s*(?:–|-|/|bis|to|oder|or)\s*$")

_DE_MENTION = re.compile(
    r"\bdeutsch(?:kenntniss\w*|sprach\w*|niveau\w*|kurs\w*|unterricht\w*|förder\w*|foerder\w*|"
    r"lern\w*|zertifikat\w*|prüfung\w*|test\w*|e sprach\w*|en sprach\w*|er sprach\w*)?(?![a-zäöüß])"
    r"|\bgerman(?![a-z])"
)
_DE_COURSE_WORD = re.compile(r"kurs|unterricht|förder|foerder|lern")
_DE_CERT_WORD = re.compile(r"zertifikat|prüfung|test")
_COURSE = re.compile(
    r"\b(?:sprachkurs\w*|sprachförder\w*|sprachfoerder\w*|sprachunterricht\w*|integrationskurs\w*|"
    r"sprachschul\w*|language\s+(?:course|classes|training|lessons))"
)
_CERT = re.compile(
    r"\b(?:sprach)?(?:zertifikat|nachweis|zeugnis|prüfung|test)\w*|\bgoethe\w*|\btelc\b|\btestdaf\b|"
    r"\bösd\b|\bdsh\b|\bcertificate\w*"
)
_OTHER = re.compile(
    r"\b(?:englisch|english|französisch|franzoesisch|french|spanisch|spanish|polnisch|polish|"
    r"russisch|russian|türkisch|tuerkisch|turkish|italienisch|italian|arabisch|arabic|ukrainisch|"
    r"ukrainian|niederländisch|niederlaendisch|dutch|chinesisch|chinese|tschechisch|czech|"
    r"portugiesisch|portuguese|rumänisch|romanian|japanisch|japanese|koreanisch|griechisch|"
    r"ungarisch|kroatisch|serbisch|schwedisch|dänisch|norwegisch|finnisch|persisch|farsi|kurdisch|"
    r"vietnamesisch|hindi|fremdsprach)\w*"
)
_OTHER_NAMES = {
    "engl": "английский", "fran": "французский", "spani": "испанский", "poln": "польский",
    "polis": "польский", "russ": "русский", "türk": "турецкий", "tuerk": "турецкий",
    "turk": "турецкий", "ital": "итальянский", "arab": "арабский", "ukra": "украинский",
    "nied": "нидерландский", "dutc": "нидерландский", "chin": "китайский", "fremd": "другой язык",
}
# уровни-«самозванцы»: права, корпуса, тарифные группы
_NOISE = re.compile(
    r"\b(?:führerschein\w*|fuehrerschein\w*|fahrerlaubnis\w*|klasse|lkw|pkw|kfz|gebäude|gebaeude|"
    r"haus|raum|räume|halle|zimmer|etage|ebene|bauteil|block|werk|tor|eingang|gleis|linie|"
    r"straße|strasse|nr|nummer|hausnummer|platz|zone|stellplatz|parkplatz|vitamin|kategorie|"
    r"schutzklasse|entgeltgruppe|tarifgruppe|lohngruppe|besoldungsgruppe|eg|autobahn|bundesstraße|"
    r"bundesstrasse|ausgang|treppenhaus|lager|halle)\b"
)
# немецкий как школьный предмет («gute Note in Deutsch»)
_SCHOOL = re.compile(
    r"\b(?:note|noten|zensur\w*|schulfach|schulfächer\w*|fächer\w*|fach|schulnote\w*|"
    r"zeugnisnote\w*|notendurchschnitt\w*|befriedigend|mathe\w*|physik|chemie|biologie)\b"
)
_LOCALE = re.compile(r"deutschsprachig\w*\s+(?:raum|räum|länd|gebiet|region|ausland|markt|märkt)")

_SECTION_OFFER = re.compile(
    r"wir bieten|bieten wir|bieten dir|bieten ihnen|unser angebot|deine vorteile|ihre vorteile|"
    r"benefits|was dich erwartet|das erwartet dich|was sie erwartet|we offer|what we offer|"
    r"darauf kannst du dich freuen|unsere leistungen|deine perspektive"
)
_SECTION_PREF = re.compile(
    r"wünschenswert|von vorteil|nice to have|idealerweise|pluspunkte|bonuspunkte|optional|gern gesehen"
)
_SECTION_OTHER = re.compile(
    r"aufgaben|tätigkeit|was du lernst|ausbildungsinhalt|inhalte|über uns|wer wir sind|kontakt|"
    r"ablauf|standort|arbeitszeit|your tasks|about us"
)
_SECTION_REQ = re.compile(
    r"bringst du mit|mitbringen|mitbringst|dein profil|ihr profil|qualifikation|anforderung|"
    r"voraussetzung|wir erwarten|erwarten wir|was wir von dir|was wir von ihnen|requirements|"
    r"your profile|qualifications|das zeichnet dich aus|was du brauchst|du überzeugst|"
    r"wen wir suchen|sprachkenntnisse|kenntnisse"
)

# слова роли: (роль, направление: before — к следующему, after — к предыдущему, both)
_ROLE_KW = [
    ("not_required", "after", r"(?:(?:ist|sind|wird|werden)\s+)?(?:jedoch\s+|aber\s+)?nicht\s+"
     r"(?:zwingend\s+|unbedingt\s+|mehr\s+|direkt\s+|sofort\s+)?(?:erforderlich|notwendig|nötig|noetig|"
     r"vorausgesetzt|benötigt|gefordert|verlangt|voraussetzung|pflicht|required|necessary|needed|"
     r"mandatory)\w*"),
    ("not_required", "after", r"(?:(?:ist|sind)\s+)?kein(?:e|en)?\s+(?:muss|pflicht|voraussetzung|bedingung|must)\b"),
    ("not_required", "after", r"\b(?:(?:is|are)\s+)?not\s+(?:required|necessary|needed|mandatory)\b"),
    ("preferred", "before", r"\b(?:idealerweise|optimalerweise|möglichst|vorzugsweise|bevorzugt|"
     r"wünschenswerterweise|ideally|preferably|gerne?)\b"),
    ("preferred", "after", r"\b(?:(?:ist|sind|wäre|wären|ist\s+ein|wäre\s+ein)\s+)?(?:von\s+vorteil|"
     r"vorteilhaft|wünschenswert|willkommen|gerne?\s+gesehen|wäre\s+schön|ein\s+plus|pluspunkt|"
     r"a\s+plus|an\s+advantage|advantageous|desirable|preferred|beneficial|nice\s+to\s+have)\b"),
    ("sufficient", "after", r"\b(?:reicht|reichen|genügt|genügen|ausreichend|is\s+enough|are\s+enough|"
     r"sufficient)\b(?:\s+aus\b)?"),
    ("required", "before", r"\b(?:mindestens|mind\.|min\.|minimum|wenigstens|at\s+least)"),
    ("required", "before", r"\bab(?=\s?[abcABC]\s?[-–]?\s?[12])"),
    ("required", "both", r"\b(?:zwingend|unbedingt|unerlässlich|unabdingbar|voraussetzung|"
     r"vorausgesetzt|pflicht|required|mandatory|essential|necessary|must)\b"),
    ("required", "after", r"\b(?:erforderlich|notwendig|nötig|noetig|benötigt|gefordert|verlangt|"
     r"erwartet|setzen\s+wir\s+voraus|wird\s+vorausgesetzt)\b"),
    ("required", "before", r"\b(?:brauchst|benötigst|musst|solltest|need|needs)\b"),
]
_ROLE_KW = [(role, way, re.compile(rx)) for role, way, rx in _ROLE_KW]
_GTE = re.compile(r"mindestens|mind\.|min\.|minimum|wenigstens|at\s+least|^ab$")
_IMPLIED = re.compile(
    r"\b(?:du|ihr|sie)\s+(?:beherrschst|beherrscht|beherrschen|sprichst|sprecht|sprechen|verfügst|"
    r"verfügt|verfügen|hast|habt|bringst|bringt|bringen|kannst|könnt|können)\b|"
    r"\bbringst\s+du\b|\bsetzen\s+wir\b|\berwarten\s+wir\b|\byou\s+(?:speak|have|bring)\b"
)
_NEG_BEFORE = re.compile(
    r"(?:\bkeine?n?|\bohne|\bno)\s+(?:(?:vorherigen?|jegliche[n]?|besonderen?|prior|previous)\s+)?$"
)
_TIMING_KW = [
    ("application", re.compile(
        r"\b(?:bei|zur|mit|zum\s+zeitpunkt\s+der)\s+(?:der\s+|deiner\s+|ihrer\s+|einer\s+)?bewerbung\w*|"
        r"\bbereits\s+(?:jetzt|bei)\b|\bschon\s+jetzt\b|\bat\s+(?:the\s+time\s+of\s+)?application\b|"
        r"\bwhen\s+applying\b")),
    ("start", re.compile(
        r"\b(?:bis\s+(?:zum\s+|spätestens\s+(?:zum\s+)?)?|zum\s+|vor\s+(?:dem\s+)?)(?:ausbildungs)?"
        r"(?:beginn|start|antritt)\w*|\bby\s+the\s+start\b|\bbefore\s+(?:the\s+)?start\b")),
    ("during", re.compile(
        r"\bwährend\s+(?:der\s+|deiner\s+|ihrer\s+)?ausbildung\b|\bim\s+(?:laufe|verlauf)\s+der\s+"
        r"ausbildung\b|\bbis\s+zur\s+(?:zwischen|abschluss)?prüfung\b|\bduring\s+(?:the\s+)?"
        r"(?:training|apprenticeship)\b")),
]
_SKILL_KW = [
    ("oral", re.compile(r"\bmündlich\w*|\bmuendlich\w*|\bspoken\b|\boral\b|\bim\s+sprechen\b")),
    ("written", re.compile(r"\bschriftlich\w*|\bwritten\b|\bim\s+schreiben\b")),
]
_STRONG = re.compile(
    r"\bsehr\s+gut\w*|\bsehr\s+sicher\w*|\bflie(?:ß|ss)end\w*|\bverhandlungssicher\w*|"
    r"\bverhandlungsfähig\w*|\bmuttersprach\w*|\bausgezeichnet\w*|\bexzellent\w*|\bhervorragend\w*|"
    r"\bperfekt\w*|\beinwandfrei\w*|\bfluent\w*|\bnative\b|\bexcellent\b|\bproficient\b"
)
_NATIVE = re.compile(r"muttersprach|native")
_BASIC = re.compile(
    r"\bgrundkenntnisse\w*|\bgrundlegende\w*|\berste\w*\s+(?:deutsch)?kenntnisse\w*|"
    r"\bbasiskenntnisse\w*|\bbasic\b|\bausreichend\w*|\beinfache\w*|\bgrundlagen\b"
)
_NEGATED_ADJ = re.compile(r"(?:\bnicht|\bkein\w*|\bohne|\bnicht\s+unbedingt)\s+(?:\w+\s+)?$")
_COND = re.compile(
    r"\bnur\s+(?:bei|wenn|für|falls|sofern)\b[^,;]*|\bfalls\b[^,;]*|\bsofern\b[^,;]*|"
    r"\bsoweit\b[^,;]*|\bbei\s+ausländisch\w*[^,;]*|\bbei\s+nicht[- ]?deutsch\w*[^,;]*|"
    r"\bfür\s+(?:bewerber\w*|kandidat\w*|interessent\w*|personen|menschen|azubis|auszubildende)\s+"
    r"(?:mit|ohne|aus)\b[^,;]*|\bfür\s+nicht[- ]?muttersprachl\w*[^,;]*|\bonly\s+(?:if|for)\b[^,;]*|"
    r"\bunless\b[^,;]*|\bes\s+sei\s+denn\b[^,;]*|\bwenn\s+(?:du|sie|ihr)\b[^,;]*"
)
_ALT = re.compile(r"\b(?:oder|or|alternativ\w*|bzw\.?|beziehungsweise|entweder)(?![a-zäöüß])")
_OFFER_VERB = re.compile(
    r"\b(?:bieten|bietet|biete|bekommst|erhältst|erhalten|finanzieren|übernehmen|unterstützen|"
    r"fördern|ermöglichen|stellen|organisieren|offer|provide)\w*"
)
_CHAIN_GAP = re.compile(r"^\s*-?\s*(?:,|und|sowie|&|/|and)?\s*$")

_POSITIVE = [
    (re.compile(r"sprachkurs|deutschkurs|sprachförder|sprachfoerder|sprachunterricht|integrationskurs"),
     "Sprachkurs"),
    (re.compile(r"geflüchtet|gefluechtet|flüchtling|fluechtling"), "для беженцев"),
    (re.compile(
        r"internationale[nr]? (?:bewerb|azubi|talent|fachkr)|aus dem ausland|ausländische|"
        r"migrationshintergrund|alle nationalitäten|jeder herkunft"), "international"),
]


# ==================================================================== разбор


class _Doc:
    """Нормализованный текст одного источника (заголовок или описание)."""

    def __init__(self, raw: str, source: str):
        self.source = source
        self.text = normalize(raw)
        self.low = _lower(self.text)


def _mentions(doc: _Doc, s: int, e: int) -> list[dict]:
    """Языки и «шум» в фрагменте: lang = de / other / cert / noise."""
    low, out = doc.low, []
    seg = low[s:e]
    locale = [(m.start() + s, m.end() + s) for m in _LOCALE.finditer(seg)]
    for m in _DE_MENTION.finditer(seg):
        a, b = m.start() + s, m.end() + s
        word = m.group(0)
        if any(x <= a < y for x, y in locale):
            continue
        kind = "lang"
        if _DE_COURSE_WORD.search(word[7:]):
            kind = "course"
        elif _DE_CERT_WORD.search(word[7:]):
            kind = "cert"
        if word == "deutsch":
            around = low[max(s, a - 30):a] + " " + low[b:min(e, b + 30)]
            if _SCHOOL.search(around):
                out.append({"start": a, "end": b, "lang": "noise", "kind": "school"})
                continue
            if re.match(r"\s+(?:gmbh|ag|se|kg|group|holding)\b", low[b:b + 10]):
                continue
        out.append({"start": a, "end": b, "lang": "de", "kind": kind})
    for rx, lang, kind in ((_COURSE, "de", "course"), (_CERT, "cert", "cert"),
                           (_OTHER, "other", "lang"), (_NOISE, "noise", "noise")):
        for m in rx.finditer(seg):
            a, b = m.start() + s, m.end() + s
            if any(x["start"] <= a < x["end"] or a <= x["start"] < b for x in out):
                continue
            out.append({"start": a, "end": b, "lang": lang, "kind": kind, "word": m.group(0)})
    out.sort(key=lambda x: x["start"])
    return out


def _tokens(doc: _Doc, s: int, e: int) -> list[dict]:
    """Уровни CEFR во фрагменте; «B1–B2», «B2.1 / B2+» склеиваются в один диапазон."""
    toks = []
    for m in _LVL.finditer(doc.text, s, e):
        letter, sep = m.group(1), m.group(2)
        if letter.islower() and sep:
            continue  # «a 1-year …» — не уровень
        toks.append({
            "start": m.start(), "end": m.end(), "level": f"{letter.upper()}{m.group(3)}",
            "mod": (f".{m.group(4)}" if m.group(4) else "") + (m.group(5) or ""),
        })
    merged = []
    for t in toks:
        prev = merged[-1] if merged else None
        if prev and _RANGE_JOIN.match(doc.low[prev["end"]:t["start"]]) and \
                re.fullmatch(r"\s*(?:–|-|/|bis|to|oder|or)\s*", doc.low[prev["end"]:t["start"]]):
            prev["end"], prev["level2"], prev["mod2"] = t["end"], t["level"], t["mod"]
            continue
        merged.append(dict(t))
    for t in merged:
        # «B 2» -> «B2»; модификаторы и диапазоны — как у работодателя: «B2+», «B2.1 / B2+», «B1–B2»
        t["raw"] = t["level"] + t["mod"]
        if t.get("level2"):
            first = _LVL.match(doc.text, t["start"])
            sep = re.sub(r"\s+", " ", doc.text[first.end():t["end"]])
            sep = sep[:len(sep) - len(re.search(r"[ABCabc]\s?[-–]?\s?[12](?:\.[12])?\+?$", sep).group(0))]
            t["raw"] += sep + t["level2"] + t.get("mod2", "")
        lo, hi = t["level"], t.get("level2")
        if hi and LEVELS.index(hi) < LEVELS.index(lo):
            t["level"], t["level2"] = hi, lo
    return merged


def _chain(mentions: list[dict], idx: int, low: str) -> list[dict]:
    """Перечисление языков: «Deutsch und Englisch», «Deutsch- und Englischkenntnisse»."""
    langs = [m for m in mentions if m["lang"] in ("de", "other")]
    if mentions[idx] not in langs:
        return [mentions[idx]]
    i = langs.index(mentions[idx])
    out = [langs[i]]
    j = i
    while j > 0 and _CHAIN_GAP.match(low[langs[j - 1]["end"]:langs[j]["start"]]):
        j -= 1
        out.insert(0, langs[j])
    j = i
    while j + 1 < len(langs) and _CHAIN_GAP.match(low[langs[j]["end"]:langs[j + 1]["start"]]):
        j += 1
        out.append(langs[j])
    return out


def _bind(tok: dict, mentions: list[dict], low: str, s: int, heading_lang: str | None):
    """К какому языку относится уровень: (lang, mention|None, via)."""
    # 1) прямо за уровнем: «B2-Deutschkenntnisse», «B2 Deutsch»
    for i, m in enumerate(mentions):
        if 0 <= m["start"] - tok["end"] <= 2 and re.fullmatch(r"[\s\-–]*", low[tok["end"]:m["start"]]):
            if m["lang"] == "cert":
                return "de", m, "cert"
            return m["lang"], m, "direct"
    # 2) ближайшее упоминание слева
    left = [i for i, m in enumerate(mentions) if m["end"] <= tok["start"]]
    if left:
        i = left[-1]
        m = mentions[i]
        if m["lang"] == "cert":
            prev = mentions[i - 1] if i > 0 else None
            if prev and prev["lang"] in ("de", "other") and m["start"] - prev["end"] <= 1:
                return prev["lang"], prev, "cert"
            return "de", m, "cert"
        if m["lang"] == "other":
            chain = _chain(mentions, i, low)
            de = [x for x in chain if x["lang"] == "de"]
            if de:
                return "de", de[0], "shared"
        return m["lang"], m, "left"
    # 3) справа, недалеко
    right = [m for m in mentions if m["start"] >= tok["end"] and m["start"] - tok["end"] <= 30]
    if right:
        m = right[0]
        return ("de" if m["lang"] == "cert" else m["lang"]), m, "right"
    # 4) из заголовка раздела: «Deutschkenntnisse:» + пункты
    if heading_lang:
        return heading_lang, None, "heading"
    return None, None, ""


def _keywords(low: str, s: int, e: int, table) -> list[dict]:
    used, out = [], []
    seg = low[s:e]
    for item in table:
        role, way, rx = item if len(item) == 3 else (item[0], "both", item[1])
        for m in rx.finditer(seg):
            a, b = m.start() + s, m.end() + s
            if a == b or any(x < b and a < y for x, y in used):
                continue
            used.append((a, b))
            out.append({"role": role, "way": way, "start": a, "end": b, "text": m.group(0).strip()})
    return out


def _attach(kw: dict, targets: list[dict], limit: int = 45):
    """Ближайшая цель для слова; против «естественного» направления — штраф."""
    best, best_d = None, None
    for t in targets:
        if t["start"] >= kw["end"]:
            d, side = t["start"] - kw["end"], "before"
        elif t["end"] <= kw["start"]:
            d, side = kw["start"] - t["end"], "after"
        else:
            d, side = 0, kw["way"]
        if kw["way"] in ("before", "after") and side != kw["way"]:
            d += 15
        if kw["text"] == "ab" and (side != "before" or t.get("type") != "lvl" or d > 2):
            continue
        if d <= limit and (best_d is None or d < best_d):
            best, best_d = t, d
    return best


_ROLE_RANK = {"not_required": 4, "preferred": 3, "sufficient": 2, "required": 1}


def _pick_role(kws: list[dict]):
    if not kws:
        return None
    return max(kws, key=lambda k: _ROLE_RANK[k["role"]])


def _other_label(word: str, level: str = "") -> str:
    word = (word or "").lower()
    name = next((v for k, v in _OTHER_NAMES.items() if word.startswith(k)), word)
    return f"{name} {level}".strip()


def _segment(doc: _Doc, s: int, e: int, section: str | None, heading_lang: str | None,
             out: dict) -> None:
    low = doc.low
    mentions = _mentions(doc, s, e)
    toks = _tokens(doc, s, e)
    has_de = any(m["lang"] == "de" for m in mentions)
    if not has_de and not toks:
        return
    if not has_de and heading_lang != "de" and not any(m["lang"] == "cert" for m in mentions):
        if not any(_bind(t, mentions, low, s, heading_lang)[0] == "de" for t in toks):
            return

    targets = []
    for t in toks:
        lang, mention, via = _bind(t, mentions, low, s, heading_lang)
        t.update(lang=lang, mention=mention, via=via, type="lvl")
        if lang in ("de", "other"):
            targets.append(t)
    for m in mentions:
        if m["lang"] in ("de", "other"):
            m["type"] = "mention"
            targets.append(m)

    role_kws = _keywords(low, s, e, _ROLE_KW)
    for kw in role_kws:
        kw["target"] = _attach(kw, targets)
    timing_kws = _keywords(low, s, e, [(r, "both", rx) for r, rx in _TIMING_KW])
    skill_kws = _keywords(low, s, e, [(r, "both", rx) for r, rx in _SKILL_KW])
    de_targets = [t for t in targets if t.get("lang") == "de" and t.get("kind") not in ("course", "cert")]
    de_levels = [t for t in toks if t["lang"] == "de"]
    for group in (timing_kws, skill_kws):
        for kw in group:
            kw["target"] = _attach(kw, de_levels or de_targets, limit=40)

    cond = _COND.search(low, s, e)
    cond_text = ""
    if cond:
        stops = [x["start"] for x in mentions + toks if x["start"] > cond.start()]
        end = min([cond.end()] + stops)
        cond_text = re.sub(r"\s+(?:ist|sind|wird|werden|muss|müssen|gilt)$", "",
                           doc.text[cond.start():end].strip(" ,.;:–-"))
    offer_ctx = section == "offer" or bool(_OFFER_VERB.search(low, s, e))
    evidence_id = _evidence(doc, s, e, out)
    facts = []

    def own(target):
        return [k for k in role_kws if k["target"] is target]

    def shared_roles(target):
        """Общее слово на всё перечисление: «B1 bei Bewerbung, B2 bis Beginn erforderlich»."""
        kws = [k for k in role_kws if k["target"] is not None and k["target"] is not target
               and k["target"].get("lang") == "de" and k["target"].get("kind") != "course"
               and ((k["way"] != "before" and k["start"] >= target["end"])
                    or (k["way"] != "after" and k["end"] <= target["start"]))]
        roles = {k["role"] for k in kws}
        return kws[0] if len(roles) == 1 else None

    def alternative(target):
        """«Deutsch C1 oder Englisch B2» — другой язык через «oder»."""
        others = [t for t in targets if t.get("lang") == "other"]
        for alt in _ALT.finditer(low, s, e):
            for o in others:
                if o["start"] >= target["end"]:
                    lo_, hi_ = target["end"], o["start"]
                elif o["end"] <= target["start"]:
                    lo_, hi_ = o["end"], target["start"]
                else:
                    continue
                if not (lo_ <= alt.start() and alt.end() <= hi_):
                    continue
                if o["type"] == "lvl":
                    m = o.get("mention") or {}
                    word = m.get("word") or (low[m["start"]:m["end"]] if m else "")
                    return _other_label(word, o["raw"]), o
                lvl = next((t for t in toks if t.get("mention") is o), None)
                word = o.get("word") or low[o["start"]:o["end"]]
                return _other_label(word, lvl["raw"] if lvl else ""), (lvl or o)
        return "", None

    def extras(fact, target):
        timing = {k["role"] for k in timing_kws if k["target"] is target}
        if len(timing) == 1:
            fact["timing"] = timing.pop()
        skills = {k["role"] for k in skill_kws if k["target"] is target}
        if len(skills) == 1:
            fact["skill"] = skills.pop()
        if cond_text:
            fact["condition"] = cond_text

    # ---- уровни, привязанные к немецкому
    for t in toks:
        if t["lang"] != "de":
            continue
        mention = t["mention"]
        fact = {"language": "de", "level": t["level"], "raw": t["raw"]}
        if t.get("level2"):
            fact["level_max"] = t["level2"]
        if t["mod"] or t.get("mod2"):
            fact["modifier"] = t["mod"] or t.get("mod2")
        kw = _pick_role(own(t)) or (_pick_role(own(mention)) if mention else None)
        explicit = kw is not None
        alt_label, alt_target = alternative(t)
        if kw is None:
            kw = shared_roles(t)
            explicit = kw is not None
        if kw is None and alt_target is not None:
            kw = _pick_role(own(alt_target) + (own(alt_target.get("mention")) if alt_target.get("mention") else []))
            explicit = kw is not None
        role = kw["role"] if kw else None
        if role is None and _IMPLIED.search(low, s, e):
            role, explicit = "required", True  # «Du hast Deutschkenntnisse auf B1-Niveau»
        is_course = (mention and mention.get("kind") == "course") or (
            offer_ctx and any(m.get("kind") == "course" for m in mentions))
        if is_course:
            role, explicit = "offer", True
        elif t["via"] == "cert" or (mention and mention.get("kind") == "cert"):
            fact["certificate"] = "required"
            if role == "not_required":
                role, fact["certificate"] = "note", "not_required"
        elif role == "not_required" and kw and kw["start"] > t["end"] and _CERT.search(low[t["end"]:kw["start"]]):
            role, fact["certificate"] = None, "not_required"  # «B2 (Zertifikat nicht nötig)»
            kw = shared_roles(t)
        if role is None:
            if section == "req":
                role, explicit = "required", False
            elif section == "pref":
                role, explicit = "preferred", True
            elif section == "offer":
                role, explicit = "offer", True
            else:
                role, explicit = "unclear", False
        fact["role"] = role
        if role in ("required", "sufficient", "unclear"):
            fact["explicit"] = explicit
        if kw and role == "required" and _GTE.search(kw["text"]):
            fact["operator"] = "gte"
        if alt_label:
            fact["alternative"] = alt_label
        if t["via"] == "heading":
            fact["via"] = "heading"
        extras(fact, t)
        fact["source"], fact["evidence_id"] = doc.source, evidence_id
        facts.append(fact)

    # ---- словесные требования без уровня
    if not any(t["lang"] == "de" for t in toks):
        de_mentions = [m for m in mentions if m["lang"] == "de" and m["kind"] in ("lang", "cert")]
        if de_mentions:
            fact = {"language": "de", "level": None}
            negated = any(_NEG_BEFORE.search(low[max(s, m["start"] - 30):m["start"]]) for m in de_mentions)
            kws = [k for m in de_mentions for k in own(m)]
            kw = _pick_role(kws)
            if negated:
                role, explicit = "not_required", True
            elif kw:
                role, explicit = kw["role"], True
            elif _IMPLIED.search(low, s, e):
                role, explicit = "required", True
            elif section in ("req", "pref", "offer"):
                role = {"req": "required", "pref": "preferred", "offer": "offer"}[section]
                explicit = section != "req"
            else:
                role, explicit = "unclear", False
            if role == "sufficient":
                role = "required"
            fact["role"] = role
            if role != "not_required":
                strength, native, phrase_at = _strength(low, s, e, mentions, de_mentions)
                fact["verbal"] = strength
                if native:
                    fact["native"] = True
                if role in ("required", "unclear"):
                    fact["explicit"] = explicit
                fact["phrase"] = _phrase(doc, s, e, de_mentions[0], phrase_at)
                alt_label, _ = alternative(de_mentions[0])
                if alt_label:
                    fact["alternative"] = alt_label
                extras(fact, de_mentions[0])
            fact["source"], fact["evidence_id"] = doc.source, evidence_id
            facts.append(fact)
        elif any(m["lang"] == "de" and m["kind"] == "course" for m in mentions):
            facts.append({"language": "de", "level": None, "role": "offer",
                          "source": doc.source, "evidence_id": evidence_id})

    out["facts"] += facts


def _strength(low: str, s: int, e: int, mentions: list[dict], de_mentions: list[dict]):
    """Сила словесного требования: strong / normal / basic; ("strong", native, позиция слова)."""
    langs = [m for m in mentions if m["lang"] in ("de", "other")]
    found = []
    for rx, name in ((_STRONG, "strong"), (_BASIC, "basic")):
        for m in rx.finditer(low, s, e):
            if _NEGATED_ADJ.search(low[max(s, m.start() - 25):m.start()]):
                continue
            near = min(langs, key=lambda x: min(abs(x["start"] - m.end()), abs(m.start() - x["end"])),
                       default=None)
            if near is None:
                continue
            dist = min(abs(near["start"] - m.end()), abs(m.start() - near["end"]))
            if dist > 40:
                continue
            chain = _chain(mentions, mentions.index(near), low)
            if any(x in de_mentions for x in chain):
                found.append((name, m))
    strong = [m for n, m in found if n == "strong"]
    if strong:
        native = any(_NATIVE.search(m.group(0)) for m in strong)
        return "strong", native, strong[0].start()
    basic = [m for n, m in found if n == "basic"]
    if basic:
        return "basic", False, basic[0].start()
    return "normal", False, None


def _phrase(doc: _Doc, s: int, e: int, mention: dict, at: int | None) -> str:
    """Формулировка работодателя: «sehr gute Deutschkenntnisse» (до 60 символов)."""
    whole = doc.text[s:e].strip(" ,.;:()–-")
    if len(whole) <= 60:
        return whole
    a, b = mention["start"], mention["end"]
    if at is not None:
        a, b = min(a, at), max(b, at)
        b = max(b, re.search(r"\w*", doc.low[b:]).end() + b if b < len(doc.low) else b)
    a = max(s, a)
    if at is None or at >= mention["end"]:
        # «Deutschkenntnisse in Wort und Schrift», «Deutsch fließend»
        tail = re.match(r"[^,;.()]{0,40}", doc.text[b:e])
        b = b + (tail.end() if tail else 0)
    text = doc.text[a:min(b, e)].strip(" ,.;:()–-")
    if len(text) > 60:
        text = text[:59].rstrip() + "…"
    return text


def _evidence(doc: _Doc, s: int, e: int, out: dict) -> int:
    quote = doc.text[s:e].strip()
    if len(quote) > 200:
        m = _DE_MENTION.search(doc.low, s, e) or _LVL.search(doc.text, s, e)
        mid = m.start() if m else s
        a = max(s, mid - 90)
        quote = ("…" if a > s else "") + doc.text[a:min(e, a + 190)].strip() + "…"
    key = (doc.source, quote)
    for i, ev in enumerate(out["evidence"]):
        if (ev["source"], ev["quote"]) == key:
            return i
    out["evidence"].append({"source": doc.source, "quote": quote})
    return len(out["evidence"]) - 1


def _heading(line_low: str):
    """Заголовок раздела: (тип раздела, язык) или None."""
    text = line_low.strip(" *#:–-")
    if not text:
        return None
    is_heading = (line_low.rstrip().endswith(":") and len(line_low) <= 80) or (
        len(text) <= 45 and not _LVL.search(text) and not text.endswith(".")
        and not _DE_MENTION.search(text) and not _OTHER.search(text)
        and _section_of(text) and not re.fullmatch(r".*kenntnisse\w*", text))
    if not is_heading:
        return None
    lang = "de" if _DE_MENTION.search(text) else ("other" if _OTHER.search(text) else None)
    return _section_of(text), lang


def _section_of(text: str):
    if _SECTION_OFFER.search(text):
        return "offer"
    if _SECTION_PREF.search(text):
        return "pref"
    if _SECTION_OTHER.search(text):
        return "other"
    if _SECTION_REQ.search(text):
        return "req"
    return None


def _analyze_doc(doc: _Doc, out: dict) -> None:
    section, heading_lang, pos = None, None, 0
    for line in doc.text.split("\n"):
        start, pos = pos, pos + len(line) + 1
        llow = doc.low[start:start + len(line)]
        h = _heading(llow)
        if h:
            section, heading_lang = h
            section = None if section == "other" else section
            if not _LVL.search(line):
                continue
        line_section = section
        label = re.match(r"^\W*([^:]{3,40}):\s+\S", llow)
        if label and _section_of(label.group(1)):
            line_section = _section_of(label.group(1))
            line_section = None if line_section == "other" else line_section
        for s, e in _pieces(line, start):
            if e > s:
                _segment(doc, s, e, line_section, heading_lang, out)


def _dedupe(facts: list[dict]) -> list[dict]:
    seen, out = set(), []
    for f in facts:
        key = tuple((k, f.get(k)) for k in (
            "level", "level_max", "modifier", "role", "timing", "skill", "condition", "alternative",
            "verbal", "certificate", "source"))
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


_CURRENT = (None, "application")


def _conflict(facts: list[dict]) -> str:
    """Несовместимые факты: «C1 zwingend» в заголовке и «B1 reicht aus» в описании."""
    plain = [f for f in facts if f.get("level") and f["role"] in ("required", "sufficient", "unclear")
             and not f.get("condition") and not f.get("alternative")]
    title = [f for f in plain if f["source"] == "titel"]
    desc = [f for f in plain if f["source"] == "beschreibung"]
    if title and desc:
        desc_levels = {f["level"] for f in desc} | {f["level_max"] for f in desc if f.get("level_max")}
        bad = [f for f in title if f["level"] not in desc_levels]
        if bad:
            return f"{bad[0]['raw']} в заголовке, {desc[0]['raw']} в описании"
    for group in (title, desc):
        req = [f for f in group if f["role"] == "required" and f.get("explicit") and not f.get("level_max")]
        for a in req:
            for b in req:
                if a["level"] != b["level"] and a.get("skill") == b.get("skill") and \
                        (a.get("timing") in _CURRENT) == (b.get("timing") in _CURRENT):
                    return f"обязательно и {a['raw']}, и {b['raw']}"
        for suf in (f for f in group if f["role"] == "sufficient"):
            for r in req:
                if LEVELS.index(suf["level"]) < LEVELS.index(r["level"]) and suf.get("skill") == r.get("skill"):
                    return f"{r['raw']} обязательно, но «{suf['raw']} достаточно»"
    nope = [f for f in facts if f["role"] == "not_required" and not f.get("level")]
    need = [f for f in facts if f["role"] in ("required", "sufficient") and not f.get("condition")]
    if nope and need:
        return "«немецкий не нужен», но есть обязательное требование"
    return ""


def analyze(titel: str, beschreibung: str) -> dict:
    """Факты о требованиях к немецкому из заголовка и описания вакансии."""
    out = {"facts": [], "evidence": []}
    title_doc, desc_doc = _Doc(titel or "", "titel"), _Doc(beschreibung or "", "beschreibung")
    if title_doc.text:
        for s, e in _pieces(title_doc.text.replace("\n", " "), 0):
            if e > s:
                _segment(title_doc, s, e, None, None, out)
    if desc_doc.text:
        _analyze_doc(desc_doc, out)
    facts = _dedupe(out["facts"])
    conflict = _conflict(facts)
    requirement_roles = ("required", "sufficient", "unclear", "preferred", "not_required")
    has_requirement = any(f["role"] in requirement_roles for f in facts)

    current = [f for f in facts if f.get("level") and f["role"] in ("required", "sufficient")
               and f.get("timing") in _CURRENT and not f.get("condition") and not f.get("alternative")
               and not f.get("level_max")]
    required = {f["level"] for f in current}
    preferred = [f["level"] for f in facts if f.get("level") and f["role"] == "preferred"]
    all_text = f"{title_doc.low}\n{desc_doc.low}"
    result = {
        "parser": PARSER_VERSION,
        "coverage": "full" if desc_doc.text else "partial",
        "status": "conflict" if conflict else ("found" if has_requirement else "not_found"),
        "facts": facts,
        "evidence": out["evidence"],
        "required_level": required.pop() if len(required) == 1 else None,
        "preferred_level": max(preferred, key=LEVELS.index) if preferred else None,
        "has_requirement": has_requirement,
        "positive": ", ".join(label for rx, label in _POSITIVE if rx.search(all_text)),
    }
    if conflict:
        result["conflict"] = conflict
    return result


_SUMMARY_KEYS = ("level", "level_max", "modifier", "raw", "role", "explicit", "operator", "timing",
                 "skill", "condition", "alternative", "certificate", "verbal", "native", "phrase", "via")


def summary(analysis: dict) -> dict:
    """Компактная сводка для списков (без цитат): хранится в jobs.de_summary."""
    facts = []
    for f in analysis.get("facts", []):
        item = {k: f[k] for k in _SUMMARY_KEYS if f.get(k) not in (None, "", False)}
        if item.get("condition"):
            item["condition"] = item["condition"][:60]
        item["src"] = "t" if f.get("source") == "titel" else "d"
        facts.append(item)
    out = {"v": analysis.get("parser", PARSER_VERSION), "cov": analysis.get("coverage", "partial"),
           "st": analysis.get("status", "not_found"), "req": 1 if analysis.get("has_requirement") else 0,
           "f": facts}
    if analysis.get("conflict"):
        out["cf"] = analysis["conflict"]
    return out


def dumps(data) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
