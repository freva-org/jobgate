"""The token API, through HTTP."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from conftest import CLAW_TOKEN, ENTRA, KC, ROGUE, AppFactory, Harness

from jobgate.identity import SystemUser


class TestPublic:
    def test_healthz(self, gw: Harness) -> None:
        assert gw.client.get("/healthz").json() == {"status": "ok"}

    def test_well_known(self, gw: Harness) -> None:
        info = gw.client.get("/.well-known/jobgate").json()
        assert info["mode"] == "single-user"
        assert info["caller_header"] == "Jobgate-Caller-Token"
        assert {p["issuer"] for p in info["providers"]} == {KC.url, ENTRA.url}


class TestCreate:
    def test_exchange_and_mint(self, gw: Harness) -> None:
        token = gw.new_token(label="freva api token 7")
        assert token["token"].startswith(f"jg_{token['id']}_")
        assert token["user"] == "jane" and token["caller"] == "freva"
        assert token["issuer"] == KC.url and token["label"] == "freva api token 7"
        # The default lifetime is the maximum.
        expires = datetime.fromisoformat(token["expires_at"])
        assert expires == gw.clock.now + timedelta(days=90)
        # The token was exchanged at the provider, with the gateway's client.
        (call,) = gw.exchange.calls
        assert call["endpoint"] == "token_endpoint"
        assert call["data"]["subject_token"]

    def test_expiry_from_the_caller_is_kept(self, gw: Harness) -> None:
        wanted = gw.clock.now + timedelta(days=7)
        token = gw.new_token(expires_at=wanted.isoformat())
        assert datetime.fromisoformat(token["expires_at"]) == wanted

    def test_expiry_is_capped(self, gw: Harness) -> None:
        token = gw.new_token(
            expires_at=(gw.clock.now + timedelta(days=400)).isoformat()
        )
        assert datetime.fromisoformat(token["expires_at"]) == gw.clock.now + timedelta(
            days=90
        )

    def test_bad_expiry(self, gw: Harness) -> None:
        for value in ["2020-01-01T00:00:00Z", "2027-02-01T00:00:00"]:
            response = gw.client.post(
                "/api/v1/tokens",
                headers=gw.headers(KC.token()),
                json={"expires_at": value},
            )
            assert response.status_code == 400, value

    def test_without_exchange_the_token_itself_counts(self, gw: Harness) -> None:
        response = gw.client.post(
            "/api/v1/tokens",
            headers=gw.headers(ENTRA.token(onprem_sam="b123456", roles=["hpc"])),
            json={},
        )
        assert response.status_code == 201, response.text
        assert response.json()["user"] == "b123456"
        assert gw.exchange.calls == []

    def test_limit_per_user_and_caller(self, gw: Harness) -> None:
        for _ in range(3):
            gw.new_token()
        response = gw.client.post(
            "/api/v1/tokens", headers=gw.headers(KC.token()), json={}
        )
        assert response.status_code == 409
        # Expired tokens do not count.
        gw.clock.advance(days=91)
        gw.new_token()


class TestRefused:
    def _create(self, gw: Harness, headers: dict[str, str]) -> int:
        return gw.client.post("/api/v1/tokens", headers=headers, json={}).status_code

    def test_caller_must_authenticate(self, gw: Harness) -> None:
        bearer = {"Authorization": f"Bearer {KC.token()}"}
        assert self._create(gw, bearer) == 401
        assert self._create(gw, {**bearer, **gw.caller("jgc_wrong")}) == 401

    def test_user_token_needed(self, gw: Harness) -> None:
        assert self._create(gw, gw.caller()) == 401
        assert self._create(gw, gw.headers("not-a-jwt")) == 401

    def test_untrusted_or_forged_tokens(self, gw: Harness) -> None:
        assert self._create(gw, gw.headers(ROGUE.token())) == 401
        assert self._create(gw, gw.headers(KC.token(signer=ROGUE))) == 401
        assert self._create(gw, gw.headers(KC.token(aud="freva"))) == 401
        assert gw.exchange.calls == []

    def test_token_of_another_callers_client(self, gw: Harness) -> None:
        # A ClimateClaw user token, sent by freva: refused.
        assert self._create(gw, gw.headers(KC.token(azp="climateclaw"))) == 403
        # Sent by ClimateClaw itself: fine.
        claw = gw.headers(KC.token(azp="climateclaw"), caller=CLAW_TOKEN)
        assert self._create(gw, claw) == 201

    def test_required_claims_come_from_the_exchanged_token(self, gw: Harness) -> None:
        # The subject token claims the role itself: it does not count.
        gw.exchange.claims = {"azp": "jobgate", "realm_access": {"roles": []}}
        token = KC.token(realm_access={"roles": ["hpc-user"]})
        response = gw.client.post("/api/v1/tokens", headers=gw.headers(token), json={})
        assert response.status_code == 403
        assert "realm_access.roles=hpc-user" in response.json()["detail"]

    def test_provider_refuses_the_exchange(self, gw: Harness) -> None:
        gw.exchange.answer = {"error": "invalid_request"}
        assert self._create(gw, gw.headers(KC.token())) >= 400

    def test_exchange_must_keep_the_user(self, gw: Harness) -> None:
        gw.exchange.claims = {**gw.exchange.claims, "sub": "sub-someone-else"}
        assert self._create(gw, gw.headers(KC.token())) == 502

    def test_bad_user_name(self, gw: Harness) -> None:
        gw.exchange.claims = {
            **gw.exchange.claims,
            "preferred_username": "-oProxyCommand=evil",
        }
        assert self._create(gw, gw.headers(KC.token())) == 403


class TestUse:
    def test_list_only_own_tokens_of_this_caller(self, gw: Harness) -> None:
        first = gw.new_token(label="a")
        gw.new_token(label="b")
        gw.client.post(
            "/api/v1/tokens",
            headers=gw.headers(KC.token(sub="sub-joe", preferred_username="joe")),
            json={},
        )
        listed = gw.client.get("/api/v1/tokens", headers=gw.headers(first["token"]))
        assert listed.status_code == 200
        tokens = listed.json()
        assert {t["label"] for t in tokens} == {"a", "b"}
        assert all("token" not in t for t in tokens)

    def test_gateway_token_is_bound_to_its_caller(self, gw: Harness) -> None:
        token = gw.new_token()["token"]
        response = gw.client.get(
            "/api/v1/tokens", headers=gw.headers(token, caller=CLAW_TOKEN)
        )
        assert response.status_code == 401

    def test_wrong_secret_and_garbage(self, gw: Harness) -> None:
        token = gw.new_token()["token"]
        for bad in [token[:-2] + "xx", "jg_nothex_secret", "jg_0123456789abcdef_x"]:
            response = gw.client.get("/api/v1/tokens", headers=gw.headers(bad))
            assert response.status_code == 401, bad
            assert response.headers["WWW-Authenticate"] == "Bearer"

    def test_expired_token(self, gw: Harness) -> None:
        token = gw.new_token(expires_at=(gw.clock.now + timedelta(hours=1)).isoformat())
        gw.clock.advance(hours=2)
        response = gw.client.get("/api/v1/tokens", headers=gw.headers(token["token"]))
        assert response.status_code == 401

    def test_revoke(self, gw: Harness) -> None:
        keep, drop = gw.new_token(), gw.new_token()
        url = f"/api/v1/tokens/{drop['id']}"
        assert (
            gw.client.delete(url, headers=gw.headers(keep["token"])).status_code == 204
        )
        assert (
            gw.client.delete(url, headers=gw.headers(keep["token"])).status_code == 404
        )
        response = gw.client.get("/api/v1/tokens", headers=gw.headers(drop["token"]))
        assert response.status_code == 401
        # A token can revoke itself; then it is gone.
        url = f"/api/v1/tokens/{keep['id']}"
        assert (
            gw.client.delete(url, headers=gw.headers(keep["token"])).status_code == 204
        )
        response = gw.client.get("/api/v1/tokens", headers=gw.headers(keep["token"]))
        assert response.status_code == 401

    def test_cannot_revoke_someone_elses(self, gw: Harness) -> None:
        mine = gw.new_token()
        joe = gw.client.post(
            "/api/v1/tokens",
            headers=gw.headers(KC.token(sub="sub-joe", preferred_username="joe")),
            json={},
        ).json()
        url = f"/api/v1/tokens/{joe['id']}"
        assert (
            gw.client.delete(url, headers=gw.headers(mine["token"])).status_code == 404
        )


class TestMultiUser:
    def test_system_user_rules(self, make_app: AppFactory) -> None:
        gw = make_app(mode="multi-user", multi_user={"allowed_groups": ["hpc"]})

        def create() -> int:
            return gw.client.post(
                "/api/v1/tokens", headers=gw.headers(KC.token()), json={}
            ).status_code

        assert create() == 403  # jane does not exist here
        gw.users["jane"] = SystemUser("jane", 900, frozenset({"hpc"}))
        assert create() == 403  # a system account
        gw.users["jane"] = SystemUser("jane", 20001, frozenset({"users"}))
        assert create() == 403  # not in an allowed group
        gw.users["jane"] = SystemUser("jane", 20001, frozenset({"users", "hpc"}))
        assert create() == 201


def test_clock_is_aware() -> None:
    assert datetime.now(UTC).tzinfo is UTC
