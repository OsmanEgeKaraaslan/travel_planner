"""Static UI mount stays opt-in and cannot shadow the API or expose source/env files."""

from fastapi.testclient import TestClient

from app.main import create_app


def test_compiled_frontend_mount_and_api_precedence(config, tmp_path):
    (tmp_path / "index.html").write_text("<html><body>Compiled local frontend</body></html>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log('public asset')")
    config.frontend_dir = tmp_path
    with TestClient(create_app(config), base_url=config.allowed_origin) as client:
        assert client.get("/").status_code == 200
        assert "Compiled local frontend" in client.get("/").text
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/health/ready").status_code == 200
        assert client.get("/api/v1/capabilities").json()["frontend"] is True
        assert client.get("/.env").status_code == 404
        assert client.get("/app/config.py").status_code == 404
        assert client.get("/../.env").status_code == 404
        assert client.get("/api/v1/not-a-route").status_code == 404
        assert (
            client.post("/api/v1/sessions", headers={"origin": "https://evil.test"}).status_code
            == 403
        )


def test_missing_artifact_keeps_api_available(config, tmp_path):
    config.frontend_dir = tmp_path / "missing"
    with TestClient(create_app(config), base_url=config.allowed_origin) as client:
        assert client.get("/").status_code == 404
        assert client.get("/api/v1/capabilities").json()["frontend"] is False
        assert client.get("/health/ready").status_code == 200
