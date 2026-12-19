"""Vendor default passwords ("admin/admin", "root/toor", "changeme").

A default password does not look random, so layers 2 and 3 alone let it through when
no explicit "Passwort:" stands before it ("Router-Login: admin/admin"). Leaving a
default password in a work order is still a finding: it tells the next reader how to
get into the device.

The list (resources/default_passwords.txt) is derived from the MIT-licensed
DefaultCreds cheat sheet by scripts/fetch_datasets.py. Many vendor defaults are
ordinary words ("access", "field", "help") or years ("1988"), so the list never
decides on its own: see is_default_password for when an entry counts.
"""
from __future__ import annotations

import re
from functools import lru_cache
from importlib import resources

_QUOTES = "\"'„“”‚‘’»«`()[]{}<>"


def _clean(v: str) -> str:
    return v.strip(_QUOTES).rstrip(".,;:").strip(_QUOTES).lower()

# Words that are passwords in any context; they need no user name to count.
UNMISTAKABLE = frozenset({
    "password", "passwort", "passw0rd", "p@ssw0rd", "p@ssword", "kennwort",
    "changeme", "changeit", "changethis", "changepass", "change_on_install", "letmein",
    "toor", "ubnt", "raspberry", "qwerty", "qwertz", "adminadmin", "guestguest", "adminpass",
    "adminpw", "adminpwd", "rootpw", "abc123", "admin123", "admin1234", "root123", "test123",
    "hallo123", "start123", "welcome1", "passwort1", "passwort123", "password1", "password123",
})
# not listed on purpose: "geheim" ("Kennwort geheim halten"), "willkommen", "sommer" and
# other German words that follow a keyword in ordinary notes.


_YEAR = re.compile(r"^(?:19|20)\d\d$")


@lru_cache(maxsize=1)
def default_passwords() -> frozenset[str]:
    try:
        raw = resources.files("techdoc").joinpath("resources/default_passwords.txt").read_text("utf-8")
    except (FileNotFoundError, OSError):  # list missing: fall back to the curated words only
        return frozenset(UNMISTAKABLE)
    return frozenset(line.strip() for line in raw.splitlines()
                     if line.strip() and not line.startswith("#")) | UNMISTAKABLE


def is_default_password(value: str, *, user: str | None = None) -> bool:
    """True if `value` is a known default password in a context where that matters.

    - an unmistakable password word ("changeme", "passwort") always counts;
    - with a user name (a "user/password" pair): a password equal to the user name
      ("admin/admin", "mueller/mueller"), or any listed entry that is not a plain word ("admin/1234");
    - without a user name (after a keyword with a weak separator): only listed entries that
      mix letters with digits or symbols ("admin123", "!admin"), or listed numbers ("1234"),
      never a bare word, a year or a round number.
    """
    c = _clean(value)
    # "admin!" at the end of a sentence: look up "admin" too (the caller redacts the whole token)
    return any(_check(x, user) for x in {c, c.rstrip("!?")})


def _check(c: str, user: str | None) -> bool:
    if len(c) < 4:
        return False
    if c in UNMISTAKABLE:
        return True
    if user is not None and _clean(user) == c:     # password = user name: weak whatever the word
        return True
    if c not in default_passwords():
        return False
    has_alpha = any(ch.isalpha() for ch in c)
    plain_word = c.isalpha()
    if user is not None:
        return not plain_word
    if c.isdigit():   # "Passwort - 1234"; not a year or a round count ("Passwort - 1000 Nutzer")
        return not _YEAR.match(c) and not c.endswith("00")
    return has_alpha and not plain_word
