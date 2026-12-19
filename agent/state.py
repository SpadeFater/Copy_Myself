from __future__ import annotations

from typing import Any, TypedDict

from agent.trace import ReasoningStep


class ButlerState(TypedDict):
    """Shared state passed between LangGraph nodes."""

    user_input: str
    skill_context: str
    session_id: str
    memory_context: list[str]
    conversation: list[dict[str, Any]]
    pending_tool_calls: list[dict[str, Any]]
    steps: list[ReasoningStep]
    iteration: int
    plan_summary: str
    tool_result: dict[str, Any] | None
    tool_definitions: list[dict[str, Any]]
    response: str | None
    error: str | None


def create_initial_state(user_input: str, session_id: str = "default", *, skill_context: str = "") -> ButlerState:
    return {
        "user_input": user_input,
        "skill_context": skill_context,
        "session_id": session_id,
        "memory_context": [],
        "conversation": [],
        "pending_tool_calls": [],
        "steps": [],
        "iteration": 0,
        "plan_summary": "",
        "tool_result": None,
        "tool_definitions": [],
        "response": None,
        "error": None,
    }
