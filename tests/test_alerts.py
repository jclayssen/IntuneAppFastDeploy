"""Notifications: their settings, who gets which event, once, in the chosen language."""

import datetime as dt
import json

import pytest

from iafd.alertchannels import AlertError, Message
from iafd.alerts import EVENTS, Alert, AlertStore, Notifier, compose
from iafd.store import StoreError

NOW = dt.datetime(2026, 12, 3, 6, 41, tzinfo=dt.UTC).timestamp()


class FakeChannel:
    def __init__(self, channel_id, needs_recipients=False, missing=(), fail=None):
        self.id = channel_id
        self.needs_recipients = needs_recipients
        self._missing = list(missing)
        self.fail = fail
        self.sent: list[tuple[Message, list[str]]] = []

    def missing(self):
        return list(self._missing)

    def details(self):
        return {"host": "hooks.contoso.com"}

    def send(self, message, recipients):
        if self.fail:
            raise self.fail
        self.sent.append((message, list(recipients)))


@pytest.fixture
def store(tmp_path):
    return AlertStore(tmp_path / "config", default_language="en")


def channels(**overrides):
    found = {
        "smtp": FakeChannel("smtp", needs_recipients=True),
        "graph_mail": FakeChannel("graph_mail", needs_recipients=True),
        "teams": FakeChannel("teams"),
        "webhook": FakeChannel("webhook"),
    }
    found.update(overrides)
    return found


def notifier(store, found=None, **kwargs):
    return Notifier(
        store, found or channels(), "https://iafd.contoso.com", clock=lambda: NOW, **kwargs
    )


def failed(automation="removal_sweep", day="2026-12-03"):
    return Alert(
        "failed",
        day,
        automation=automation,
        label_key="auto.removal_sweep",
        values={"time": "2026-12-03 06:41 UTC", "who": "admin@contoso.com"},
        route="#/removals",
    )


def turn_on(store, channel, **settings):
    store.update_settings(
        {"channels": {channel: {"enabled": True, **settings}}}, "admin@contoso.com", "now"
    )


# --------------------------------------------------------------------------- settings


def test_every_channel_starts_off_with_every_event(store):
    settings = store.settings()
    assert settings["language"] == "en"
    assert list(settings["channels"]) == ["smtp", "graph_mail", "teams", "webhook"]
    for channel in settings["channels"].values():
        assert channel == {"enabled": False, "events": list(EVENTS), "to": []}


def test_the_language_defaults_to_the_tool_language(tmp_path):
    assert AlertStore(tmp_path, default_language="fr").settings()["language"] == "fr"
    assert AlertStore(tmp_path / "x", default_language="xx").settings()["language"] == "en"


def test_settings_are_validated_and_merged(store):
    saved = store.update_settings(
        {
            "language": "fr",
            "channels": {
                "smtp": {
                    "enabled": True,
                    "events": ["failed"],
                    "to": [" IT@contoso.com ", "it@contoso.com", "ops@contoso.com"],
                },
                "teams": {"enabled": True},
            },
        },
        "admin@contoso.com",
        "2026-12-03T06:41:00Z",
    )
    assert saved["language"] == "fr"
    assert saved["channels"]["smtp"] == {
        "enabled": True,
        "events": ["failed"],
        "to": ["IT@contoso.com", "ops@contoso.com"],
    }
    assert saved["channels"]["teams"]["enabled"] is True
    assert saved["channels"]["teams"]["events"] == list(EVENTS)
    assert store.settings_by() == {"by": "admin@contoso.com", "at": "2026-12-03T06:41:00Z"}


@pytest.mark.parametrize(
    "changes",
    [
        None,
        [],
        {"colour": "red"},
        {"language": "xx"},
        {"channels": {"fax": {"enabled": True}}},
        {"channels": {"smtp": {"enabled": "yes"}}},
        {"channels": {"smtp": {"events": ["failed", "party"]}}},
        {"channels": {"smtp": {"events": "failed"}}},
        {"channels": {"smtp": {"to": ["not an address"]}}},
        {"channels": {"smtp": {"to": "it@contoso.com"}}},
        {"channels": {"smtp": {"to": [f"user{n}@contoso.com" for n in range(21)]}}},
        {"channels": {"teams": {"to": ["it@contoso.com"]}}},
        {"channels": {"smtp": {"password": "x"}}},
        {"channels": {"smtp": []}},
    ],
)
def test_anything_else_is_refused_and_nothing_saved(store, changes):
    with pytest.raises(StoreError) as raised:
        store.update_settings(changes, "admin@contoso.com", "now")
    assert raised.value.args[0] == "error.alert_bad_setting"
    assert not store.path.exists()


def test_a_file_edited_by_hand_falls_back_to_defaults_and_is_kept(store):
    store.path.parent.mkdir(parents=True)
    store.path.write_text(
        json.dumps(
            {"settings": {"language": "zz", "channels": {"smtp": {"enabled": 1, "to": ["bad"]}}}}
        ),
        encoding="utf-8",
    )
    settings = store.settings()
    assert settings["language"] == "en"
    assert settings["channels"]["smtp"] == {"enabled": False, "events": list(EVENTS), "to": []}
    assert store.path.with_name("alerts.json.bak").exists()


# --------------------------------------------------------------------------- messages


def test_a_message_is_written_in_the_chosen_language_with_a_link():
    message = compose(failed(), "fr", "https://iafd.contoso.com", NOW)
    assert message.event == "failed"
    assert message.automation == "removal_sweep"
    assert message.key == "2026-12-03"
    assert "Terminer les désinstallations finies" in message.subject
    assert "admin@contoso.com" in message.text
    assert message.link == "https://iafd.contoso.com/#/removals"
    assert message.at == "2026-12-03T06:41:00Z"
    assert message.values["automation"] == "Terminer les désinstallations finies"
    english = compose(failed(), "en", "https://iafd.contoso.com", NOW)
    assert "End finished removals" in english.subject


def test_a_route_that_is_not_one_of_the_tool_opens_the_automations_page():
    alert = Alert("failed", "k", route="https://evil.example/")
    assert compose(alert, "en", "https://iafd.contoso.com", NOW).link == (
        "https://iafd.contoso.com/#/automations"
    )


def test_values_lose_control_characters_and_length():
    alert = Alert("failed", "k", values={"who": "a\r\nb" + "x" * 500, "time": "t"})
    message = compose(alert, "en", "https://iafd.contoso.com", NOW)
    assert "\r" not in message.values["who"] and "\n" not in message.values["who"]
    assert len(message.values["who"]) <= 200


# --------------------------------------------------------------------------- emit


def test_an_event_goes_only_to_the_channels_that_are_on_and_want_it(store):
    found = channels()
    turn_on(store, "teams")
    turn_on(store, "webhook", events=["cert_expiring"])
    turn_on(store, "smtp", to=["it@contoso.com"])

    outcome = notifier(store, found).emit(failed())

    assert outcome == {"smtp": "sent", "teams": "sent"}
    assert found["smtp"].sent[0][1] == ["it@contoso.com"]
    assert found["teams"].sent[0][0].subject.endswith("stopped on an error")
    assert found["webhook"].sent == [] and found["graph_mail"].sent == []


def test_the_same_alert_goes_out_once_per_channel(store):
    found = channels()
    turn_on(store, "teams")
    alerts = notifier(store, found)

    assert alerts.emit(failed()) == {"teams": "sent"}
    assert alerts.emit(failed()) == {"teams": "already"}
    assert alerts.emit(failed(day="2026-12-04")) == {"teams": "sent"}
    assert alerts.emit(failed(automation="update_sweep")) == {"teams": "sent"}
    assert len(found["teams"].sent) == 3


def test_a_channel_not_configured_or_without_recipients_is_skipped(store):
    found = channels(teams=FakeChannel("teams", missing=["TEAMS_WORKFLOW_URL"]))
    turn_on(store, "teams")
    turn_on(store, "smtp")

    assert notifier(store, found).emit(failed()) == {
        "smtp": "no_recipients",
        "teams": "not_configured",
    }


def test_a_failing_channel_stops_no_other_and_is_tried_again_next_time(store, caplog):
    found = channels(teams=FakeChannel("teams", fail=AlertError("error.alert_http", "500")))
    turn_on(store, "teams")
    turn_on(store, "webhook")
    alerts = notifier(store, found)

    assert alerts.emit(failed()) == {"teams": "failed", "webhook": "sent"}
    assert "error.alert_http" in caplog.text
    assert store.results()["teams"] == {
        "at": "2026-12-03T06:41:00Z",
        "ok": False,
        "code": "error.alert_http",
        "detail": "500",
    }
    assert store.results()["webhook"]["ok"] is True

    found["teams"].fail = None
    assert alerts.emit(failed()) == {"teams": "sent", "webhook": "already"}


def test_an_unexpected_error_in_a_channel_is_logged_not_raised(store, caplog):
    found = channels(webhook=FakeChannel("webhook", fail=RuntimeError("bug")))
    turn_on(store, "webhook")
    assert notifier(store, found).emit(failed()) == {"webhook": "failed"}
    assert store.results()["webhook"]["code"] == "error.alert_failed"


def test_emit_never_raises_when_the_settings_cannot_be_read(store, caplog):
    store.path.parent.mkdir(parents=True)
    store.path.write_text("{not json", encoding="utf-8")
    assert notifier(store).emit(failed()) == {}
    assert "alerts" in caplog.text


def test_the_list_of_alerts_sent_is_capped(store, monkeypatch):
    monkeypatch.setattr("iafd.alerts.SENT_LIMIT", 3)
    turn_on(store, "teams")
    alerts = notifier(store)
    for day in range(1, 6):
        alerts.emit(failed(day=f"2026-12-0{day}"))
    assert len(json.loads(store.path.read_text(encoding="utf-8"))["sent"]) == 3


# --------------------------------------------------------------------------- test send


def test_a_test_message_goes_to_one_channel_even_when_it_is_off(store):
    found = channels()
    notifier(store, found).test("webhook", "admin@contoso.com")
    ((sent, _),) = found["webhook"].sent
    assert sent.test is True
    assert sent.event == "test"
    assert "admin@contoso.com" in sent.text
    assert store.results()["webhook"]["ok"] is True


def test_a_test_needs_a_configured_channel_and_its_recipients(store):
    found = channels(teams=FakeChannel("teams", missing=["TEAMS_WORKFLOW_URL"]))
    alerts = notifier(store, found)
    with pytest.raises(AlertError) as raised:
        alerts.test("teams", "admin@contoso.com")
    assert raised.value.code == "error.alert_not_configured"
    assert raised.value.detail == "TEAMS_WORKFLOW_URL"
    with pytest.raises(AlertError) as raised:
        alerts.test("smtp", "admin@contoso.com")
    assert raised.value.code == "error.alert_no_recipients"
    with pytest.raises(AlertError) as raised:
        alerts.test("fax", "admin@contoso.com")
    assert raised.value.code == "error.alert_channel_unknown"


def test_a_failed_test_is_recorded_and_raised(store):
    found = channels(webhook=FakeChannel("webhook", fail=AlertError("error.alert_blocked")))
    with pytest.raises(AlertError):
        notifier(store, found).test("webhook", "admin@contoso.com")
    assert store.results()["webhook"]["code"] == "error.alert_blocked"


# --------------------------------------------------------------------------- page


def test_the_page_shows_each_channel_without_any_secret(store, monkeypatch):
    found = channels(teams=FakeChannel("teams", missing=["TEAMS_WORKFLOW_URL"]))
    turn_on(store, "smtp", to=["it@contoso.com"])
    page = notifier(store, found).describe()

    assert page["language"] == "en"
    assert page["events"] == list(EVENTS)
    assert set(page["languages"]) >= {"en", "fr"}
    rows = {row["id"]: row for row in page["channels"]}
    assert list(rows) == ["smtp", "graph_mail", "teams", "webhook"]
    assert rows["smtp"] == {
        "id": "smtp",
        "configured": True,
        "missing": [],
        "details": {"host": "hooks.contoso.com"},
        "needs_recipients": True,
        "enabled": True,
        "events": list(EVENTS),
        "to": ["it@contoso.com"],
        "last": None,
    }
    assert rows["teams"]["configured"] is False
    assert rows["teams"]["missing"] == ["TEAMS_WORKFLOW_URL"]


# --------------------------------------------------------------------------- certificates


def certificate_ending(days: float):
    return lambda: [
        ("MAIL_APP_CERT_FILE", dt.datetime.fromtimestamp(NOW, dt.UTC) + dt.timedelta(days=days))
    ]


@pytest.mark.parametrize(("days", "sent"), [(60, 0), (29.5, 1), (6, 1), (-1, 1)])
def test_a_certificate_close_to_its_end_is_announced_once(store, days, sent):
    found = channels()
    turn_on(store, "teams")
    alerts = notifier(store, found, certificates=certificate_ending(days))
    alerts.check_expiry(NOW)
    alerts.check_expiry(NOW)
    assert len(found["teams"].sent) == sent
    if sent:
        message = found["teams"].sent[0][0]
        assert message.event == "cert_expiring"
        assert "MAIL_APP_CERT_FILE" in message.text


def test_a_certificate_is_announced_again_a_week_before(store):
    found = channels()
    turn_on(store, "teams")
    alerts = notifier(store, found, certificates=certificate_ending(20))
    alerts.check_expiry(NOW)
    alerts.check_expiry(NOW + 15 * 86400)  # the same end, 5 days left
    assert len(found["teams"].sent) == 2


def test_no_certificate_set_means_nothing_to_announce(store):
    found = channels()
    turn_on(store, "teams")
    alerts = notifier(store, found, certificates=lambda: [("MAIL_APP_CERT_FILE", None)])
    alerts.check_expiry(NOW)
    assert found["teams"].sent == []


# --------------------------------------------------------------------------- review fixes


def test_a_record_that_cannot_be_written_keeps_the_send_and_the_other_channels(store, monkeypatch):
    found = channels()
    turn_on(store, "teams")
    turn_on(store, "webhook")

    def unwritable(*args):
        raise StoreError("error.config_not_writable")

    monkeypatch.setattr(store, "mark_sent", unwritable)
    assert notifier(store, found).emit(failed()) == {"teams": "sent", "webhook": "sent"}


def test_a_list_that_cannot_be_read_sends_rather_than_loses_the_alert(store, monkeypatch):
    found = channels()
    turn_on(store, "teams")

    def unreadable(*args):
        raise StoreError("error.config_unreadable")

    monkeypatch.setattr(store, "was_sent", unreadable)
    assert notifier(store, found).emit(failed()) == {"teams": "sent"}


def test_a_stored_address_that_is_not_valid_is_dropped_not_the_channel(store):
    store.path.parent.mkdir(parents=True)
    store.path.write_text(
        json.dumps(
            {
                "settings": {
                    "channels": {
                        "smtp": {
                            "enabled": True,
                            "events": ["failed", "gone_event"],
                            "to": ["it@contoso.com", "bad"],
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    assert store.settings()["channels"]["smtp"] == {
        "enabled": True,
        "events": ["failed"],
        "to": ["it@contoso.com"],
    }
    assert store.path.with_name("alerts.json.bak").exists()


def test_the_same_alert_raised_twice_at_once_goes_out_once(store):
    import threading

    release = threading.Event()
    entered = threading.Event()

    class Slow(FakeChannel):
        def send(self, message, recipients):
            entered.set()
            release.wait(5)
            super().send(message, recipients)

    found = channels(teams=Slow("teams"))
    turn_on(store, "teams")
    alerts = notifier(store, found)
    outcomes = []
    first = threading.Thread(target=lambda: outcomes.append(alerts.emit(failed())))
    first.start()
    entered.wait(5)
    outcomes.append(alerts.emit(failed()))  # while the first one is still sending
    release.set()
    first.join(5)
    assert len(found["teams"].sent) == 1
    assert {"teams": "already"} in outcomes


def test_a_slow_channel_does_not_hold_back_another_alert(store):
    import threading

    release = threading.Event()
    entered = threading.Event()

    class Slow(FakeChannel):
        def send(self, message, recipients):
            if message.automation == "removal_sweep":
                entered.set()
                release.wait(5)
            super().send(message, recipients)

    found = channels(teams=Slow("teams"))
    turn_on(store, "teams")
    alerts = notifier(store, found)
    first = threading.Thread(target=lambda: alerts.emit(failed()))
    first.start()
    entered.wait(5)
    assert alerts.emit(failed(automation="update_sweep")) == {"teams": "sent"}
    release.set()
    first.join(5)


def test_recipients_outside_the_allowed_domains_are_refused_and_never_sent_to(store):
    env = {"NOTIFY_ALLOWED_DOMAINS": "contoso.com, Fabrikam.com"}
    found = channels()
    alerts = notifier(store, found, environ=env)
    with pytest.raises(StoreError) as raised:
        alerts.update_settings(
            {"channels": {"smtp": {"enabled": True, "to": ["x@evil.example"]}}}, "admin", "now"
        )
    assert raised.value.args[0] == "error.alert_domain_not_allowed"
    alerts.update_settings(
        {"channels": {"smtp": {"enabled": True, "to": ["it@contoso.com", "ops@fabrikam.com"]}}},
        "admin",
        "now",
    )
    # A file edited by hand, or a list narrowed later: the address is left out at send time.
    env["NOTIFY_ALLOWED_DOMAINS"] = "contoso.com"
    alerts.emit(failed())
    assert found["smtp"].sent[-1][1] == ["it@contoso.com"]


def test_a_change_of_the_settings_is_told_to_the_channels_that_were_on(store):
    found = channels()
    turn_on(store, "teams", events=[])  # no event chosen: the notice goes anyway
    alerts = notifier(store, found)
    alerts.update_settings(
        {"channels": {"teams": {"enabled": False}}}, "mallory@contoso.com", "now"
    )

    ((sent, _),) = found["teams"].sent
    assert sent.event == "settings_changed"
    assert "mallory@contoso.com" in sent.text
    found["teams"].sent.clear()
    alerts.update_settings({"language": "fr"}, "admin@contoso.com", "now")  # channels unchanged
    assert found["teams"].sent == []


def test_the_page_lists_a_channel_it_has_no_settings_for(store):
    found = channels()
    found["extra"] = FakeChannel("extra")
    rows = notifier(store, found).describe()["channels"]
    assert rows[-1]["id"] == "extra" and rows[-1]["enabled"] is False
