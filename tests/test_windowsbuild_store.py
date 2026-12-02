import json

import pytest

from iafd.store import StoreError, WindowsBuildStore

DEFAULTS = {"mode": "manual", "lag_days": 14, "grace_days": 0, "versions": None, "policy_id": ""}
GUID = "0a1b2c3d-0000-4000-8000-123456789abc"


def test_defaults_without_file(tmp_path):
    store = WindowsBuildStore(tmp_path)
    assert store.settings() == DEFAULTS
    assert store.history() == []


def test_file_without_keys_reads_defaults(tmp_path):
    (tmp_path / "windowsbuild.json").write_text("{}", encoding="utf-8")
    store = WindowsBuildStore(tmp_path)
    assert store.settings() == DEFAULTS
    assert store.history() == []


def test_partial_file_keeps_missing_defaults(tmp_path):
    (tmp_path / "windowsbuild.json").write_text(
        json.dumps({"settings": {"lag_days": 3}}), encoding="utf-8"
    )
    assert WindowsBuildStore(tmp_path).settings() == {**DEFAULTS, "lag_days": 3}


def test_bad_json_raises(tmp_path):
    (tmp_path / "windowsbuild.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(StoreError, match="error.config_unreadable"):
        WindowsBuildStore(tmp_path).settings()


def test_update_merges_and_persists(tmp_path):
    store = WindowsBuildStore(tmp_path)
    result = store.update_settings({"mode": "automatic", "lag_days": 0})
    assert result == {**DEFAULTS, "mode": "automatic", "lag_days": 0}
    again = WindowsBuildStore(tmp_path).update_settings({"grace_days": 30})
    assert again["mode"] == "automatic" and again["grace_days"] == 30


def test_versions_and_policy_id_accepted(tmp_path):
    result = WindowsBuildStore(tmp_path).update_settings(
        {"versions": ["24H2", "23H2", "24H2"], "policy_id": GUID}
    )
    assert result["versions"] == ["24H2", "23H2"]
    assert result["policy_id"] == GUID
    assert WindowsBuildStore(tmp_path).update_settings({"policy_id": ""})["policy_id"] == ""


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": "other"},
        {"lag_days": -1},
        {"lag_days": 61},
        {"lag_days": True},
        {"lag_days": "7"},
        {"grace_days": 31},
        {"grace_days": -1},
        {"versions": "24H2"},
        {"versions": ["24h2"]},
        {"versions": ["2024H2"]},
        {"versions": [f"2{i}H1" for i in range(11)]},
        {"versions": [5]},
        {"policy_id": "not-a-guid"},
        {"policy_id": 3},
        {"unknown": 1},
    ],
)
def test_invalid_changes_rejected_and_nothing_written(tmp_path, changes):
    store = WindowsBuildStore(tmp_path)
    with pytest.raises(StoreError, match="error.windows_build_bad_setting"):
        store.update_settings({"lag_days": 5, **changes})
    assert store.settings() == DEFAULTS


def test_versions_none_resets(tmp_path):
    store = WindowsBuildStore(tmp_path)
    store.update_settings({"versions": ["24H2"]})
    assert store.update_settings({"versions": None})["versions"] is None


def test_history_newest_first_and_capped(tmp_path):
    store = WindowsBuildStore(tmp_path)
    for i in range(205):
        store.add_history({"n": i})
    history = store.history()
    assert len(history) == 200
    assert history[0] == {"n": 204}
    assert history[-1] == {"n": 5}


def test_history_and_settings_do_not_clobber_each_other(tmp_path):
    store = WindowsBuildStore(tmp_path)
    store.add_history({"n": 1})
    store.update_settings({"lag_days": 2})
    store.add_history({"n": 2})
    assert store.settings()["lag_days"] == 2
    assert [e["n"] for e in store.history()] == [2, 1]


def _write_raw(tmp_path, payload):
    (tmp_path / "windowsbuild.json").write_text(json.dumps(payload), encoding="utf-8")


def test_stored_wrong_types_fall_back_to_defaults(tmp_path):
    _write_raw(
        tmp_path,
        {
            "settings": {
                "lag_days": "abc",
                "mode": 5,
                "versions": "24H2",
                "grace_days": 3,
                "policy_id": "nope",
                "foo": 1,
            }
        },
    )
    assert WindowsBuildStore(tmp_path).settings() == {**DEFAULTS, "grace_days": 3}


def test_stored_settings_not_a_dict(tmp_path):
    _write_raw(tmp_path, {"settings": [1], "history": "x"})
    store = WindowsBuildStore(tmp_path)
    assert store.settings() == DEFAULTS
    assert store.history() == []


def test_stored_history_entries_must_be_dicts(tmp_path):
    _write_raw(tmp_path, {"history": [{"n": 1}, "x", 3, None, {"n": 2}]})
    assert WindowsBuildStore(tmp_path).history() == [{"n": 1}, {"n": 2}]


def test_float_days_rejected(tmp_path):
    with pytest.raises(StoreError, match="error.windows_build_bad_setting"):
        WindowsBuildStore(tmp_path).update_settings({"lag_days": 7.0})


def test_empty_versions_kept_distinct_from_none(tmp_path):
    store = WindowsBuildStore(tmp_path)
    assert store.update_settings({"versions": []})["versions"] == []
    assert store.settings()["versions"] == []


@pytest.mark.parametrize(
    "changes",
    [
        {"versions": ["24H2\n"]},
        {"versions": ["٢٤H2"]},
        {"policy_id": GUID + "\n"},
    ],
)
def test_trailing_newline_and_non_ascii_refused(tmp_path, changes):
    with pytest.raises(StoreError, match="error.windows_build_bad_setting"):
        WindowsBuildStore(tmp_path).update_settings(changes)


def test_rejected_first_update_writes_no_file(tmp_path):
    with pytest.raises(StoreError):
        WindowsBuildStore(tmp_path).update_settings({"mode": "x"})
    assert not (tmp_path / "windowsbuild.json").exists()


def test_threaded_add_history_keeps_all(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    store = WindowsBuildStore(tmp_path)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: store.add_history({"n": n}), range(8)))
    assert sorted(e["n"] for e in store.history()) == list(range(8))


def test_who_last_changed_what_the_automatic_raise_follows_is_kept(tmp_path):
    store = WindowsBuildStore(tmp_path)
    assert store.settings_by() == {}
    store.update_settings({"mode": "automatic"}, by="a@example.test", at="2026-12-01T08:00:00Z")
    assert store.settings_by() == {"by": "a@example.test", "at": "2026-12-01T08:00:00Z"}
    # Unchanged lag, and a grace period (not used by the raise): the author stays.
    store.update_settings({"lag_days": 14, "grace_days": 5}, by="b@example.test", at="x")
    store.update_settings({"policy_id": GUID})
    assert WindowsBuildStore(tmp_path).settings_by()["by"] == "a@example.test"
    store.update_settings({"versions": ["24H2"]}, by="c@example.test", at="2026-12-02T08:00:00Z")
    assert store.settings_by() == {"by": "c@example.test", "at": "2026-12-02T08:00:00Z"}
    assert "settings_by" not in store.settings()


@pytest.mark.parametrize("stored", ["x", 3, {"by": 3}, {"at": "2026-12-01T08:00:00Z"}])
def test_a_hand_edited_settings_author_is_ignored(tmp_path, stored):
    _write_raw(tmp_path, {"settings_by": stored})
    assert WindowsBuildStore(tmp_path).settings_by() == {}
