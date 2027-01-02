"""Local deployment tool: launch the delivered ASGI app, verify it, record evidence."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings
from ..db import utc_now
from ..sandbox import build_sanitized_env
from ..storage import ArtifactStore

APP_MODULE = "app.main:app"
DEPLOY_ARTIFACT_STAGE = "devops"


class DeploymentError(RuntimeError):
    """The requested local deployment could not be started."""


class DeploymentManager:
    """Owns detached local uvicorn processes started for delivery runs."""

    def __init__(self, settings: Settings, artifacts: ArtifactStore) -> None:
        self.settings = settings
        self.artifacts = artifacts
        self.runs_dir = Path(settings.runs_dir).resolve()
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._lock = threading.RLock()

    # --------------------------------------------------------------- public
    def deploy(
        self,
        *,
        run_id: str,
        workspace: str | Path,
        stage_id: str = DEPLOY_ARTIFACT_STAGE,
        version: int = 1,
        requested_port: int | None = None,
    ) -> dict[str, Any]:
        workspace_path = Path(workspace).resolve()
        runtime_dir = self.runs_dir / run_id / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            return self._deploy_locked(
                run_id=run_id,
                workspace=workspace_path,
                runtime_dir=runtime_dir,
                stage_id=stage_id,
                version=version,
                requested_port=requested_port,
            )

    def stop(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            runtime_dir = self.runs_dir / run_id / "runtime"
            record = self._read_runtime_record(runtime_dir)
            process = self._processes.pop(run_id, None)
            if process is not None:
                if process.poll() is None:
                    self._terminate_process(process)
            elif record and isinstance(record.get("pid"), int):
                self._terminate_pid(record["pid"])
            if record is None:
                return None
            record["status"] = "stopped"
            record["stopped_at"] = utc_now()
            payload = json.dumps(record, ensure_ascii=False, indent=2)
            (runtime_dir / "deployment.json").write_text(payload, encoding="utf-8")
            latest = self.artifacts.db.get_latest_artifact_record(run_id, DEPLOY_ARTIFACT_STAGE, "deployment.json")
            if latest is not None:
                self.artifacts.write_text(
                    run_id=run_id,
                    stage_id=DEPLOY_ARTIFACT_STAGE,
                    version=int(latest["version"]),
                    name="deployment.json",
                    content=payload,
                    title="本地部署记录",
                )
            return record

    def is_process_running(self, run_id: str) -> bool:
        process = self._processes.get(run_id)
        return bool(process is not None and process.poll() is None)

    # -------------------------------------------------------------- internals
    def _deploy_locked(
        self,
        *,
        run_id: str,
        workspace: Path,
        runtime_dir: Path,
        stage_id: str,
        version: int,
        requested_port: int | None,
    ) -> dict[str, Any]:
        self._stop_previous(run_id)
        host = self.settings.deploy_host or "127.0.0.1"
        preferred = requested_port if requested_port is not None else self.settings.deploy_port
        if preferred is not None and preferred != 0 and not 1 <= int(preferred) <= 65535:
            raise DeploymentError("端口必须在 1–65535 之间")
        port = self._pick_port(host, int(preferred or 0))
        display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
        base_url = f"http://{display_host}:{port}"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        log_path = runtime_dir / "server.log"
        started_at = utc_now()
        command = [sys.executable, "-m", "uvicorn", APP_MODULE, "--host", host, "--port", str(port)]
        env = build_sanitized_env()
        env["MULTIJ_APP_DB"] = str(runtime_dir / "app.db")
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        popen_kwargs: dict[str, Any] = {
            "cwd": str(workspace),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = (
                getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        else:
            popen_kwargs["start_new_session"] = True

        with open(log_path, "ab") as log_file:
            log_file.write(f"\n--- deploy {started_at} · {base_url} ---\n".encode())
            log_file.flush()
            popen_kwargs["stdout"] = log_file
            popen_kwargs["stderr"] = subprocess.STDOUT
            try:
                process = subprocess.Popen(command, **popen_kwargs)
            except OSError as exc:
                raise DeploymentError(f"无法启动 uvicorn: {type(exc).__name__}: {exc}") from exc

        healthy = False
        health_latency_ms = 0.0
        health_detail = ""
        last_error = ""
        deadline = time.monotonic() + 30.0
        checks: list[dict[str, Any]] = []
        http = httpx.Client(timeout=2.0, trust_env=False)
        try:
            while time.monotonic() < deadline:
                exit_code = process.poll()
                if exit_code is not None:
                    last_error = f"应用进程提前退出（exit code {exit_code}）"
                    break
                request_started = time.perf_counter()
                try:
                    response = http.get(f"{base_url}/api/health")
                    health_latency_ms = round((time.perf_counter() - request_started) * 1000, 1)
                    if response.status_code == 200:
                        payload = response.json()
                        if isinstance(payload, dict) and payload.get("status") == "ok":
                            healthy = True
                            health_detail = (
                                f"status=ok · service={payload.get('service', 'unknown')} · "
                                f"version={payload.get('version', 'unknown')}"
                            )
                            checks.append(
                                {
                                    "name": "health",
                                    "passed": True,
                                    "detail": health_detail,
                                    "latency_ms": health_latency_ms,
                                }
                            )
                            break
                        last_error = "健康检查返回 200，但 status 不是 ok"
                    else:
                        last_error = f"健康检查返回 HTTP {response.status_code}"
                except (httpx.HTTPError, ValueError) as exc:
                    last_error = type(exc).__name__
                time.sleep(0.25)

            if healthy:
                checks.extend(self._run_smoke_checks(http, base_url))
            required_checks = [check for check in checks if not check.get("optional")]
            all_checks_passed = healthy and len(required_checks) >= 2 and all(check["passed"] for check in required_checks)
            status = "healthy" if all_checks_passed else "unhealthy"
            error: str | None = None
            if not all_checks_passed:
                failed_names = ", ".join(check["name"] for check in required_checks if not check["passed"])
                error = last_error if not healthy else f"冒烟检查失败: {failed_names}"
        finally:
            http.close()

        if status != "healthy":
            self._terminate_process(process)
            self._processes.pop(run_id, None)
        else:
            self._processes[run_id] = process

        record: dict[str, Any] = {
            "status": status,
            "url": base_url,
            "host": host,
            "port": port,
            "pid": process.pid,
            "run_id": run_id,
            "started_at": started_at,
            "checked_at": utc_now(),
            "app_module": APP_MODULE,
            "command": f"python -m uvicorn {APP_MODULE} --host {host} --port {port}",
            "checks": checks,
            "error": error,
            "log_path": str(log_path),
            "log_tail": self._log_tail(log_path) if status != "healthy" else "",
        }
        payload = json.dumps(record, ensure_ascii=False, indent=2)
        (runtime_dir / "deployment.json").write_text(payload, encoding="utf-8")
        self.artifacts.write_text(
            run_id=run_id,
            stage_id=stage_id,
            version=version,
            name="deployment.json",
            content=payload,
            title="本地部署记录",
            media_type="application/json",
        )
        return record

    def _run_smoke_checks(self, http: httpx.Client, base_url: str) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []

        def checked(name: str, path: str, validator: Any, *, optional: bool = False) -> httpx.Response | None:
            started = time.perf_counter()
            try:
                response = http.get(f"{base_url}{path}")
                latency = round((time.perf_counter() - started) * 1000, 1)
                passed, detail = validator(response)
                checks.append(
                    {
                        "name": name,
                        "passed": bool(passed),
                        "optional": bool(optional),
                        "detail": detail,
                        "latency_ms": latency,
                    }
                )
                return response
            except (httpx.HTTPError, ValueError) as exc:
                latency = round((time.perf_counter() - started) * 1000, 1)
                checks.append(
                    {
                        "name": name,
                        "passed": False,
                        "optional": bool(optional),
                        "detail": f"{type(exc).__name__}: {exc}",
                        "latency_ms": latency,
                    }
                )
                return None

        def root_validator(response: httpx.Response) -> tuple[bool, str]:
            content_type = response.headers.get("content-type", "")
            passed = response.status_code == 200 and "text/html" in content_type and len(response.content) > 200
            return passed, f"HTTP {response.status_code} · {content_type.split(';')[0]} · {len(response.content)} bytes"

        def openapi_validator(response: httpx.Response) -> tuple[bool, str]:
            try:
                payload = response.json()
                paths = payload.get("paths") if isinstance(payload, dict) else None
            except ValueError:
                paths = None
            passed = response.status_code == 200 and isinstance(paths, dict) and "/api/health" in paths
            return passed, f"HTTP {response.status_code} · {len(paths or {})} paths"

        checked("homepage", "/", root_validator)
        openapi_response = checked("openapi", "/openapi.json", openapi_validator)
        paths: dict[str, Any] = {}
        if openapi_response is not None:
            try:
                candidate = openapi_response.json().get("paths", {})
                if isinstance(candidate, dict):
                    paths = candidate
            except ValueError:
                paths = {}

        if "get" in (paths.get("/api/tickets") or {}):

            def tickets_validator(response: httpx.Response) -> tuple[bool, str]:
                try:
                    data = response.json()
                except ValueError:
                    data = None
                passed = response.status_code == 200 and isinstance(data, list)
                return passed, f"HTTP {response.status_code} · {len(data) if isinstance(data, list) else '非数组'}"

            # tickets_api / stats_api are legacy, business-shaped and
            # unauthenticated probes. They are optional evidence only: for an
            # app that requires auth or exposes a different response shape these
            # endpoints are never required health items and must not mark a
            # correctly running authenticated delivery unhealthy.
            checked("tickets_api", "/api/tickets", tickets_validator, optional=True)

        if "get" in (paths.get("/api/stats") or {}):

            def stats_validator(response: httpx.Response) -> tuple[bool, str]:
                try:
                    data = response.json()
                except ValueError:
                    data = None
                passed = response.status_code == 200 and isinstance(data, dict) and "total" in data
                return passed, f"HTTP {response.status_code} · total={data.get('total') if isinstance(data, dict) else 'n/a'}"

            checked("stats_api", "/api/stats", stats_validator, optional=True)

        return checks

    def _stop_previous(self, run_id: str) -> None:
        process = self._processes.pop(run_id, None)
        if process is not None:
            if process.poll() is None:
                self._terminate_process(process)
            return
        record = self._read_runtime_record(self.runs_dir / run_id / "runtime")
        if record and isinstance(record.get("pid"), int) and record.get("status") == "healthy":
            self._terminate_pid(record["pid"])

    @staticmethod
    def _read_runtime_record(runtime_dir: Path) -> dict[str, Any] | None:
        path = runtime_dir / "deployment.json"
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _pick_port(host: str, preferred: int) -> int:
        def available(port: int) -> bool:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind((host, port))
                    return True
            except OSError:
                return False

        if preferred > 0 and available(preferred):
            return preferred
        if preferred > 0:
            for candidate in range(preferred + 1, min(preferred + 31, 65536)):
                if available(candidate):
                    return candidate
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, 0))
            return int(sock.getsockname()[1])

    @staticmethod
    def _terminate_process(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=4.0)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                pass
        except OSError:
            pass

    @staticmethod
    def _terminate_pid(pid: int) -> None:
        if pid <= 0:
            return
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    timeout=10,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(0.15)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    @staticmethod
    def _log_tail(path: Path, limit: int = 2500) -> str:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return text[-limit:]
