from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal

from agent.dependencies import create_default_memory_store
from agent.runner import AgentRunner
from agent.tool_execution import PendingApproval, ToolExecutionCoordinator
from agent.trace import ReasoningStep, StepListener
from llm.base import ModelClient
from memory.base import MemoryStore


@dataclass(frozen=True)
class ChatRunResult:
    message: str
    response: str
    plan_summary: str
    tool_result: dict[str, Any] | None
    memory_context: list[str]
    steps: list[ReasoningStep]
    status: Literal["completed", "pending_approval", "failed"] = "completed"
    pending_approval: PendingApproval | None = None


class ChatService:
    def __init__(
        self,
        memory: MemoryStore | None = None,
        coordinator: ToolExecutionCoordinator | None = None,
        model_client: ModelClient | None = None,
        on_step: StepListener | None = None,
    ) -> None:
        self.runner = AgentRunner(memory or create_default_memory_store(), coordinator, model_client, on_step=on_step)
        self._pending_sessions: dict[str, str] = {}

    async def achat(self, message: str, session_id: str = "default", skill_context: str = "") -> ChatRunResult:
        return self._result(message, await self.runner.arun_state(message, session_id, skill_context), session_id)

    async def achat_with_approval(
        self,
        message: str,
        session_id: str = "default",
        skill_context: str = "",
        on_approval: Callable[[PendingApproval], bool | Awaitable[bool]] | None = None,
    ) -> ChatRunResult:
        result = await self.achat(message, session_id, skill_context)
        while on_approval is not None and result.status == "pending_approval" and result.pending_approval is not None:
            decision = on_approval(result.pending_approval)
            if inspect.isawaitable(decision):
                decision = await decision
            result = await self.resume(result.pending_approval.approval_id, bool(decision), session_id)
        return result

    async def resume(self, approval_id: str, approved: bool, session_id: str) -> ChatRunResult:
        if self._pending_sessions.get(approval_id) != session_id:
            return self.failed_result("approval_session_mismatch")
        del self._pending_sessions[approval_id]
        return self._result("", await self.runner.resume_state(approved, session_id), session_id)

    def _result(self, message: str, state: dict[str, Any], session_id: str) -> ChatRunResult:
        interrupts = state.get("__interrupt__", ())
        pending = PendingApproval(**interrupts[0].value) if interrupts else None
        if pending:
            self._pending_sessions[pending.approval_id] = session_id
        result = state.get("tool_result")
        status = "pending_approval" if pending else ("failed" if state.get("error") else "completed")
        return ChatRunResult(
            message,
            state.get("response") or "",
            state.get("plan_summary") or "",
            result,
            state.get("memory_context", []),
            list(state.get("steps", [])),
            status,
            pending,
        )

    @staticmethod
    def failed_result(code: str) -> ChatRunResult:
        return ChatRunResult("", code, "", None, [], [], "failed")


__all__ = ["ChatRunResult", "ChatService"]
