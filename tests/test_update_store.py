from iafd.store import UpdateStore


def test_update_store_file_is_updates_json(tmp_path):
    UpdateStore(tmp_path).save({"id": "a", "package_id": "Git.Git", "scope": "machine"})

    assert (tmp_path / "updates.json").exists()
    assert not (tmp_path / "removals.json").exists()


def test_active_for_matches_id_casefolded(tmp_path):
    store = UpdateStore(tmp_path)
    store.save({"id": "a", "package_id": "Git.Git", "scope": "machine"})

    assert store.active_for("git.git", "machine")["id"] == "a"
    assert store.active_for("Git.Git", "user") is None


def test_history_capped_at_200(tmp_path):
    store = UpdateStore(tmp_path)
    for i in range(205):
        store.save({"id": str(i), "package_id": "X.Y", "scope": "machine"})
        assert store.end(str(i), {"id": str(i)})

    ended = store.ended()
    assert len(ended) == 200
    assert ended[0]["id"] == "204"
