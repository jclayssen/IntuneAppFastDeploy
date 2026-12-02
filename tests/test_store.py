"""The local JSON stores of the config folder: what they accept, read and write."""

import json
import logging
import os
import stat

import pytest

from iafd import store as store_module
from iafd.store import (
    PreferencesStore,
    RemovalStore,
    RolloutStore,
    StoreError,
    UpdateStore,
    WindowsBuildStore,
    clean_stage,
)

GROUP = "11111111-1111-1111-1111-111111111111"


# --------------------------------------------------------------------------- groups typed


@pytest.mark.parametrize(
    "stage",
    [
        "required",
        ["group"],
        {"targets": ["allDevices"]},
        {"targets": "allDevices"},
        {"targets": {"type": "allDevices"}},
        {"targets": [None]},
    ],
)
def test_a_stage_or_target_that_is_not_an_object_is_refused(stage):
    with pytest.raises(StoreError, match="error.bad_target"):
        clean_stage(stage)


def test_a_group_id_must_be_one_guid_and_nothing_else():
    for bad in (GROUP + "\nx", GROUP + "0", "x" + GROUP):
        with pytest.raises(StoreError, match="error.bad_group_id"):
            clean_stage({"targets": [{"type": "group", "id": bad}]})
    found = clean_stage({"targets": [{"type": "group", "id": f" {GROUP.upper()}\n"}]})
    assert found["targets"][0]["id"] == GROUP


def test_the_name_kept_with_the_groups_of_an_app_is_capped(tmp_path):
    saved = RolloutStore(tmp_path).set("app", "x" * 5000, None, None)

    assert len(saved["name"]) == store_module.NAME_LIMIT
    assert RolloutStore(tmp_path).get("app")["name"] == "x" * store_module.NAME_LIMIT


# --------------------------------------------------------------------------- files edited by hand


def write(path, data) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize(
    ("make", "name"),
    [
        (RolloutStore, "rollout.json"),
        (RemovalStore, "removals.json"),
        (UpdateStore, "updates.json"),
        (PreferencesStore, "preferences.json"),
    ],
)
@pytest.mark.parametrize("content", [[], "text", 3, {"apps": [], "rules": [], "users": []}])
def test_a_file_that_is_not_in_the_shape_written_is_unreadable_and_kept(
    tmp_path, make, name, content
):
    write(tmp_path / name, content)
    store = make(tmp_path)
    read = store.all if isinstance(store, RemovalStore | UpdateStore) else lambda: store.get("a")

    with pytest.raises(StoreError, match="error.config_unreadable"):
        read()
    assert json.loads((tmp_path / name).read_text(encoding="utf-8")) == content


def test_an_app_record_that_is_not_an_object_is_skipped(tmp_path, caplog):
    write(tmp_path / "rollout.json", {"apps": {"bad": "x", "good": {"name": "7-Zip"}}})
    store = RolloutStore(tmp_path)

    with caplog.at_level(logging.WARNING, logger="iafd.store"):
        assert store.get("bad")["name"] == ""
        assert store.has("bad") is False
    assert store.get("good")["name"] == "7-Zip"
    assert "rollout.json" in caplog.text
    store.set("other", "Other", None, None)
    assert RolloutStore(tmp_path).get("good")["name"] == "7-Zip"


def test_a_rule_or_ended_entry_that_is_not_an_object_is_skipped(tmp_path):
    write(
        tmp_path / "removals.json",
        {
            "rules": {"bad": ["x"], "good": {"id": "good", "label": "Zoom"}},
            "ended": ["x", None, {"id": "old"}],
        },
    )
    store = RemovalStore(tmp_path)

    assert [rule["id"] for rule in store.all()] == ["good"]
    assert store.get("bad") is None
    assert store.ended() == [{"id": "old"}]
    assert store.known_ids() == {"good", "old"}
    assert store.adopt({"id": "new"}) is True


def test_a_preference_that_is_not_an_object_is_skipped(tmp_path):
    write(tmp_path / "preferences.json", {"users": {"u": "dark"}})
    store = PreferencesStore(tmp_path)

    assert store.get("u") == {}
    assert store.set_theme("u", "dark") == {"theme": "dark"}
    assert PreferencesStore(tmp_path).get("u") == {"theme": "dark"}


# --------------------------------------------------------------------------- order


def test_rules_are_listed_in_the_same_order_whatever_order_they_were_saved_in(tmp_path):
    first, second = UpdateStore(tmp_path / "a"), UpdateStore(tmp_path / "b")
    rules = [{"id": rule_id, "package_id": "Git.Git", "scope": "machine"} for rule_id in "cab"]
    for rule in rules:
        first.save(rule)
    for rule in reversed(rules):
        second.save(rule)

    assert [rule["id"] for rule in first.all()] == ["a", "b", "c"]
    assert first.all() == second.all()


def test_update_rules_are_listed_by_name(tmp_path):
    store = UpdateStore(tmp_path)
    store.save({"id": "1", "name": "Zoom"})
    store.save({"id": "2", "name": "git"})

    assert [rule["name"] for rule in store.all()] == ["git", "Zoom"]


# --------------------------------------------------------------------------- writes


def every_store(config):
    return [
        lambda: RolloutStore(config).set("app", "App", None, None),
        lambda: RemovalStore(config).save({"id": "r", "label": "x"}),
        lambda: UpdateStore(config).save({"id": "u", "package_id": "Git.Git"}),
        lambda: PreferencesStore(config).set_theme("user", "dark"),
        lambda: WindowsBuildStore(config).update_settings({"lag_days": 3}),
    ]


def test_every_store_writes_through_a_temporary_file_of_its_own(tmp_path):
    """Something left at a fixed temporary name (a folder here) does not block a write."""
    config = tmp_path / "config"
    config.mkdir()
    for name in ("rollout", "removals", "updates", "preferences", "windowsbuild"):
        (config / f"{name}.tmp").mkdir()

    for save in every_store(config):
        save()

    names = sorted(item.name for item in config.iterdir() if item.is_file())
    assert names == [
        "preferences.json",
        "removals.json",
        "rollout.json",
        "updates.json",
        "windowsbuild.json",
    ]


def test_every_store_flushes_its_file_to_disk_before_the_rename(tmp_path, monkeypatch):
    order: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(handle):
        order.append("fsync")
        real_fsync(handle)

    def replace(source, target):
        order.append("replace")
        real_replace(source, target)

    monkeypatch.setattr(store_module.os, "fsync", fsync)
    monkeypatch.setattr(store_module.os, "replace", replace)

    for save in every_store(tmp_path):
        order.clear()
        save()
        assert order == ["fsync", "replace"]


def test_a_write_that_fails_leaves_the_file_and_no_temporary_file(tmp_path, monkeypatch):
    store = RolloutStore(tmp_path)
    store.set("app", "Before", None, None)

    def refuse(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(store_module.os, "replace", refuse)

    with pytest.raises(StoreError, match="error.config_not_writable"):
        store.set("app", "After", None, None)
    assert [item.name for item in tmp_path.iterdir()] == ["rollout.json"]
    assert RolloutStore(tmp_path).get("app")["name"] == "Before"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_a_store_file_keeps_the_permissions_it_had(tmp_path):
    store = RolloutStore(tmp_path)
    store.set("app", "App", None, None)
    path = tmp_path / "rollout.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600  # a new file: its owner only
    path.chmod(0o640)

    store.set("app", "Again", None, None)

    assert stat.S_IMODE(path.stat().st_mode) == 0o640
