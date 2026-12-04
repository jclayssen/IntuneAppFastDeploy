"""The Notifications page over HTTP: settings, test messages, and no secret in any answer."""

import pytest
from fastapi.testclient import TestClient

from .demo import build
from .test_alerts import FakeChannel

CHANNELS = ["smtp", "graph_mail", "teams", "webhook"]


@pytest.fixture
def client():
    test_client = TestClient(build())
    test_client.headers["X-IAFD"] = "1"
    with test_client:
        yield test_client


def channels_of(client, **overrides) -> dict:
    found = {
        "smtp": FakeChannel("smtp", needs_recipients=True),
        "graph_mail": FakeChannel(
            "graph_mail", needs_recipients=True, missing=["GRAPH_MAIL_SENDER"]
        ),
        "teams": FakeChannel("teams"),
        "webhook": FakeChannel("webhook"),
    }
    found.update(overrides)
    client.app.state.notifier.channels = found
    return found


def error_of(answer) -> str:
    return answer.json()["error"]["code"]


def test_the_page_lists_the_four_channels_and_the_events(client):
    answer = client.get("/api/alerts")
    assert answer.status_code == 200, answer.text
    page = answer.json()
    assert [row["id"] for row in page["channels"]] == CHANNELS
    assert page["events"] == [
        "failed",
        "cert_expiring",
        "new_version",
        "needs_info",
        "blocked",
        "published",
        "promoted",
    ]
    assert page["language"] == "fr"  # the demo's language


def test_settings_are_saved_and_shown_back(client):
    channels_of(client)
    answer = client.put(
        "/api/alerts",
        json={"language": "en", "channels": {"smtp": {"enabled": True, "to": ["it@contoso.com"]}}},
    )
    assert answer.status_code == 200, answer.text
    rows = {row["id"]: row for row in answer.json()["channels"]}
    assert rows["smtp"]["enabled"] is True
    assert rows["smtp"]["to"] == ["it@contoso.com"]
    assert answer.json()["language"] == "en"
    assert answer.json()["settings_by"]["by"] == "admin@example.test"


def test_settings_that_are_not_valid_are_refused(client):
    answer = client.put("/api/alerts", json={"channels": {"smtp": {"to": ["x"]}}})
    assert answer.status_code == 400
    assert error_of(answer) == "error.alert_bad_setting"


def test_changing_the_settings_or_testing_needs_an_intune_role(client):
    channels_of(client)
    client.app.state.intune.no_intune_role = True
    assert client.put("/api/alerts", json={"language": "en"}).status_code == 403
    answer = client.post("/api/alerts/teams/test")
    assert answer.status_code == 403
    assert error_of(answer) == "error.intune_role_required"


def test_changes_need_the_header_of_the_page(client):
    answer = client.put("/api/alerts", json={"language": "en"}, headers={"X-IAFD": ""})
    assert answer.status_code == 403
    assert error_of(answer) == "error.csrf"


def test_a_test_message_goes_out_and_its_result_is_shown(client):
    found = channels_of(client)
    answer = client.post("/api/alerts/teams/test")
    assert answer.status_code == 200, answer.text
    assert len(found["teams"].sent) == 1
    rows = {row["id"]: row for row in answer.json()["channels"]}
    assert rows["teams"]["last"]["ok"] is True


def test_a_second_test_on_one_channel_waits_a_little(client):
    channels_of(client)
    assert client.post("/api/alerts/teams/test").status_code == 200
    answer = client.post("/api/alerts/teams/test")
    assert answer.status_code == 429
    assert error_of(answer) == "error.alert_too_soon"
    assert client.post("/api/alerts/webhook/test").status_code == 200


def test_a_channel_not_configured_says_what_to_set_and_can_be_tried_again(client):
    channels_of(client)
    answer = client.post("/api/alerts/graph_mail/test")
    assert answer.status_code == 409
    assert error_of(answer) == "error.alert_not_configured"
    assert answer.json()["error"]["detail"] == "GRAPH_MAIL_SENDER"
    assert client.post("/api/alerts/graph_mail/test").status_code == 409, "no wait after that"


def test_a_failed_test_says_why(client):
    from iafd.alertchannels import AlertError

    channels_of(client, webhook=FakeChannel("webhook", fail=AlertError("error.alert_http", "404")))
    answer = client.post("/api/alerts/webhook/test")
    assert answer.status_code == 502
    assert answer.json()["error"] == {"code": "error.alert_http", "detail": "404"}


def test_an_unknown_channel_is_not_found(client):
    answer = client.post("/api/alerts/fax/test")
    assert answer.status_code == 404
    assert error_of(answer) == "error.alert_channel_unknown"


def test_no_answer_carries_a_secret(monkeypatch, tmp_path):
    secrets = {
        "SMTP_HOST": "smtp.contoso.com",
        "SMTP_FROM": "iafd@contoso.com",
        "SMTP_USERNAME": "iafd@contoso.com",
        "SMTP_PASSWORD": "hunter2-smtp",
        "TEAMS_WORKFLOW_URL": "https://prod-01.westeurope.logic.azure.com/workflows/x?sig=TEAMSSIG",
        "NOTIFY_WEBHOOK_URL": "https://hooks.contoso.com/iafd?token=HOOKTOKEN",
        "NOTIFY_WEBHOOK_SECRET": "webhook-hmac-key",
    }
    for name, value in secrets.items():
        monkeypatch.setenv(name, value)
    with TestClient(build()) as client:
        client.headers["X-IAFD"] = "1"
        text = client.get("/api/alerts").text
        saved = client.put("/api/alerts", json={"language": "en"}).text
    for secret in ("hunter2-smtp", "TEAMSSIG", "HOOKTOKEN", "webhook-hmac-key"):
        assert secret not in text and secret not in saved
    page = {row["id"]: row for row in __import__("json").loads(text)["channels"]}
    assert page["smtp"]["configured"] is True
    assert page["teams"]["details"] == {"host": "prod-01.westeurope.logic.azure.com"}
    assert page["webhook"]["details"] == {"host": "hooks.contoso.com", "signed": True}


def test_reading_the_page_needs_an_intune_role_too(client):
    client.app.state.intune.no_intune_role = True
    answer = client.get("/api/alerts")
    assert answer.status_code == 403
    assert error_of(answer) == "error.intune_role_required"


def test_a_body_that_is_not_an_object_is_refused_with_a_key(client):
    answer = client.put("/api/alerts", json=["smtp"])
    assert answer.status_code == 400
    assert error_of(answer) == "error.alert_bad_setting"


def test_tests_on_one_channel_are_capped_per_hour(client, monkeypatch):
    import iafd.alertsweb as alertsweb

    monkeypatch.setattr(alertsweb, "TEST_COOLDOWN", 0.0)
    monkeypatch.setattr(alertsweb, "TESTS_PER_HOUR", 2)
    channels_of(client)
    assert client.post("/api/alerts/teams/test").status_code == 200
    assert client.post("/api/alerts/teams/test").status_code == 200
    answer = client.post("/api/alerts/teams/test")
    assert answer.status_code == 429
    assert error_of(answer) == "error.alert_too_many_tests"
