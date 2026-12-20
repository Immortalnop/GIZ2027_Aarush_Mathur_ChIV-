"""Manage the blind test set in data/blind/.

    python scripts/blind_set.py import submissions/      # text files from writers -> data/blind/H01 …
    python scripts/blind_set.py freeze                   # record SHA-256 of every case (data/blind/FROZEN.json)
    python scripts/blind_set.py status                   # frozen / changed / not frozen, and counts

Then score it once:  techdoc eval --set blind --out docs/blind_results.md
                     techdoc eval --set blind --adapter ollama --out docs/blind_results_ollama.md

Submission format (one note per .txt file, see docs/blind_test_template.txt):

    === NOTIZ ===
    <the technician note, any number of lines>
    === TICKET ===
    kunde: <customer>            (optional lines: kunde, techniker, kategorie, beschreibung, bemerkung)
    === GEHEIMNISSE ===
    <each planted fake secret on its own line, exactly as written above, or nothing>
    === BEHALTEN ===
    <optional: IPs, serials, hostnames … that must NOT be removed, one per line>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from techdoc.evaluation import blind_fingerprint, blind_freeze_status, load_blind_cases  # noqa: E402
from techdoc.textio import read_text_any  # noqa: E402

BLIND = ROOT / "data" / "blind"
_SECTION = re.compile(r"^===\s*(NOTIZ|TICKET|GEHEIMNISSE|BEHALTEN)\s*===\s*$", re.MULTILINE | re.IGNORECASE)
TICKET_KEYS = ("kunde", "techniker", "kategorie", "beschreibung", "bemerkung")


class SubmissionError(ValueError):
    pass


def parse_submission(text: str) -> dict:
    parts = _SECTION.split(text)
    if len(parts) < 3:
        raise SubmissionError("keine Abschnitte '=== NOTIZ ===' usw. gefunden")
    sec: dict[str, str] = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        sec[name.upper()] = body.strip("\n")
    note = sec.get("NOTIZ", "").strip()
    if len(note) < 20:
        raise SubmissionError("Notiz fehlt oder ist kürzer als 20 Zeichen")
    ticket: dict[str, str | None] = {}
    for line in sec.get("TICKET", "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip().lower()
            if k in TICKET_KEYS:
                ticket[k] = v.strip() or None
    secrets = [s.strip() for s in sec.get("GEHEIMNISSE", "").splitlines() if s.strip()]
    keep = [s.strip() for s in sec.get("BEHALTEN", "").splitlines() if s.strip()]
    where = note + "\n" + "\n".join(v or "" for v in ticket.values())
    missing = [i + 1 for i, s in enumerate(secrets) if s not in where]
    if missing:
        raise SubmissionError(f"Geheimnis Nr. {', '.join(map(str, missing))} steht nicht wörtlich in Notiz/Ticket")
    if any(len(s) < 4 for s in secrets):
        raise SubmissionError("Geheimnis kürzer als 4 Zeichen")
    return {"note": note, "ticket": ticket, "secrets": secrets, "keep": [k for k in keep if k in where]}


def cmd_import(folder: Path, source: str) -> int:
    if blind_freeze_status(BLIND) == "frozen":
        print("Der Satz ist eingefroren. Neue Notizen ändern ihn: erst bewusst entscheiden, dann FROZEN.json löschen.")
        return 1
    files = sorted(p for p in folder.glob("*.txt"))
    if not files:
        print(f"Keine .txt-Dateien in {folder}")
        return 2
    BLIND.mkdir(parents=True, exist_ok=True)
    taken = {d.name for d in BLIND.iterdir() if d.is_dir()}
    n = 1 + max((int(x[1:]) for x in taken if re.fullmatch(r"H\d+", x)), default=0)
    ok = bad = 0
    for f in files:
        try:
            d = parse_submission(read_text_any(f))
        except (SubmissionError, OSError, UnicodeDecodeError) as exc:
            print(f"  {f.name}: übersprungen ({exc})")
            bad += 1
            continue
        cid = f"H{n:02d}"
        n += 1
        out = BLIND / cid
        out.mkdir()
        ticket = {"ticket_id": f"T-2027-9{n - 1:03d}", **{k: d["ticket"].get(k, "") for k in TICKET_KEYS}}
        ticket["bemerkung"] = ticket["bemerkung"] or None
        (out / "notiz.txt").write_text(d["note"] + "\n", "utf-8")
        (out / "ticket.json").write_text(json.dumps(ticket, ensure_ascii=False, indent=2) + "\n", "utf-8")
        (out / "secrets.json").write_text(json.dumps(d["secrets"], ensure_ascii=False, indent=2) + "\n", "utf-8")
        (out / "keep.json").write_text(json.dumps(d["keep"], ensure_ascii=False, indent=2) + "\n", "utf-8")
        # the file name is not stored: writers stay anonymous
        (out / "meta.json").write_text(json.dumps({"source": source, "imported": date.today().isoformat()},
                                                  indent=2) + "\n", "utf-8")
        print(f"  {f.name} -> {cid}: {len(d['secrets'])} Geheimnis(se), {len(d['keep'])} Kennungen")
        ok += 1
    print(f"{ok} importiert, {bad} übersprungen")
    return 0 if ok else 1


def cmd_freeze() -> int:
    cases = load_blind_cases(BLIND)
    if not cases:
        print("Kein Blind-Testsatz in data/blind/")
        return 2
    fp = blind_fingerprint(BLIND)
    (BLIND / "FROZEN.json").write_text(json.dumps(
        {"frozen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cases": fp}, indent=2) + "\n", "utf-8")
    print(f"{len(fp)} Fälle eingefroren. Jetzt einmal auswerten: techdoc eval --set {BLIND.name} --out docs/blind/<runde>.md")
    return 0


def cmd_status() -> int:
    cases = load_blind_cases(BLIND)
    by_src: dict[str, int] = {}
    for c in cases:
        by_src[c.typ] = by_src.get(c.typ, 0) + 1
    print(f"{len(cases)} Fälle {by_src}, {sum(len(c.secrets) for c in cases)} Geheimnisse, "
          f"{sum(1 for c in cases if not c.secrets)} ohne Geheimnis; Status: {blind_freeze_status(BLIND)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ap.add_argument("--set", default="blind", help="blind (round 1) | blind2 … : data/<set>/")
    imp = sub.add_parser("import")
    imp.add_argument("folder", type=Path)
    imp.add_argument("--source", default="human")
    sub.add_parser("freeze")
    sub.add_parser("status")
    a = ap.parse_args()
    global BLIND
    if not re.fullmatch(r"blind\d*", a.set):
        ap.error("--set muss blind, blind2, blind3 … sein")
    BLIND = ROOT / "data" / a.set
    if a.cmd == "import":
        return cmd_import(a.folder, a.source)
    return cmd_freeze() if a.cmd == "freeze" else cmd_status()


if __name__ == "__main__":
    sys.exit(main())
