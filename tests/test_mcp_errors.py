"""Which tool errors reach the /mcp caller, and which stay in the server log."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from main import server
from main.tools.cloudflare import dns
from main.tools.cloudflare.base import CloudflareAPIError


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    with TestClient(server.app) as c:
        yield c


def _call_list_policies(client, monkeypatch, error):
    async def boom(**kwargs):
        raise error

    monkeypatch.setattr(server, "list_access_policies", boom)
    body = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": "list_access_policies", "arguments": {}},
    }
    r = client.post("/mcp", json=body)
    assert r.status_code == 200
    return r.json()


def test_cloudflare_error_message_reaches_the_caller(client, monkeypatch):
    response = _call_list_policies(
        client, monkeypatch, CloudflareAPIError("No Access application found with id: x")
    )

    assert response["id"] == 7
    assert response["error"] == {
        "code": -32603,
        "message": "No Access application found with id: x",
    }


def test_other_errors_stay_generic(client, monkeypatch):
    response = _call_list_policies(client, monkeypatch, RuntimeError("/srv/secret/path"))

    assert response["error"] == {"code": -32603, "message": "Internal server error"}


DETAIL = "open /home/someone/.cloudflared/cert.pem: host 10.0.0.1 refused"


class FailedProcess:
    returncode = 1

    async def communicate(self):
        return b"", DETAIL.encode()


@pytest.mark.parametrize("spawn_fails", [False, True])
def test_cloudflared_output_stays_in_the_server_log(monkeypatch, caplog, spawn_fails):
    async def fake_exec(*args, **kwargs):
        if spawn_fails:
            raise OSError(DETAIL)
        return FailedProcess()

    monkeypatch.setattr(dns.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(dns, "VPS_SERVERS", ["prod"], raising=False)

    with pytest.raises(CloudflareAPIError) as excinfo:
        asyncio.run(dns._create_dns_via_cloudflared("prod-main", "app.example.com", "prod"))

    assert str(excinfo.value) == "cloudflared DNS route failed on prod; see the server log"
    assert DETAIL in caplog.text
