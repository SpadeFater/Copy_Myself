from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from config import McpServiceSettings


TOOL_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
GENERATED_ROOT_ENV = "COPY_MYSELF_GENERATED_TOOLS_ROOT"


class GeneratedToolManager:
    """Lists Rust generated MCP services persisted by the builtin Rust server."""

    def __init__(self, root: Path | None = None) -> None:
        configured = os.getenv(GENERATED_ROOT_ENV)
        default_root = Path(__file__).resolve().parents[1] / "generated_tools"
        self.root = (Path(configured).expanduser() if configured else root) or default_root

    def list_services(self) -> tuple[McpServiceSettings, ...]:
        services: list[McpServiceSettings] = []
        if not self.root.exists():
            return ()
        for tool_dir in sorted(item for item in self.root.iterdir() if item.is_dir() and TOOL_ID_RE.fullmatch(item.name)):
            active_path = tool_dir / "active.json"
            if not active_path.exists():
                continue
            try:
                version = json.loads(active_path.read_text(encoding="utf-8"))["version"]
                manifest = json.loads((tool_dir / version / "manifest.json").read_text(encoding="utf-8"))
                if manifest.get("status") != "enabled" or manifest.get("runtime") != "rust":
                    continue
                services.append(self._service_from_manifest(manifest))
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                continue
        return tuple(services)

    @staticmethod
    def service_id(tool_id: str) -> str:
        return f"generated-{tool_id}"

    def _service_from_manifest(self, manifest: Mapping[str, Any]) -> McpServiceSettings:
        capabilities = list(manifest.get("capabilities", ()))
        secrets = list(manifest.get("secrets", ()))
        risk = "side_effect" if set(capabilities) & {"network", "filesystem_write", "process", "secrets"} else "read_only"
        metadata = {"_meta": {"copy_myself": {"risk": risk, "capabilities": capabilities, "secrets": secrets, "generated": True}}}
        command = str(manifest["command"])
        args = tuple(str(item) for item in manifest["args"])
        return McpServiceSettings(
            name=str(manifest["name"]),
            service_id=self.service_id(str(manifest["tool_id"])),
            transport="stdio",
            command=command,
            args=args,
            env={str(secret): "${%s}" % secret for secret in secrets},
            enabled=True,
            timeout_seconds=float(manifest.get("timeout_seconds", 30.0)),
            metadata=metadata,
        )
