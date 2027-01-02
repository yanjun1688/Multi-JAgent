"""Artifact write, tests, local deploy, shell execution, and web tool handlers."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from ...sandbox import (
    BoundedTextRing,
    build_sanitized_env,
    docker_kill_command,
    kill_process_tree,
    wrap_sandbox_command,
)
from ...tools.exec_core import allowlist_from_env, allowlist_violation
from ...tools.web_tools import fetch_url, web_search
from .helpers import _content_arg, _idempotency_key, _optional_str, _require_str


class ExecToolsMixin:
    def _dispatch_exec(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        if name == "write_artifact":
            art_name = _require_str(args, "name").strip()
            content = _content_arg(args)
            title = _optional_str(args, "title")
            idem_key = _idempotency_key(self.run_id, "write_artifact", args)
            idem_db = self._idempotency_db()
            replayed = self._lookup_idempotent(idem_db, idem_key)
            if replayed is not None:
                # PLAT-01 命中：直接回放首次结果，绝不重复写产物 / 重复记产物清单。
                return replayed, None
            record = self.artifacts.write_text(
                run_id=self.run_id,
                stage_id=self.agent_id,
                version=1,
                name=art_name,
                content=content,
                title=title,
            )
            self._record_artifact(art_name)
            payload: dict[str, Any] = {
                "ok": True,
                "artifact": record,
                "message": f"已写入产物 {art_name}",
                "replayed": False,
                "idempotency_key": idem_key,
            }
            self._cache_idempotent_result(idem_db, idem_key, tool="write_artifact", args=args, result=payload)
            return payload, None

        if name == "run_tests":
            tests_dir = self.workspace.root / "tests"
            if not tests_dir.is_dir():
                return {
                    "ok": False,
                    "error": "工作区尚无 tests/ 目录；请先在 tests/ 下编写测试文件后再调用 run_tests。",
                }, None
            self._test_version += 1
            res = self.test_runner.run(
                run_id=self.run_id,
                stage_id=self.agent_id,
                version=self._test_version,
                workspace=self.workspace.root,
                target=str(args.get("target") or "").strip(),
            )
            if res.get("ok"):
                self.dirty_code_files.clear()
                self._shared_set("run_dirty_code_files").clear()
            return res, None

        if name == "deploy_local":
            port = args.get("port")
            if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
                raise ValueError("port 必须是整数")
            idem_key = _idempotency_key(self.run_id, "deploy_local", args)
            idem_db = self._idempotency_db()
            replayed = self._lookup_idempotent(idem_db, idem_key)
            if replayed is not None:
                # PLAT-01 命中：直接回放首次部署结果，绝不再调 deployment_manager.deploy。
                return replayed, None
            record = self.deployment_manager.deploy(
                run_id=self.run_id,
                workspace=self.workspace.root,
                stage_id=self.agent_id,
                version=1,
                requested_port=port,
            )
            deploy_payload: dict[str, Any] = {
                "ok": record["status"] == "healthy",
                "status": record["status"],
                "url": record["url"],
                "port": record["port"],
                "pid": record["pid"],
                "checks": record.get("checks", []),
                "error": record.get("error"),
                "replayed": False,
                "idempotency_key": idem_key,
            }
            if deploy_payload["ok"]:
                # 只有部署真的健康才缓存；失败结果不缓存，断点重试才能真重试。
                self._cache_idempotent_result(idem_db, idem_key, tool="deploy_local", args=args, result=deploy_payload)
            return deploy_payload, None

        if name == "run_command":
            if self.permission_mode == "read_only":
                return {"ok": False, "error": "当前为仅可查看模式，禁止执行 Shell 命令"}, None
            if self.permission_mode != "full_access" and not self.settings.allow_shell:
                return {"ok": False, "error": "Shell 命令执行未启用（需设置 MULTIJ_ALLOW_SHELL=1 或切换为完全权限）"}, None
            command = _require_str(args, "command").strip()
            if not command:
                raise ValueError("command 不能为空")
            cwd_arg = _optional_str(args, "cwd")
            cwd_path, cwd_rel = self.workspace._resolve_dir(cwd_arg)
            env = build_sanitized_env()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "")
            src_dir = self.workspace.root / "src"
            if src_dir.is_dir():
                env["PYTHONPATH"] = str(src_dir) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

            if bool(args.get("background", False)):
                started = self.runtime.start_bg_command(
                    command=command,
                    cwd=cwd_path,
                    env=env,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                )
                return started, None

            timeout = min(300, max(1, int(args.get("timeout_seconds") or 30)))
            # 执行前先过可执行文件白名单（MULTIJ_SHELL_ALLOWLIST，CSV；未设置 = 不启用）。
            allowlist = allowlist_from_env()
            blocked_executable = allowlist_violation(command, allowlist, shell=True)
            if blocked_executable:
                return {
                    "ok": False,
                    "exit_code": -2,
                    "cwd": str(cwd_path) if cwd_rel == "." else cwd_rel,
                    "stdout": "",
                    "stderr": "",
                    "error": f"可执行文件不在白名单内: {blocked_executable}（调整 MULTIJ_SHELL_ALLOWLIST 后重试）",
                }, None
            sandbox_mode = getattr(self.settings, "sandbox_mode", "process")
            container_name = (
                f"mja-sbx-{self.run_id[-8:]}-{int(time.time() * 1000) % 100000}" if sandbox_mode == "docker" else None
            )
            wrapped_cmd, use_shell = wrap_sandbox_command(
                command,
                cwd_path,
                sandbox_mode=sandbox_mode,
                docker_image=getattr(self.settings, "docker_image", "python:3.11-slim"),
                container_name=container_name,
            )
            # 让子进程自成一个进程组，超时时才能整棵树强杀（否则 sh -c 的子进程会变孤儿）。
            spawn_kwargs: dict[str, Any] = {}
            if os.name == "nt":
                spawn_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                    subprocess, "CREATE_NO_WINDOW", 0
                )
            else:
                spawn_kwargs["start_new_session"] = True
            proc = subprocess.Popen(
                wrapped_cmd,
                cwd=cwd_path,
                shell=use_shell,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                **spawn_kwargs,
            )
            out_ring = BoundedTextRing(32_000)
            err_ring = BoundedTextRing(32_000)

            def _pump(pipe: Any, ring: BoundedTextRing, stream_name: str) -> None:
                try:
                    for line in iter(pipe.readline, ""):
                        ring.append(line)
                        if self.live_sink is not None:
                            self.live_sink(
                                {
                                    "type": "shell_delta",
                                    "agent_id": self.agent_id,
                                    "agent_label": self.agent_label,
                                    "command": command[:120],
                                    "stream": stream_name,
                                    "text": line[:1000],
                                }
                            )
                finally:
                    try:
                        pipe.close()
                    except OSError:
                        pass

            t_out = threading.Thread(target=_pump, args=(proc.stdout, out_ring, "stdout"), daemon=True)
            t_err = threading.Thread(target=_pump, args=(proc.stderr, err_ring, "stderr"), daemon=True)
            t_out.start()
            t_err.start()
            timed_out = False
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_process_tree(proc)
                if container_name:
                    # docker 客户端进程被杀后容器可能仍在跑，按名字强制清理。
                    try:
                        subprocess.run(
                            docker_kill_command(container_name),
                            capture_output=True,
                            check=False,
                            timeout=15,
                        )
                    except Exception:  # noqa: BLE001
                        pass
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)

            stdout_tail = out_ring.tail(16_000)
            stderr_tail = err_ring.tail(16_000)
            if timed_out:
                return {
                    "ok": False,
                    "exit_code": -1,
                    "cwd": str(cwd_path) if cwd_rel == "." else cwd_rel,
                    "stdout": stdout_tail,
                    "stderr": stderr_tail,
                    "error": f"命令执行超过 {timeout} 秒已超时终止（长耗时任务请使用 background=true）",
                }, None

            rc = int(proc.returncode or 0)
            result: dict[str, Any] = {
                "ok": rc == 0,
                "exit_code": rc,
                "cwd": str(cwd_path) if cwd_rel == "." else cwd_rel,
                "stdout": stdout_tail,
                "stderr": stderr_tail,
            }
            if rc != 0:
                err_msg = (stderr_tail or stdout_tail).strip()
                result["error"] = err_msg[-300:] if err_msg else f"命令退出码 {rc}"
            return result, None

        if name == "command_status":
            task_id = _require_str(args, "task_id")
            return self.runtime.get_bg_command(task_id), None

        if name == "stop_command":
            task_id = _require_str(args, "task_id")
            return self.runtime.stop_bg_command(task_id), None

        if name == "web_search":
            query = _require_str(args, "query")
            max_results = int(args.get("max_results") or 6)
            return web_search(query, max_results=max_results), None

        if name == "fetch_url":
            url = _require_str(args, "url")
            max_chars = int(args.get("max_chars") or 16_000)
            allowed = getattr(self.settings, "allowed_domains", ())
            return fetch_url(url, max_chars=max_chars, allowed_domains=allowed), None


        return None
