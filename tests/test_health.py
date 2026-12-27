from fastapi.testclient import TestClient

from app.main import app


def test_health_without_llm_key(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "llm_configured": False}


def test_health_with_llm_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "llm_configured": True}
