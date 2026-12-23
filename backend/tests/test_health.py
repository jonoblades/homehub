from app import create_app


def test_health_endpoint():
    app = create_app()
    client = app.test_client()

    response = client.get("/api/health")

    assert response.status_code == 200

    data = response.get_json()

    assert data["status"] == "healthy"
    assert data["service"] == "homehub"
    assert data["version"] == "0.1.0"


def test_frontend_shell_is_served():
    app = create_app()

    response = app.test_client().get("/")

    assert response.status_code == 200
    assert b"<app-shell></app-shell>" in response.data


def test_unknown_api_route_returns_json():
    app = create_app()

    response = app.test_client().get("/api/unknown")

    assert response.status_code == 404
    assert response.get_json() == {"error": "API endpoint not found"}