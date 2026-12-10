from fastapi.testclient import TestClient


def test_health_returns_ok_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/intelbook/health")
    assert response.status_code == 200
    assert response.json() == {"isSuccess": True, "message": "OK", "data": {"status": "ok"}}


def test_ready_returns_ok_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/intelbook/health/ready")
    assert response.status_code == 200
    assert response.json()["isSuccess"] is True
