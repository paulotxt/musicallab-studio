from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import BASE_URL


def test_request_without_token_is_401(app: FastAPI) -> None:
    with TestClient(app, base_url=BASE_URL) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_request_with_wrong_token_is_401(app: FastAPI) -> None:
    with TestClient(app, base_url=BASE_URL, headers={"Authorization": "Bearer " + "x" * 43}) as client:
        assert client.get("/api/v1/health").status_code == 401


def test_openapi_also_requires_token(app: FastAPI) -> None:
    with TestClient(app, base_url=BASE_URL) as client:
        assert client.get("/api/v1/openapi.json").status_code == 401


def test_foreign_host_header_is_rejected(app: FastAPI, token: str) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, base_url="http://evil.example.com", headers=headers) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_host"


def test_health_with_token(client: TestClient) -> None:
    body = client.get("/api/v1/health").json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["api"] == "v1"


def test_unknown_route_uses_error_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
