from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent.dependencies import create_default_memory_store
from agent.trace import ReasoningStep
from memory.base import MemoryStore


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True)
class RunSummary:
    message: str
    response: str
    plan_summary: str
    stage_label: str
    tool_result: dict[str, Any] | None
    memory_context: list[str]
    steps: list[ReasoningStep]


@dataclass
class WorkbenchViewModel:
    memory: MemoryStore = field(default_factory=create_default_memory_store)
    messages: list[ChatMessage] = field(default_factory=list)
    latest_run: RunSummary | None = None

    def __post_init__(self) -> None:
        if not self.messages:
            self.messages.append(
                ChatMessage(
                    role="assistant",
                    content="Copy_Myself personal butler is ready.",
                )
            )
