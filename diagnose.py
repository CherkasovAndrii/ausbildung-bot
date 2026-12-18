"""Диагностика разбора требований к немецкому — локально, по refnr или по фикстуре.

    python diagnose.py --text "Deutsch mindestens B2, idealerweise C1" [--title "..."] [--level B1]
    python diagnose.py --fixture tests/fixtures/detail.json      # ответ /jobdetails или {"titel","beschreibung"}
    python diagnose.py --refnr 10000-1234567890-S [--db jobs.db] # из базы, без сети
    python diagnose.py --refnr 10000-1234567890-S --fetch        # загрузить детали из API

Печатает выбранные поля, состояние загрузки, фрагменты про язык, факты (правило) и
ранг с причиной. Целые ответы API, токены и контакты не выводятся.
"""

import argparse
import asyncio
import copy
import json
import os
import sys

import german
import matching


def report(job: dict, s: dict, source_keys: list[str] | None = None) -> str:
    """Текстовый отчёт по строке вакансии (из базы или собранной из фикстуры)."""
    lines = [f"refnr: {job.get('refnr') or '—'}", f"titel: {job.get('titel') or '—'}"]
    state = job.get("fetch_state")
    lines.append(f"fetch_state: {state or 'pending'}"
                 + (f", попыток: {job.get('fetch_attempts')}" if job.get("fetch_attempts") else "")
                 + (f", ошибка: {job['fetch_error']}" if job.get("fetch_error") else "")
                 + (", stale" if job.get("stale") else ""))
    if source_keys is not None:
        lines.append(f"поля описания: {', '.join(source_keys) or 'нет текста'}")
    text = job.get("beschreibung") or ""
    lines.append(f"описание: {len(german.normalize(text))} символов после очистки")
    if job.get("parser_version"):
        lines.append(f"parser: {job['parser_version']}, отпечаток: {job.get('input_hash') or '—'}")
    analysis = None
    if job.get("de_facts"):
        try:
            analysis = json.loads(job["de_facts"])
        except ValueError:
            analysis = None
    if analysis is None and state is not None:
        analysis = german.analyze(job.get("titel") or "", text if state == "ok" else "")
    if analysis:
        lines.append(f"coverage: {analysis['coverage']}, status: {analysis['status']}"
                     + (f", конфликт: {analysis['conflict']}" if analysis.get("conflict") else ""))
        lines.append("фрагменты:")
        for i, ev in enumerate(analysis["evidence"]):
            lines.append(f"  [{i}] {ev['source']}: «{ev['quote']}»")
        lines.append("факты:")
        for f in analysis["facts"]:
            fact = {k: v for k, v in f.items() if k not in ("language",)}
            lines.append("  " + json.dumps(fact, ensure_ascii=False))
        if not analysis["facts"]:
            lines.append("  —")
    if not job.get("de_summary") and analysis:
        job = dict(job, de_summary=german.dumps(german.summary(analysis)))
    a = matching.assess(job, s)
    lines.append(f"профиль: {s['de_level']}, strict={s['strict']}, hide_unknown={s['hide_unknown']}")
    lines.append(f"ранг: {a['rank']} — {a['reason']}")
    lines.append(f"строка: {a['line']}")
    lines.append(f"скрыта: {matching.HIDE_REASONS[a['hide']] if a['hide'] else 'нет'}")
    return "\n".join(lines)


def _settings(args) -> dict:
    from db import DEFAULT_SETTINGS
    s = copy.deepcopy(DEFAULT_SETTINGS)
    s.update(de_level=args.level, strict=args.strict, hide_unknown=args.hide_unknown)
    return s


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--refnr")
    p.add_argument("--fixture")
    p.add_argument("--text")
    p.add_argument("--title", default="")
    p.add_argument("--db")
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--level", default="B2", choices=german.LEVELS)
    p.add_argument("--strict", action="store_true")
    p.add_argument("--hide-unknown", action="store_true")
    args = p.parse_args(argv)
    s = _settings(args)

    if args.text is not None:
        job = {"refnr": "text", "titel": args.title, "beschreibung": args.text, "fetch_state": "ok"}
        print(report(job, s))
        return 0
    if args.fixture:
        with open(args.fixture, encoding="utf-8") as fh:
            data = json.load(fh)
        if "beschreibung" in data and "titel" in data and len(data) <= 4:
            job = {"refnr": data.get("refnr", "fixture"), "titel": data["titel"],
                   "beschreibung": data["beschreibung"], "fetch_state": data.get("fetch_state", "ok")}
            print(report(job, s))
            return 0
        import api
        info = api.parse_details(data)
        titel = data.get("stellenangebotsTitel") or data.get("titel") or ""
        job = {"refnr": data.get("referenznummer") or "fixture", "titel": titel,
               "beschreibung": info["beschreibung"], "fetch_state": info["state"]}
        print(report(job, s, info["source_keys"]))
        return 0
    if args.refnr and args.fetch:
        import api

        async def load():
            async with api.client() as http:
                return await api.fetch_details(http, args.refnr)
        info = asyncio.run(load())
        if info is None:
            print("Детали недоступны (403/404).")
            return 1
        job = {"refnr": args.refnr, "titel": args.title, "beschreibung": info["beschreibung"],
               "fetch_state": info["state"]}
        print(report(job, s, info["source_keys"]))
        return 0
    if args.refnr:
        if args.db:
            os.environ["DB_PATH"] = args.db
        import db
        if args.db:
            db.DB_PATH = args.db
        job = db.job_full(args.refnr)
        if not job:
            print("Такой вакансии в базе нет.")
            return 1
        print(report(job, s))
        return 0
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
