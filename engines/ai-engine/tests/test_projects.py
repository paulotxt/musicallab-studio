from fastapi.testclient import TestClient

from musicallab_engine.api import create_app
from musicallab_engine.config import Settings
from tests.conftest import BASE_URL


def test_project_crud(client: TestClient) -> None:
    created = client.post("/api/v1/projects", json={"name": "  Estudo de baixo  "})
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Estudo de baixo"
    assert project["last_opened_at"] is None

    opened = client.get(f"/api/v1/projects/{project['id']}").json()
    assert opened["last_opened_at"] is not None

    renamed = client.patch(f"/api/v1/projects/{project['id']}", json={"name": "Groove"})
    assert renamed.json()["name"] == "Groove"

    assert client.delete(f"/api/v1/projects/{project['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{project['id']}").status_code == 404


def test_project_search_escapes_wildcards(client: TestClient) -> None:
    client.post("/api/v1/projects", json={"name": "100% acústico"})
    client.post("/api/v1/projects", json={"name": "Rock"})
    names = [p["name"] for p in client.get("/api/v1/projects", params={"q": "%"}).json()]
    assert names == ["100% acústico"]


def test_blank_or_control_names_rejected(client: TestClient) -> None:
    assert client.post("/api/v1/projects", json={"name": "   "}).status_code == 422
    assert client.post("/api/v1/projects", json={"name": "a\x00b"}).status_code == 422
    assert client.post("/api/v1/projects", json={"name": "x" * 201}).status_code == 422


def test_projects_persist_across_restart(settings: Settings, token: str) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(settings), base_url=BASE_URL, headers=headers) as first:
        project_id = first.post("/api/v1/projects", json={"name": "Persistente"}).json()["id"]

    with TestClient(create_app(settings), base_url=BASE_URL, headers=headers) as second:
        projects = second.get("/api/v1/projects").json()
    assert [p["id"] for p in projects] == [project_id]


def test_settings_roundtrip(client: TestClient) -> None:
    assert client.put("/api/v1/settings/audio.master_volume", json={"value": 0.8}).status_code == 200
    assert client.get("/api/v1/settings").json() == {"audio.master_volume": 0.8}
    assert client.put("/api/v1/settings/Bad Key", json={"value": 1}).status_code == 422


def test_storage_report(client: TestClient, settings: Settings) -> None:
    body = client.get("/api/v1/system/storage").json()
    assert body["data_dir"] == str(settings.data_dir)
    assert body["disk_free_bytes"] > 0
    assert body["app_data_bytes"] > 0  # the SQLite file exists
