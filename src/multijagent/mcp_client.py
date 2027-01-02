"""Lightweight JSON-RPC 2.0 MCP Client supporting stdio subprocess and HTTP transports."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from .sandbox import build_sanitized_env

_PROTOCOL_VERSION = "2024-11-05"


def mcp_config_path(base_dir: str | Path) -> Path:
    return Path(base_dir).resolve() / ".multijagent" / "mcp.json"


def load_raw_mcp_entries(base_dir: str | Path) -> dict[str, dict[str, Any]]:
    """Read raw ``mcpServers`` entries (including disabled) from ``.multijagent/mcp.json``."""
    cfg_file = mcp_config_path(base_dir)
    if not cfg_file.is_file():
        return {}
    try:
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name, spec in servers.items():
        if isinstance(name, str) and name.strip() and isinstance(spec, dict):
            out[name.strip()] = dict(spec)
    return out


def mask_secret(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("bearer "):
        token = raw[7:].strip()
        return f"Bearer {mask_secret(token)}" if token else "Bearer ***"
    if len(raw) <= 6:
        return "*" * len(raw)
    if len(raw) <= 11:
        return f"{raw[:2]}***"
    return f"{raw[:3]}***{raw[-3:]}"


def extract_auth_meta(spec: dict[str, Any]) -> dict[str, Any]:
    headers = spec.get("headers") if isinstance(spec.get("headers"), dict) else {}
    lower_map = {str(k).lower(): (str(k), str(v)) for k, v in headers.items() if str(k).strip()}
    if "authorization" in lower_map:
        _, val = lower_map["authorization"]
        if val.lower().startswith("bearer "):
            return {
                "auth_type": "bearer",
                "auth_header_name": "Authorization",
                "has_auth": True,
                "masked_auth": mask_secret(val),
                "headers_keys": [k for k, _ in lower_map.values()],
            }
    for lk, (orig_k, val) in lower_map.items():
        if lk in {"x-api-key", "api-key", "x-auth-token"} or "key" in lk or "token" in lk or lk == "authorization":
            return {
                "auth_type": "api_key",
                "auth_header_name": orig_k,
                "has_auth": bool(val),
                "masked_auth": mask_secret(val),
                "headers_keys": [k for k, _ in lower_map.values()],
            }
    if lower_map:
        return {
            "auth_type": "custom",
            "auth_header_name": "",
            "has_auth": True,
            "masked_auth": f"{len(lower_map)} 个自定义 Header",
            "headers_keys": [k for k, _ in lower_map.values()],
        }
    return {
        "auth_type": "none",
        "auth_header_name": "",
        "has_auth": False,
        "masked_auth": "",
        "headers_keys": [],
    }


def normalize_mcp_spec(payload: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    transport = str(payload.get("transport") or ("stdio" if payload.get("command") else "http")).strip().lower()
    if transport not in {"http", "stdio"}:
        raise ValueError(f"不支持的 MCP 传输协议: {transport}")
    disabled = bool(payload.get("disabled", False))

    if transport == "http":
        url = str(payload.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise ValueError("HTTP MCP 端点必须以 http:// 或 https:// 开头")
        auth_type = str(payload.get("auth_type") or "none").strip().lower()
        auth_token = str(payload.get("auth_token") or "").strip()
        auth_header_name = str(payload.get("auth_header_name") or "X-API-Key").strip() or "X-API-Key"
        existing_headers = dict(existing.get("headers") or {}) if isinstance(existing, dict) and isinstance(existing.get("headers"), dict) else {}
        headers: dict[str, str] = {}

        if auth_type == "bearer":
            if auth_token:
                headers["Authorization"] = auth_token if auth_token.lower().startswith("bearer ") else f"Bearer {auth_token}"
            elif isinstance(existing_headers.get("Authorization"), str) and existing_headers["Authorization"].strip():
                headers["Authorization"] = existing_headers["Authorization"]
            else:
                raise ValueError("Bearer 鉴权需要填写 Token")
        elif auth_type == "api_key":
            if auth_token:
                headers[auth_header_name] = auth_token
            elif isinstance(existing_headers.get(auth_header_name), str) and existing_headers[auth_header_name].strip():
                headers[auth_header_name] = existing_headers[auth_header_name]
            else:
                raise ValueError(f"API Key 鉴权需要填写 {auth_header_name} 的值")
        elif auth_type == "custom":
            raw_headers = payload.get("headers")
            if isinstance(raw_headers, dict):
                for k, v in raw_headers.items():
                    ks = str(k).strip()
                    if ks:
                        headers[ks] = str(v)
            elif existing_headers:
                headers = existing_headers

        spec: dict[str, Any] = {"url": url}
        if headers:
            spec["headers"] = headers
        if disabled:
            spec["disabled"] = True
        return spec

    command = str(payload.get("command") or "").strip()
    if not command:
        raise ValueError("stdio MCP 配置必须填写 command")
    raw_args = payload.get("args")
    if isinstance(raw_args, str):
        args = [part for part in raw_args.split() if part]
    elif isinstance(raw_args, list):
        args = [str(a) for a in raw_args if str(a).strip()]
    else:
        args = []
    raw_env = payload.get("env")
    env: dict[str, str] = {}
    if isinstance(raw_env, dict):
        for k, v in raw_env.items():
            ks = str(k).strip()
            if ks:
                env[ks] = str(v)
    spec = {"command": command, "args": args}
    if env:
        spec["env"] = env
    if disabled:
        spec["disabled"] = True
    return spec


def save_mcp_server_config(base_dir: str | Path, name: str, spec: dict[str, Any]) -> dict[str, Any]:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("MCP 服务名称不能为空")
    cfg_file = mcp_config_path(base_dir)
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            data = {}
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    servers[clean_name] = spec
    data["mcpServers"] = servers
    tmp = cfg_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(cfg_file)
    return dict(spec)


def delete_mcp_server_config(base_dir: str | Path, name: str) -> bool:
    clean_name = name.strip()
    cfg_file = mcp_config_path(base_dir)
    if not cfg_file.is_file():
        return False
    try:
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict) or clean_name not in servers:
        return False
    del servers[clean_name]
    data["mcpServers"] = servers
    tmp = cfg_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(cfg_file)
    return True


def test_mcp_server_spec(
    name: str,
    spec: dict[str, Any],
    cwd: str | Path,
    *,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    conn: _StdioMCPConn | _HttpMCPConn
    if spec.get("url"):
        conn = _HttpMCPConn(name, spec, client=http_client)
    else:
        conn = _StdioMCPConn(name, spec, Path(cwd).resolve())
    try:
        conn.connect()
        latency_ms = max(1, round((time.perf_counter() - t0) * 1000))
        return {
            "ok": True,
            "connected": True,
            "name": name,
            "transport": conn.transport,
            "latency_ms": latency_ms,
            "tool_count": len(conn.tools),
            "tools": [
                {"name": str(t.get("name")), "description": str(t.get("description") or "")[:160]}
                for t in conn.tools
            ],
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        latency_ms = max(1, round((time.perf_counter() - t0) * 1000))
        return {
            "ok": False,
            "connected": False,
            "name": name,
            "transport": conn.transport,
            "latency_ms": latency_ms,
            "tool_count": 0,
            "tools": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def load_mcp_configs(workspace_root: str | Path, app_root: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Merge ``.multijagent/mcp.json`` from app_root and workspace_root (workspace wins)."""
    merged: dict[str, dict[str, Any]] = {}
    roots: list[Path] = []
    if app_root is not None:
        roots.append(Path(app_root).resolve())
    ws = Path(workspace_root).resolve()
    if ws not in roots:
        roots.append(ws)

    for base in roots:
        cfg_file = base / ".multijagent" / "mcp.json"
        if not cfg_file.is_file():
            continue
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            continue
        for name, spec in servers.items():
            if isinstance(name, str) and name.strip() and isinstance(spec, dict) and not spec.get("disabled"):
                merged[name.strip()] = dict(spec)
    return merged


class _StdioMCPConn:
    def __init__(self, name: str, spec: dict[str, Any], cwd: Path) -> None:
        self.name = name
        self.transport = "stdio"
        self.spec = spec
        self.cwd = cwd
        self._lock = threading.Lock()
        self._req_id = 0
        self._proc: subprocess.Popen[str] | None = None
        self.tools: list[dict[str, Any]] = []
        self.connected = False
        self.error: str | None = None

    def connect(self) -> None:
        command = str(self.spec.get("command") or "").strip()
        if not command:
            raise ValueError("stdio MCP 配置缺少 command")
        args = [str(a) for a in (self.spec.get("args") or [])]
        env = build_sanitized_env()
        extra_env = self.spec.get("env")
        if isinstance(extra_env, dict):
            for k, v in extra_env.items():
                env[str(k)] = str(v)
        self._proc = subprocess.Popen(
            [command, *args],
            cwd=str(self.cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self._rpc(
            "initialize",
            {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "multijagent", "version": "1.0"},
            },
        )
        self._notify("notifications/initialized", {})
        res = self._rpc("tools/list", {})
        self.tools = [t for t in (res.get("tools") or []) if isinstance(t, dict) and t.get("name")]
        self.connected = True
        self.error = None

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            return
        msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False)
        with self._lock:
            self._proc.stdin.write(msg + "\n")
            self._proc.stdin.flush()

    def _rpc(self, method: str, params: dict[str, Any], *, timeout: float = 15.0) -> dict[str, Any]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("MCP stdio 进程未启动")
        with self._lock:
            self._req_id += 1
            req_id = self._req_id
            payload = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}, ensure_ascii=False)
            self._proc.stdin.write(payload + "\n")
            self._proc.stdin.flush()

            result_holder: dict[str, Any] = {}
            err_holder: list[str] = []

            def _read_until_match() -> None:
                assert self._proc is not None and self._proc.stdout is not None
                for raw_line in iter(self._proc.stdout.readline, ""):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if obj.get("id") == req_id:
                        result_holder["msg"] = obj
                        return

            t = threading.Thread(target=_read_until_match, daemon=True)
            t.start()
            t.join(timeout=timeout)
            if "msg" not in result_holder:
                raise TimeoutError(f"MCP {self.name} 调用 {method} 超时 ({timeout}s)")
            msg = result_holder["msg"]
            if "error" in msg and msg["error"] is not None:
                err_holder.append(str(msg["error"]))
                raise RuntimeError(f"MCP {self.name} 错误: {err_holder[0]}")
            return dict(msg.get("result") or {})

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        res = self._rpc("tools/call", {"name": tool_name, "arguments": arguments}, timeout=30.0)
        return _normalize_mcp_result(res)

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        self.connected = False
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass


class _HttpMCPConn:
    def __init__(self, name: str, spec: dict[str, Any], client: httpx.Client | None = None) -> None:
        self.name = name
        self.transport = "http"
        self.url = str(spec.get("url") or "").strip()
        self.headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if isinstance(spec.get("headers"), dict):
            for k, v in spec["headers"].items():
                self.headers[str(k)] = str(v)
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=20.0)
        self._req_id = 0
        self.tools: list[dict[str, Any]] = []
        self.connected = False
        self.error: str | None = None

    def connect(self) -> None:
        if not self.url.startswith(("http://", "https://")):
            raise ValueError("HTTP MCP 配置缺少合法 url")
        self._rpc(
            "initialize",
            {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "multijagent", "version": "1.0"},
            },
        )
        try:
            self._client.post(
                self.url,
                headers=self.headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            )
        except Exception:  # noqa: BLE001
            pass
        res = self._rpc("tools/list", {})
        self.tools = [t for t in (res.get("tools") or []) if isinstance(t, dict) and t.get("name")]
        self.connected = True
        self.error = None

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._req_id += 1
        req_id = self._req_id
        resp = self._client.post(
            self.url,
            headers=self.headers,
            json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
        )
        resp.raise_for_status()
        ctype = str(resp.headers.get("content-type") or "").lower()
        body: dict[str, Any] | None = None
        if "text/event-stream" in ctype:
            for raw_line in resp.text.splitlines():
                line = raw_line.strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    obj = json.loads(data_str)
                except ValueError:
                    continue
                if isinstance(obj, dict) and (obj.get("id") == req_id or "result" in obj or "error" in obj):
                    body = obj
                    if obj.get("id") == req_id:
                        break
            if body is None:
                raise RuntimeError(f"MCP {self.name} SSE 响应未包含有效 JSON-RPC 结果")
        else:
            body = resp.json()
        if "error" in body and body["error"] is not None:
            raise RuntimeError(f"MCP {self.name} 错误: {body['error']}")
        return dict(body.get("result") or {})

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        res = self._rpc("tools/call", {"name": tool_name, "arguments": arguments})
        return _normalize_mcp_result(res)

    def close(self) -> None:
        self.connected = False
        if self._owns_client:
            self._client.close()


def _normalize_mcp_result(res: dict[str, Any]) -> dict[str, Any]:
    is_error = bool(res.get("isError", False))
    parts: list[str] = []
    for item in res.get("content") or []:
        if isinstance(item, dict) and item.get("text"):
            parts.append(str(item["text"]))
        elif isinstance(item, dict):
            parts.append(json.dumps(item, ensure_ascii=False))
    text = "\n".join(parts)
    if not text and "structuredContent" in res:
        text = json.dumps(res["structuredContent"], ensure_ascii=False)
    return {"ok": not is_error, "content": text[:20_000], "raw": res}


class MCPClientManager:
    """Manages all configured MCP server connections and tool schemas for a run."""

    def __init__(
        self,
        workspace_root: str | Path,
        app_root: str | Path | None = None,
        *,
        http_client: httpx.Client | None = None,
        auto_connect: bool = True,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.app_root = Path(app_root).resolve() if app_root is not None else None
        self._http_client = http_client
        self._conns: dict[str, _StdioMCPConn | _HttpMCPConn] = {}
        self._tool_map: dict[str, tuple[str, str]] = {}
        if auto_connect:
            self.connect_all()

    def connect_all(self) -> None:
        configs = load_mcp_configs(self.workspace_root, self.app_root)
        for name, spec in configs.items():
            conn: _StdioMCPConn | _HttpMCPConn
            if spec.get("url"):
                conn = _HttpMCPConn(name, spec, client=self._http_client)
            else:
                conn = _StdioMCPConn(name, spec, self.workspace_root)
            try:
                conn.connect()
                for tool in conn.tools:
                    tname = str(tool["name"])
                    full_name = f"mcp__{name}__{tname}"
                    self._tool_map[full_name] = (name, tname)
            except Exception as exc:  # noqa: BLE001
                conn.connected = False
                conn.error = f"{type(exc).__name__}: {exc}"
            self._conns[name] = conn

    def list_servers(self) -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "transport": conn.transport,
                "connected": conn.connected,
                "tool_count": len(conn.tools),
                "tools": [str(t.get("name")) for t in conn.tools],
                "error": conn.error,
            }
            for name, conn in self._conns.items()
        ]

    def tool_specs(self) -> list[dict[str, Any]]:
        specs: list[dict[str, Any]] = []
        for name, conn in self._conns.items():
            if not conn.connected:
                continue
            for tool in conn.tools:
                tname = str(tool["name"])
                full_name = f"mcp__{name}__{tname}"
                schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {"type": "object", "properties": {}}
                specs.append(
                    {
                        "type": "function",
                        "function": {
                            "name": full_name,
                            "description": f"[MCP:{name}] {str(tool.get('description') or tname)[:240]}",
                            "parameters": schema,
                        },
                    }
                )
        return specs

    def has_tool(self, full_name: str) -> bool:
        return full_name in self._tool_map

    def call_tool(self, full_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        target = self._tool_map.get(full_name)
        if target is None:
            raise ValueError(f"未知 MCP 工具: {full_name}")
        server_name, tool_name = target
        conn = self._conns.get(server_name)
        if conn is None or not conn.connected:
            raise RuntimeError(f"MCP 服务 {server_name} 未连接")
        return conn.call_tool(tool_name, arguments)

    def close(self) -> None:
        for conn in self._conns.values():
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
