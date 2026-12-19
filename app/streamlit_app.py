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
from techdoc.config import load_config
from techdoc.dynamics import WriteBlocked
from techdoc.evaluation import load_cases
from techdoc.models import SECTION_LABELS, SECTIONS, Bericht, DraftResult, Eintrag, Herkunft
from techdoc.pipeline import InputError, approve, run_pipeline

st.set_page_config(page_title="TechDoc – Einsatzbericht", page_icon="🛠️", layout="wide")

ADAPTERS = {"Regelbasiert (ohne Modell)": "rule_based", "Ollama (lokal)": "ollama", "Azure OpenAI (Cloud)": "azure"}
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


def _run(note: str, ticket_text: str, adapter_key: str, answers=None) -> None:
    cfg = load_config()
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
    return pd.DataFrame([{"Eintrag": e.text, "Beleg": e.quelle, "Herkunft": e.herkunft.value} for e in items],
                        columns=["Eintrag", "Beleg", "Herkunft"])


def _from_frame(df: pd.DataFrame, original: list[Eintrag]) -> list[Eintrag]:
    out = []
    for i, row in df.reset_index(drop=True).iterrows():
        text = " ".join(str(row.get("Eintrag") or "").split())
        if not text or text == "nan":
            continue
        orig = original[i] if i < len(original) else None
        if orig is not None and orig.text == text:
            out.append(orig)
        else:
            out.append(Eintrag(text=text, quelle=orig.quelle if orig else "", herkunft=Herkunft.TECHNIK))
    return out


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
        note_in = st.text_area("Technikernotiz", height=180, key="note_custom")
        ticket_in = st.text_area("Ticket-JSON", height=180, key="ticket_custom",
                                 value='{\n  "ticket_id": "T-2026-0001",\n  "kunde": "",\n  "techniker": "",\n  "beschreibung": ""\n}')
    adapter_label = st.selectbox("Modell", list(ADAPTERS), key="adapter")
    approver = st.text_input("Freigebende Person", key="approver", value="")
    if st.button("Entwurf erstellen", type="primary", key="btn_run", width="stretch"):
        _run(note_in, ticket_in, ADAPTERS[adapter_label])

st.title("TechDoc – Einsatzbericht")
st.caption("Technikernotiz → strukturierter Bericht · Geheimnisfilter · Freigabe → Dynamics 365 (Mock)")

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
    st.caption(f"Kunde: {draft.bericht.kunde or '–'} · Techniker: {draft.bericht.techniker or '–'} · Modell: {draft.adapter}")
    edited: dict[str, list[Eintrag]] = {}
    v = st.session_state.get("editor_version", 0)
    for sec in SECTIONS:
        st.markdown(f"**{SECTION_LABELS[sec]}**")
        df = st.data_editor(_frame(draft.bericht.section(sec)), key=f"ed_{sec}_{v}", num_rows="dynamic",
                            width="stretch", hide_index=True,
                            column_config={"Eintrag": st.column_config.TextColumn("Eintrag", width="large"),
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
    if b1.button("Freigeben und übertragen", type="primary", key="btn_approve", width="stretch"):
        final = Bericht(ticket_id=draft.bericht.ticket_id, kunde=draft.bericht.kunde, techniker=draft.bericht.techniker,
                        **{s: edited[s] + restored[s] for s in SECTIONS})
        try:
            st.session_state.result = approve(draft, final, approver=approver or "", cfg=load_config())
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
    if res is not None:
        st.success(f"Übertragen ({res.status}, Ziel: {res.ziel}) · Arbeitsauftrag {res.workorder_id} · "
                   f"Bearbeitungsquote {res.edit_rate:.0%}")
        st.caption(f"Datei: {res.pfad}")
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
