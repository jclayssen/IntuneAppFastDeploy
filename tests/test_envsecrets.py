"""Secrets of the notifications: from the environment or a Docker secret, never a file of
``config``."""

import logging

from iafd import envsecrets


def test_a_value_set_in_the_environment_is_read_as_it_is(tmp_path):
    assert envsecrets.read("SMTP_PASSWORD", {"SMTP_PASSWORD": " s3cret \n"}) == "s3cret"


def test_a_docker_secret_file_is_read_when_the_value_is_not_set(tmp_path):
    secret = tmp_path / "smtp_password"
    secret.write_text("from-file\n", encoding="utf-8")
    env = {"SMTP_PASSWORD_FILE": str(secret)}

    assert envsecrets.read("SMTP_PASSWORD", env) == "from-file"
    assert envsecrets.is_set("SMTP_PASSWORD", env)


def test_the_value_wins_over_the_file(tmp_path):
    secret = tmp_path / "smtp_password"
    secret.write_text("from-file", encoding="utf-8")
    env = {"SMTP_PASSWORD": "direct", "SMTP_PASSWORD_FILE": str(secret)}

    assert envsecrets.read("SMTP_PASSWORD", env) == "direct"


def test_nothing_set_is_an_empty_secret():
    assert envsecrets.read("SMTP_PASSWORD", {}) == ""
    assert not envsecrets.is_set("SMTP_PASSWORD", {})


def test_a_missing_file_is_logged_with_its_reason_only(tmp_path, caplog):
    path = tmp_path / "nowhere" / "secret"
    with caplog.at_level(logging.WARNING):
        assert envsecrets.read("TEAMS_WORKFLOW_URL", {"TEAMS_WORKFLOW_URL_FILE": str(path)}) == ""
    assert "cannot be read (FileNotFoundError)" in caplog.text
    assert str(path) not in caplog.text


def test_a_file_too_large_or_not_text_is_refused(tmp_path, caplog):
    large = tmp_path / "large"
    large.write_bytes(b"x" * (envsecrets.MAX_FILE_BYTES + 1))
    binary = tmp_path / "binary"
    binary.write_bytes(b"\xff\xfe\x00")

    with caplog.at_level(logging.WARNING):
        assert envsecrets.read("A", {"A_FILE": str(large)}) == ""
        assert envsecrets.read("B", {"B_FILE": str(binary)}) == ""
    assert "larger than" in caplog.text and "not UTF-8" in caplog.text


def test_the_process_environment_is_read_by_default(monkeypatch):
    monkeypatch.setenv("IAFD_TEST_SECRET", "here")
    assert envsecrets.read("IAFD_TEST_SECRET") == "here"
