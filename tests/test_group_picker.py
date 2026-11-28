"""The search of groups by name: what the server tells the interface, and the guide.

The search opens when the Entra app registration grants its permission. The interface
explains how to grant it; that explanation, both READMEs and the code must name the same
permission, and nothing must send people to a setting of the server any more.
"""

import json
import re
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from iafd import config

from .demo import build

ROOT = Path(__file__).parent.parent
LOCALES = {
    path.stem: json.loads(path.read_text("utf-8"))
    for path in (ROOT / "src" / "iafd" / "locales").glob("*.json")
}
# The steps shown wherever a section is locked, in the order they are displayed.
STEPS = [f"locked.step{number}" for number in range(1, 5)]


def permission() -> str:
    """The delegated permission the search needs, read from the code."""
    (needed,) = config.FEATURE_PERMISSIONS["group_picker"]
    return needed


def signed_in(**options):
    client = TestClient(build(**options))
    client.headers["X-IAFD"] = "1"
    return client


def test_the_search_is_locked_until_its_permission_is_granted():
    with signed_in() as client:
        state = client.get("/api/me").json()["features"]["group_picker"]
        assert state == {"available": False, "missing": [permission()]}
        response = client.get("/api/groups", params={"q": "Pilot"})
        assert response.status_code == 403
        assert response.json()["error"] == {
            "code": "error.permission_missing",
            "detail": permission(),
        }


def test_with_the_permission_groups_are_found_by_the_start_of_their_name():
    with signed_in(group_picker=True) as client:
        assert client.get("/api/me").json()["features"]["group_picker"]["available"] is True
        found = client.get("/api/groups", params={"q": "pilot"}).json()["groups"]
        assert found, "the demo directory has a pilot group"
        assert all(group["name"].lower().startswith("pilot") for group in found)
        assert set(found[0]) == {"id", "name"}
        everything = client.get("/api/groups").json()["groups"]
        assert len(everything) > len(found)
        assert client.get("/api/groups", params={"q": "zzz"}).json()["groups"] == []


def test_a_name_with_an_apostrophe_is_searched_as_typed():
    app = build(group_picker=True)
    app.state.intune.directory["55555555-5555-5555-5555-000000000099"] = "L'atelier"
    with TestClient(app) as client:
        client.headers["X-IAFD"] = "1"
        found = client.get("/api/groups", params={"q": "l'at"}).json()["groups"]
        assert [group["name"] for group in found] == ["L'atelier"]
        # A quote cannot end the filter and add a condition of its own.
        assert client.get("/api/groups", params={"q": "x') or ('"}).json()["groups"] == []


def test_the_search_needs_exactly_one_read_only_permission():
    assert permission() == "GroupMember.Read.All"


@pytest.mark.parametrize("code", sorted(LOCALES))
def test_the_guide_of_a_locked_section_sends_people_to_entra_only(code):
    texts = LOCALES[code]
    steps = [texts[key] for key in STEPS]
    # The one link of the guide goes to the Entra admin center, and nowhere else.
    links = [link for text in steps for link in re.findall(r"https://[^\s)]+", text)]
    assert [urlparse(link).hostname for link in links] == ["entra.microsoft.com"]
    assert links[0] in steps[0]
    # The consent is granted before signing in again: a new sign-in is what reads it.
    consent = next(index for index, text in enumerate(steps) if "<" in text and ">" in text)
    assert consent < len(steps) - 1
    # Nothing is to be changed on the server any more.
    for text in steps:
        assert "docker" not in text and "ENABLE_" not in text
    assert permission() in texts["groups.setup_scope"]


@pytest.mark.parametrize("name", ["README.md", "README.fr.md"])
def test_the_readme_names_the_permission_and_no_setting_to_turn_on(name):
    text = (ROOT / name).read_text("utf-8")
    assert permission() in text
    assert 'ENABLE_GROUP_PICKER: "true"' not in text


def test_the_compose_file_has_no_setting_for_the_optional_sections():
    compose = (ROOT / "docker-compose.yml").read_text("utf-8")
    assert "ENABLE_" not in compose
