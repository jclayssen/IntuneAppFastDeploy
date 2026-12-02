"""The proof of an Intune role, and the small reads of Intune it is made of."""

import httpx
import pytest
from fastapi import HTTPException

from iafd import intunerole
from iafd.auth import Session
from iafd.graph import Graph, GraphError

BASE = "https://graph.example.test/beta"
TWO = {"value": [{"id": "a"}, {"id": "b"}]}


def graph_factory(*statuses):
    """Graph clients whose server answers ``statuses`` in turn, then 200; and the URLs asked."""
    seen: list[httpx.URL] = []
    answers = list(statuses)

    def handler(request):
        seen.append(request.url)
        status = answers.pop(0) if answers else 200
        body = TWO if status < 400 else {"error": {"code": "Refused", "message": ""}}
        return httpx.Response(status, json=body)

    def make_graph(_session=None) -> Graph:
        transport = httpx.MockTransport(handler)
        return Graph(lambda: "token", BASE, transport=transport, sleep=lambda _: None)

    return make_graph, seen


def session() -> Session:
    return Session("id", "oid", "Admin", "admin@example.test", "", float("inf"))


@pytest.mark.parametrize(
    ("read", "path"),
    [
        (Graph.peek_apps, "/beta/deviceAppManagement/mobileApps"),
        (Graph.peek_compliance_policies, "/beta/deviceManagement/deviceCompliancePolicies"),
    ],
)
def test_a_peek_asks_for_one_id_and_keeps_one_at_most(read, path):
    make_graph, seen = graph_factory()
    assert read(make_graph()) == [{"id": "a"}]
    assert [url.path for url in seen] == [path]
    assert dict(seen[0].params) == {"$top": "1", "$select": "id"}


def test_a_list_that_refuses_the_query_options_is_read_without_them():
    """Graph says support of query parameters varies between operations."""
    make_graph, seen = graph_factory(400)
    assert make_graph().peek_apps() == [{"id": "a"}]
    assert len(seen) == 2 and dict(seen[1].params) == {}


@pytest.mark.parametrize("statuses", [(401,), (403,), (400, 403)])
def test_a_refusal_by_intune_means_no_intune_role(statuses):
    make_graph, _ = graph_factory(*statuses)
    person = session()

    with pytest.raises(HTTPException) as refused:
        intunerole.require_intune_role(person, make_graph, "apps")

    assert refused.value.status_code == 403
    assert refused.value.detail == {"code": "error.intune_role_required", "detail": ""}
    assert "intune_role:apps" not in person.data  # a refusal is never kept


def test_any_other_failure_is_raised_and_proves_nothing():
    make_graph, _ = graph_factory(500)
    person = session()

    with pytest.raises(GraphError) as failed:
        intunerole.require_intune_role(person, make_graph, "windows_build")

    assert failed.value.status == 500
    assert "intune_role:windows_build" not in person.data


def test_a_proof_is_kept_for_its_lifetime_and_for_its_domain_only():
    make_graph, seen = graph_factory()
    person = session()

    assert intunerole.require_intune_role(person, make_graph, "apps") is person
    intunerole.require_intune_role(person, make_graph, "apps")
    assert len(seen) == 1

    intunerole.require_intune_role(person, make_graph, "windows_build")
    assert len(seen) == 2  # another domain needs its own proof

    person.data["intune_role:apps"]["at"] -= intunerole.ROLE_TTL + 1
    intunerole.require_intune_role(person, make_graph, "apps")
    assert len(seen) == 3
