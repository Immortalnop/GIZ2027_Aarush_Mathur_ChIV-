"""run_pipeline() produces a draft; approve() is the only function that writes.

Pipeline order
 1. load note + ticket
 2. guardrail pass 1 on the note and every ticket field (findings keep types only)
 3. prompt-injection quarantine
 4. extraction via the configured adapter (retry, fallback)
 5. guardrail pass 2 on the model output
 6. grounding checks -> unsupported entries removed
 7. exposure response (system follow-up tasks) + up to 3 German follow-up questions
 -> DraftResult (nothing written yet)
 approve(): guardrail pass 3 on the edited report -> final gate -> Dynamics -> audit line
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from . import billing, canary, changes, egress, grounding, identity, questions, secret_registry
from .adapters import BaseAdapter, get_adapter
from .config import load_config, resolve_path
from .edits import ParsedEdit, parse_edit
from .dynamics import DynamicsClient, WriteBlocked, append_audit, build_payload, workorder_id
from .outbox_queue import OutboxQueue, queue_path
from .extract import extract
from .guardrail import RedactionContext, SecretLeakError, scan_and_redact, scan_obj
from .guardrail import llm_check as l4
from .injection import quarantine, quarantine_obj
from .models import (SECTIONS, ApprovalResult, Bericht, DraftResult, Eintrag, Finding, Herkunft, Rueckfrage,
                     Ticket)

log = logging.getLogger("techdoc.pipeline")


class InputError(ValueError):
    """Unusable input (German message, safe to show)."""


class GuardrailSelfTestFailed(InputError):
    """The canary self-test failed: no drafts until fixed (German message, names only)."""


EXPOSURE_TASKS: dict[str, str] = {
    "PASSWORT": "Passwort ändern bzw. Änderung erzwingen und nur im Passwortmanager hinterlegen (stand im Klartext in Notiz/Ticket)",
    "ZUGANGSDATEN": "Zugangsdaten ändern und nur im Passwortmanager hinterlegen (standen im Klartext in Notiz/Ticket)",
    "UMSCHRIEBEN": "Umschriebenes Passwort ändern – Bildungsregel stand im Klartext in der Notiz",
    "WLAN_KEY": "WLAN-Schlüssel ändern, falls er weitergegeben wurde, und im Passwortmanager hinterlegen",
    "API_KEY": "API-Schlüssel rotieren und nur im Key Vault/Passwortmanager speichern (stand im Klartext)",
    "TOKEN": "Token widerrufen und neu ausstellen (stand im Klartext)",
    "CONNECTION_STRING": "Speicherschlüssel rotieren und Connection String nur im Key Vault speichern (stand im Klartext)",
    "PRIVATE_KEY": "Privaten Schlüssel als kompromittiert behandeln und neues Schlüsselpaar erzeugen",
    "RECOVERY_KEY": "BitLocker-Wiederherstellungsschlüssel neu generieren (wurde verwendet und stand im Klartext)",
    "PIN": "PIN ändern (stand im Klartext)",
    "LIZENZSCHLUESSEL": "Lizenzschlüssel nur in der Lizenzverwaltung dokumentieren",
    "KODIERT": "Kodiert übermitteltes Geheimnis prüfen und rotieren",
    "HOCH_ENTROPIE": "Entfernte Zeichenfolge prüfen: falls Schlüssel/Passwort, bitte rotieren",
}
SOURCE_CLEANUP_TASK = "Klartext-Geheimnis im Quellsystem (Ticket/Notiz-App) löschen"


def _audit_path(cfg: dict[str, Any]) -> Any:
    try:
        return resolve_path(cfg, "audit_log")
    except (KeyError, TypeError):
        return None


def _ticket_text(obj: Any) -> str:
    parts: list[str] = []

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str):
            parts.append(o)
    walk(obj)
    return "\n".join(parts)


def _exposure_items(findings: list[Finding]) -> list[Eintrag]:
    by_type: dict[str, list[str]] = {}
    for f in findings:
        if f.typ == "SCAN_FEHLER":
            continue
        by_type.setdefault(f.typ, [])
        if f.platzhalter not in by_type[f.typ]:
            by_type[f.typ].append(f.platzhalter)
    items = [Eintrag(text=EXPOSURE_TASKS.get(t, EXPOSURE_TASKS["HOCH_ENTROPIE"]), quelle=", ".join(phs),
                     herkunft=Herkunft.SYSTEM) for t, phs in by_type.items()]
    if items:
        items.append(Eintrag(text=SOURCE_CLEANUP_TASK, quelle="", herkunft=Herkunft.SYSTEM))
    return items


def run_pipeline(note: str | None, ticket: dict[str, Any] | Ticket, adapter: BaseAdapter | None = None,
                 cfg: dict[str, Any] | None = None, *, answers: list[Rueckfrage] | None = None) -> DraftResult:
    t0 = time.perf_counter()
    cfg = cfg or load_config()
    adapter = adapter or get_adapter(cfg)

    if isinstance(ticket, Ticket):
        ticket_raw: Any = ticket.model_dump()
    elif isinstance(ticket, str):
        try:
            ticket_raw = json.loads(ticket.lstrip("\ufeff"))
        except json.JSONDecodeError as exc:
            raise InputError(f"Ticket-JSON ungültig (Zeile {exc.lineno}, Spalte {exc.colno})") from None
    else:
        ticket_raw = ticket
    if not isinstance(ticket_raw, dict):
        raise InputError("Ticket muss ein JSON-Objekt sein")
    note = "" if note is None else str(note)
    if answers:
        # answers become extra note lines; they pass the guardrail like everything else
        note += "\n" + "\n".join(a.antwort.strip() for a in answers if a.antwort.strip())

    # ---- guardrail self-test (canary): fail closed if the live guardrail misses a fresh canary
    selftest = canary.ensure(cfg)
    if not selftest.ok:
        raise GuardrailSelfTestFailed(
            f"Geheimnisfilter-Selbsttest fehlgeschlagen ({', '.join(selftest.failed)}) – Entwürfe sind gesperrt, "
            "bis die Ursache behoben ist (Prüfung: techdoc canary)")

    # ---- pass 1: before anything else sees the data (also before validation errors could echo values)
    fp_key = secret_registry.load_key()
    allow = frozenset()
    if fp_key is not None and isinstance(ticket_raw, dict):
        allow = secret_registry.SecretRegistry(secret_registry.registry_path(cfg), fp_key).allowed(
            str(ticket_raw.get("kunde") or ""))
    ctx = RedactionContext(fp_key=fp_key, allow_fps=allow)
    gcfg = cfg.get("guardrail", {})
    llm_check = None
    l4_mode = l4.mode_of(gcfg.get("llm_check", "off"))
    l4_down = False
    l4_remote = False
    if l4_mode != "off" and not egress.is_trusted_url(cfg["ollama"]["url"], cfg):
        # layer 4 reads unredacted sentences: it only ever runs on this machine (or a listed host)
        l4_remote, l4_mode = True, "off"
    if l4_mode != "off":
        if l4.reachable(cfg["ollama"]["url"]):
            llm_check = l4.make_llm_check(cfg["ollama"]["url"], gcfg.get("llm_check_model", "qwen3:8b"),
                                          only_uncertain=l4_mode == "uncertain")
        else:
            l4_down = True
    emin = int(gcfg.get("entropy_min_len", 16))
    red_note, f_note = scan_and_redact(note, ctx, feld="notiz", entropy_min_len=emin, llm_check=llm_check)
    red_ticket, f_ticket = scan_obj(ticket_raw, ctx, entropy_min_len=emin, llm_check=llm_check)
    findings = f_note + f_ticket
    if ctx.allowlisted:
        ctx.warnings.append(f"{ctx.allowlisted} Zeichenfolge(n) nicht geschwärzt: von der Teamleitung für diesen Kunden "
                            "als „kein Geheimnis“ freigegeben")
    if l4_remote:
        ctx.warnings.append("Schicht 4 (lokales Modell) nicht ausgeführt: der Ollama-Server liegt nicht auf diesem "
                            "Rechner und steht nicht unter egress.trusted_hosts – ungeschwärzte Sätze verlassen "
                            "den Rechner nie")
    if l4_down and (l4.candidate_sentences(red_note) or l4.candidate_sentences(json.dumps(red_ticket, ensure_ascii=False))):
        ctx.warnings.append("Schicht 4 (lokales Modell) nicht erreichbar: Sätze mit Zugangsdaten-Begriffen ohne "
                            "Fund wurden nicht zusätzlich geprüft – bitte bei der Freigabe darauf achten")
    try:
        tk = Ticket.model_validate(red_ticket)
    except ValidationError as exc:
        fields = ", ".join(".".join(map(str, e["loc"])) for e in exc.errors())
        raise InputError(f"Ticket unvollständig oder ungültig: {fields}") from None

    warnings: list[str] = list(ctx.warnings)
    max_chars = int(cfg.get("pipeline", {}).get("max_note_chars", 12000))
    manuell = False
    if len(red_note) > max_chars:
        red_note_model = red_note[:max_chars]
        warnings.append(f"Notiz gekürzt auf {max_chars} Zeichen – bitte Rest manuell prüfen")
        manuell = True
    else:
        red_note_model = red_note

    # ---- prompt-injection quarantine
    q_note, inj_note = quarantine(red_note_model)
    q_ticket, inj_ticket = quarantine_obj(red_ticket)
    injections = inj_note + inj_ticket
    if injections:
        warnings.append(f"Prompt-Injection-Verdacht: {len(injections)} Satz/Sätze isoliert und nicht an das Modell gegeben")

    # ---- extraction
    outcome = extract(adapter, q_note, q_ticket, cfg, ctx=ctx, audit=_audit_path(cfg))
    warnings += outcome.warnings
    manuell = manuell or outcome.manuell_pruefen
    bericht = Bericht(ticket_id=tk.ticket_id, kunde=tk.kunde, techniker=tk.techniker,
                      **{s: [Eintrag(text=i["text"], quelle=i["quelle"], herkunft=Herkunft.MODELL)
                             for i in outcome.sections.get(s, [])] for s in SECTIONS})

    # ---- pass 2: model output
    f_out: list[Finding] = []
    for sec in SECTIONS:
        for e in bericht.section(sec):
            e.text, f1 = scan_and_redact(e.text, ctx, feld=f"bericht.{sec}", entropy_min_len=emin)
            e.quelle, f2 = scan_and_redact(e.quelle, ctx, feld=f"bericht.{sec}.quelle", entropy_min_len=emin)
            f_out += f1 + f2
    if f_out:
        warnings.append(f"Pass 2: {len(f_out)} Geheimnis(se) in der Modellausgabe entfernt")

    # ---- grounding against what the model actually received (+ full redacted note)
    input_text = red_note + "\n" + _ticket_text(red_ticket)
    bericht, violations, removed = grounding.check(bericht, input_text, tk, injections)

    # ---- Änderungen the model forgot: suggested from lasting changes in Arbeiten
    if cfg.get("pipeline", {}).get("suggest_changes", True):
        n_sug = changes.suggest(bericht)
        if n_sug:
            warnings.append(f"{n_sug} Änderung(en) aus den Arbeiten vorgeschlagen (Herkunft „vorschlag“) – bitte prüfen")

    # ---- exposure response + follow-up questions
    bericht.folgeaufgaben += _exposure_items(findings)
    if fp_key is not None and ctx.keyed:
        reg = secret_registry.SecretRegistry(secret_registry.registry_path(cfg), fp_key)
        for hit in reg.check(tk.kunde, ctx.keyed):
            ph = hit["platzhalter"]
            if hit["andere_kunden"]:
                warnings.append(f"{ph} wurde auch bei {hit['andere_kunden']} anderen Kunden gesehen – "
                                "Wiederverwendung über Kunden hinweg")
                bericht.folgeaufgaben.append(Eintrag(
                    text=f"{ph} wird auch bei {hit['andere_kunden']} anderen Kunden verwendet: bei allen betroffenen "
                         "Kunden ändern (Register: techdoc debt list)", herkunft=Herkunft.SYSTEM))
            if hit["rotiert_gemeldet"]:
                warnings.append(f"{ph} war bei diesem Kunden als rotiert gemeldet, steht aber wieder in einer Notiz – "
                                "wurde es wirklich geändert?")
    rq = questions.generate(red_note, tk, bericht, findings,
                            max_questions=int(cfg.get("pipeline", {}).get("max_questions", 3)),
                            ticket_text=_ticket_text({k: v for k, v in red_ticket.items()
                                                      if k not in ("ticket_id", "kunde", "techniker")}))

    abrechnung = billing.assess(bericht, red_note)
    warnings += [billing.warning_text(h) for h in abrechnung["zusatzleistungen"]]

    draft = DraftResult(bericht=bericht, findings=findings + f_out, violations=violations, entfernt=removed,
                        rueckfragen=rq, warnungen=warnings, adapter=outcome.adapter, manuell_pruefen=manuell,
                        redacted_note=red_note, redacted_ticket=red_ticket,
                        latency_s=round(time.perf_counter() - t0, 3), abrechnung=abrechnung)
    draft._ctx = ctx
    log.info("Entwurf %s: %d Funde, %d entfernt, %d Rückfragen, Adapter %s", tk.ticket_id, len(draft.findings),
             len(removed), len(rq), outcome.adapter)
    return draft


# ------------------------------------------------------------------ approval
def _items_key(b: Bericht) -> dict[str, list[str]]:
    return {s: [e.text.strip().lower() for e in b.section(s)] for s in SECTIONS}


def edit_rate(draft: Bericht, final: Bericht) -> float:
    """Share of entries the technician changed, added or deleted (0 = accepted as is)."""
    a, b = _items_key(draft), _items_key(final)
    total = changed = 0
    for s in SECTIONS:
        sa, sb = a[s], b[s]
        total += max(len(sa), len(sb))
        changed += len([x for x in sb if x not in sa]) + max(0, len(sa) - len(sb))
    return round(min(1.0, changed / total), 3) if total else 0.0


def _coerce(edited: Bericht | dict[str, Any] | None, draft: DraftResult) -> ParsedEdit:
    if edited is None:
        parsed = ParsedEdit(bericht=draft.bericht.model_copy(deep=True))
    elif isinstance(edited, Bericht):
        parsed = ParsedEdit(bericht=edited.model_copy(deep=True))
    else:
        parsed = parse_edit(edited, draft.bericht)
    b = parsed.bericht
    # ticket header is locked to the ticket
    b.ticket_id, b.kunde, b.techniker = draft.bericht.ticket_id, draft.bericht.kunde, draft.bericht.techniker
    for s in SECTIONS:
        setattr(b, s, [e for e in b.section(s) if e.text.strip()])
    return parsed


def coerce_bericht(edited: Bericht | dict[str, Any] | None, draft: DraftResult) -> Bericht:
    return _coerce(edited, draft).bericht


def _secret_reason(text: str, ctx: RedactionContext | None, where: str, feld: str) -> str | None:
    _, f = scan_and_redact(text, RedactionContext(), feld=feld)
    if f:
        return f"{where}: Geheimnis erkannt ({', '.join(sorted({x.typ for x in f}))})"
    if ctx is not None and ctx.contains_known_secret(text):
        return f"{where}: ein zuvor entferntes Geheimnis wurde wieder eingefügt"
    return None


def propose_not_secret(draft: DraftResult, platzhalter: str, user: identity.User, cfg: dict[str, Any]) -> tuple[int, str]:
    """A technician says a heuristic redaction is not a secret: a proposal for the team lead.

    Stores only the keyed fingerprint, a character-class mask and the redacted sentence.
    """
    from .explain import proposable
    identity.require(user, "draft")
    ctx = draft._ctx
    f = next((x for x in draft.findings if x.platzhalter == platzhalter), None)
    if f is None or not proposable(f):
        raise WriteBlocked("Nur zufällig wirkende Zeichenfolgen ohne Beschriftung (Schicht 3) können als "
                           "„kein Geheimnis“ vorgeschlagen werden")
    if ctx is None or ctx.fp_key is None or platzhalter not in ctx.keyed:
        raise WriteBlocked("Ausnahmen brauchen TECHDOC_FINGERPRINT_KEY")
    sent = next((ln for ln in draft.redacted_note.splitlines() if platzhalter in ln), platzhalter)
    reg = secret_registry.SecretRegistry(secret_registry.registry_path(cfg), ctx.fp_key)
    try:
        return reg.propose(draft.bericht.kunde, ctx.keyed[platzhalter][1], ctx.shapes.get(platzhalter, "?"),
                           sent.strip(), draft.bericht.ticket_id, user.id)
    except ValueError as exc:
        raise WriteBlocked(str(exc)) from None


def approve(draft: DraftResult, edited: Bericht | dict[str, Any] | None = None, *, approver: str = "",
            cfg: dict[str, Any] | None = None, client: DynamicsClient | None = None,
            user: identity.User | None = None) -> ApprovalResult:
    """Pass 3 + final gate + write. Raises WriteBlocked with German reasons.

    ``user`` is the signed-in session (UI "Angemeldet als", CLI --user): it must hold the
    approve permission, and its name becomes the approver. A bare ``approver`` string is
    accepted for library use and the test suite (no role check).
    """
    cfg = cfg or load_config()
    if user is not None:
        try:
            identity.require(user, "approve")
        except identity.NotAllowed as exc:
            raise WriteBlocked(str(exc)) from None
        approver = user.name
    approver = (approver or "").strip()
    if not approver:
        raise WriteBlocked("Freigebende Person fehlt")
    parsed = _coerce(edited, draft)
    final = parsed.bericht

    ctx: RedactionContext | None = draft._ctx
    reasons: list[str] = list(parsed.fehler)
    if not any(final.section(s) for s in SECTIONS):
        reasons.insert(0, "Bericht ist leer – mindestens einen Eintrag dokumentieren")
    for n, name in enumerate(parsed.namen, 1):
        # never echo the name itself: it may be the secret
        r = _secret_reason(name, ctx, f"Abschnittsname Nr. {n}", "abschnitt")
        if r:
            reasons.append(r)
    for s in SECTIONS:
        for i, e in enumerate(final.section(s), 1):
            for part in (e.text, e.quelle):
                r = _secret_reason(part, ctx, f"{s} Eintrag {i}", s)
                if r:
                    reasons.append(r)
                    break
    for i, u in enumerate(parsed.nicht_zugeordnet, 1):
        r = _secret_reason(u["text"], ctx, f"Nicht zugeordneter Eintrag {i}", "nicht_zugeordnet")
        if r:
            reasons.append(r)
    if reasons:
        raise WriteBlocked(reasons)

    rate = edit_rate(draft.bericht, final)
    payload = build_payload(final, approver=approver, adapter=draft.adapter,
                            redaction_count=len({f.platzhalter for f in draft.findings}), edit_rate=rate,
                            nicht_zugeordnet=parsed.nicht_zugeordnet,
                            abrechnung=billing.assess(final, draft.redacted_note))   # on the report as approved
    blob = json.dumps(payload, ensure_ascii=False)
    try:
        egress.check("dynamics", payload, ctx, audit=_audit_path(cfg))
    except SecretLeakError as exc:
        raise WriteBlocked(f"Abschlussprüfung: {exc}") from None

    client = client or DynamicsClient(cfg, resolve_path(cfg, "outbox"))
    # transactional outbox: stored first, then delivered; throttling or an outage leaves the job
    # queued for `techdoc queue run` instead of losing the approval
    sha = hashlib.sha256(blob.encode()).hexdigest()
    q = OutboxQueue(queue_path(cfg))
    job = q.enqueue(final.ticket_id, payload, sha)
    st = q.deliver(job, client)            # raises WriteBlocked on a permanent rejection (job -> failed)
    if st["status"] == "sent":
        wid, target, path, status = st["workorder_id"], st["target"], st["path"] or "", st["result"]
    else:
        wid, target, path, status = workorder_id(final.ticket_id), "warteschlange", "", "in_warteschlange"
    audit = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ticket_id": final.ticket_id,
        "approver": approver,
        "approver_id": user.id if user else None,
        "approver_rolle": user.rolle if user else None,
        "adapter": draft.adapter,
        "target": target,
        "status": status,
        "payload_sha256": sha,
        "queue_job": job,
        "secrets_redacted": len({f.platzhalter for f in draft.findings}),
        "secret_types": draft.secret_types,
        "removed_unsupported": len(draft.entfernt),
        "edit_rate": rate,
        "unassigned_entries": len(parsed.nicht_zugeordnet),
    }
    append_audit(resolve_path(cfg, "audit_log"), audit)
    if ctx is not None and ctx.keyed and ctx.fp_key is not None:
        # only approved reports count: register the credentials seen (keyed fingerprints only)
        # only certain findings (structural, format, keyword); heuristic ones (layer 3/4) may be false
        # alarms and must not turn into rotation debt
        certain = {f.platzhalter for f in draft.findings if f.layer in (0, 1, 2)}
        secret_registry.SecretRegistry(secret_registry.registry_path(cfg), ctx.fp_key).record(
            final.kunde, final.ticket_id, {ph: v for ph, v in ctx.keyed.items() if ph in certain})
    hinweise = list(parsed.hinweise)
    if status == "in_warteschlange":
        hinweise.append(f"Dynamics ist gerade ausgelastet oder nicht erreichbar: der Bericht ist freigegeben und "
                        f"in der Warteschlange (Auftrag {job}); er wird automatisch nachgesendet (`techdoc queue run`).")
        status_out = "in_warteschlange"
    else:
        status_out = "unveraendert" if status == "unveraendert" else "geschrieben"
    return ApprovalResult(status=status_out, workorder_id=wid,
                          ziel=target, pfad=path, payload=payload, edit_rate=rate, audit=audit,
                          hinweise=hinweise)
