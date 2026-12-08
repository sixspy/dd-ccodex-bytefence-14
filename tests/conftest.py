import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BYTEFENCE_DB", str(tmp_path / "fence.sqlite"))
    from backend.bytefence.app import create_app

    application = create_app()
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture()
def authed(client):
    response = client.post(
        "/api/fence/session/enter",
        json={"username": "fence01", "password": "fence01"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    return client, {"Authorization": f"Bearer {token}"}