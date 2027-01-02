"""Execute the QA test suite in a subprocess and turn real output into evidence."""

from __future__ import annotations

import json
import os
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from ..db import utc_now
from ..sandbox import build_sanitized_env
from ..storage import ArtifactStore
from .exec_core import run_process

MAX_CAPTURE_CHARS = 120_000
MAX_CASE_MESSAGE = 900


def _tail(text: str, limit: int = 4000) -> str:
    return text if len(text) <= limit else text[-limit:]


class TestRunner:
    """Runs ``python -m pytest tests -q`` and records JUnit-derived facts.

    The runner never trusts a test report supplied by an agent: it executes the
    tests itself and writes ``test-output.txt``, ``test-results.json`` and
    ``test-report.md`` as versioned artifacts.
    """

    def __init__(self, artifacts: ArtifactStore, runs_dir: str | Path, *, timeout: int = 240) -> None:
        self.artifacts = artifacts
        self.runs_dir = Path(runs_dir).resolve()
        self.timeout = timeout

    def run(self, *, run_id: str, stage_id: str, version: int, workspace: str | Path, target: str = "") -> dict[str, Any]:
        ws = Path(workspace).resolve()
        run_dir = self.runs_dir / run_id
        runtime_dir = run_dir / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        junit_path = runtime_dir / f"junit-qa-v{version}.xml"
        if junit_path.exists():
            junit_path.unlink()

        started_wall = utc_now()
        started = time.perf_counter()
        tests_dir = ws / "tests"
        clean_target = (target or "").strip()
        if clean_target:
            raw_path, _, node_suffix = clean_target.partition("::")
            resolved_target = (ws / raw_path).resolve()
            if not resolved_target.is_relative_to(ws):
                return {"ok": False, "error": f"测试目标越界: {clean_target}"}
            pytest_target = f"{resolved_target}::{node_suffix}" if node_suffix else str(resolved_target)
        else:
            pytest_target = str(tests_dir)
        command = [
            sys.executable,
            "-m",
            "pytest",
            pytest_target,
            "-q",
            "--color=no",
            "-p",
            "no:cacheprovider",
            "--junitxml",
            str(junit_path),
        ]
        env = build_sanitized_env()
        py_paths = [str(ws)]
        src_dir = ws / "src"
        if src_dir.is_dir():
            py_paths.insert(0, str(src_dir))
        if env.get("PYTHONPATH"):
            py_paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(py_paths)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # Importing app.main creates the module-level app; point it at an isolated DB.
        env["MULTIJ_APP_DB"] = str(runtime_dir / f"qa-import-v{version}.db")

        exit_code: int | None = None
        timed_out = False
        stdout = b""
        stderr = b""
        if not tests_dir.is_dir():
            raw_output = f"未找到测试目录: {tests_dir}\n请 QA 先写入 tests/ 下的测试文件。"
            exit_code = 4
        else:
            raw_output = ""
            try:
                # 统一走 exec_core：流式输出上限 + 进程树强杀（Windows 用 taskkill /T）。
                result = run_process(
                    command,
                    cwd=ws,
                    env=env,
                    timeout=self.timeout,
                    max_output_bytes=400_000,
                )
                stdout = str(result.get("stdout") or "").encode("utf-8", errors="replace")
                stderr = str(result.get("stderr") or "").encode("utf-8", errors="replace")
                exit_code = int(result.get("exit_code") or 0)
                if result.get("timed_out"):
                    timed_out = True
                    exit_code = 124
                elif exit_code == 127 and result.get("error"):
                    raw_output = f"无法启动 pytest: {result['error']}"
            except OSError as exc:
                raw_output = f"无法启动 pytest: {type(exc).__name__}: {exc}"
                exit_code = 127
            if not raw_output:
                raw_output = (stdout + b"\n" + stderr).decode("utf-8", errors="replace").strip()
                if timed_out:
                    raw_output = f"[超时] 测试超过 {self.timeout} 秒，已终止。\n\n{raw_output}"
                raw_output = raw_output or "(pytest 没有输出)"

        duration = round(time.perf_counter() - started, 2)
        cases = self._parse_junit(junit_path)
        failed = sum(1 for case in cases if case["status"] == "failed")
        errors = sum(1 for case in cases if case["status"] == "error")
        skipped = sum(1 for case in cases if case["status"] == "skipped")
        passed = sum(1 for case in cases if case["status"] == "passed")

        # Collection errors, crashes and timeouts may not yield a normal testcase.
        if (exit_code != 0 and failed == 0 and errors == 0) or (exit_code == 0 and not cases):
            if timed_out:
                message = f"测试超时（>{self.timeout}s）"
            elif exit_code == 0:
                message = "pytest 正常退出但没有执行任何测试"
            else:
                message = f"pytest 未能正常执行（exit code {exit_code}）"
            cases.append({"name": "pytest collection/execution", "status": "error", "duration": 0.0, "message": message})
            errors += 1

        total = len(cases)
        ok = bool(exit_code == 0 and total > 0 and failed == 0 and errors == 0)
        report: dict[str, Any] = {
            "version": version,
            "generated_at": utc_now(),
            "started_at": started_wall,
            "command": "python -m pytest tests -q",
            "exit_code": exit_code,
            "timed_out": timed_out,
            "duration_seconds": duration,
            "ok": ok,
            "total": total,
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "skipped": skipped,
            "cases": cases,
        }
        failures = [
            {"name": case["name"], "message": case.get("message", "")}
            for case in cases
            if case["status"] in {"failed", "error"}
        ]
        report["failures"] = failures

        self.artifacts.write_text(
            run_id=run_id,
            stage_id=stage_id,
            version=version,
            name="test-output.txt",
            content=raw_output,
            title="测试原始输出",
        )
        self.artifacts.write_text(
            run_id=run_id,
            stage_id=stage_id,
            version=version,
            name="test-results.json",
            content=json.dumps(report, ensure_ascii=False, indent=2),
            title="自动化测试结果",
        )
        self.artifacts.write_text(
            run_id=run_id,
            stage_id=stage_id,
            version=version,
            name="test-report.md",
            content=self._markdown(report, raw_output),
            title="测试报告",
            media_type="text/markdown",
        )
        return {
            "ok": ok,
            "exit_code": exit_code,
            "timed_out": timed_out,
            "total": total,
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "skipped": skipped,
            "duration_seconds": duration,
            "failures": failures[:12],
            "report_artifact": "test-results.json",
            "exit_code_note": "0 表示全部测试通过" if ok else "非 0 或存在失败/错误用例",
        }

    @staticmethod
    def _parse_junit(path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError):
            return []
        nodes = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
        cases: list[dict[str, Any]] = []
        for suite in nodes:
            for node in suite.findall("testcase"):
                failure = node.find("failure")
                error = node.find("error")
                skipped = node.find("skipped")
                status = "passed"
                message = ""
                if failure is not None:
                    status = "failed"
                    message = failure.get("message") or "".join(failure.itertext())
                elif error is not None:
                    status = "error"
                    message = error.get("message") or "".join(error.itertext())
                elif skipped is not None:
                    status = "skipped"
                    message = skipped.get("message") or ""
                classname = node.get("classname") or ""
                name = node.get("name") or "unknown"
                display = f"{classname}::{name}" if classname else name
                cases.append(
                    {
                        "name": display,
                        "status": status,
                        "duration": round(float(node.get("time") or 0.0), 3),
                        "message": _tail(str(message).strip(), MAX_CASE_MESSAGE),
                    }
                )
        return cases

    @staticmethod
    def _markdown(report: dict[str, Any], raw_output: str) -> str:
        outcome = "通过" if report["ok"] else "未通过"
        lines = [
            "# 自动化测试报告",
            "",
            f"- **结论**：{outcome}",
            f"- **执行时间**：{report['started_at']}（UTC）",
            f"- **命令**：`{report['command']}`",
            f"- **耗时**：{report['duration_seconds']} 秒",
            f"- **统计**：总计 {report['total']} · 通过 {report['passed']} · 失败 {report['failed']} · 错误 {report['errors']} · 跳过 {report['skipped']}",
            f"- **退出码**：{report['exit_code']}",
            "",
            "## 用例明细",
            "",
            "| 用例 | 结果 | 耗时(s) |",
            "| --- | --- | --- |",
        ]
        label = {"passed": "通过", "failed": "失败", "error": "错误", "skipped": "跳过"}
        for case in report["cases"]:
            name = str(case["name"]).replace("|", "\\|")
            lines.append(f"| `{name}` | {label.get(case['status'], case['status'])} | {case['duration']} |")
        if report["failures"]:
            lines.extend(["", "## 失败与错误明细", ""])
            for failure in report["failures"]:
                message = str(failure.get("message") or "").replace("|", "\\|").replace("\n", " ")
                lines.append(f"- **{failure['name']}**：{message[:700]}")
        lines.extend(
            [
                "",
                "## 原始输出（末尾）",
                "",
                "```text",
                _tail(raw_output, 5000),
                "```",
                "",
                "> 本报告由 Multi-JAgent 的 `run_tests` 工具在真实执行 pytest 后自动生成，内容来自 JUnit XML 与进程输出。",
                "",
            ]
        )
        return "\n".join(lines)
