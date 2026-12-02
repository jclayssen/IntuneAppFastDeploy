"""Sign-in that does not hold everyone while Entra answers, Graph without an answer, and
the download guard when httpx changes or an address hides an IPv4 inside."""

import ipaddress
import threading
import time

import httpx
import pytest

from iafd import auth as auth_module
from iafd import download
from iafd.auth import AuthError, Session
from iafd.download import AddressGuard
from iafd.graph import Graph, GraphError

from .test_auth import FakeMsal, make

WAIT = 5  # seconds a call may take before the test calls it blocked


def session(auth, name: str, home: str, token: str = "", expires: float = 0.0) -> Session:
    item = Session(
        id=f"id-{name}",
        user_id=f"oid-{name}",
        user_name=name,
        login=f"{name}@x.test",
        home_account_id=home,
        expires=time.time() + 3600,
        access_token=token,
        token_expires=expires,
    )
    auth._sessions[item.id] = item
    return item


def in_thread(call):
    """Run ``call`` in a thread; returns (thread, results)."""
    results: list = []

    def run():
        try:
            results.append(call())
        except Exception as exc:  # noqa: BLE001 - handed to the test
            results.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, results


# ------------------------------------------- Entra answering slowly


def test_a_slow_renewal_does_not_hold_the_other_sessions():
    """The lock of the sessions was held while Entra answered: every request waited."""
    auth = make()
    auth._client.accounts = [{"home_account_id": "home-a"}, {"home_account_id": "home-b"}]
    slow = session(auth, "a", "home-a")
    fresh = session(auth, "b", "home-b", token="token-b", expires=time.time() + 3600)
    entra = threading.Event()

    def silent(scopes, account=None):
        entra.wait(WAIT)
        return {"access_token": "renewed"}

    auth._client.acquire_token_silent = silent
    waiting, _ = in_thread(lambda: auth.token(slow))
    time.sleep(0.1)

    other, results = in_thread(lambda: (auth.session(fresh.id), auth.token(fresh)))
    other.join(1)
    blocked = other.is_alive()
    entra.set()
    waiting.join(WAIT)
    other.join(WAIT)

    assert not blocked, "another session waited for Entra"
    assert results == [(fresh, "token-b")]


def test_a_slow_sign_in_does_not_hold_the_other_sessions():
    auth = make()
    fresh = session(auth, "b", "home-b", token="token-b", expires=time.time() + 3600)
    auth.begin_login()
    entra = threading.Event()
    answer = auth._client.acquire_token_by_auth_code_flow

    def slow(flow, query):
        entra.wait(WAIT)
        return answer(flow, query)

    auth._client.acquire_token_by_auth_code_flow = slow
    signing_in, _ = in_thread(lambda: auth.finish_login({"state": "s1", "code": "good"}))
    time.sleep(0.1)

    other, results = in_thread(lambda: auth.session(fresh.id))
    other.join(1)
    blocked = other.is_alive()
    entra.set()
    signing_in.join(WAIT)
    other.join(WAIT)

    assert not blocked, "a session waited for a sign-in"
    assert results == [fresh]


def test_two_requests_of_one_session_renew_its_token_once():
    auth = make()
    auth._client.accounts = [{"home_account_id": "home-a"}]
    expired = session(auth, "a", "home-a")
    calls = []

    def silent(scopes, account=None):
        calls.append(1)
        time.sleep(0.2)
        return {"access_token": "renewed", "expires_in": 3600}

    auth._client.acquire_token_silent = silent
    threads = [in_thread(lambda: auth.token(expired)) for _ in range(2)]
    for thread, _ in threads:
        thread.join(WAIT)

    assert [results for _, results in threads] == [["renewed"], ["renewed"]]
    assert calls == [1]


def test_the_msal_client_has_a_time_limit(monkeypatch):
    built = []

    class Recorder:
        def __init__(self, client_id, **kwargs):
            built.append(kwargs)

    monkeypatch.setattr(auth_module.msal, "PublicClientApplication", Recorder)
    auth = auth_module.Auth(auth_module.Settings(tenant_id="t", client_id="c"))

    auth._app()

    assert built[0]["timeout"] == auth_module.MSAL_TIMEOUT


# ------------------------------------------- sessions and accounts


def test_a_session_signed_out_gets_no_token_even_when_its_account_lives_on():
    """Another session of the same person keeps the account: the ended one must not use it."""
    auth = make()
    auth._client.accounts = [{"home_account_id": "home-a"}]
    ended = session(auth, "a1", "home-a")
    session(auth, "a2", "home-a")
    auth.logout(ended.id)

    with pytest.raises(AuthError, match="error.session_expired"):
        auth.token(ended)


@pytest.mark.parametrize(
    "overrides",
    [{"allowed_users": ["boss@x.test"]}],
)
def test_a_refused_sign_in_leaves_no_refresh_token_behind(overrides):
    auth = make(**overrides)
    auth.begin_login()

    with pytest.raises(AuthError):
        auth.finish_login({"state": "s1", "code": "good"})

    assert auth._client.accounts == []


def test_a_sign_in_without_the_base_permission_leaves_no_refresh_token_behind():
    auth = make()
    auth._client.scope = "https://graph.microsoft.com/User.Read openid"
    auth.begin_login()

    with pytest.raises(AuthError, match="error.base_permission_missing"):
        auth.finish_login({"state": "s1", "code": "good"})

    assert auth._client.accounts == []


# ------------------------------------------- sign-ins started and not finished


def test_one_source_cannot_push_out_the_sign_ins_of_others(monkeypatch):
    """/auth/login needs no session: one address calling it again and again drops its own
    oldest sign-ins, not the one an administrator is finishing."""
    monkeypatch.setattr(auth_module, "MAX_PENDING_LOGINS", 5)
    monkeypatch.setattr(auth_module, "MAX_PENDING_PER_SOURCE", 2)
    auth = make()
    states = iter(f"s{index}" for index in range(1, 100))
    auth._client.initiate_auth_code_flow = lambda *_, **__: {
        "state": (state := next(states)),
        "auth_uri": f"https://login.test/authorize?state={state}",
    }
    auth.begin_login(source="8.8.8.8")
    for _ in range(20):
        auth.begin_login(source="1.1.1.1")

    assert "s1" in auth._flows
    assert sum(1 for entry in auth._flows.values() if entry[3] == "1.1.1.1") == 2
    assert auth.finish_login({"state": "s1", "code": "good"}).user_id == "oid-1"


def test_the_sign_in_route_says_where_it_comes_from(tmp_path):
    from fastapi.testclient import TestClient

    from iafd.config import Settings
    from iafd.web import create_app

    settings = Settings(tenant_id="t", client_id="c", config_dir=tmp_path, work_dir=tmp_path / "w")
    auth = auth_module.Auth(settings)
    auth._client = FakeMsal()
    with TestClient(create_app(settings, auth=auth)) as client:
        client.get("/auth/login", follow_redirects=False)

    assert [entry[3] for entry in auth._flows.values()] == ["testclient"]


# ------------------------------------------- Graph without an answer


def graph_with(handler) -> Graph:
    return Graph(
        lambda: "t",
        "https://graph.test/beta",
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
    )


def test_a_read_that_gets_no_answer_is_tried_again():
    calls = []

    def handler(request):
        calls.append(request.method)
        if len(calls) < 3:
            raise httpx.ConnectError("no route")
        return httpx.Response(200, json={"id": "app-1"})

    graph = graph_with(handler)
    try:
        assert graph.get_app("app-1") == {"id": "app-1"}
    finally:
        graph.close()
    assert calls == ["GET", "GET", "GET"]


def test_graph_without_an_answer_is_a_graph_error():
    def handler(request):
        raise httpx.ConnectError("no route")

    graph = graph_with(handler)
    try:
        with pytest.raises(GraphError) as refused:
            graph.get_app("app-1")
    finally:
        graph.close()
    assert refused.value.status == 0 and refused.value.code == "unreachable"


def test_a_write_that_gets_no_answer_is_not_sent_again():
    """It may have been applied: sending it again could make a second application."""
    calls = []

    def handler(request):
        calls.append(request.method)
        raise httpx.ReadTimeout("no answer")

    graph = graph_with(handler)
    try:
        with pytest.raises(GraphError):
            graph.create_app({"displayName": "x"})
    finally:
        graph.close()
    assert calls == ["POST"]


# ------------------------------------------- the download guard


def test_the_download_guard_fails_closed_when_httpx_changes(monkeypatch):
    """It sets a private attribute of httpx: if that is gone, no download goes unguarded."""

    class Changed:
        def __init__(self, *args, **kwargs):
            pass

    monkeypatch.setattr(download.httpx, "HTTPTransport", Changed)

    with pytest.raises(RuntimeError, match="guard"):
        download.guarded_transport()


@pytest.mark.parametrize(
    ("address", "refused"),
    [
        ("64:ff9b::a00:1", True),  # NAT64 of 10.0.0.1
        ("64:ff9b::7f00:1", True),  # NAT64 of 127.0.0.1
        ("64:ff9b::a9fe:a9fe", True),  # NAT64 of 169.254.169.254 (cloud metadata)
        ("64:ff9b::808:808", False),  # NAT64 of 8.8.8.8
        ("2002:a00:1::", True),  # 6to4 of 10.0.0.1
    ],
)
def test_an_address_with_an_ipv4_inside_is_judged_by_that_ipv4(address, refused):
    assert AddressGuard().refused(ipaddress.ip_address(address)) is refused


def test_an_allowed_network_still_lets_its_nat64_address_through():
    guard = AddressGuard(["10.0.5.0/24"])

    assert guard.refused(ipaddress.ip_address("64:ff9b::a00:507")) is False


def counted_states(auth):
    states = iter(f"s{index}" for index in range(1, 1000))
    auth._client.initiate_auth_code_flow = lambda *_, **__: {
        "state": (state := next(states)),
        "auth_uri": f"https://login.test/authorize?state={state}",
    }


def test_behind_a_proxy_every_sign_in_counts_against_the_total_only(monkeypatch):
    """Every request then comes from the proxy: a cap per address would be the total."""
    monkeypatch.setattr(auth_module, "MAX_PENDING_LOGINS", 50)
    monkeypatch.setattr(auth_module, "MAX_PENDING_PER_SOURCE", 2)
    auth = make()
    counted_states(auth)
    for _ in range(10):
        auth.begin_login(source="10.0.0.1")

    assert len(auth._flows) == 10


def test_ipv6_addresses_of_one_network_count_as_one_source(monkeypatch):
    monkeypatch.setattr(auth_module, "MAX_PENDING_LOGINS", 50)
    monkeypatch.setattr(auth_module, "MAX_PENDING_PER_SOURCE", 2)
    auth = make()
    counted_states(auth)
    for index in range(10):
        auth.begin_login(source=f"2a00:1450:4007:80c::{index + 1:x}")

    assert len(auth._flows) == 2


def test_a_sign_out_during_a_renewal_leaves_no_refresh_token(monkeypatch):
    """MSAL caches the renewed tokens when Entra answers, after the account was removed."""
    auth = make()
    account = {"home_account_id": "home-a", "local_account_id": "oid-a"}
    auth._client.accounts = [account]
    renewing = session(auth, "a", "home-a")
    entra = threading.Event()

    def silent(scopes, account=None):
        entra.wait(WAIT)
        auth._client.accounts = [dict(account)]  # cached again by MSAL
        return {"access_token": "renewed"}

    auth._client.acquire_token_silent = silent
    waiting, results = in_thread(lambda: auth.token(renewing))
    time.sleep(0.1)
    auth.logout(renewing.id)
    entra.set()
    waiting.join(WAIT)

    assert isinstance(results[0], AuthError)
    assert auth._client.accounts == []


def test_a_session_without_an_account_leaves_no_renewal_lock_behind():
    auth = make()
    alone = session(auth, "a", "")
    with pytest.raises(AuthError):
        auth.token(alone)  # no account in MSAL's cache: the session ends

    assert auth._renewing == {}


def test_a_request_that_was_not_sent_is_sent_again_even_a_write():
    calls = []

    def handler(request):
        calls.append(request.method)
        if len(calls) == 1:
            raise httpx.ConnectError("refused")
        return httpx.Response(201, json={"id": "app-1"})

    graph = graph_with(handler)
    try:
        assert graph.create_app({"displayName": "x"}) == {"id": "app-1"}
    finally:
        graph.close()
    assert calls == ["POST", "POST"]


def test_an_error_that_will_not_pass_is_not_tried_again():
    calls = []

    def handler(request):
        calls.append(request.method)
        raise httpx.UnsupportedProtocol("no")

    graph = graph_with(handler)
    try:
        with pytest.raises(GraphError):
            graph.get_app("app-1")
    finally:
        graph.close()
    assert calls == ["GET"]


def test_a_deletion_sent_again_after_no_answer_and_now_gone_is_done():
    """The first one was applied, its answer lost: the second finds nothing to delete."""
    calls = []

    def handler(request):
        calls.append(request.method)
        if len(calls) == 1:
            raise httpx.ReadTimeout("no answer")
        return httpx.Response(404, json={"error": {"code": "NotFound", "message": ""}})

    graph = graph_with(handler)
    try:
        graph.delete_app("app-1")
    finally:
        graph.close()
    assert calls == ["DELETE", "DELETE"]


def test_a_deletion_that_finds_nothing_at_once_is_still_not_found():
    def handler(request):
        return httpx.Response(404, json={"error": {"code": "NotFound", "message": ""}})

    graph = graph_with(handler)
    try:
        with pytest.raises(GraphError) as refused:
            graph.delete_app("app-1")
    finally:
        graph.close()
    assert refused.value.status == 404


@pytest.mark.parametrize("address", ["::7f00:1", "::a00:1", "::a9fe:a9fe"])
def test_an_ipv4_compatible_address_is_judged_by_its_ipv4(address):
    assert AddressGuard().refused(ipaddress.ip_address(address)) is True


def test_an_allowed_ipv6_network_still_matches_the_address_itself():
    guard = AddressGuard(["64:ff9b::/96"])

    assert guard.refused(ipaddress.ip_address("64:ff9b::a00:1")) is False
