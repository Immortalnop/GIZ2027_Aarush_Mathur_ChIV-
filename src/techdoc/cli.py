"""Command line interface:  techdoc --help

Exit codes: 0 ok, 1 write blocked / check failed, 2 input error.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

import typer
import yaml
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .adapters import ADAPTER_NAMES, get_adapter
from .config import PROJECT_ROOT, load_config
from .dynamics import WriteBlocked
from .evaluation import find_case, load_cases, run_eval, summary, to_markdown
from .guardrail import scan_and_redact
from .history_scan import read_records, scan_records, write_report
from .models import SECTION_LABELS, SECTIONS, Bericht, DraftResult, Eintrag, Herkunft
from .pipeline import InputError, approve as approve_draft, run_pipeline

app = typer.Typer(add_completion=False, no_args_is_help=True, help="TechDoc Agent – IT-Einsatzdokumentation mit Geheimnisschutz")
console = Console()
err_console = Console(stderr=True)


def _load_input(case: Optional[str], note: Optional[Path], ticket: Optional[Path]) -> tuple[str, dict]:
    if case:
        c = find_case(case)
        return c.note, c.ticket
    if not (note and ticket):
        raise typer.BadParameter("Szenario-ID (z. B. S07) oder --note und --ticket angeben")
    try:
        return note.read_text(encoding="utf-8"), json.loads(ticket.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        console.print(f"[red]Ticket-JSON ungültig: Zeile {exc.lineno}, Spalte {exc.colno}[/red]")
        raise typer.Exit(2) from None
    except OSError as exc:
        console.print(f"[red]Datei nicht lesbar: {exc.filename}[/red]")
        raise typer.Exit(2) from None


def _cfg(adapter: Optional[str]) -> dict:
    cfg = load_config()
    if adapter:
        if adapter not in ADAPTER_NAMES and adapter != "regelbasiert":
            raise typer.BadParameter(f"Adapter muss einer von {', '.join(ADAPTER_NAMES)} sein")
        cfg["adapter"] = adapter
    return cfg


def print_draft(d: DraftResult) -> None:
    badge = (f"[bold red]{len({f.platzhalter for f in d.findings})} Geheimnis(se) entfernt ({', '.join(d.secret_types)})[/]"
             if d.findings else "[bold green]Keine Geheimnisse gefunden[/]")
    head = f"Ticket {d.bericht.ticket_id} · {d.bericht.kunde} · {d.bericht.techniker}\nAdapter: {d.adapter} · {d.latency_s:.1f} s\n{badge}"
    if d.manuell_pruefen:
        head += "\n[yellow]Bericht manuell prüfen[/]"
    console.print(Panel(head, title="Entwurf"))
    for sec in SECTIONS:
        t = Table(title=SECTION_LABELS[sec], show_lines=False, expand=True)
        t.add_column("#", width=3)
        t.add_column("Eintrag")
        t.add_column("Beleg (Quelle)", style="dim")
        t.add_column("Herkunft", width=8)
        for i, e in enumerate(d.bericht.section(sec), 1):
            t.add_row(str(i), e.text, e.quelle, e.herkunft.value)
        if not d.bericht.section(sec):
            t.add_row("–", "keine", "", "")
        console.print(t)
    if d.entfernt:
        t = Table(title="Entfernt: nicht belegt", style="yellow")
        t.add_column("Abschnitt")
        t.add_column("Eintrag")
        t.add_column("Gründe")
        for r in d.entfernt:
            t.add_row(SECTION_LABELS[r.abschnitt], r.eintrag.text, ", ".join(r.gruende))
        console.print(t)
    for q in d.rueckfragen:
        console.print(f"[cyan]Rückfrage:[/] {q.frage}")
    for w in d.warnungen:
        console.print(f"[yellow]Hinweis:[/] {w}")


def _edit_in_editor(d: DraftResult) -> Bericht:
    data = {SECTION_LABELS[s]: [e.text for e in d.bericht.section(s)] for s in SECTIONS}
    header = ("# Bericht bearbeiten: ein Eintrag pro Zeile. Speichern und schließen zum Übertragen.\n"
              "# Keine Passwörter oder Schlüssel eintragen – die Übertragung wird sonst blockiert.\n")
    with tempfile.NamedTemporaryFile("w+", suffix=".yaml", delete=False, encoding="utf-8") as fh:
        fh.write(header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
        path = fh.name
    try:
        editor = os.environ.get("EDITOR") or os.environ.get("VISUAL") or "nano"
        subprocess.call([*editor.split(), path])
        edited = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    finally:
        Path(path).unlink(missing_ok=True)
    return bericht_from_texts(d, {s: edited.get(SECTION_LABELS[s]) or [] for s in SECTIONS})


def bericht_from_texts(d: DraftResult, texts: dict[str, list[str]]) -> Bericht:
    """Rebuild a report from edited lines, keeping source/origin of unchanged entries."""
    b = d.bericht.model_copy(deep=True)
    for s in SECTIONS:
        old = {e.text: e for e in d.bericht.section(s)}
        items = []
        for t in texts.get(s, []):
            t = " ".join(str(t).split())
            if not t:
                continue
            items.append(old[t] if t in old else Eintrag(text=t, herkunft=Herkunft.TECHNIK))
        setattr(b, s, items)
    return b


@app.command()
def run(case: Optional[str] = typer.Argument(None, help="Szenario/Variante, z. B. S07 oder V12"),
        note: Optional[Path] = typer.Option(None, "--note", help="Notiz-Datei (.txt)"),
        ticket: Optional[Path] = typer.Option(None, "--ticket", help="Ticket-Datei (.json)"),
        adapter: Optional[str] = typer.Option(None, "--adapter", "-a", help="rule_based | ollama | azure | openai_compat"),
        as_json: bool = typer.Option(False, "--json", help="Entwurf als JSON ausgeben")) -> None:
    """Entwurf erzeugen (es wird nichts geschrieben)."""
    n, t = _load_input(case, note, ticket)
    cfg = _cfg(adapter)
    try:
        d = run_pipeline(n, t, get_adapter(cfg), cfg)
    except InputError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None
    if as_json:
        typer.echo(d.model_dump_json(indent=2))
    else:
        print_draft(d)


@app.command()
def approve(case: Optional[str] = typer.Argument(None),
            note: Optional[Path] = typer.Option(None, "--note"),
            ticket: Optional[Path] = typer.Option(None, "--ticket"),
            adapter: Optional[str] = typer.Option(None, "--adapter", "-a"),
            edit: bool = typer.Option(False, "--edit", help="Entwurf im $EDITOR bearbeiten"),
            yes: bool = typer.Option(False, "--yes", "-y", help="Ohne Rückfrage freigeben"),
            approver: str = typer.Option(os.environ.get("USER", ""), "--approver", help="Freigebende Person"),
            answer: list[str] = typer.Option([], "--answer", help="Antwort auf Rückfrage (Reihenfolge wie angezeigt)"),
            add: list[str] = typer.Option([], "--add", help="Zusätzlicher Eintrag 'abschnitt:Text', z. B. 'arbeiten:Outlook-Profil neu angelegt'")) -> None:
    """Entwurf erzeugen, optional bearbeiten, freigeben und an Dynamics (Mock) übertragen."""
    n, t = _load_input(case, note, ticket)
    cfg = _cfg(adapter)
    ad = get_adapter(cfg)
    try:
        d = run_pipeline(n, t, ad, cfg)
        if answer and d.rueckfragen:
            for q, a in zip(d.rueckfragen, answer):
                q.antwort = a
            d = run_pipeline(n, t, ad, cfg, answers=d.rueckfragen)
    except InputError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None
    print_draft(d)
    final = _edit_in_editor(d) if edit else d.bericht.model_copy(deep=True)
    for a in add:
        sec, _, text = a.partition(":")
        sec = sec.strip().lower().replace("ä", "ae")
        if sec not in SECTIONS or not text.strip():
            console.print(f"[red]--add ungültig: {a!r}[/red]")
            raise typer.Exit(2)
        final.section(sec).append(Eintrag(text=text.strip(), herkunft=Herkunft.TECHNIK))
    if not yes and not typer.confirm("Freigeben und an Dynamics übertragen?", default=False):
        console.print("Verworfen. Es wurde nichts geschrieben.")
        raise typer.Exit(0)
    try:
        res = approve_draft(d, final, approver=approver, cfg=cfg)
    except WriteBlocked as exc:
        console.print(Panel("\n".join(exc.reasons), title="Übertragung blockiert", style="red"))
        raise typer.Exit(1) from None
    console.print(Panel(f"Status: {res.status} · Ziel: {res.ziel}\nArbeitsauftrag: {res.workorder_id}\nDatei: {res.pfad}\n"
                        f"Bearbeitungsquote: {res.edit_rate:.0%}", title="Übertragen", style="green"))


@app.command("eval")
def eval_cmd(adapter: Optional[str] = typer.Option(None, "--adapter", "-a"),
             out: Optional[Path] = typer.Option(None, "--out", help="Markdown-Ergebnis, z. B. docs/results.md"),
             variants: bool = typer.Option(True, "--variants/--no-variants"),
             only: Optional[str] = typer.Option(None, "--only", help="z. B. S01,S07")) -> None:
    """Alle Szenarien (und Varianten) auswerten: Leaks, F1, Grounding, Rückfragen, Latenz."""
    cfg = _cfg(adapter)
    ad = get_adapter(cfg)
    rows = run_eval(ad, cfg, include_variants=variants, only=only.split(",") if only else None)
    s = summary(rows)
    t = Table(title=f"Evaluation – {ad.describe()}")
    t.add_column("Kennzahl")
    t.add_column("Wert")
    for k, v in s.items():
        t.add_row(k, str(v))
    console.print(t)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(to_markdown(rows, ad.describe()), encoding="utf-8")
        (out.with_suffix(".json")).write_text(json.dumps({"summary": s, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"Geschrieben: {out}")
    if s["secrets_leaked"]:
        raise typer.Exit(1)


@app.command()
def scan(path: str = typer.Argument("-", help="Datei oder '-' für stdin")) -> None:
    """Nur den Geheimnisfilter auf einen Text anwenden."""
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    clean, findings = scan_and_redact(text)
    typer.echo(clean)
    for f in findings:
        err_console.print(f"[red]{f.platzhalter}[/] Typ {f.typ}, Schicht {f.layer}", highlight=False)


@app.command("scan-history")
def scan_history(export: Path = typer.Argument(..., help="CSV/JSON/JSONL-Export alter Tickets"),
                 out: Optional[Path] = typer.Option(None, "--out", help="Bericht (.md oder .csv)")) -> None:
    """Altbestand nach Klartext-Geheimnissen durchsuchen (nur Typen, nie Werte)."""
    try:
        records = read_records(export)
    except (OSError, json.JSONDecodeError) as exc:
        console.print(f"[red]Export nicht lesbar: {exc}[/red]")
        raise typer.Exit(2) from None
    hits, s = scan_records(records)
    console.print(f"Tickets: {s['tickets_gesamt']} · mit Geheimnis: {s['tickets_mit_geheimnis']} · Funde: {s['funde']}")
    for typ, n in s["nach_typ"].items():
        console.print(f"  {typ}: {n}")
    if out:
        console.print(f"Bericht: {write_report(hits, s, out)}")


@app.command()
def serve(port: int = typer.Option(8765), host: str = typer.Option("127.0.0.1")) -> None:
    """Mock-Dynamics-365-Server starten."""
    import uvicorn
    uvicorn.run("techdoc.mock_server:app", host=host, port=port, log_level="info")


@app.command()
def scenarios() -> None:
    """Szenarien und Varianten auflisten."""
    t = Table(title="Eingaben")
    for col in ("ID", "Typ", "Geheimnisse", "Titel/Beschreibung"):
        t.add_column(col)
    for c in load_cases():
        title = c.expected.get("titel") or json.loads((c.path / "meta.json").read_text(encoding="utf-8"))["beschreibung"]  # type: ignore[operator]
        t.add_row(c.id, c.typ, str(len(c.secrets)), title)
    console.print(t)


@app.command()
def check(smoke: bool = typer.Option(False, "--smoke", help="Kurzer deutscher Testprompt an das lokale Modell")) -> None:
    """Konfiguration und Backends prüfen."""
    cfg = load_config()
    console.print(f"Projekt: {PROJECT_ROOT}\nAdapter (config): {cfg['adapter']}")
    ok = True
    for name in ADAPTER_NAMES:
        a = get_adapter(cfg, name)
        avail = a.available()
        console.print(f"  {name:14} {'[green]verfügbar[/]' if avail else '[yellow]nicht verfügbar[/]'}  {a.describe()}")
        if name == cfg["adapter"] and not avail:
            ok = False
    if smoke:
        a = get_adapter(cfg, "ollama")
        d = run_pipeline("drucker druckt nicht, treiber neu inst., testdruck ok, 10:00-10:30",
                         {"ticket_id": "SMOKE-1", "kunde": "Test", "techniker": "Test"}, a, cfg)
        print_draft(d)
        ok = ok and not d.manuell_pruefen
    raise typer.Exit(0 if ok else 1)


if __name__ == "__main__":
    app()
