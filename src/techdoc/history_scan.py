"""Scan an export of old tickets for plaintext secrets (guardrail only, no model).

Reads CSV (German Excel exports: ';' and cp1252 are handled), JSON (list of
objects) or JSONL. Reports ticket id, field and secret type, never the value.
"""
from __future__ import annotations

import csv
import io
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from .guardrail import RedactionContext, scan_obj
from .textio import read_text_any

SUPPORTED = (".csv", ".txt", ".tsv", ".json", ".jsonl")


class UnsupportedFormat(ValueError):
    """The export is not a text format we can read (e.g. .xlsx)."""


_ID_KEYS = ("ticket_id", "ticketid", "ticket", "id", "ticketnummer", "ticketnr", "incidentid", "nummer", "msdyn_name")


def read_records(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix not in SUPPORTED:
        raise UnsupportedFormat(f"Format {suffix or '(ohne Endung)'} wird nicht unterstützt. "
                                f"Bitte als {', '.join(SUPPORTED)} exportieren (Excel: Speichern unter → CSV).")
    text = read_text_any(p)
    if suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if suffix == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("value") or data.get("tickets") or [data]
        return [d for d in data if isinstance(d, dict)]
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";" if sample.count(";") > sample.count(",") else ","
    return [dict(r) for r in csv.DictReader(io.StringIO(text), dialect=dialect)]


def _ticket_id(rec: dict[str, Any], n: int) -> str:
    low = {str(k).lower().replace(" ", "").replace("-", ""): v for k, v in rec.items()}
    for k in _ID_KEYS:
        if low.get(k) not in (None, ""):
            return str(low[k])[:64]
    return f"Zeile {n}"


def scan_records(records: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    total = 0
    for n, rec in enumerate(records, 1):
        total += 1
        _, findings = scan_obj(rec, RedactionContext(), path="")
        tid = _ticket_id(rec, n)
        for f in findings:
            hits.append({"ticket_id": tid, "feld": f.feld.lstrip("."), "typ": f.typ, "schicht": f.layer})
    by_type = Counter(h["typ"] for h in hits)
    summary = {"tickets_gesamt": total, "tickets_mit_geheimnis": len({h["ticket_id"] for h in hits}),
               "funde": len(hits), "nach_typ": dict(by_type.most_common())}
    return hits, summary


def write_report(hits: list[dict[str, Any]], summary: dict[str, Any], out: str | Path) -> Path:
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.suffix.lower() == ".csv":
        with p.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["ticket_id", "feld", "typ", "schicht"], delimiter=";")
            w.writeheader()
            w.writerows(hits)
        return p
    lines = ["# Altbestand-Scan: Klartext-Geheimnisse in Tickets", "",
             f"- Tickets gesamt: {summary['tickets_gesamt']}",
             f"- Tickets mit Geheimnis: {summary['tickets_mit_geheimnis']}",
             f"- Funde: {summary['funde']}", "", "| Ticket | Feld | Typ | Schicht |", "| --- | --- | --- | --- |"]
    lines += [f"| {h['ticket_id']} | {h['feld']} | {h['typ']} | {h['schicht']} |" for h in hits]
    lines += ["", "Werte werden nie ausgegeben. Empfehlung: betroffene Zugangsdaten rotieren und Klartext im Quellsystem löschen."]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p
