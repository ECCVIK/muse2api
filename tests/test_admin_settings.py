from __future__ import annotations

import asyncio
import time

import httpx
from fastapi.testclient import TestClient

from muse2api.accounts.proxies import ProxyPool
from muse2api.app import create_app
from muse2api.drivers.mock import MockDriver


def test_settings_require_admin_and_key_is_only_returned_on_create(client, auth, admin):
    assert client.get("/admin/settings", headers=auth).status_code == 401
    assert client.put("/admin/settings/models", headers=auth, json={}).status_code == 401
    assert client.post("/admin/settings/proxy/pair", headers=auth).status_code == 401
    prefs = client.get("/admin/settings", headers=admin)
    assert prefs.status_code == 200
    assert "admin-key" not in prefs.text and "test-key" not in prefs.text
    issued = client.post("/admin/keys", headers=admin, json={"name": "client-fixture"})
    assert issued.headers["cache-control"] == "no-store"
    key = issued.json()["api_key"]
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {key}"}).status_code == 200
    assert key not in client.get("/admin/keys", headers=admin).text


def test_model_preferences_affect_routes_and_survive_restart(settings, admin, auth):
    new = {"chat": "muse-chat", "image": "muse-image", "video": "muse-video",
           "image_format": "b64_json"}
    with TestClient(create_app(settings, MockDriver(delay=0))) as client:
        assert client.put("/admin/settings/models", headers=admin, json={
            **new, "chat": "muse-video",
        }).status_code == 400
        assert client.put("/admin/settings/models", headers=admin, json=new).json() == {
            "defaults": new,
        }
    with TestClient(create_app(settings, MockDriver(delay=0))) as client:
        assert client.get("/admin/settings", headers=admin).json()["models"]["defaults"] == new
        reply = client.post("/v1/chat/completions", headers=auth, json={
            "messages": [{"role": "user", "content": "fixture"}],
        }).json()
        assert reply["model"] == "muse-chat"
        assert "[mock:muse-chat]" in reply["choices"][0]["message"]["content"]
        assert client.post("/v1/responses", headers=auth, json={"input": "fixture"}).json()[
            "model"
        ] == "muse-chat"
        image = client.post("/v1/images/generations", headers=auth, json={"prompt": "fixture"})
        assert image.json()["data"][0]["b64_json"]
        image = client.post("/v1/images/generations", headers=auth, json={
            "prompt": "fixture", "response_format": "url",
        })
        assert image.json()["data"][0]["url"]


def test_proxy_policy_triggers_probe_and_pairing_without_restart(settings, admin, monkeypatch):
    settings.proxy_health_interval = 0
    settings.proxy_health_url = "https://fixture.invalid/health"
    settings.ip_echo_url = "https://fixture.invalid/exit"
    exits = {
        "192.0.2.11": "203.0.113.10",
        "192.0.2.12": "203.0.113.10",
        "192.0.2.13": "203.0.113.11",
    }
    visited = []

    def proxy_client(self, entry):
        def answer(request):
            visited.append(entry.host)
            if request.url.path == "/exit":
                return httpx.Response(200, json={"ip": exits[entry.host]})
            return httpx.Response(204)

        return httpx.AsyncClient(transport=httpx.MockTransport(answer), trust_env=False)

    monkeypatch.setattr(ProxyPool, "_client", proxy_client)
    policy = {"health_interval": 600, "strategy": "round_robin", "auto_pair": True}
    with TestClient(create_app(settings, MockDriver(delay=0))) as client:
        def call(method, path, payload):
            response = client.request(method, path, headers=admin, json=payload)
            assert response.is_success, response.text
            return response.json()

        for host in (*exits, "192.0.2.14"):
            call("POST", "/admin/proxies", {"url": f"http://{host}:8080", "enabled": host in exits})
        accounts = [call("POST", "/admin/accounts/drafts", {"label": str(n)})["account"]["id"]
                    for n in range(3)]
        assert visited == []
        assert client.put("/admin/settings/proxy", headers=admin, json={
            **policy, "health_interval": 0,
        }).status_code == 400
        call("PUT", "/admin/settings/proxy", policy)

        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            proxy_settings = client.get("/admin/settings", headers=admin).json()["proxy"]
            if proxy_settings["pending"] == 1:
                break
            time.sleep(0.02)
        assert proxy_settings["pending"] == 1
        assert proxy_settings["last_sweep"]["checked"] == 3
        assert set(visited) == set(exits)
        bound = {a["id"]: a["proxy_id"] for a in
                 client.get("/admin/accounts", headers=admin).json()["data"]}
        assert bound[accounts[0]] and bound[accounts[1]] and not bound[accounts[2]]
        assert bound[accounts[0]] != bound[accounts[1]]
        assert call("POST", "/admin/settings/proxy/pair", {})["paired"] == 0
        call("POST", f"/admin/accounts/{accounts[0]}/proxy", {"proxy_id": None})
        assert call("POST", "/admin/settings/proxy/pair", {})["paired"] == 1
        updated = {a["id"]: a["proxy_id"] for a in
                   client.get("/admin/accounts", headers=admin).json()["data"]}
        assert not updated[accounts[0]] and updated[accounts[1]] == bound[accounts[1]]
        assert updated[accounts[2]]

    with TestClient(create_app(settings, MockDriver(delay=0))) as client:
        proxy = client.get("/admin/settings", headers=admin).json()["proxy"]
        assert proxy["policy"] == policy and proxy["pending"] == 0


async def test_round_robin_pairs_use_a_stable_cursor(tmp_path):
    from muse2api.accounts.proxies import JsonProxyStore, ProxyEntry

    pool = ProxyPool(JsonProxyStore(tmp_path / "proxies.json"), strategy="round_robin")
    entries = [await pool.add(ProxyEntry(host=f"192.0.2.{n}", port=8080,
                                       last_check_at=time.time(), exit_ip=f"203.0.113.{n}"))
               for n in (1, 2, 3)]
    first, second = await asyncio.gather(pool.pair_verified(["first"]), pool.pair_verified(["second"]))
    assert first["first"] == entries[0].id and second["second"] == entries[1].id
    await pool.unbind("first")
    assert (await pool.pair_verified(["third"]))["third"] == entries[2].id
    assert pool.bound_proxy_id("second") == entries[1].id
