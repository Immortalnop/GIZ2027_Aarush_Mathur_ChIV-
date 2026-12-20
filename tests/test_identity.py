"""Simulated Entra ID: roles, lookup, and approval taken from the session (item 8)."""
from __future__ import annotations

import pytest

from techdoc import identity
from techdoc.adapters import RuleBasedAdapter
from techdoc.dynamics import WriteBlocked
from techdoc.pipeline import approve, run_pipeline

from conftest import SCENARIOS, read_all


def test_roles():
    u = identity.directory()
    assert u["u-mkeller"].can("approve") and not u["u-mkeller"].can("review")
    assert u["u-sotto"].can("review") and not u["u-lpeters"].can("approve")


def test_find_by_id_or_name():
    assert identity.find_user("u-sotto").name == "S. Otto"
    assert identity.find_user("s. otto").id == "u-sotto"
    with pytest.raises(identity.NotAllowed, match="Unbekannter"):
        identity.find_user("x")
    with pytest.raises(identity.NotAllowed, match="Nicht angemeldet"):
        identity.find_user("")


def test_config_users_replace_demo_users():
    cfg = {"identity": {"users": [{"id": "oid-1", "name": "A. B", "rolle": "teamleitung"}]}}
    assert list(identity.directory(cfg)) == ["oid-1"]
    with pytest.raises(ValueError, match="Rolle"):
        identity.directory({"identity": {"users": [{"id": "x", "name": "y", "rolle": "chef"}]}})


def _draft(cfg):
    c = SCENARIOS[0]
    return run_pipeline(c.note, c.ticket, RuleBasedAdapter(), cfg)


def test_trainee_blocked_and_nothing_written(cfg, tmp_path):
    with pytest.raises(WriteBlocked, match="nicht freigeben"):
        approve(_draft(cfg), None, user=identity.find_user("u-lpeters"), cfg=cfg)
    assert not (tmp_path / "outbox").exists()


def test_session_name_wins_over_free_text(cfg, tmp_path):
    res = approve(_draft(cfg), None, approver="Jemand Anderes", user=identity.find_user("u-mkeller"), cfg=cfg)
    assert res.payload["techdoc_meta"]["approved_by"] == "M. Keller"
    log = read_all(tmp_path)
    assert '"approver_id": "u-mkeller"' in log and "Jemand Anderes" not in log
