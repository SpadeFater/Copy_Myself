from __future__ import annotations

from typing import Any, Protocol, TypedDict


class ChatMessage(TypedDict, total=False):
    role: str
    content: str | None
    tool_calls: list[dict[str, Any]]
    tool_call_id: str
    name: str


class ToolCallRequest(TypedDict):
    id: str
    name: str
    arguments: dict[str, Any]


class ToolDecision(TypedDict):
    content: str | None
    tool_calls: list[ToolCallRequest]


class ModelClient(Protocol):
    def complete(self, messages: list[ChatMessage]) -> str:
        """Return assistant text for the provided message list."""


class EmbeddingClient(Protocol):
    model_key: str

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text."""


class ToolCallingModelClient(ModelClient, Protocol):
    def decide(self, messages: list[ChatMessage], tools: list[dict[str, Any]]) -> ToolDecision:
        """Return model text plus zero or more tool calls for one ReAct step."""
