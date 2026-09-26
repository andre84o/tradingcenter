from fastapi.testclient import TestClient

from app.dependencies.auth import require_authenticated_user
from app.main import app

client = TestClient(app)


def test_health_is_public() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_login_route_is_public() -> None:
    response = client.post("/v1/auth/login", json={})

    assert response.status_code == 422


def test_protected_route_rejects_missing_token() -> None:
    response = client.get("/v1/runtime")

    assert response.status_code == 401
    assert response.json()["detail"] == "Authentication required"
    assert response.headers["www-authenticate"] == "Bearer"


def test_protected_route_accepts_authenticated_dependency() -> None:
    async def authenticated_user() -> dict[str, str]:
        return {"id": "test-user"}

    app.dependency_overrides[require_authenticated_user] = authenticated_user

    try:
        response = client.get("/v1/runtime")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["execution_mode"] == "paper"
