"""TechDoc – Streamlit approval UI (German).

Start:  streamlit run app/streamlit_app.py
"""
from __future__ import annotations

import html
import json
import re

import pandas as pd
import streamlit as st

from techdoc.adapters import get_adapter
from techdoc.config import ConfigError, load_config, resolve_path
from techdoc.edits import rows_to_entries
from techdoc.dynamics import WriteBlocked
from techdoc.evaluation import load_cases
from techdoc import briefing, explain, identity, secret_registry, voice
from techdoc.models import SECTION_LABELS, SECTIONS, Bericht, DraftResult, Eintrag, Herkunft
from techdoc.pipeline import InputError, approve, propose_not_secret, run_pipeline

st.set_page_config(page_title="TechDoc – Einsatzbericht", page_icon="🛠️", layout="wide")

ADAPTERS = {"Regelbasiert (ohne Modell)": "rule_based", "Ollama (lokal)": "ollama", "Claude (Cloud, Anthropic API)": "claude",
            "Azure OpenAI (Cloud)": "azure", "OpenAI-kompatibel (Cloud/Server)": "openai_compat"}
COLORS = {"arbeiten": "#dbeafe", "aenderungen": "#fef3c7", "folgeaufgaben": "#dcfce7"}


@st.cache_data
def _cases() -> dict[str, dict]:
    out = {}
    for c in load_cases():
        title = c.expected.get("titel") or json.loads((c.path / "meta.json").read_text(encoding="utf-8"))["beschreibung"]
        out[f"{c.id} – {title}"] = {"note": c.note, "ticket": c.ticket}
    return out


def _state(key: str, default):
    if key not in st.session_state:
        st.session_state[key] = default
    return st.session_state[key]


def _cfg() -> dict:
    try:
        return load_config()
    except ConfigError as exc:
        st.error(f"Konfiguration ungültig: {exc}")
        st.stop()


@st.cache_data(ttl=600, show_spinner=False)
def _verify(adapter_key: str, described: str) -> tuple[bool, str]:
    """Live sign-in check for a cloud model, at most every 10 minutes (sends no note data)."""
    return get_adapter(_cfg(), adapter_key).verify()


def _run(note: str, ticket_text: str, adapter_key: str, answers=None) -> None:
    cfg = _cfg()
    cfg["adapter"] = adapter_key
    try:
        ticket = json.loads(ticket_text)
    except json.JSONDecodeError as exc:
        st.session_state.error = f"Ticket-JSON ungültig (Zeile {exc.lineno}, Spalte {exc.colno})"
        return
    try:
        with st.spinner("Notiz wird analysiert …"):
            st.session_state.draft = run_pipeline(note, ticket, get_adapter(cfg), cfg, answers=answers)
        st.session_state.inputs = (note, ticket_text, adapter_key)
        st.session_state.result = None
        st.session_state.error = None
        st.session_state.blocked = None
        st.session_state.editor_version = st.session_state.get("editor_version", 0) + 1
    except InputError as exc:
        st.session_state.error = str(exc)


def highlight(note: str, quellen: list[tuple[str, str]]) -> str:
    """HTML of the redacted note with sources highlighted and placeholders marked red."""
    text = html.escape(note)
    for q, sec in quellen:
        qe = html.escape(q.strip())
        if len(qe) < 3:
            continue
        idx = text.lower().find(qe.lower())
        if idx >= 0:
            text = (text[:idx] + f'<mark style="background:{COLORS[sec]};padding:0 2px">' + text[idx: idx + len(qe)]
                    + "</mark>" + text[idx + len(qe):])
    text = re.sub(r"\[GEHEIMNIS:[A-Z_]+_\d+\]",
                  lambda m: f'<span style="background:#fee2e2;color:#991b1b;border-radius:4px;padding:0 3px">{m.group(0)}</span>',
                  text)
    return f'<div style="white-space:pre-wrap;font-family:monospace;font-size:0.9em;line-height:1.5">{text}</div>'


def _frame(items: list[Eintrag]) -> pd.DataFrame:
    # "_id" is the entry's original position, hidden in the table. It keeps each row tied to its
    # own source when the technician deletes or reorders rows.
    return pd.DataFrame([{"_id": i, "Eintrag": e.text, "Beleg": e.quelle, "Herkunft": e.herkunft.value}
                         for i, e in enumerate(items)],
                        columns=["_id", "Eintrag", "Beleg", "Herkunft"])


def _from_frame(df: pd.DataFrame, original: list[Eintrag]) -> list[Eintrag]:
    return rows_to_entries(df.to_dict("records"), original)


# ------------------------------------------------------------------ sidebar
cases = _cases()
with st.sidebar:
    st.header("Eingabe")
    mode = st.radio("Quelle", ["Szenario", "Eigene Eingabe"], key="mode", horizontal=True)
    if mode == "Szenario":
        choice = st.selectbox("Szenario", list(cases), key="case")
        note_in = cases[choice]["note"]
        ticket_in = json.dumps(cases[choice]["ticket"], ensure_ascii=False, indent=2)
        with st.expander("Rohdaten anzeigen (ungeschwärzt)"):
            st.caption("Nur zur Demo. Diese Rohdaten verlassen den Rechner nicht.")
            st.code(note_in)
    else:
        if voice.available():
            _audio = st.audio_input("Notiz diktieren (lokal, Whisper – Audio verlässt den Rechner nicht)", key="dictate")
            if _audio is not None and st.session_state.get("dictated_id") != _audio.file_id:
                try:
                    with st.spinner("Transkribiere lokal …"):
                        _said = voice.transcribe(_audio.getvalue(), _cfg())
                except Exception as _exc:      # model missing, unreadable audio: say so, keep the typed note
                    st.error(f"Diktat nicht möglich: {type(_exc).__name__}. Bitte tippen.")
                else:
                    st.session_state.note_custom = (st.session_state.get("note_custom", "") + "\n" + _said).strip()
                st.session_state.dictated_id = _audio.file_id
        note_in = st.text_area("Technikernotiz", height=180, key="note_custom")
        ticket_in = st.text_area("Ticket-JSON", height=180, key="ticket_custom",
                                 value='{\n  "ticket_id": "T-2026-0001",\n  "kunde": "",\n  "techniker": "",\n  "beschreibung": ""\n}')
    adapter_label = st.selectbox("Modell", list(ADAPTERS), key="adapter")
    _ad = get_adapter(_cfg(), ADAPTERS[adapter_label])
    if _ad.leaves_machine:
        _ok, _why = _verify(ADAPTERS[adapter_label], _ad.describe()) if _ad.available() else (False, "Zugang fehlt")
        st.caption(f"{_ad.describe()} · verlässt den Rechner: Eingaben vorher geschwärzt und pseudonymisiert, "
                   "Ausgangsprüfung aktiv" + ("" if _ok else f" · **{_why}** (siehe README)"))
    # simulated Entra ID sign-in: the approver comes from the session, not from a text box
    users = identity.directory(_cfg())
    user_id = st.selectbox("Angemeldet als (Demo, simuliert Entra ID)", list(users), key="user",
                           format_func=lambda k: users[k].label())
    session_user = users[user_id]
    _key = secret_registry.load_key()
    if _key is None:
        st.caption("Wiederverwendungsprüfung aus: TECHDOC_FINGERPRINT_KEY nicht gesetzt")
    elif session_user.can("review"):
        _reg = secret_registry.SecretRegistry(secret_registry.registry_path(_cfg()), _key)
        _sum = _reg.summary()
        _np = len(_reg.proposals())
        with st.expander(f"Geheimnis-Register · {_sum['offen']} offen" + (f" · {_np} Vorschlag/Vorschläge" if _np else ""),
                         expanded=False):
            st.caption(f"Älter als 30 Tage: {_sum['aelter_30_tage']} · bei mehreren Kunden verwendet: "
                       f"{_sum['ueber_kunden_wiederverwendet']} · nur Kennungen, keine Werte oder Namen")
            _props = _reg.proposals()
            for _p in _props:
                st.markdown(f"**Ausnahme-Vorschlag {_p['id']}** ({_p['ticket_id']}, von {_p['proposed_by']}): "
                            f"Form `{_p['shape']}` in „{_p['kontext']}“")
                _a, _b = st.columns(2)
                _own = _p["proposed_by"] == session_user.id        # four-eyes: not your own proposal
                if _own:
                    st.caption("Eigener Vorschlag – eine andere Teamleitung entscheidet.")
                if _a.button("Erlauben", key=f"btn_allow_{_p['id']}", disabled=_own):
                    _reg.decide(_p["id"], True, session_user.id)
                    st.rerun()
                if _b.button("Ablehnen", key=f"btn_deny_{_p['id']}", disabled=_own):
                    _reg.decide(_p["id"], False, session_user.id)
                    st.rerun()
            _rows = _reg.debts()
            if _rows:
                st.dataframe(pd.DataFrame([{"Nr.": r["id"], "Typ": r["typ"], "Alter (Tage)": r["alter_tage"],
                                            "Tickets": r["tickets"], "andere Kunden": r["andere_kunden"]} for r in _rows]),
                             hide_index=True, width="stretch")
                _nr = st.selectbox("Rotiert:", [r["id"] for r in _rows], key="debt_pick")
                if st.button("Als rotiert markieren", key="btn_debt"):
                    _reg.resolve(_nr, session_user.id)
                    st.rerun()
    try:
        _kunde = str(json.loads(ticket_in).get("kunde") or "")
    except (ValueError, AttributeError):
        _kunde = ""
    if _kunde and st.button(f"Briefing vor dem Einsatz ({_kunde})", key="btn_brief", width="stretch"):
        _k2 = secret_registry.load_key()
        st.session_state.briefing = briefing.build(
            _kunde, resolve_path(_cfg(), "outbox"),
            secret_registry.SecretRegistry(secret_registry.registry_path(_cfg()), _k2) if _k2 else None).markdown()
    if st.button("Entwurf erstellen", type="primary", key="btn_run", width="stretch"):
        _run(note_in, ticket_in, ADAPTERS[adapter_label])

st.title("TechDoc – Einsatzbericht")
st.caption("Technikernotiz → strukturierter Bericht · Geheimnisfilter · Freigabe → Dynamics 365 (Mock) · "
           "KI-gestützter Entwurf – jeden Eintrag vor der Freigabe prüfen")

if st.session_state.get("briefing"):
    with st.expander("Briefing vor dem Einsatz", expanded=True):
        st.markdown(st.session_state.briefing)

if st.session_state.get("error"):
    st.error(st.session_state.error)

draft: DraftResult | None = st.session_state.get("draft")
if draft is None:
    st.info("Links ein Szenario wählen oder eine eigene Notiz eingeben und **Entwurf erstellen** klicken.")
    st.stop()

# ------------------------------------------------------------------ status
n_secrets = len({f.platzhalter for f in draft.findings})
c1, c2, c3, c4 = st.columns(4)
with c1:
    if n_secrets:
        st.error(f"🔒 {n_secrets} Geheimnis(se) entfernt ({', '.join(draft.secret_types)})", icon=None)
    else:
        st.success("Keine Geheimnisse gefunden")
if n_secrets:
    with st.expander("Warum geschwärzt?"):
        _seen: set[str] = set()
        for _i, _f in enumerate(draft.findings):
            if _f.platzhalter in _seen:
                continue
            _seen.add(_f.platzhalter)
            _shape = (draft._ctx.shapes.get(_f.platzhalter) if draft._ctx else None)
            st.markdown(f"`{_f.platzhalter}` · Schicht {_f.layer} · {explain.explain(_f)}"
                        + (f" · Form `{_shape}`" if _shape else ""))
            if explain.proposable(_f) and secret_registry.load_key() is not None:
                if st.button("Kein Geheimnis? Ausnahme für diesen Kunden vorschlagen", key=f"btn_prop_{_i}"):
                    try:
                        _pid, _st = propose_not_secret(draft, _f.platzhalter, session_user, _cfg())
                        st.session_state.prop_msg = (f"Vorschlag {_pid}: {_st}" if _st == "vorgeschlagen" else
                                                     f"Vorschlag {_pid} abgelehnt: bereits als Zugangsdatum erfasst")
                    except (WriteBlocked, identity.NotAllowed) as exc:
                        st.session_state.prop_msg = str(exc)
        if st.session_state.get("prop_msg"):
            st.info(st.session_state.prop_msg)
c2.metric("Nicht belegte Einträge entfernt", len(draft.entfernt))
c3.metric("Rückfragen", len(draft.rueckfragen))
c4.metric("Laufzeit", f"{draft.latency_s:.1f} s", help=draft.adapter)
if draft.manuell_pruefen:
    st.warning("Bericht bitte manuell prüfen (Fallback oder gekürzte Eingabe).")
for w in draft.warnungen:
    st.warning(w)

left, right = st.columns([5, 7])

# ------------------------------------------------------------------ edit
with right:
    st.subheader(f"Bericht {draft.bericht.ticket_id}")
    _ab = draft.abrechnung or {}
    _min = _ab.get("arbeitszeit_minuten")
    st.caption(f"Kunde: {draft.bericht.kunde or '–'} · Techniker: {draft.bericht.techniker or '–'} · Modell: {draft.adapter}"
               f" · Arbeitszeit: {f'{_min} min' if _min is not None else 'nicht erkannt'}"
               + (f" · {len(_ab['zusatzleistungen'])} mögliche Zusatzleistung(en)" if _ab.get("zusatzleistungen") else ""))
    edited: dict[str, list[Eintrag]] = {}
    v = st.session_state.get("editor_version", 0)
    for sec in SECTIONS:
        st.markdown(f"**{SECTION_LABELS[sec]}**")
        if any(e.herkunft == Herkunft.VORSCHLAG for e in draft.bericht.section(sec)):
            st.caption("Herkunft „vorschlag“: aus einer dauerhaften Änderung unter Arbeiten übernommen. "
                       "Behalten, anpassen oder Zeile löschen.")
        df = st.data_editor(_frame(draft.bericht.section(sec)), key=f"ed_{sec}_{v}", num_rows="dynamic",
                            width="stretch", hide_index=True,
                            column_config={"_id": None,
                                           "Eintrag": st.column_config.TextColumn("Eintrag", width="large"),
                                           "Beleg": st.column_config.TextColumn("Beleg (aus der Notiz)", disabled=True),
                                           "Herkunft": st.column_config.TextColumn("Herkunft", disabled=True, width="small")})
        edited[sec] = _from_frame(df, draft.bericht.section(sec))

    restored: dict[str, list[Eintrag]] = {s: [] for s in SECTIONS}
    if draft.entfernt:
        with st.expander(f"Entfernt: nicht belegt ({len(draft.entfernt)})"):
            st.caption("Diese Einträge waren durch die Eingabe nicht gedeckt. Nur bewusst wiederherstellen.")
            for i, r in enumerate(draft.entfernt):
                if st.checkbox(f"{SECTION_LABELS[r.abschnitt]}: {r.eintrag.text}  ·  Gründe: {', '.join(r.gruende)}",
                               key=f"restore_{i}_{v}"):
                    restored[r.abschnitt].append(Eintrag(text=r.eintrag.text, quelle=r.eintrag.quelle, herkunft=Herkunft.TECHNIK))

    if draft.rueckfragen:
        st.markdown("**Rückfragen**")
        answers = []
        for i, q in enumerate(draft.rueckfragen):
            a = st.text_input(q.frage, key=f"ans_{i}_{v}")
            answers.append(q.model_copy(update={"antwort": a}))
        if st.button("Antworten übernehmen und neu analysieren", key="btn_rerun"):
            note, ticket_text, ak = st.session_state.inputs
            _run(note, ticket_text, ak, answers=answers)
            st.rerun()

    b1, b2 = st.columns(2)
    may_approve = session_user.can("approve")
    if not may_approve:
        st.info(f"{session_user.label()} darf Entwürfe erstellen, aber nicht freigeben.")
    if b1.button("Freigeben und übertragen", type="primary", key="btn_approve", width="stretch",
                 disabled=not may_approve):
        final = Bericht(ticket_id=draft.bericht.ticket_id, kunde=draft.bericht.kunde, techniker=draft.bericht.techniker,
                        **{s: edited[s] + restored[s] for s in SECTIONS})
        try:
            st.session_state.result = approve(draft, final, user=session_user, cfg=_cfg())
            st.session_state.blocked = None
        except WriteBlocked as exc:
            st.session_state.blocked = exc.reasons
            st.session_state.result = None
    if b2.button("Verwerfen", key="btn_discard", width="stretch"):
        for k in ("draft", "result", "blocked", "inputs"):
            st.session_state.pop(k, None)
        st.rerun()

    if st.session_state.get("blocked"):
        st.error("**Übertragung blockiert**\n\n" + "\n".join(f"- {r}" for r in st.session_state.blocked))
    res = st.session_state.get("result")
    if res is not None and res.status == "in_warteschlange":
        st.warning(f"Freigegeben, aber Dynamics ist gerade ausgelastet: der Bericht wartet in der Warteschlange "
                   f"und wird automatisch nachgesendet · Arbeitsauftrag {res.workorder_id}")
    elif res is not None:
        st.success(f"Übertragen ({res.status}, Ziel: {res.ziel}) · Arbeitsauftrag {res.workorder_id} · "
                   f"Bearbeitungsquote {res.edit_rate:.0%}")
        st.caption(f"Datei: {res.pfad}")
        for h in res.hinweise:
            st.warning(h)
        with st.expander("Dynamics-JSON"):
            st.json(res.payload)
        with st.expander("Audit-Eintrag (ohne Inhalte)"):
            st.json(res.audit)

# ------------------------------------------------------------------ source view
with left:
    st.subheader("Eingabe (geschwärzt)")
    items = [(e.quelle, s) for s in SECTIONS for e in draft.bericht.section(s) if e.herkunft != Herkunft.SYSTEM]
    labels = ["Alle Belege"] + [f"{SECTION_LABELS[s]}: {e.text}" for s in SECTIONS for e in draft.bericht.section(s)
                                if e.herkunft != Herkunft.SYSTEM]
    pick = st.selectbox("Beleg anzeigen für", labels, key=f"pick_{st.session_state.get('editor_version', 0)}")
    shown = items if pick == "Alle Belege" else [items[labels.index(pick) - 1]]
    st.markdown(highlight(draft.redacted_note, shown), unsafe_allow_html=True)
    st.caption("Farben: blau = Arbeiten · gelb = Änderungen · grün = Folgeaufgaben · rot = entferntes Geheimnis")
    with st.expander("Ticket (geschwärzt)"):
        st.json(draft.redacted_ticket)
