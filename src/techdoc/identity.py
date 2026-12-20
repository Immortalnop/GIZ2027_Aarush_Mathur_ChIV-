"""Who is signed in, and what they may do (item 8: simulated Entra ID).

The prototype has no real sign-in. A small directory of invented demo users stands in
for Microsoft Entra ID; the UI offers "Angemeldet als" and the CLI takes --user. Approval
takes the approver from that session, never from a free-text box, and the audit log
records the user id and role.

Production (designed, see the deployment plan in docs/report.pdf): the app is registered in Entra ID,
users sign in with OIDC (MSAL), and the same fields come from the ID token:
``oid`` -> User.id, ``name`` -> User.name, app roles ``TechDoc.Draft`` /
``TechDoc.Approve`` / ``TechDoc.Review`` -> permissions. Nothing else in the code changes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# role -> permissions. draft: make drafts; approve: approve and write back;
# review: decide "not a secret" proposals and see the team registers.
ROLES: dict[str, frozenset[str]] = {
    "azubi": frozenset({"draft"}),
    "techniker": frozenset({"draft", "approve"}),
    "teamleitung": frozenset({"draft", "approve", "review"}),
}

# invented people, matching the techniker names in the synthetic scenarios
DEMO_USERS: list[dict[str, str]] = [
    {"id": "u-mkeller", "name": "M. Keller", "rolle": "techniker"},
    {"id": "u-jbrandt", "name": "J. Brandt", "rolle": "techniker"},
    {"id": "u-sotto", "name": "S. Otto", "rolle": "teamleitung"},
    {"id": "u-lpeters", "name": "L. Peters", "rolle": "azubi"},
]


class NotAllowed(PermissionError):
    """The signed-in user lacks a permission. The message is safe to show."""


@dataclass(frozen=True)
class User:
    id: str
    name: str
    rolle: str

    @property
    def rechte(self) -> frozenset[str]:
        return ROLES.get(self.rolle, frozenset())

    def can(self, permission: str) -> bool:
        return permission in self.rechte

    def label(self) -> str:
        return f"{self.name} ({self.rolle})"


def directory(cfg: dict[str, Any] | None = None) -> dict[str, User]:
    """Users by id: config identity.users if given, else the demo users."""
    raw = ((cfg or {}).get("identity") or {}).get("users") or DEMO_USERS
    users = {}
    for u in raw:
        rolle = str(u.get("rolle", "")).strip().lower()
        if rolle not in ROLES:
            raise ValueError(f"identity.users: unbekannte Rolle {rolle!r} (erlaubt: {', '.join(ROLES)})")
        users[str(u["id"])] = User(str(u["id"]), str(u["name"]), rolle)
    return users


def find_user(key: str, cfg: dict[str, Any] | None = None) -> User:
    """By id ("u-mkeller") or exact name ("M. Keller")."""
    key = (key or "").strip()
    users = directory(cfg)
    if key in users:
        return users[key]
    for u in users.values():
        if u.name.lower() == key.lower():
            return u
    raise NotAllowed(f"Unbekannter Benutzer {key!r} – bekannt: {', '.join(users)}" if key else "Nicht angemeldet")


def require(user: User | None, permission: str) -> User:
    if user is None:
        raise NotAllowed("Nicht angemeldet")
    if not user.can(permission):
        what = {"approve": "nicht freigeben", "review": "keine Vorschläge und Register prüfen",
                "draft": "keine Entwürfe erstellen"}.get(permission, f"nicht {permission}")
        raise NotAllowed(f"{user.label()} darf {what}")
    return user
