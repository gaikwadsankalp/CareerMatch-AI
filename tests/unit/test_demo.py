from fastapi.testclient import TestClient

from app.main import app


def test_demo_assets_and_evaluation():
    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200 and "CareerMatch" in page.text
        assert "default-src 'self'" in page.headers["content-security-policy"]
        for path in ("/demo/assets/style.css", "/demo/assets/workspace.js"):
            assert client.get(path).status_code == 200
        assert client.get("/demo/assets/.env").status_code == 404
        report = client.get("/demo/evaluation").json()
        assert report["synthetic"]["corpus"]["jobs"] == 12
        assert report["agent"]["completed"] == 13 and report["historical"]["evaluated"] == 0
