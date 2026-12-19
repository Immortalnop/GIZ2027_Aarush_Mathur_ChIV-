"""Guardrail benchmark on public data we did not write (run scripts/fetch_datasets.py first).

    python scripts/benchmark_datasets.py                       # -> docs/dataset_benchmark.md
    python scripts/benchmark_datasets.py --out other.md --show # also print every flagged snippet

1. False alarms: every ticket of two real/synthetic support corpora is scanned. These
   tickets contain no secrets, so every redaction is a false alarm.
2. Recall on real vendor defaults: every user/password pair of the DefaultCreds list is
   placed into typical German note phrasings; we count how often the password is redacted.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from collections import Counter
from pathlib import Path

from techdoc.guardrail.normalize import normalize
from techdoc.guardrail.scanner import detect, scan_and_redact

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "data" / "external"
csv.field_size_limit(10**8)

TEMPLATES = [
    ("Router-Login: {u}/{p}", "Login-Paar"),
    ("Zugang {u} / {p}", "Login-Paar"),
    ("Zugangsdaten: {u} / {p}", "Schlüsselwort + Doppelpunkt"),
    ("Passwort: {p}", "Schlüsselwort + Doppelpunkt"),
    ("Kennwort lautet {p}", "Schlüsselwort + Verb"),
    ("Admin-Passwort - {p}", "Schlüsselwort + Gedankenstrich"),
]
_NO_PASSWORD = {"<blank>", "<empty>", "(none)", "n/a", "none", "null", "blank", ""}
_ENDS_WITH_PLACEHOLDER = re.compile(r"\[GEHEIMNIS:[A-Z_]+_\d+\]\S*$")


def corpora() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    de = EXT / "tickets_de" / "tickets_de.csv"
    if de.exists():
        with de.open(encoding="utf-8") as f:
            out["tickets_de (13k, Deutsch, synthetisch)"] = [
                ((r["subject"] or "") + "\n" + (r["body"] or "")).replace("\\n", "\n") for r in csv.DictReader(f)]
    zen = sorted((EXT / "zenodo_it").glob("group_*.csv"))
    if zen:
        rows: list[str] = []
        for p in zen:
            with p.open(encoding="utf-8", errors="replace") as f:
                # the corpus glues anonymisation tags to words ("for[LOCATION]authenticator"): pad them
                rows += [re.sub(r"\[[A-Z_]+\]", lambda m: f" {m.group(0)} ", r["text"]) for r in csv.DictReader(f)]
        out["zenodo_it (300, echt, gemischt)"] = rows
    return out


def false_alarms(show: bool) -> list[dict]:
    res = []
    for name, texts in corpora().items():
        t0 = time.perf_counter()
        flagged, spans, kinds = 0, 0, Counter()
        for txt in texts:
            t = normalize(txt)
            found = detect(t)
            flagged += bool(found)
            spans += len(found)
            for s, e, typ, layer in found:
                kinds[f"Schicht {layer} {typ}"] += 1
                if show:
                    print(f"[{name}] {typ}: …{t[max(0, s - 40):s]}⟦{t[s:e]}⟧{t[e:e + 20]}…")
        res.append({"corpus": name, "n": len(texts), "flagged": flagged, "spans": spans,
                    "kinds": dict(kinds), "s": time.perf_counter() - t0})
    return res


def default_pairs() -> list[tuple[str, str]]:
    p = EXT / "defaultcreds" / "DefaultCreds-Cheat-Sheet.csv"
    if not p.exists():
        return []
    with p.open(encoding="utf-8", errors="replace") as f:
        pairs = {((r["username"] or "").strip(), (r["password"] or "").strip()) for r in csv.DictReader(f)}
    return sorted((u, pw) for u, pw in pairs
                  if pw.lower() not in _NO_PASSWORD and u and not u.startswith(("<", "("))
                  and " " not in u and " " not in pw and len(pw) >= 4)


def recall(pairs: list[tuple[str, str]]) -> list[dict]:
    res = []
    for tmpl, kind in TEMPLATES:
        missed = Counter()
        for u, pw in pairs:
            out, _ = scan_and_redact(tmpl.format(u=u, p=pw))
            if not _ENDS_WITH_PLACEHOLDER.search(out):
                missed["Wort" if pw.isalpha() else "Zahl" if pw.isdigit() else "gemischt"] += 1
        caught = len(pairs) - sum(missed.values())
        res.append({"template": tmpl, "kind": kind, "caught": caught, "n": len(pairs), "missed": dict(missed)})
    return res


def to_markdown(fa: list[dict], rc: list[dict]) -> str:
    lines = ["# Guardrail-Benchmark auf öffentlichen Daten", "",
             "Erzeugt mit `python scripts/benchmark_datasets.py` (Daten: `python scripts/fetch_datasets.py`).",
             "", "## 1. Fehlalarme auf Tickets ohne Geheimnisse", "",
             "| Korpus | Tickets | mit Fund | Fehlalarm-Quote | Funde | Laufzeit |",
             "|---|---|---|---|---|---|"]
    for r in fa:
        lines.append(f"| {r['corpus']} | {r['n']} | {r['flagged']} | {r['flagged'] / max(r['n'], 1):.2%} | "
                     f"{r['spans']} | {r['s']:.1f} s |")
    if not fa:
        lines.append("| – | Daten fehlen | | | | |")
    lines += ["", "## 2. Erkennung echter Hersteller-Standardpasswörter (DefaultCreds, MIT)", "",
              "Jedes Paar Benutzer/Passwort wird in eine typische Notiz-Formulierung eingesetzt.", "",
              "| Formulierung | Art | erkannt | Quote | verpasst (Art des Passworts) |", "|---|---|---|---|---|"]
    for r in rc:
        miss = ", ".join(f"{k}: {v}" for k, v in sorted(r["missed"].items())) or "–"
        lines.append(f"| `{r['template']}` | {r['kind']} | {r['caught']}/{r['n']} | "
                     f"{r['caught'] / max(r['n'], 1):.1%} | {miss} |")
    lines += ["", "**Lesart.** Nach einem klaren Schlüsselwort mit Doppelpunkt oder Verb wird fast jedes",
              "Standardpasswort erkannt; die Lücken sind Passwörter, die zugleich Füllwörter sind (`manager`, `mail`).",
              "In Login-Paaren und nach einem Gedankenstrich sind die Verpassten fast nur gewöhnliche Wörter",
              "(`friend`, `access`, `operator`) mit anderem Benutzernamen: absichtlich nicht erkannt, weil",
              "`Account admin/user` oder `Passwort - Test erfolgreich` sonst Fehlalarme würden.",
              "Paare mit gleichem Benutzer und Passwort (`admin/admin`) und Passwörter mit Ziffern oder",
              "Sonderzeichen (`admin/1234`, `!admin`) werden erkannt.", "",
              "Lizenzen: DefaultCreds MIT; tickets_de CC BY-NC 4.0 (Tobi-Bueck/customer-support-tickets);",
              "zenodo_it CC BY 4.0 (doi:10.5281/zenodo.7426225). Rohdaten werden nicht eingecheckt.", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "docs" / "dataset_benchmark.md"))
    ap.add_argument("--show", action="store_true", help="print every flagged snippet")
    a = ap.parse_args()
    if not EXT.exists():
        print("Keine Daten: zuerst python scripts/fetch_datasets.py", file=sys.stderr)
        return 1
    fa = false_alarms(a.show)
    rc = recall(default_pairs())
    md = to_markdown(fa, rc)
    Path(a.out).write_text(md, "utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
