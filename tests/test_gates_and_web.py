from __future__ import annotations

from fastapi.testclient import TestClient

from multijagent.service import RunService
from multijagent.web.app import create_app


def test_dashboard_assets_are_self_contained_and_safe(settings) -> None:
    service = RunService(settings)
    app = create_app(settings, service=service)
    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert 'id="app"' in home.text
        assert "/static/app.js" in home.text and "/static/styles.css" in home.text
        assert 'src="http' not in home.text and 'href="http' not in home.text

        js = client.get("/static/app.js")
        css = client.get("/static/styles.css")
        assert js.status_code == 200 and len(js.text) > 10_000
        assert css.status_code == 200 and len(css.text) > 20_000
        javascript = js.text
        for required in (
            "function escapeHtml",
            "escapeHtml(run.title)",
            "sandbox=\"\"",
            "renderMarkdown",
            "MJBLOCKPLACEHOLDER",
            "role=\"dialog\"",
            "aria-modal=\"true\"",
            "/api/runs",
            "/api/artifacts/",
            "artifact-mode",
            "window.addEventListener('hashchange'",
        ):
            assert required in javascript, required
        for banned in ("eval(", "new Function(", "innerHTML = record.content", "cdn.jsdelivr", "unpkg.com"):
            assert banned not in javascript
        assert 'fetch("http' not in javascript and "fetch('http" not in javascript
        assert 'src="http' not in javascript and 'href="http' not in javascript
        assert "cdn." not in javascript.lower()

        stylesheet = css.text
        assert ":focus-visible" in stylesheet
        assert "@media (max-width: 680px)" in stylesheet
        assert "prefers-reduced-motion" in stylesheet
        assert ".artifact-drawer" in stylesheet

        meta = client.get("/api/meta").json()
        assert meta["app"] == "Multi-JAgent"
        assert meta["version"] == "2.0.0"
        assert meta["provider"]["provider"] == "demo"
        assert len(meta["subagent_profiles"]) >= 6
        assert client.get("/api/docs").status_code == 200
        schema = client.get("/openapi.json").json()
        assert "/api/runs" in schema["paths"]
        assert "/api/runs/{run_id}/followup" in schema["paths"]
        assert "/api/runs/{run_id}/files" in schema["paths"]
        assert "/api/artifacts/{artifact_id}" in schema["paths"]
