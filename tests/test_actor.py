"""The identity an automation acts as."""

import pytest

from iafd.actor import Actor
from iafd.auth import Session


def session(login: str = "admin@example.com") -> Session:
    return Session(
        id="s",
        user_id="u",
        user_name="Admin",
        login=login,
        home_account_id="h",
        expires=0.0,
        permissions=frozenset({"DeviceManagementApps.ReadWrite.All"}),
    )


def test_an_actor_built_from_a_session_is_that_administrator():
    actor = Actor.of_session(session())
    assert actor.kind == "delegated"
    assert actor.login == "admin@example.com"
    assert actor.permissions == frozenset({"DeviceManagementApps.ReadWrite.All"})
    assert actor.label() == "delegated:admin@example.com"


def test_a_long_login_is_cut_in_the_label():
    assert len(Actor.of_session(session("a" * 500)).login) == 200


def test_an_actor_cannot_be_changed():
    actor = Actor.of_session(session())
    with pytest.raises(AttributeError):
        actor.login = "other"  # type: ignore[misc]
