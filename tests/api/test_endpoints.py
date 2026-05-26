import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

_TEST_SECRET = "dev_secret"


@pytest.fixture
def client():
    with patch("store.postgres.create_tables", new_callable=AsyncMock), \
         patch("store.redis_client.get_redis", new_callable=AsyncMock), \
         patch("store.postgres.get_pool", new_callable=AsyncMock), \
         patch("store.redis_client.close_redis", new_callable=AsyncMock), \
         patch("store.postgres.close_pool", new_callable=AsyncMock):
        from api.main import app
        import api.main as api_module
        api_module.settings.api_secret_key = _TEST_SECRET
        return TestClient(app)


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_halt_requires_auth(client):
    assert client.post("/agent/halt").status_code == 403


def test_halt_with_auth(client):
    with patch("api.main.get_redis", new_callable=AsyncMock) as mock_r:
        mock_redis = AsyncMock()
        mock_r.return_value = mock_redis
        resp = client.post("/agent/halt", headers={"Authorization": "Bearer dev_secret"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "halted"


def test_macro_flag_rejects_invalid_value(client):
    resp = client.post(
        "/agent/macro-flag",
        headers={"Authorization": "Bearer dev_secret"},
        json={"flag": "INVALID"},
    )
    assert resp.status_code == 422
