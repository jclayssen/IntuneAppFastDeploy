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


# ---------------------------------------------------------------- the write proof

RBAC = "DeviceManagementRBAC.Read.All"
APPS_WRITE = intunerole.WRITE_ACTIONS["apps"]


def effective(allowed, not_allowed=()):
    """An answer of getEffectivePermissions with one rolePermission."""
    return {
        "value": [
            {
                "resourceActions": [
                    {
                        "allowedResourceActions": list(allowed),
                        "notAllowedResourceActions": list(not_allowed),
                    }
                ]
            }
        ]
    }


def rbac_factory(answer=None, status=200, peek_status=200):
    """Graph clients for the write proof: the peek of the read proof answers ``peek_status``,
    getEffectivePermissions answers ``answer`` with ``status``; and the paths asked."""
    seen: list[str] = []

    def handler(request):
        seen.append(request.url.path)
        if "getEffectivePermissions" in request.url.path:
            body = answer if status < 400 else {"error": {"code": "Refused", "message": ""}}
            return httpx.Response(status, json=body)
        body = TWO if peek_status < 400 else {"error": {"code": "Refused", "message": ""}}
        return httpx.Response(peek_status, json=body)

    def make_graph(_session=None) -> Graph:
        transport = httpx.MockTransport(handler)
        return Graph(lambda: "token", BASE, transport=transport, sleep=lambda _: None)

    return make_graph, seen


OID = "0f8fad5b-d9cb-469f-a165-70867728950e"


def writer(*permissions, login="admin@example.test", oid=OID) -> Session:
    return Session("id", oid, "Admin", login, "", float("inf"), permissions=frozenset(permissions))


def refused_code(call) -> str:
    with pytest.raises(HTTPException) as refused:
        call()
    assert refused.value.status_code == 403
    return refused.value.detail["code"]


def test_effective_permissions_are_read_for_the_whole_tenant():
    make_graph, seen = rbac_factory(effective(["*"]))
    assert make_graph().effective_permissions() == effective(["*"])
    assert seen == ["/beta/deviceManagement/getEffectivePermissions(scope='')"]


def test_a_listed_automation_admin_passes_without_reading_the_roles():
    make_graph, seen = rbac_factory(effective([]))
    person = writer(login="Admin@Example.test")

    proven = intunerole.require_write_role(
        person, make_graph, "apps", admins=["admin@example.test"]
    )

    assert proven is person
    assert not any("getEffectivePermissions" in path for path in seen)
    assert any(path.endswith("/mobileApps") for path in seen)  # the read proof still runs


def test_a_person_left_out_of_the_automation_admins_is_refused_even_with_every_action():
    make_graph, _ = rbac_factory(effective(["*"]))
    person = writer(RBAC, login="other@example.test")

    code = refused_code(
        lambda: intunerole.require_write_role(
            person, make_graph, "apps", admins=["admin@example.test"]
        )
    )

    assert code == "error.write_role_required"


def test_a_listed_automation_admin_still_needs_the_read_proof():
    make_graph, _ = rbac_factory(effective(["*"]), peek_status=403)
    code = refused_code(
        lambda: intunerole.require_write_role(
            writer(), make_graph, "apps", admins=["admin@example.test"]
        )
    )
    assert code == "error.intune_role_required"


@pytest.mark.parametrize(
    ("allowed", "not_allowed"),
    [
        (APPS_WRITE, ()),
        ([action.upper() for action in APPS_WRITE], ()),  # matched without case
        (["*"], ()),
        (["Microsoft.Intune_MobileApps_*"], ()),
        (["microsoft.intune_*"], ["Microsoft.Intune_DeviceCompliancePolices_Create"]),
    ],
)
def test_a_role_that_allows_every_action_of_the_domain_passes(allowed, not_allowed):
    make_graph, _ = rbac_factory(effective(allowed, not_allowed))
    person = writer(RBAC)
    assert intunerole.require_write_role(person, make_graph, "apps") is person


@pytest.mark.parametrize(
    ("allowed", "not_allowed"),
    [
        (["Microsoft.Intune_MobileApps_Read"], ()),  # a read-only role
        (APPS_WRITE[:-1], ()),  # one action missing
        (["*"], ["Microsoft.Intune_MobileApps_Assign"]),  # allowed, then taken away
        (["*"], ["Microsoft.Intune_MobileApps_*"]),
        (["Microsoft.Intune_Mobile*Apps_Create"], ()),  # a star counts only at the end
        ([], ()),
    ],
)
def test_a_role_that_lacks_one_action_of_the_domain_is_refused(allowed, not_allowed):
    make_graph, _ = rbac_factory(effective(allowed, not_allowed))
    person = writer(RBAC)

    code = refused_code(lambda: intunerole.require_write_role(person, make_graph, "apps"))

    assert code == "error.write_role_required"
    assert "write_role:apps" not in person.data  # a refusal is never kept


def test_the_windows_build_domain_needs_the_compliance_policy_actions():
    make_graph, _ = rbac_factory(effective(APPS_WRITE))
    code = refused_code(
        lambda: intunerole.require_write_role(writer(RBAC), make_graph, "windows_build")
    )
    assert code == "error.write_role_required"

    make_graph, _ = rbac_factory(effective(intunerole.WRITE_ACTIONS["windows_build"]))
    intunerole.require_write_role(writer(RBAC), make_graph, "windows_build")


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_read_of_the_roles_means_no_write_role(status):
    make_graph, _ = rbac_factory(status=status)
    code = refused_code(lambda: intunerole.require_write_role(writer(RBAC), make_graph, "apps"))
    assert code == "error.write_role_required"


def test_another_failure_of_the_read_of_the_roles_is_raised():
    make_graph, _ = rbac_factory(status=500)
    person = writer(RBAC)
    with pytest.raises(GraphError):
        intunerole.require_write_role(person, make_graph, "apps")
    assert "write_role:apps" not in person.data


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"value": "x"},
        {"value": [{"resourceActions": "x"}]},
        {"value": [{"resourceActions": [{"allowedResourceActions": "*"}]}]},
        {"value": [{"resourceActions": [{"allowedResourceActions": [1, None]}]}]},
    ],
)
def test_an_answer_of_an_unexpected_shape_proves_nothing(answer):
    make_graph, _ = rbac_factory(answer)
    code = refused_code(lambda: intunerole.require_write_role(writer(RBAC), make_graph, "apps"))
    assert code == "error.write_role_required"


def test_without_admins_nor_the_rbac_permission_the_write_is_refused():
    make_graph, seen = rbac_factory(effective(["*"]))
    code = refused_code(lambda: intunerole.require_write_role(writer(), make_graph, "apps"))
    assert code == "error.write_role_unproven"
    assert not any("getEffectivePermissions" in path for path in seen)


def test_the_rbac_permission_counts_as_its_read_write_sibling():
    make_graph, _ = rbac_factory(effective(["*"]))
    intunerole.require_write_role(writer("DeviceManagementRBAC.ReadWrite.All"), make_graph, "apps")


def test_a_write_proof_is_kept_for_its_lifetime_and_for_its_domain_only():
    every = [*APPS_WRITE, *intunerole.WRITE_ACTIONS["windows_build"]]
    make_graph, seen = rbac_factory(effective(every))
    person = writer(RBAC)
    reads = lambda: sum("getEffectivePermissions" in path for path in seen)  # noqa: E731

    intunerole.require_write_role(person, make_graph, "apps")
    intunerole.require_write_role(person, make_graph, "apps")
    assert reads() == 1
    intunerole.require_write_role(person, make_graph, "windows_build")
    assert reads() == 2
    person.data["write_role:apps"]["at"] -= intunerole.WRITE_TTL + 1
    intunerole.require_write_role(person, make_graph, "apps")
    assert reads() == 3


def test_holds_intune_role_answers_without_raising():
    make_graph, _ = rbac_factory(peek_status=403)
    assert intunerole.holds_intune_role(writer(), make_graph, "apps") is False
    make_graph, _ = rbac_factory(peek_status=500)
    assert intunerole.holds_intune_role(writer(), make_graph, "apps") is False
    make_graph, _ = rbac_factory()
    assert intunerole.holds_intune_role(writer(), make_graph, "apps") is True


def test_a_write_proof_lives_two_minutes_and_a_read_proof_ten():
    assert intunerole.WRITE_TTL == 120
    assert intunerole.ROLE_TTL == 600


def test_an_object_id_in_the_automation_admins_matches_the_oid_not_the_name():
    make_graph, _ = rbac_factory(effective([]))
    listed = [OID.upper()]  # an id matches whatever its case
    person = writer(login="renamed@example.test")
    assert intunerole.require_write_role(person, make_graph, "apps", admins=listed) is person

    other = writer(login="renamed@example.test", oid="11111111-2222-3333-4444-555555555555")
    code = refused_code(
        lambda: intunerole.require_write_role(other, make_graph, "apps", admins=listed)
    )
    assert code == "error.write_role_required"


def test_a_name_that_looks_like_nothing_else_still_matches_the_sign_in_name():
    make_graph, _ = rbac_factory(effective([]))
    person = writer(login=OID)  # a sign-in name is never taken for an object id
    code = refused_code(
        lambda: intunerole.require_write_role(
            person, make_graph, "apps", admins=["22222222-2222-2222-2222-222222222222"]
        )
    )
    assert code == "error.write_role_required"


def test_a_listed_admin_whose_token_reads_the_roles_must_also_hold_the_actions():
    make_graph, _ = rbac_factory(effective(["Microsoft.Intune_MobileApps_Read"]))
    code = refused_code(
        lambda: intunerole.require_write_role(writer(RBAC), make_graph, "apps", admins=[OID])
    )
    assert code == "error.write_role_required"

    make_graph, seen = rbac_factory(effective(APPS_WRITE))
    person = writer(RBAC)
    assert intunerole.require_write_role(person, make_graph, "apps", admins=[OID]) is person
    assert any("getEffectivePermissions" in path for path in seen)
