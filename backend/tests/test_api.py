from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import get_settings
from app.context import TenantCtx
from app.main import app


def fake_ctx() -> TenantCtx:
    return TenantCtx(
        mode="demo",
        dialect="postgres",
        allowed_tables={"orders"},
        schema_ctx="TABLE orders (id int PK, status text)",
        tenant_id="test",
        max_rows=100,
        schema={"orders": {"columns": [{"name": "id", "type": "int"}]}},
    )


def response_payload(**overrides):
    payload = {
        "question": "How many orders?",
        "sql": "SELECT count(*) AS n FROM orders LIMIT 100",
        "columns": ["n"],
        "rows": [[1]],
        "explanation": "There is one order.",
        "attempts": 0,
        "model_used": "fake-model",
        "cost_usd_notional": 0.0001,
        "latency_ms": 12,
        "executed": True,
        "mode": "demo",
        "blocked": False,
        "abstained": False,
        "row_count": 1,
        "cached": False,
    }
    payload.update(overrides)
    return payload


def test_health_and_schema(monkeypatch):
    import psycopg

    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    import app.main as main_module

    monkeypatch.setattr(main_module, "build_demo_ctx", lambda *a, **k: fake_ctx())
    client = TestClient(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["db"] == "down"
    schema = client.get("/schema")
    assert schema.status_code == 200
    assert schema.json()["tables"][0]["name"] == "orders"
    assert len(schema.json()["examples"]) == 6


def test_ask_endpoint_returns_structured_response(monkeypatch):
    import app.main as main_module

    monkeypatch.setattr(main_module, "build_demo_ctx", lambda *a, **k: fake_ctx())
    monkeypatch.setattr(main_module.service, "ask", lambda q, ctx: response_payload(question=q))
    client = TestClient(app)
    resp = client.post("/ask", json={"question": "How many orders?"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["sql"].startswith("SELECT count")
    assert body["rows"] == [[1]]
    assert body["model_used"] == "fake-model"


def test_api_key_is_enforced(monkeypatch):
    settings = get_settings()
    settings.api_key = "top-secret-key"
    import app.main as main_module

    monkeypatch.setattr(main_module, "build_demo_ctx", lambda *a, **k: fake_ctx())
    monkeypatch.setattr(main_module.service, "ask", lambda q, ctx: response_payload(question=q))
    client = TestClient(app)
    assert client.post("/ask", json={"question": "How many orders?"}).status_code == 401
    assert (
        client.post(
            "/ask", json={"question": "How many orders?"}, headers={"X-API-Key": "wrong"}
        ).status_code
        == 401
    )
    ok = client.post(
        "/ask",
        json={"question": "How many orders?"},
        headers={"X-API-Key": "top-secret-key"},
    )
    assert ok.status_code == 200
    settings.api_key = ""


def test_ask_stream_sends_sse_events(monkeypatch):
    import app.main as main_module

    monkeypatch.setattr(main_module, "build_demo_ctx", lambda *a, **k: fake_ctx())

    def fake_stream(q, ctx):
        yield {"type": "status", "node": "generate", "message": "Writing SQL"}
        yield {"type": "status", "node": "validate", "message": "Validating SQL"}
        yield {"type": "result", "data": response_payload(question=q)}

    monkeypatch.setattr(main_module.service, "ask_stream", fake_stream)
    client = TestClient(app)
    with client.stream("POST", "/ask/stream", json={"question": "How many orders?"}) as resp:
        assert resp.status_code == 200
        text = "".join(resp.iter_text())
    assert '"type": "status"' in text
    assert '"type": "result"' in text
    assert "Writing SQL" in text
    assert '"rows": [[1]]' in text


def test_ask_rate_limit(monkeypatch):
    settings = get_settings()
    settings.rate_limit_demo_per_hour = 1
    import app.main as main_module

    monkeypatch.setattr(main_module, "build_demo_ctx", lambda *a, **k: fake_ctx())
    monkeypatch.setattr(main_module.service, "ask", lambda q, ctx: response_payload(question=q))
    client = TestClient(app)
    first = client.post("/ask", json={"question": "How many orders?"})
    second = client.post("/ask", json={"question": "How many orders?"})
    assert first.status_code == 200
    assert second.status_code == 429
    assert "Rate limit" in second.json()["detail"]


def test_schema_only_requires_ddl(monkeypatch):
    client = TestClient(app)
    resp = client.post("/ask", json={"question": "How many?", "mode": "schema_only"})
    assert resp.status_code == 400


def test_schema_only_request_uses_pasted_schema(monkeypatch):
    import app.main as main_module

    seen = {}

    def fake_ask(q, ctx):
        seen["ctx"] = ctx
        return response_payload(question=q, mode="schema_only", executed=False, rows=[], columns=[], row_count=0)

    monkeypatch.setattr(main_module.service, "ask", fake_ask)
    client = TestClient(app)
    resp = client.post(
        "/ask",
        json={
            "question": "How many patients?",
            "mode": "schema_only",
            "schema_ddl": "CREATE TABLE patients (id INT PRIMARY KEY, name TEXT);",
            "dialect": "postgres",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["executed"] is False
    assert seen["ctx"].mode == "schema_only"
    assert "patients" in seen["ctx"].allowed_tables


def test_connect_disabled_returns_403(monkeypatch):
    settings = get_settings()
    settings.enable_byod = False
    client = TestClient(app)
    resp = client.post("/connect", json={"uri": "postgresql://u:p@example.com:5432/db"})
    assert resp.status_code == 403


def test_connect_blocks_private_host(monkeypatch):
    import app.main as main_module

    def boom(*a, **k):
        raise main_module.ConnectBlocked("blocked_host")

    monkeypatch.setattr(main_module, "introspect_database", boom)
    client = TestClient(app)
    resp = client.post("/connect", json={"uri": "postgresql://u:p@127.0.0.1:5432/db"})
    assert resp.status_code == 400
    assert "blocked" in resp.json()["detail"].lower()


def test_connected_mode_requires_token(monkeypatch):
    client = TestClient(app)
    resp = client.post("/ask", json={"question": "How many?", "mode": "connected"})
    assert resp.status_code == 401


def test_feedback(monkeypatch):
    import app.main as main_module

    saved = {}
    monkeypatch.setattr(
        main_module, "save_feedback", lambda q, s, r, c, m: saved.update(q=q, rating=r)
    )
    client = TestClient(app)
    resp = client.post(
        "/feedback", json={"question": "q", "sql": "SELECT 1", "rating": 1, "comment": "good"}
    )
    assert resp.status_code == 200
    assert saved == {"q": "q", "rating": 1}
