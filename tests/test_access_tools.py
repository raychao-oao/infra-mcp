"""Zone resolution for the Cloudflare Access and DNS tools."""
import asyncio

import pytest

from main.tools.cloudflare import access, dns
from main.tools.cloudflare.base import CloudflareClient


class FakeClient:
    """Two zones; the only Access application lives in the second one."""

    def __init__(self, broken_zones=()):
        self.broken_zones = set(broken_zones)
        self.deleted = []

    async def list_zones(self):
        return [
            {"id": "z1", "name": "one.example.com"},
            {"id": "z2", "name": "two.example.com"},
        ]

    async def get(self, endpoint, params=None):
        zone_id = endpoint.split("/")[2]
        if zone_id in self.broken_zones:
            raise access.CloudflareAPIError("Authentication error")
        if endpoint == "/zones/z2/access/apps":
            return {"result": [{"id": "app-1", "name": "Demo"}]}
        if endpoint == "/zones/z2/access/apps/app-1/policies":
            return {"result": [{"id": "pol-1", "name": "Allow"}]}
        return {"result": []}

    async def delete(self, endpoint):
        self.deleted.append(endpoint)
        return {}


def _use(monkeypatch, fake):
    monkeypatch.setattr(access, "get_client", lambda: fake)
    return fake


def test_delete_by_app_id_only_finds_the_zone(monkeypatch):
    fake = _use(monkeypatch, FakeClient())

    asyncio.run(access.delete_access_application(app_id="app-1"))

    assert fake.deleted == ["/zones/z2/access/apps/app-1"]


def test_delete_unknown_app_id_deletes_nothing(monkeypatch):
    fake = _use(monkeypatch, FakeClient())

    with pytest.raises(access.CloudflareAPIError, match="No Access application found with id: nope"):
        asyncio.run(access.delete_access_application(app_id="nope"))

    assert fake.deleted == []


def test_unreadable_zone_is_not_reported_as_missing_app(monkeypatch):
    fake = _use(monkeypatch, FakeClient(broken_zones={"z2"}))

    with pytest.raises(access.CloudflareAPIError) as excinfo:
        asyncio.run(access.delete_access_application(app_id="app-1"))

    message = str(excinfo.value)
    assert "Could not verify" in message
    assert "two.example.com" in message
    assert "Authentication error" in message
    assert "No Access application found" not in message
    assert fake.deleted == []


def test_unreadable_zone_does_not_block_a_match_elsewhere(monkeypatch):
    fake = _use(monkeypatch, FakeClient(broken_zones={"z1"}))

    asyncio.run(access.delete_access_application(app_id="app-1"))

    assert fake.deleted == ["/zones/z2/access/apps/app-1"]


def test_list_policies_by_app_id_only(monkeypatch):
    _use(monkeypatch, FakeClient())

    result = asyncio.run(access.list_access_policies(app_id="app-1"))

    assert [p["id"] for p in result["policies"]] == ["pol-1"]


def test_list_policies_without_arguments_says_what_to_pass(monkeypatch):
    _use(monkeypatch, FakeClient())

    with pytest.raises(access.CloudflareAPIError, match="Either app_id or domain is required"):
        asyncio.run(access.list_access_policies())


def test_delete_dns_record_by_record_id_alone_is_rejected_up_front():
    validation = dns.validate_delete_dns_record_input({"record_id": "r1"})

    assert validation["valid"] is False
    assert any("domain" in e for e in validation["errors"])


def test_delete_dns_record_by_record_id_and_domain_is_accepted():
    validation = dns.validate_delete_dns_record_input(
        {"record_id": "r1", "domain": "app.example.com"}
    )

    assert validation == {"valid": True}


@pytest.mark.parametrize("domain", ["app.example.com/output", "example.com/a.b/c"])
def test_zone_lookup_ignores_the_path_part_of_a_domain(monkeypatch, domain):
    client = CloudflareClient(api_token="t", account_id="a")

    async def fake_get(endpoint, params=None):
        found = params["name"] == "example.com"
        return {"result": [{"id": "z1"}] if found else []}

    monkeypatch.setattr(client, "get", fake_get)

    assert asyncio.run(client.get_zone_id(domain)) == "z1"
