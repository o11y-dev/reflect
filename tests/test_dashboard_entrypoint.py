import pytest
from fastapi.testclient import TestClient

from reflect.dashboard_server import build_dashboard_app


@pytest.mark.parametrize("filename", ["report.html", "index.html"])
def test_dashboard_entrypoint_matches_running_app(tmp_path, filename):
    dashboard = tmp_path / filename
    dashboard.write_text("<html>original dashboard</html>", encoding="utf-8")
    if filename == "report.html":
        (tmp_path / "index.html").write_text("<html>marketing</html>", encoding="utf-8")
    db_path = tmp_path / "reflect.sqlite"
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    dashboard.write_text("<html>updated dashboard</html>", encoding="utf-8")

    with TestClient(app) as client:
        for entrypoint in ("/", f"/{filename}"):
            response = client.get(entrypoint)
            assert response.status_code == 200
            assert response.headers["content-type"] == "text/html; charset=utf-8"
            assert response.text == "<html>original dashboard</html>"
        if filename == "report.html":
            assert client.get("/index.html").text == "<html>marketing</html>"

    with TestClient(build_dashboard_app(docs_dir=tmp_path, db_path=db_path)) as client:
        assert client.get("/").text == "<html>updated dashboard</html>"
