"""Command line interface:  techdoc --help

Exit codes: 0 ok, 1 write blocked / check failed, 2 input error.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
import yaml
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .adapters import ADAPTER_NAMES, get_adapter
from .edits import map_section, parse_edit
from .textio import read_text_any
from .config import PROJECT_ROOT, ConfigError, load_config, resolve_path
from .dynamics import DynamicsClient, WriteBlocked, append_audit
from .outbox_queue import OutboxQueue, queue_path
from .secret_registry import KEY_ENV, SecretRegistry, load_key, registry_path
from .evaluation import (blind_fingerprint, blind_freeze_status, blind_root, find_case, is_blind_set,
                         load_blind_cases, load_cases,
                         run_eval, summary, to_markdown)
from .guardrail import scan_and_redact
from .history_scan import UnsupportedFormat, read_records, scan_records, write_report
from .models import SECTION_LABELS, SECTIONS, Bericht, DraftResult, Eintrag, Herkunft
from . import identity
from .pipeline import InputError, approve as approve_draft, run_pipeline

app = typer.Typer(add_completion=False, no_args_is_help=True, help="TechDoc Agent – IT-Einsatzdokumentation mit Geheimnisschutz")
console = Console()
err_console = Console(stderr=True)



@app.callback()
def _check_config() -> None:
    """Fail early with a readable message if config.yaml or an override is invalid."""
    try:
        load_config()
    except ConfigError as exc:
        err_console.print(f"[red]Konfiguration ungültig: {exc}[/red]")
        raise typer.Exit(2) from None

def _load_input(case: Optional[str], note: Optional[Path], ticket: Optional[Path]) -> tuple[str, dict]:
    if case:
        c = find_case(case)
        return c.note, c.ticket
    if not (note and ticket):
        raise typer.BadParameter("Szenario-ID (z. B. S07) oder --note und --ticket angeben")
    try:
        return read_text_any(note), json.loads(read_text_any(ticket))
    except json.JSONDecodeError as exc:
        console.print(f"[red]Ticket-JSON ungültig: Zeile {exc.lineno}, Spalte {exc.colno}[/red]")
        raise typer.Exit(2) from None
    except OSError as exc:
        console.print(f"[red]Datei nicht lesbar: {exc.filename}[/red]")
        raise typer.Exit(2) from None


MODEL_SECTION = {"ollama": "ollama", "claude": "claude", "anthropic": "claude", "openai_compat": "openai_compat"}


def _cfg(adapter: Optional[str], model: Optional[str] = None) -> dict:
    cfg = load_config()
    if adapter:
        if adapter not in ADAPTER_NAMES and adapter not in ("regelbasiert", "anthropic"):
            raise typer.BadParameter(f"Adapter muss einer von {', '.join(ADAPTER_NAMES)} sein")
        cfg["adapter"] = adapter
    if model:
        sec = MODEL_SECTION.get(cfg["adapter"])
        if sec is None:
            raise typer.BadParameter(f"--model gilt für ollama, claude und openai_compat, nicht für {cfg['adapter']}")
        cfg.setdefault(sec, {})["model"] = model
    return cfg


MODEL_OPT = typer.Option(None, "--model", "-m", help="Modell für den gewählten Adapter, z. B. qwen3:8b oder claude-sonnet-5-5")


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


def _edit_in_editor(d: DraftResult) -> dict:
    """Open the draft as YAML in $EDITOR and return the edited mapping (section name -> lines)."""
    data = {SECTION_LABELS[s]: [e.text for e in d.bericht.section(s)] for s in SECTIONS}
    header = ("# Bericht bearbeiten: ein Eintrag pro Zeile. Speichern und schließen zum Übertragen.\n"
              "# Keine Passwörter oder Schlüssel eintragen – die Übertragung wird sonst blockiert.\n")
    with tempfile.NamedTemporaryFile("w+", suffix=".yaml", delete=False, encoding="utf-8") as fh:
        fh.write(header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
        path = fh.name
    try:
        editor = os.environ.get("EDITOR") or os.environ.get("VISUAL") or "nano"
        subprocess.call([*editor.split(), path])
        try:
            edited = yaml.safe_load(read_text_any(path))
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f" (Zeile {mark.line + 1})" if mark else ""
            console.print(f"[red]Bearbeitung ist kein gültiges YAML{where}. Es wurde nichts geschrieben.[/red]")
            raise typer.Exit(2) from None
    finally:
        Path(path).unlink(missing_ok=True)
    if edited is None:
        return {}
    if not isinstance(edited, dict):
        console.print("[red]Bearbeitung muss Abschnitte mit Einträgen enthalten. Es wurde nichts geschrieben.[/red]")
        raise typer.Exit(2)
    return edited


def bericht_from_texts(d: DraftResult, texts: dict) -> Bericht:
    """Rebuild a report from edited lines (kept for scripts; approve() accepts the dict directly)."""
    return parse_edit(texts, d.bericht).bericht


@app.command()
def run(case: Optional[str] = typer.Argument(None, help="Szenario/Variante, z. B. S07 oder V12"),
        note: Optional[Path] = typer.Option(None, "--note", help="Notiz-Datei (.txt)"),
        ticket: Optional[Path] = typer.Option(None, "--ticket", help="Ticket-Datei (.json)"),
        adapter: Optional[str] = typer.Option(None, "--adapter", "-a", help="rule_based | ollama | claude | azure | openai_compat"),
        model: Optional[str] = MODEL_OPT,
        as_json: bool = typer.Option(False, "--json", help="Entwurf als JSON ausgeben")) -> None:
    """Entwurf erzeugen (es wird nichts geschrieben)."""
    n, t = _load_input(case, note, ticket)
    cfg = _cfg(adapter, model)
    try:
        d = run_pipeline(n, t, get_adapter(cfg), cfg)
    except InputError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None
    if as_json:
        typer.echo(d.model_dump_json(indent=2))
    else:
        print_draft(d)


queue_app = typer.Typer(no_args_is_help=True, help="Sende-Warteschlange (freigegebene Berichte, die Dynamics noch nicht angenommen hat)")
app.add_typer(queue_app, name="queue")


def _queue() -> tuple[OutboxQueue, dict]:
    cfg = _cfg(None)
    return OutboxQueue(queue_path(cfg)), cfg


@queue_app.command("status")
def queue_status(failed: bool = typer.Option(False, "--failed", help="nur fehlgeschlagene Aufträge")) -> None:
    """Zähler und die letzten Aufträge (nur Metadaten, keine Inhalte)."""
    q, _ = _queue()
    st = q.stats()
    console.print(f"Wartend: {st['pending']} · Zugestellt: {st['sent_total']} · Fehlgeschlagen: {st['failed_total']}")
    t = Table()
    for c in ("Auftrag", "Ticket", "Status", "Versuche", "Letzter Fehler"):
        t.add_column(c)
    for j in q.jobs("failed" if failed else None, limit=20):
        t.add_row(str(j["id"]), j["ticket_id"], j["status"], str(j["attempts"]), (j["last_error"] or "")[:80])
    console.print(t)


@queue_app.command("run")
def queue_run(wait: bool = typer.Option(False, "--wait", help="warten, bis nichts mehr ansteht (Retry-After beachten)"),
              timeout: float = typer.Option(120, "--timeout", help="höchstens so viele Sekunden warten")) -> None:
    """Fällige Aufträge an Dynamics senden (Worker; in Produktion eine Azure Function)."""
    q, cfg = _queue()
    client = DynamicsClient(cfg, resolve_path(cfg, "outbox"))
    audit = resolve_path(cfg, "audit_log")

    def log(st: dict) -> None:
        append_audit(audit, {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": "nachgesendet",
                             "ticket_id": st["ticket_id"], "queue_job": st["id"], "target": st["target"],
                             "status": st["result"], "attempts": st["attempts"], "payload_sha256": st["payload_sha256"]})
    r = q.drain(client, wait=wait, timeout_s=timeout, on_sent=log)
    console.print(f"Zugestellt: {r['sent']} · fehlgeschlagen: {r['failed']} · noch wartend: {r['pending']}")
    raise typer.Exit(0 if r["pending"] == 0 and r["failed"] == 0 else 1)


@queue_app.command("retry")
def queue_retry(job: int = typer.Argument(..., help="Auftragsnummer aus `techdoc queue status --failed`")) -> None:
    """Einen fehlgeschlagenen Auftrag wieder einreihen (nach Prüfung durch eine Person)."""
    q, _ = _queue()
    if not q.retry(job):
        console.print(f"[red]Auftrag {job} ist nicht fehlgeschlagen oder schon zugestellt[/red]")
        raise typer.Exit(1)
    console.print(f"Auftrag {job} wieder eingereiht. Senden: `techdoc queue run`")


@app.command()
def purge(dry_run: bool = typer.Option(False, "--dry-run", help="nur zählen, nichts löschen")) -> None:
    """Löschkonzept umsetzen: alte Audit-Zeilen, zugestellte/fehlgeschlagene Aufträge, alte Berichtsversionen."""
    from .retention import purge as do_purge
    cfg = _cfg(None)
    r = do_purge(cfg, dry_run=dry_run)
    verb = "würde löschen" if dry_run else "gelöscht"
    console.print(f"{verb}: {r['audit_lines']} Audit-Zeilen · {r['queue_sent']} zugestellte und "
                  f"{r['queue_failed']} fehlgeschlagene Aufträge · {r['history_files']} alte Berichtsversionen · "
                  f"{r['registry_rotated']} rotierte Registereinträge")


debt_app = typer.Typer(no_args_is_help=True, help="Geheimnis-Schulden: in Notizen gesehene Zugangsdaten, die rotiert werden müssen")
app.add_typer(debt_app, name="debt")


def _registry() -> SecretRegistry:
    key = load_key()
    if key is None:
        console.print(f"[red]Register aus: {KEY_ENV} ist nicht gesetzt (mindestens 32 Zeichen; in Produktion aus Azure Key Vault)[/red]")
        raise typer.Exit(2)
    return SecretRegistry(registry_path(_cfg(None)), key)


@debt_app.command("list")
def debt_list(alle: bool = typer.Option(False, "--alle", help="auch bereits rotierte")) -> None:
    """Offene Rotationen: je Zugangsdatum und Kunde, mit Alter und Wiederverwendung (keine Werte, keine Namen)."""
    reg = _registry()
    rows = reg.debts(include_rotated=alle)
    s = reg.summary()
    console.print(f"Offen: {s['offen']} · älter als 30 Tage: {s['aelter_30_tage']} · "
                  f"bei mehreren Kunden verwendet: {s['ueber_kunden_wiederverwendet']}")
    t = Table()
    for c in ("Nr.", "Kennung", "Typ", "Status", "Alter (Tage)", "Tickets", "andere Kunden"):
        t.add_column(c)
    for r in rows:
        t.add_row(str(r["id"]), r["kennung"], r["typ"], r["status"], str(r["alter_tage"]), r["tickets"],
                  str(r["andere_kunden"]))
    console.print(t)


@debt_app.command("proposals")
def debt_proposals() -> None:
    """Vorschläge „kein Geheimnis“ (Ausnahmen je Kunde), die auf eine Entscheidung warten."""
    t = Table(title="Ausnahme-Vorschläge")
    for c in ("Nr.", "Ticket", "Form", "Kontext (geschwärzt)", "von"):
        t.add_column(c)
    for p in _registry().proposals():
        t.add_row(str(p["id"]), p["ticket_id"], p["shape"], p["kontext"][:80], p["proposed_by"])
    console.print(t)


@debt_app.command("decide")
def debt_decide(nr: int = typer.Argument(...), erlauben: bool = typer.Option(..., "--erlauben/--ablehnen"),
                user: Optional[str] = typer.Option(None, "--user", "-u"), grund: str = typer.Option("", "--grund")) -> None:
    """Ausnahme-Vorschlag erlauben oder ablehnen (nur Teamleitung)."""
    try:
        who = identity.require(identity.find_user(user or os.environ.get("TECHDOC_USER", ""), _cfg(None)), "review")
    except identity.NotAllowed as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None
    try:
        done = _registry().decide(nr, erlauben, who.id, grund)
    except PermissionError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    if not done:
        console.print(f"[red]Vorschlag {nr} nicht gefunden oder schon entschieden[/red]")
        raise typer.Exit(1)
    console.print(f"Vorschlag {nr} {'erlaubt' if erlauben else 'abgelehnt'} von {who.label()}")


@debt_app.command("resolve")
def debt_resolve(nr: int = typer.Argument(..., help="Nr. aus `techdoc debt list`"),
                 user: Optional[str] = typer.Option(None, "--user", "-u", help="Teamleitung (Id oder Name); Standard: $TECHDOC_USER")) -> None:
    """Als rotiert markieren (nur Teamleitung)."""
    try:
        who = identity.require(identity.find_user(user or os.environ.get("TECHDOC_USER", ""), _cfg(None)), "review")
    except identity.NotAllowed as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None
    n = _registry().resolve(nr, who.id)
    if not n:
        console.print(f"[red]Nr. {nr} nicht gefunden oder schon rotiert[/red]")
        raise typer.Exit(1)
    console.print(f"Als rotiert markiert ({n} Sichtung(en)) von {who.label()}")


@app.command()
def briefing(kunde: str = typer.Argument(..., help="Kundenname wie im Ticket, z. B. 'Bäckerei Schulze'")) -> None:
    """Briefing vor dem Einsatz: letzte Einsätze, offene Folgeaufgaben, Änderungen, offene Rotationen."""
    from .briefing import build
    cfg = _cfg(None)
    key = load_key()
    reg = SecretRegistry(registry_path(cfg), key) if key else None
    from rich.markdown import Markdown
    console.print(Markdown(build(kunde, resolve_path(cfg, "outbox"), reg).markdown()))


@app.command()
def drift(tage: int = typer.Option(7, "--tage", help="aktueller Zeitraum in Tagen (Vergleich: die 4 Wochen davor)")) -> None:
    """Drift-Überwachung aus dem Audit-Log: nur Summen, nie je Person."""
    from .drift import analyse, read_audit
    r = analyse(read_audit(resolve_path(_cfg(None), "audit_log")), days=tage)
    console.print(f"Berichte: {r['berichte_jetzt']} jetzt · {r['berichte_vorher']} im Vergleichszeitraum")
    for h in r["hinweise"]:
        console.print(f"[yellow]{h}[/yellow]")
    for d in r["drift"]:
        console.print(("[red]" if d.alert else "") + d.text() + ("[/red]" if d.alert else ""))
    if any(d.alert for d in r["drift"]) or any("Selbsttest" in h for h in r["hinweise"]):
        raise typer.Exit(1)


@app.command("canary")
def canary_cmd() -> None:
    """Selbsttest des Geheimnisfilters mit frischen, zufälligen Testgeheimnissen (für Cron / Container-Job)."""
    from . import canary
    cfg = _cfg(None)
    r = canary.run(cfg)
    canary.audit(cfg, r)
    if r.ok:
        console.print(f"[green]Selbsttest bestanden[/green]: {r.checked} Prüfungen in {r.ms} ms")
        return
    console.print(f"[red]Selbsttest FEHLGESCHLAGEN[/red]: {', '.join(r.failed)} – Entwürfe sind gesperrt")
    raise typer.Exit(1)


@app.command()
def users() -> None:
    """Demo-Benutzer und Rollen (simuliertes Entra ID)."""
    t = Table(title="Benutzer (Demo, simuliert Entra ID)")
    for c in ("Id", "Name", "Rolle", "Rechte"):
        t.add_column(c)
    for u in identity.directory(_cfg(None)).values():
        t.add_row(u.id, u.name, u.rolle, ", ".join(sorted(u.rechte)))
    console.print(t)


@app.command()
def approve(case: Optional[str] = typer.Argument(None),
            note: Optional[Path] = typer.Option(None, "--note"),
            ticket: Optional[Path] = typer.Option(None, "--ticket"),
            adapter: Optional[str] = typer.Option(None, "--adapter", "-a"),
            model: Optional[str] = MODEL_OPT,
            edit: bool = typer.Option(False, "--edit", help="Entwurf im $EDITOR bearbeiten"),
            yes: bool = typer.Option(False, "--yes", "-y", help="Ohne Rückfrage freigeben"),
            user: Optional[str] = typer.Option(None, "--user", "-u",
                                     help="Angemeldeter Benutzer (Id oder Name, siehe `techdoc users`); Standard: $TECHDOC_USER"),
            answer: list[str] = typer.Option([], "--answer", help="Antwort auf Rückfrage (Reihenfolge wie angezeigt)"),
            add: list[str] = typer.Option([], "--add", help="Zusätzlicher Eintrag 'abschnitt:Text', z. B. 'arbeiten:Outlook-Profil neu angelegt'")) -> None:
    """Entwurf erzeugen, optional bearbeiten, freigeben und an Dynamics (Mock) übertragen."""
    n, t = _load_input(case, note, ticket)
    cfg = _cfg(adapter, model)
    try:
        session = identity.require(identity.find_user(user or os.environ.get("TECHDOC_USER", ""), cfg), "approve")
    except identity.NotAllowed as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None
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
    final: dict = (_edit_in_editor(d) if edit else
                   {s: [e.model_dump(mode="json") for e in d.bericht.section(s)] for s in SECTIONS})
    for a in add:
        sec, sep, text = a.partition(":")
        if not sep or not sec.strip() or not text.strip():
            console.print(f"[red]--add ungültig: erwartet 'abschnitt:Text', z. B. 'arbeiten:Kabel getauscht'[/red]")
            raise typer.Exit(2)
        key = map_section(sec) or sec.strip()     # unknown names are kept and flagged by approve()
        existing = final.get(key)
        final[key] = ([] if existing is None else existing if isinstance(existing, list) else [existing]) + [text.strip()]
    if not yes and not typer.confirm("Freigeben und an Dynamics übertragen?", default=False):
        console.print("Verworfen. Es wurde nichts geschrieben.")
        raise typer.Exit(0)
    try:
        res = approve_draft(d, final, user=session, cfg=cfg)
    except WriteBlocked as exc:
        console.print(Panel("\n".join(exc.reasons), title="Übertragung blockiert", style="red"))
        raise typer.Exit(1) from None
    console.print(Panel(f"Status: {res.status} · Ziel: {res.ziel}\nArbeitsauftrag: {res.workorder_id}\nDatei: {res.pfad}\n"
                        f"Bearbeitungsquote: {res.edit_rate:.0%}",
                        title="Freigegeben – in der Warteschlange" if res.status == "in_warteschlange" else "Übertragen",
                        style="yellow" if res.status == "in_warteschlange" else "green"))
    for h in res.hinweise:
        console.print(f"[yellow]Hinweis:[/] {h}")


@app.command("eval")
def eval_cmd(adapter: Optional[str] = typer.Option(None, "--adapter", "-a"),
             model: Optional[str] = MODEL_OPT,
             out: Optional[Path] = typer.Option(None, "--out", help="Markdown-Ergebnis, z. B. docs/results.md"),
             variants: bool = typer.Option(True, "--variants/--no-variants"),
             only: Optional[str] = typer.Option(None, "--only", help="z. B. S01,S07"),
             case_set: str = typer.Option("scenarios", "--set", help="scenarios (S01–S12 + V01–V30) | blind (data/blind) | blind2 … (later rounds)")) -> None:
    """Alle Szenarien (und Varianten) auswerten: Leaks, F1, Grounding, Rückfragen, Latenz."""
    if case_set != "scenarios" and not is_blind_set(case_set):
        console.print(f"[red]Unbekannter Satz {case_set!r}: scenarios, blind, blind2 …[/red]")
        raise typer.Exit(2)
    cfg = _cfg(adapter, model)
    ad = get_adapter(cfg)
    note = ""
    if is_blind_set(case_set):
        root = blind_root(case_set)
        if not load_blind_cases(root):
            console.print(f"[red]Kein Blind-Testsatz in data/{case_set}/ (scripts/generate_blind.py oder scripts/blind_set.py import)[/red]")
            raise typer.Exit(2)
        status = blind_freeze_status(root)
        console.print(f"Blind-Testsatz data/{case_set}: {status}" + ("" if status == "frozen" else
                      f" – erst `python scripts/blind_set.py --set {case_set} freeze`, dann einmal auswerten"))
        fp = hashlib.sha256(json.dumps(blind_fingerprint(root), sort_keys=True).encode()).hexdigest()[:12]
        note = (f"Blind set: {len(load_blind_cases(root))} notes from data/{case_set}/, status **{status}**, "
                f"set fingerprint `{fp}` (SHA-256 over all input files).")
    rows = run_eval(ad, cfg, include_variants=variants, only=only.split(",") if only else None, case_set=case_set)
    s = summary(rows)
    t = Table(title=f"Evaluation – {ad.describe()}")
    t.add_column("Kennzahl")
    t.add_column("Wert")
    for k, v in s.items():
        t.add_row(k, str(v))
    console.print(t)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(to_markdown(rows, ad.describe(), note), encoding="utf-8")
        (out.with_suffix(".json")).write_text(json.dumps({"summary": s, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        console.print(f"Geschrieben: {out}")
    if s["secrets_leaked"]:
        raise typer.Exit(1)


@app.command()
def scan(path: str = typer.Argument("-", help="Datei oder '-' für stdin")) -> None:
    """Nur den Geheimnisfilter auf einen Text anwenden."""
    try:
        text = sys.stdin.read() if path == "-" else read_text_any(path)
    except OSError as exc:
        console.print(f"[red]Datei nicht lesbar: {exc.filename}[/red]")
        raise typer.Exit(2) from None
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
    except UnsupportedFormat as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from None
    except OSError as exc:
        console.print(f"[red]Export nicht lesbar: {exc.filename}[/red]")
        raise typer.Exit(2) from None
    except (json.JSONDecodeError, UnicodeError, csv.Error) as exc:
        console.print(f"[red]Export nicht lesbar: {type(exc).__name__}[/red]")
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
        note = ""
        if avail and a.is_cloud:
            # credentials found offline; a free live request shows whether they still work
            avail, why = a.verify()
            note = f"  ({why})"
        console.print(f"  {name:14} {'[green]verfügbar[/]' if avail else '[yellow]nicht verfügbar[/]'}  {a.describe()}{note}")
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
