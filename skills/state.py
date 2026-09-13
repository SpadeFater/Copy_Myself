from __future__ import annotations

import json
import os
from pathlib import Path

from .catalog import SkillRecord


def _default_path() -> Path:
    config_dir = Path(os.getenv("COPY_MYSELF_CONFIG_DIR", Path.home() / ".copy_myself"))
    return config_dir / "skills.json"


class SkillState:
    def __init__(self, path: str | Path | None = None, workspace: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else _default_path()
        self.workspace = str((Path(workspace) if workspace is not None else Path.cwd()).resolve())

    def active_ids(self) -> tuple[str, ...]:
        workspace = self._workspace_data(self._load(), create=False)
        value = workspace.get("active_ids", []) if workspace else []
        return tuple(item for item in value if isinstance(item, str) and item)

    def set_active(self, skill_id: str, active: bool) -> None:
        data = self._load()
        workspace = self._workspace_data(data, create=True)
        assert workspace is not None
        active_ids = [item for item in workspace.get("active_ids", []) if isinstance(item, str) and item != skill_id]
        if active:
            active_ids.append(skill_id)
        workspace["active_ids"] = active_ids
        self._save(data)

    def is_authorized(self, record: SkillRecord) -> bool:
        data = self._load()
        workspace = self._workspace_data(data, create=False) or {}
        authorizations = workspace.get("authorizations", {})
        return isinstance(authorizations, dict) and authorizations.get(record.skill_id) == record.version

    def authorize(self, record: SkillRecord) -> None:
        data = self._load()
        workspace = self._workspace_data(data, create=True)
        assert workspace is not None
        authorizations = workspace.setdefault("authorizations", {})
        authorizations[record.skill_id] = record.version
        self._save(data)

    def _workspace_data(self, data: dict[str, object], *, create: bool) -> dict[str, object] | None:
        workspaces = data.get("workspaces")
        if not isinstance(workspaces, dict):
            if not create:
                return None
            workspaces = {}
            data["workspaces"] = workspaces
        value = workspaces.get(self.workspace)
        if isinstance(value, dict):
            return value
        if not create:
            return None
        value = {"active_ids": [], "authorizations": {}}
        workspaces[self.workspace] = value
        return value

    def _load(self) -> dict[str, object]:
        if not self.path.is_file():
            return {"workspaces": {}}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"workspaces": {}}
        return value if isinstance(value, dict) else {"workspaces": {}}

    def _save(self, data: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.path)
