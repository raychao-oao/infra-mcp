"""Regression tests for the /mcp endpoint's dual-era protocol dispatch.

Covers both eras on the same endpoint:
- legacy (2025-11-25 and earlier): initialize handshake, no per-request _meta
- modern (2026-07-28): stateless, every request carries params._meta

See main/server.py's "MCP 2026-07-28 (stateless) support" section.
"""
import pytest
from fastapi.testclient import TestClient

from main.server import app

MODERN_META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    with TestClient(app) as c:
        yield c


def test_legacy_initialize_unchanged(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r.status_code == 200
    assert r.json()["result"]["protocolVersion"] == "2025-11-25"


def test_legacy_tools_list_has_no_modern_fields(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert r.status_code == 200
    result = r.json()["result"]
    assert len(result["tools"]) > 0
    assert "resultType" not in result


def test_legacy_unknown_method_stays_200(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": "bogus", "params": {}})
    assert r.status_code == 200
    assert r.json()["error"]["code"] == -32601


def test_modern_discover(client):
    headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"}
    body = {"jsonrpc": "2.0", "id": 4, "method": "server/discover", "params": {"_meta": MODERN_META}}
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["resultType"] == "complete"
    assert result["supportedVersions"] == ["2026-07-28"]
    assert "io.modelcontextprotocol/serverInfo" in result["_meta"]


def test_modern_tools_list_has_cacheable_result_fields(client):
    headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"}
    body = {"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {"_meta": MODERN_META}}
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["resultType"] == "complete"
    assert isinstance(result["ttlMs"], int)
    assert result["cacheScope"] == "private"


def test_modern_tools_call_success(client):
    headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": "list_resources"}
    body = {
        "jsonrpc": "2.0", "id": 6, "method": "tools/call",
        "params": {"name": "list_resources", "arguments": {}, "_meta": MODERN_META},
    }
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 200
    assert r.json()["result"]["resultType"] == "complete"


def test_modern_mcp_name_mismatch_rejected(client):
    headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": "wrong_name"}
    body = {
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "list_resources", "arguments": {}, "_meta": MODERN_META},
    }
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == -32020


def test_modern_protocol_version_header_mismatch_rejected(client):
    headers = {"MCP-Protocol-Version": "2025-11-25", "Mcp-Method": "server/discover"}
    body = {"jsonrpc": "2.0", "id": 8, "method": "server/discover", "params": {"_meta": MODERN_META}}
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == -32020


def test_modern_missing_client_capabilities_rejected(client):
    headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"}
    body = {
        "jsonrpc": "2.0", "id": 9, "method": "server/discover",
        "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}},
    }
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == -32602


def test_modern_unsupported_version_rejected(client):
    headers = {"MCP-Protocol-Version": "1999-01-01", "Mcp-Method": "server/discover"}
    body = {
        "jsonrpc": "2.0", "id": 10, "method": "server/discover",
        "params": {"_meta": {**MODERN_META, "io.modelcontextprotocol/protocolVersion": "1999-01-01"}},
    }
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 400
    error = r.json()["error"]
    assert error["code"] == -32022
    assert error["data"]["supportedVersions"] == ["2026-07-28"]


def test_modern_unknown_method_returns_404(client):
    headers = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "bogus"}
    body = {"jsonrpc": "2.0", "id": 11, "method": "bogus", "params": {"_meta": MODERN_META}}
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == -32601


def test_invalid_origin_rejected(client):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 12, "method": "initialize", "params": {}},
        headers={"Origin": "https://evil.example.com"},
    )
    assert r.status_code == 403


def test_missing_origin_allowed(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 13, "method": "initialize", "params": {}})
    assert r.status_code == 200
