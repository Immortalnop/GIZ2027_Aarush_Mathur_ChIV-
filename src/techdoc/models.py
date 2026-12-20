"""Data models shared by every module.

Design rules
- No model ever holds a secret value. A ``Finding`` stores type, location and
  placeholder only.
- Ticket fields that end up in the report (ticket_id, kunde, techniker) are
  copied from the ticket in code, never taken from the language model.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

SECTIONS: tuple[str, str, str] = ("arbeiten", "aenderungen", "folgeaufgaben")
SECTION_LABELS: dict[str, str] = {
    "arbeiten": "Arbeiten",
    "aenderungen": "Änderungen",
    "folgeaufgaben": "Folgeaufgaben",
}


class Herkunft(str, Enum):
    """Where an entry came from."""

    MODELL = "modell"    # produced by the extraction adapter
    SYSTEM = "system"    # added by a rule (e.g. "rotate credentials")
    TECHNIK = "technik"  # typed or restored by the technician in the approval step
    VORSCHLAG = "vorschlag"  # suggested by a rule from another entry (Änderung from Arbeiten); technician decides


class Ticket(BaseModel):
    """Incoming service ticket. Unknown extra fields are kept (and scanned)."""

    model_config = ConfigDict(extra="allow")

    ticket_id: str = Field(min_length=1, max_length=64)
    kunde: str = ""
    techniker: str = ""
    kategorie: str | None = None
    beschreibung: str = ""
    bemerkung: str | None = None

    @field_validator("ticket_id", "kunde", "techniker", mode="before")
    @classmethod
    def _to_str(cls, v: Any) -> Any:
        if v is None:
            return ""
        if isinstance(v, (int, float)):
            return str(v)
        return v.strip() if isinstance(v, str) else v


class Eintrag(BaseModel):
    """One line in a report section."""

    text: str
    quelle: str = ""  # verbatim excerpt from the (redacted) input that supports the entry
    herkunft: Herkunft = Herkunft.MODELL

    @field_validator("text", "quelle", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        if v is None:
            return ""
        return " ".join(str(v).split())


class Bericht(BaseModel):
    """The structured service report (German field names on purpose)."""

    ticket_id: str
    kunde: str = ""
    techniker: str = ""
    arbeiten: list[Eintrag] = Field(default_factory=list)
    aenderungen: list[Eintrag] = Field(default_factory=list)
    folgeaufgaben: list[Eintrag] = Field(default_factory=list)

    def section(self, name: str) -> list[Eintrag]:
        return getattr(self, name)

    def all_items(self) -> list[tuple[str, int, Eintrag]]:
        return [(s, i, e) for s in SECTIONS for i, e in enumerate(self.section(s))]

    def all_text(self) -> str:
        parts = [self.ticket_id, self.kunde, self.techniker]
        for _, _, e in self.all_items():
            parts += [e.text, e.quelle]
        return "\n".join(parts)


class Finding(BaseModel):
    """A detected secret. Deliberately has no field for the value."""

    model_config = ConfigDict(extra="forbid")

    typ: str          # PASSWORT, API_KEY, ...
    layer: int        # 1 format, 2 keyword, 3 entropy, 4 LLM, 0 structural (JSON key)
    feld: str = "notiz"  # where it was found: notiz, ticket.bemerkung, bericht, ...
    start: int = -1
    end: int = -1
    platzhalter: str = ""


class Verstoss(BaseModel):
    """A grounding violation (hallucination check)."""

    abschnitt: str
    index: int
    text: str
    regel: str
    detail: str = ""


class Rueckfrage(BaseModel):
    regel: str
    prioritaet: int
    frage: str
    antwort: str = ""


class EntferntesEintrag(BaseModel):
    abschnitt: str
    eintrag: Eintrag
    gruende: list[str]


class DraftResult(BaseModel):
    """Everything the approval step needs. Nothing has been written yet."""

    bericht: Bericht
    findings: list[Finding] = Field(default_factory=list)
    violations: list[Verstoss] = Field(default_factory=list)
    entfernt: list[EntferntesEintrag] = Field(default_factory=list)
    rueckfragen: list[Rueckfrage] = Field(default_factory=list)
    warnungen: list[str] = Field(default_factory=list)
    adapter: str = ""
    manuell_pruefen: bool = False
    redacted_note: str = ""
    redacted_ticket: dict[str, Any] = Field(default_factory=dict)
    latency_s: float = 0.0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    # billing hints (billing.py): minutes on site, possible extra work to bill separately
    abrechnung: dict[str, Any] = Field(default_factory=dict)

    # Salted fingerprints of every redacted secret value. Kept in memory only
    # (PrivateAttr is never serialised) so the approval step can detect a secret
    # that is pasted back in, without storing the secret itself.
    _ctx: Any = PrivateAttr(default=None)  # guardrail.RedactionContext of this ticket
    _note_raw_len: int = PrivateAttr(default=0)

    @property
    def secret_types(self) -> list[str]:
        return sorted({f.typ for f in self.findings})


class ApprovalResult(BaseModel):
    status: Literal["geschrieben", "unveraendert", "in_warteschlange"]
    workorder_id: str
    ziel: str              # "http", "file" or "warteschlange" (queued, delivered later)
    pfad: str = ""         # outbox file path
    payload: dict[str, Any]
    edit_rate: float
    audit: dict[str, Any]
    hinweise: list[str] = Field(default_factory=list)   # e.g. section names mapped or not recognised
