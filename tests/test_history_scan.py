"""Altbestand-Scan: old ticket exports, never printing values."""
from __future__ import annotations

import json

from techdoc.history_scan import read_records, scan_records, write_report

ROWS = [
    {"Ticket": "T-1", "Beschreibung": "Drucker getauscht", "Notiz": "neues PW: Alt!Bestand#1"},
    {"Ticket": "T-2", "Beschreibung": "WLAN-Schlüssel: Funk!Netz#22", "Notiz": "ok"},
    {"Ticket": "T-3", "Beschreibung": "Switch SN FOC2741X0QZ", "Notiz": "läuft"},
]


def test_csv_semicolon_cp1252(tmp_path):
    p = tmp_path / "export.csv"
    lines = ["Ticket;Beschreibung;Notiz"] + [f"{r['Ticket']};{r['Beschreibung']};{r['Notiz']}" for r in ROWS]
    p.write_bytes("\n".join(lines).encode("cp1252"))
    hits, s = scan_records(read_records(p))
    assert s["tickets_gesamt"] == 3 and s["tickets_mit_geheimnis"] == 2
    assert {h["ticket_id"] for h in hits} == {"T-1", "T-2"}
    for out in ("r.md", "r.csv"):
        text = write_report(hits, s, tmp_path / out).read_text(encoding="utf-8")
        assert "Alt!Bestand#1" not in text and "Funk!Netz#22" not in text and "T-1" in text


def test_json_and_jsonl(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"value": ROWS}), encoding="utf-8")
    (tmp_path / "b.jsonl").write_text("\n".join(json.dumps(r) for r in ROWS) + "\n\n", encoding="utf-8")
    for f in ("a.json", "b.jsonl"):
        hits, s = scan_records(read_records(tmp_path / f))
        assert s["funde"] == 2 and "Alt!Bestand#1" not in json.dumps(hits)


def test_records_without_id_column():
    hits, _ = scan_records([{"text": "Passwort: NoId!Row#5"}])
    assert hits[0]["ticket_id"] == "Zeile 1"
