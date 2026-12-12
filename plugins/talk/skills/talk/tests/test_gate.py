"""A Talk behind a proxy that other logins reach admits only the logins the setting lists, by the proxy's signed
identity. A request straight from this machine is not asked; a proxied one with no good proof never passes."""
import hashlib
import hmac

import pytest

import talk
import talk_gate
from helpers import run, running_server

KEY = b"0123456789abcdef" * 4
FORWARDED = {"X-Forwarded-For": "100.64.0.9"}
PAGE = {"X-Talk-Page": "1"}


def vouched(login="owner@example.com", identity="ok", device="laptop", address="100.64.0.9", key=KEY):
    """The headers the proxy puts on a request, signed with `key`."""
    return {talk_gate.IDENTITY: identity, talk_gate.LOGIN: login, talk_gate.DEVICE: device, talk_gate.ADDRESS: address,
            talk_gate.PROOF: talk_gate.sign(key, identity, login, device, address)}


@pytest.fixture(autouse=True)
def speech_is_ready(monkeypatch):
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda name=None: (name or "test-voice", None))


@pytest.fixture
def gated(monkeypatch, tmp_path):
    keyfile = tmp_path / "identity.key"
    keyfile.write_bytes(KEY + b"\n")
    monkeypatch.setenv("TALK_OWNER_LOGINS", "Owner@Example.com, second@example.com")
    monkeypatch.setenv("TALK_IDENTITY_KEY_FILE", str(keyfile))
    return keyfile


def test_the_setting_lists_logins_separated_by_spaces_or_commas_in_lower_case():
    assert talk_gate.owners({"TALK_OWNER_LOGINS": "A@x.com, b@x.com  C@X.com"}) == {"a@x.com", "b@x.com", "c@x.com"}
    assert not talk_gate.enabled({}) and not talk_gate.enabled({"TALK_OWNER_LOGINS": "  "})


def test_a_proof_names_a_login_only_when_it_matches_the_four_values_it_signs():
    ok = vouched()
    assert talk_gate.proven_login(ok, KEY) == "owner@example.com"
    assert talk_gate.proven_login({**ok, talk_gate.LOGIN: "other@example.com"}, KEY) == ""  # the login was changed
    assert talk_gate.proven_login({**ok, talk_gate.DEVICE: "phone"}, KEY) == ""
    assert talk_gate.proven_login({**ok, talk_gate.ADDRESS: "100.64.0.1"}, KEY) == ""
    assert talk_gate.proven_login(vouched(key=b"another key"), KEY) == ""  # signed with a key the proxy does not hold
    assert talk_gate.proven_login({k: v for k, v in ok.items() if k != talk_gate.PROOF}, KEY) == ""
    assert talk_gate.proven_login(ok, None) == ""  # no key to check with: nothing is believed
    for identity in ("local", "unknown", "unavailable"):
        assert talk_gate.proven_login(vouched(identity=identity), KEY) == ""


def test_the_proof_is_the_message_the_proxys_identity_service_signs():
    # The proxy's whois service and the env repo's reader build this same message; this pins its format.
    expected = "v1=" + hmac.new(b"k", b"v1\nok\na@b.c\ndev\n100.1.1.1", hashlib.sha256).hexdigest()
    assert talk_gate.sign(b"k", "ok", "a@b.c", "dev", "100.1.1.1") == expected


def test_a_proxied_request_passes_only_for_a_listed_login_with_a_good_proof(gated):
    async def go():
        async with running_server() as (client, server, fake):
            listed = await client.get("/", headers={**FORWARDED, **vouched("owner@example.com")})
            listed_upper = await client.get("/api/notes", headers={**FORWARDED, **vouched("SECOND@example.com")})
            stranger = await client.get("/", headers={**FORWARDED, **vouched("tester@example.com")})
            forged = await client.get("/", headers={**FORWARDED, **vouched("tester@example.com", key=b"guess"),
                                                    talk_gate.LOGIN: "owner@example.com"})
            unsigned = await client.get("/", headers={**FORWARDED, talk_gate.IDENTITY: "ok",
                                                      talk_gate.LOGIN: "owner@example.com"})
            lookup_down = await client.get("/", headers={**FORWARDED, talk_gate.IDENTITY: "unavailable"})
            bare = await client.get("/", headers=FORWARDED)
            start_stranger = await client.post("/api/start", json={}, headers={**PAGE, **FORWARDED,
                                                                              **vouched("tester@example.com")})
            statuses = [r.status for r in (listed, listed_upper, stranger, forged, unsigned, lookup_down, bare,
                                           start_stranger)]
            return statuses, len(server.calls)

    statuses, calls = run(go())
    assert statuses == [200, 200, 403, 403, 403, 403, 403, 403] and calls == 0


def test_a_caller_on_this_machine_through_the_proxy_passes_only_where_the_setting_allows_it(gated, monkeypatch):
    local = vouched(login="", identity="local", device="", address="127.0.0.1")

    async def go():
        async with running_server() as (client, server, fake):
            signed = await client.get("/", headers={**FORWARDED, **local})
            forged = await client.get("/", headers={**FORWARDED, **vouched(login="", identity="local", device="",
                                                                          address="127.0.0.1", key=b"guess")})
            return signed.status, forged.status

    assert run(go()) == (403, 403)
    monkeypatch.setenv("TALK_ADMIT_LOCAL", "1")
    assert run(go()) == (200, 403)


def test_a_cookie_never_stands_in_for_the_login(gated):
    async def go():
        async with running_server() as (client, server, fake):
            await client.get("/")  # direct: the cookie is set
            again = await client.post("/api/start", json={}, headers={**PAGE, **FORWARDED, **vouched("tester@example.com")})
            return again.status, len(server.calls)

    assert run(go()) == (403, 0)


def test_a_request_straight_from_this_machine_is_not_asked(gated):
    async def go():
        async with running_server() as (client, server, fake):
            page = await client.get("/")
            made = await client.post("/api/start", json={}, headers=PAGE)
            return page.status, made.status

    assert run(go()) == (200, 200)


def test_a_missing_key_file_refuses_every_proxied_request(gated):
    gated.unlink()

    async def go():
        async with running_server() as (client, server, fake):
            return (await client.get("/", headers={**FORWARDED, **vouched()})).status

    assert run(go()) == 403


def test_with_no_login_listed_there_is_no_gate():
    async def go():
        async with running_server() as (client, server, fake):
            return (await client.get("/", headers={**FORWARDED, **vouched()})).status

    assert run(go()) == 404  # the old rule: a proxied browser with no cookie is locked out of the page by may_open
