"""FastAPI control plane for the Multi-JAgent delivery dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import __version__
from ..config import Settings, load_settings
from ..models import TaskBrief
from ..service import RunService, ServiceError

WEB_DIR = Path(__file__).resolve().parent / "static"


class CreateRunRequest(BaseModel):
    brief: TaskBrief | None = None


def create_app(settings: Settings | None = None, service: RunService | None = None) -> FastAPI:
    settings = settings or load_settings()
    owns_service = service is None
    service = service or RunService(settings)
    if owns_service:
        # This dashboard process is now the sole owner of queued/running work.
        service.recover_interrupted()

    app = FastAPI(
        title="Multi-JAgent Control Plane",
        version=__version__,
        description="多 Agent DevOps 交付流水线的运行、产物与审计 API。",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.service = service
    app.state.settings = settings

    @app.exception_handler(ServiceError)
    async def service_error_handler(_request: Any, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @app.get("/api/health", tags=["system"])
    def health() -> dict[str, Any]:
        return {"status": "ok", "service": "multijagent", "version": __version__}

    @app.get("/api/meta", tags=["system"])
    def meta() -> dict[str, Any]:
        payload = service.meta()
        payload["dashboard_url"] = f"http://127.0.0.1:{settings.port}"
        return payload

    @app.get("/api/runs", tags=["runs"])
    def list_runs(limit: int = Query(default=60, ge=1, le=500)) -> list[dict[str, Any]]:
        return service.list_runs(limit=limit)

    @app.post("/api/runs", status_code=201, tags=["runs"])
    def create_run(request: CreateRunRequest) -> dict[str, Any]:
        brief = request.brief or service.demo_brief()
        try:
            return service.start_run(brief, background=True)
        except ServiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"无法启动运行: {type(exc).__name__}: {exc}") from exc

    @app.get("/api/runs/{run_id}", tags=["runs"])
    def get_run(run_id: str) -> dict[str, Any]:
        return service.get_run(run_id)

    @app.post("/api/runs/{run_id}/resume", tags=["runs"])
    def resume_run(run_id: str) -> dict[str, Any]:
        return service.resume_run(run_id, background=True)

    @app.post("/api/runs/{run_id}/stop", tags=["runs"])
    def stop_run(run_id: str) -> dict[str, Any]:
        return service.stop_run(run_id)

    @app.get("/api/artifacts/{artifact_id}", tags=["artifacts"])
    def get_artifact(artifact_id: int) -> dict[str, Any]:
        record = service.get_artifact(artifact_id)
        record.pop("path", None)
        return record

    if WEB_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", media_type="text/html")

    return app


# Uvicorn factory target: `uvicorn multijagent.web.app:create_app --factory`.
# (The CLI passes an explicit Settings instance so env overrides are loaded once.)
