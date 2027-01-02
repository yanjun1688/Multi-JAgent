"""Filesystem, artifact read, and git inspection tool handlers."""

from __future__ import annotations

from typing import Any

from ...tools.git_ops import git_status_and_diff
from .helpers import _content_arg, _optional_str, _require_str


class FsToolsMixin:
    def _dispatch_fs(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        if name == "read_file":
            path = _require_str(args, "path")
            start_line = args.get("start_line")
            end_line = args.get("end_line")
            res = self.workspace.read_text_lines(path, start_line=start_line, end_line=end_line, max_chars=30_000)
            return {"ok": True, **res}, None

        if name == "write_file":
            path = _require_str(args, "path")
            content = _content_arg(args)
            before_exists, before_text, target_abs = self._read_before_snapshot(path)
            res = self.workspace.write_text_scoped(path, content, self.write_scope)
            self._record_file_change(res["path"])
            self._note_code_edit(res["path"], created=not before_exists)
            if self.checkpoints is not None and target_abs is not None:
                self.checkpoints.record(
                    abs_path=target_abs,
                    display_path=res["path"],
                    existed_before=before_exists,
                    before_text=before_text,
                    after_text=content,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                    tool="write_file",
                )
            return {"ok": True, **res, "message": f"已写入 {res['path']}（{res['lines']} 行）"}, None

        if name == "edit_file":
            path = _require_str(args, "path")
            old_text = _require_str(args, "old_text")
            new_text = _require_str(args, "new_text")
            replace_all = bool(args.get("replace_all", False))
            before_exists, before_text, target_abs = self._read_before_snapshot(path)
            res = self.workspace.edit_text_scoped(path, old_text, new_text, self.write_scope, replace_all=replace_all)
            self._record_file_change(res["path"])
            self._note_code_edit(res["path"])
            if self.checkpoints is not None and target_abs is not None:
                after_text = target_abs.read_text(encoding="utf-8", errors="replace") if target_abs.is_file() else ""
                self.checkpoints.record(
                    abs_path=target_abs,
                    display_path=res["path"],
                    existed_before=before_exists,
                    before_text=before_text,
                    after_text=after_text,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                    tool="edit_file",
                )
            return {"ok": True, **res, "message": f"已更新 {res['path']}（替换 {res['replacements']} 处）"}, None

        if name == "multi_edit_file":
            path = _require_str(args, "path")
            edits = args.get("edits")
            if not isinstance(edits, list) or not edits:
                raise ValueError("edits 必须是非空数组")
            before_exists, before_text, target_abs = self._read_before_snapshot(path)
            res = self.workspace.multi_edit_text_scoped(path, edits, self.write_scope)
            self._record_file_change(res["path"])
            self._note_code_edit(res["path"])
            if self.checkpoints is not None and target_abs is not None:
                after_text = target_abs.read_text(encoding="utf-8", errors="replace") if target_abs.is_file() else ""
                self.checkpoints.record(
                    abs_path=target_abs,
                    display_path=res["path"],
                    existed_before=before_exists,
                    before_text=before_text,
                    after_text=after_text,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                    tool="multi_edit_file",
                )
            return {"ok": True, **res, "message": f"已批量更新 {res['path']}（{res['edits_applied']} 组 / {res['replacements']} 处）"}, None

        if name == "delete_file":
            path = _require_str(args, "path")
            before_exists, before_text, target_abs = self._read_before_snapshot(path)
            res = self.workspace.delete_file_scoped(path, self.write_scope)
            self._record_file_change(res["path"])
            self._note_code_edit(res["path"])
            self.new_source_modules.discard(str(res["path"]).replace("\\", "/"))
            self._shared_set("run_new_source_modules").discard(str(res["path"]).replace("\\", "/"))
            if self.checkpoints is not None and target_abs is not None:
                self.checkpoints.record(
                    abs_path=target_abs,
                    display_path=res["path"],
                    existed_before=before_exists,
                    before_text=before_text,
                    after_text=None,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                    tool="delete_file",
                )
            return {"ok": True, **res}, None

        if name == "list_files":
            dir_path = str(args.get("path") or "")
            limit = min(500, max(1, int(args.get("limit") or 300)))
            raw_depth = args.get("max_depth")
            max_depth = min(10, max(1, int(raw_depth))) if raw_depth is not None else 2
            files = self.workspace.list_files(limit=limit, path=dir_path, max_depth=max_depth)
            return {
                "ok": True,
                "count": len(files),
                "max_depth": max_depth,
                "truncated": len(files) >= limit,
                "files": files,
            }, None

        if name == "grep_search":
            pattern = _require_str(args, "pattern")
            res = self.workspace.grep_search(
                pattern,
                path_prefix=str(args.get("path_prefix") or ""),
                glob=str(args.get("glob") or ""),
                case_sensitive=bool(args.get("case_sensitive", False)),
                max_matches=int(args.get("max_matches") or 50),
            )
            return {"ok": True, **res}, None

        if name == "glob_files":
            pattern = _require_str(args, "path_pattern" if False else "pattern")
            dir_path = str(args.get("path") or "")
            files = self.workspace.glob_files(pattern, path=dir_path, limit=int(args.get("limit") or 200))
            return {"ok": True, "count": len(files), "files": files}, None

        if name == "read_artifact":
            art_name = _require_str(args, "name").strip()
            stage_id = _optional_str(args, "stage_id")
            text = self.runtime.read_artifact_text(art_name, preferred_stage_id=stage_id or self.agent_id)
            if text is None:
                raise ValueError(f"找不到产物 {art_name}")
            limit = 40_000
            return {
                "ok": True,
                "name": art_name,
                "content": text[:limit],
                "size": len(text.encode("utf-8")),
                "truncated": len(text) > limit,
            }, None


        if name == "git_status":
            info = git_status_and_diff(self.workspace.root, max_diff_chars=2000)
            info.pop("diff", None)
            return {"ok": True, **info}, None

        if name == "git_diff":
            max_chars = int(args.get("max_chars") or 30_000)
            info = git_status_and_diff(self.workspace.root, max_diff_chars=max_chars)
            return {"ok": True, **info}, None

        if self.mcp_manager is not None and self.mcp_manager.has_tool(name):
            return self.mcp_manager.call_tool(name, args), None


        return None
