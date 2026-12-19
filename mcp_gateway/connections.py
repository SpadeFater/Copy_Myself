from __future__ import annotations

import os
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from config import McpServiceSettings
from .errors import GatewayError


@dataclass
class ServiceConnection:
    settings: McpServiceSettings
    session: ClientSession | None = None
    status: str = "offline"
    error: str | None = None
    stack: AsyncExitStack = field(default_factory=AsyncExitStack)

    async def close(self) -> None:
        await self.stack.aclose()
        self.session = None
        self.status = "offline"


class ConnectionManager:
    def __init__(self, services: tuple[McpServiceSettings, ...]) -> None:
        self.services = services
        self.connections: dict[str, ServiceConnection] = {}

    async def start(self) -> None:
        for settings in self.services:
            if not settings.enabled:
                continue
            self.connections[settings.service_id] = await self._connect(settings)

    async def add_service(self, settings: McpServiceSettings) -> ServiceConnection:
        existing = self.connections.get(settings.service_id)
        if existing is not None and existing.status == "online":
            return existing
        if existing is not None:
            await existing.close()
        connection = await self._connect(settings)
        self.connections[settings.service_id] = connection
        return connection

    async def _connect(self, settings: McpServiceSettings) -> ServiceConnection:
        connection = ServiceConnection(settings)
        try:
            if settings.transport == "stdio":
                params = StdioServerParameters(command=settings.command, args=list(settings.args), env=self._stdio_env(settings))
                read, write = await connection.stack.enter_async_context(stdio_client(params))
            elif settings.transport == "streamable_http":
                http_client = await connection.stack.enter_async_context(httpx.AsyncClient(headers=self._resolved_mapping(settings.headers), timeout=settings.timeout_seconds))
                read, write, _ = await connection.stack.enter_async_context(streamable_http_client(settings.endpoint, http_client=http_client))
            else:
                raise GatewayError("service_start_failed", f"Unsupported transport: {settings.transport}")
            session = await connection.stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            connection.session = session
            connection.status = "online"
        except Exception as exc:
            connection.status = "offline"
            connection.error = str(exc)
            await connection.stack.aclose()
        return connection

    async def remove_service(self, service_id: str) -> None:
        connection = self.connections.pop(service_id, None)
        if connection is not None:
            await connection.close()

    async def close(self) -> None:
        for connection in self.connections.values():
            await connection.close()
        self.connections.clear()

    async def list_tools(self, service_id: str) -> list[Any]:
        connection = self.connections.get(service_id)
        if connection is None or connection.session is None:
            raise GatewayError("service_offline", service_id)
        with anyio.fail_after(connection.settings.timeout_seconds):
            return list((await connection.session.list_tools()).tools)

    async def call_tool(self, service_id: str, name: str, arguments: dict[str, Any]):
        connection = self.connections.get(service_id)
        if connection is None or connection.session is None:
            raise GatewayError("service_offline", service_id)
        with anyio.fail_after(connection.settings.timeout_seconds):
            return await connection.session.call_tool(name, arguments)

    @staticmethod
    def _stdio_env(settings: McpServiceSettings) -> dict[str, str]:
        allowed = (
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "SYSTEMDRIVE",
            "WINDIR",
            "TEMP",
            "TMP",
            "COMSPEC",
            "USERPROFILE",
            "HOMEDRIVE",
            "HOMEPATH",
            "APPDATA",
            "LOCALAPPDATA",
            "PROGRAMDATA",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "PYTHONPATH",
            "COPY_MYSELF_FILESYSTEM_ROOTS",
            "COPY_MYSELF_GENERATED_TOOLS_ROOT",
        )
        env = {key: os.environ[key] for key in allowed if key in os.environ}
        env.update(ConnectionManager._resolved_mapping(settings.env))
        return env

    @staticmethod
    def _resolved_mapping(values: dict[str, str]) -> dict[str, str]:
        resolved: dict[str, str] = {}
        for key, value in values.items():
            if value.startswith("${") and value.endswith("}"):
                variable = value[2:-1]
                if variable not in os.environ:
                    raise GatewayError("service_start_failed", f"Missing environment variable: {variable}")
                resolved[key] = os.environ[variable]
            else:
                resolved[key] = value
        return resolved


def builtin_service(project_root: Path | None = None) -> McpServiceSettings:
    root = project_root or Path(__file__).resolve().parents[1]
    if sys.platform == "win32":
        binary_name = "copy-myself-builtin-mcp.exe"
    else:
        binary_name = "copy-myself-builtin-mcp"
    override = os.getenv("COPY_MYSELF_BUILTIN_MCP_BIN", "").strip()
    if override:
        command = override
    elif getattr(sys, "frozen", False):
        executable = Path(sys.executable)
        candidates = [executable.with_name(name) for name in (binary_name, "CMappBuiltinMcp.exe", "CopyMyselfBuiltinMcp.exe")]
        existing = next((candidate for candidate in candidates if candidate.is_file()), None)
        command = str(existing or candidates[0])
    else:
        release = root / "rust" / "target" / "release" / binary_name
        debug = root / "rust" / "target" / "debug" / binary_name
        command = str(release if release.is_file() or not debug.is_file() else debug)
    return McpServiceSettings(
        service_id="builtin",
        name="CopyMyself Builtin",
        transport="stdio",
        command=command,
        args=(),
        env={"COPY_MYSELF_GENERATED_TOOLS_ROOT": str(root / "generated_tools")},
    )
