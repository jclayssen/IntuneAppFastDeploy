"""The few minutes of memory per signed-in person: one load at a time, nothing kept stale."""

import threading
import time

from iafd import sessioncache
from iafd.auth import Session


def session() -> Session:
    return Session(
        id="s", user_id="u", user_name="", login="", home_account_id="", expires=time.time() + 60
    )


def test_reloads_asked_together_share_one_read_of_graph():
    """A person clicking Reload many times (or many tabs) makes one read, not one each."""
    person = session()
    started, release = threading.Event(), threading.Event()
    reads = []

    def slow():
        reads.append(1)
        started.set()
        release.wait(5)
        return [len(reads)]

    first = threading.Thread(target=lambda: sessioncache.cached(person, "k", True, slow))
    first.start()
    started.wait(5)
    answers = []
    others = [
        threading.Thread(
            target=lambda: answers.append(sessioncache.cached(person, "k", True, slow))
        )
        for _ in range(5)
    ]
    for thread in others:
        thread.start()
    time.sleep(0.05)
    release.set()
    for thread in [first, *others]:
        thread.join(5)

    assert len(reads) == 1
    assert [answer["items"] for answer in answers] == [[1]] * 5


def test_a_reload_asked_after_the_last_read_ended_reads_again():
    person = session()
    reads = []

    def load():
        reads.append(1)
        return [len(reads)]

    sessioncache.cached(person, "k", False, load)
    assert sessioncache.cached(person, "k", True, load)["items"] == [2]
    assert sessioncache.cached(person, "k", False, load)["items"] == [2]


def test_entries_past_their_lifetime_are_dropped_when_another_is_stored():
    person = session()
    person.data["kept"] = {"until": 0}  # not an entry of this cache: left alone
    sessioncache.cached(person, "old", False, lambda: ["big"], ttl=10)
    sessioncache.cached(person, "role", False, lambda: ["ok"], ttl=3600)
    person.data["old"]["at"] -= 11
    person.data["role"]["at"] -= 11

    sessioncache.cached(person, "new", False, lambda: ["fresh"])

    assert "old" not in person.data
    assert person.data["role"]["items"] == ["ok"]
    assert person.data["kept"] == {"until": 0}
    assert person.data["new"]["items"] == ["fresh"]


def test_an_entry_can_carry_more_than_its_items():
    person = session()
    entry = sessioncache.cached_entry(
        person, "k", False, lambda: {"items": [1], "owners": {"a": []}}
    )
    assert entry["items"] == [1] and entry["owners"] == {"a": []}
    assert sessioncache.cached_entry(person, "k", False, lambda: {"items": [2]}) is entry


def test_a_read_under_way_when_its_entry_is_forgotten_does_not_put_it_back():
    """After a change the entry is forgotten: what a read started before the change found
    must not come back as the entry, for this request or the next ones."""
    person = session()
    started, release = threading.Event(), threading.Event()
    reads = []

    def load():
        reads.append(1)
        if len(reads) == 1:
            started.set()
            release.wait(5)
            return ["before the change"]
        return ["after the change"]

    under_way = threading.Thread(target=lambda: sessioncache.cached(person, "k", False, load))
    under_way.start()
    started.wait(5)
    sessioncache.forget(person, "k")  # the change is made and the entry forgotten
    release.set()
    under_way.join(5)

    assert "k" not in person.data
    assert sessioncache.cached(person, "k", False, load)["items"] == ["after the change"]
