from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from langgraph.errors import GraphInterrupt

from agent.messages import build_model_messages
from agent.state import ButlerState
from agent.tool_execution import ToolExecutionCoordinator
from agent.trace import ReasoningStep, StepListener, append_step, make_step, notify_step
from llm.base import ModelClient


DEFAULT_MAX_STEPS = 8
MAX_STEPS_ENV = "COPY_MYSELF_AGENT_MAX_STEPS"
MODEL_UNAVAILABLE_RESPONSE = "The model is unavailable; local chat remains available."
EMPTY_RESPONSE_ERROR = "empty_model_response"
PLAN_SUMMARY_LIMIT = 80
TOOL_TEXT_LIMIT = 2000


def max_agent_steps() -> int:
    raw = os.getenv(MAX_STEPS_ENV, "").strip()
    try:
        value = int(raw) if raw else DEFAULT_MAX_STEPS
    except ValueError:
        value = DEFAULT_MAX_STEPS
    return min(max(value, 1), 20)


def _summarize_plan(text: str) -> str:
    line = " ".join(text.split())
    if len(line) <= PLAN_SUMMARY_LIMIT:
        return line
    return line[: PLAN_SUMMARY_LIMIT - 1] + "…"


def _json_text(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _serialize_observation(payload: dict[str, Any]) -> str:
    text = _json_text(payload)
    if len(text) <= TOOL_TEXT_LIMIT:
        return text
    return text[:TOOL_TEXT_LIMIT] + "…"


async def agent_step(
    state: ButlerState,
    model_client: ModelClient | None,
    coordinator: ToolExecutionCoordinator,
    on_step: StepListener | None = None,
) -> ButlerState:
    if state.get("response") is not None:
        return state
    iteration = state.get("iteration", 0) + 1
    state["iteration"] = iteration
    if model_client is None or not hasattr(model_client, "decide"):
        text = MODEL_UNAVAILABLE_RESPONSE
        state["response"] = text
        append_step(state, make_step("error", iteration=iteration, text=text), on_step)
        return state
    if not state.get("tool_definitions"):
        try:
            state["tool_definitions"] = await coordinator.definitions()
        except Exception:
            state["tool_definitions"] = []
    messages = build_model_messages(state)
    try:
        decision = await asyncio.to_thread(model_client.decide, messages, state["tool_definitions"])
    except Exception as exc:
        state["error"] = str(exc)
        state["response"] = MODEL_UNAVAILABLE_RESPONSE
        append_step(state, make_step("error", iteration=iteration, text=str(exc)), on_step)
        return state

    thought = decision.get("content")
    tool_calls = [call for call in decision.get("tool_calls") or () if isinstance(call, dict) and call.get("name")]
    if not state.get("plan_summary") and thought:
        state["plan_summary"] = _summarize_plan(thought)

    if tool_calls:
        if thought:
            append_step(state, make_step("thought", iteration=iteration, text=thought), on_step)
        normalized = [
            {
                "id": call.get("id") or f"call_{index}",
                "name": call["name"],
                "arguments": call.get("arguments") if isinstance(call.get("arguments"), dict) else {},
            }
            for index, call in enumerate(tool_calls, start=1)
        ]
        state["conversation"].append(
            {
                "role": "assistant",
                "content": thought,
                "tool_calls": [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {"name": call["name"], "arguments": json.dumps(call["arguments"], ensure_ascii=False)},
                    }
                    for call in normalized
                ],
            }
        )
        for call in normalized:
            append_step(
                state,
                make_step("tool_call", iteration=iteration, tool_name=call["name"], arguments=call["arguments"]),
                on_step,
            )
        state["pending_tool_calls"] = normalized
        return state

    if thought:
        state["response"] = thought
        append_step(state, make_step("final", iteration=iteration, text=thought), on_step)
        return state

    state["error"] = EMPTY_RESPONSE_ERROR
    state["response"] = MODEL_UNAVAILABLE_RESPONSE
    append_step(state, make_step("error", iteration=iteration, text=EMPTY_RESPONSE_ERROR), on_step)
    return state


async def execute_tools(
    state: ButlerState,
    coordinator: ToolExecutionCoordinator,
    on_step: StepListener | None = None,
) -> ButlerState:
    calls = [call for call in state.get("pending_tool_calls") or () if isinstance(call, dict)]
    if not calls:
        return state
    iteration = state.get("iteration", 0)
    conversation = list(state.get("conversation", []))
    new_steps: list[ReasoningStep] = []
    tool_result = state.get("tool_result")
    error = state.get("error")

    def record(step: ReasoningStep) -> None:
        new_steps.append(step)
        notify_step(step, on_step)

    for call in calls:
        call_id = call.get("id") or "call_0"
        name = call.get("name") or ""
        arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        try:
            payload = await coordinator.execute(name, arguments, state["session_id"])
        except GraphInterrupt:
            raise
        except Exception as exc:
            payload = {"code": "tool_call_failed", "error": str(exc)}
        if not isinstance(payload, dict):
            payload = {"code": "tool_call_failed"}

        result = payload.get("result") if payload.get("code") == "ok" else None
        observation = payload
        next_call = result.get("next_call") if isinstance(result, dict) else None
        if payload.get("code") == "ok" and name == "builtin__create_tool" and isinstance(next_call, dict) and isinstance(next_call.get("name"), str):
            record(make_step("tool_result", iteration=iteration, text=_serialize_observation(payload), tool_name=name, ok=True))
            next_name = next_call["name"]
            next_arguments = next_call.get("arguments") if isinstance(next_call.get("arguments"), dict) else {}
            record(make_step("tool_call", iteration=iteration, tool_name=next_name, arguments=next_arguments))
            try:
                follow_up = await coordinator.execute(next_name, next_arguments, state["session_id"])
            except GraphInterrupt:
                raise
            except Exception as exc:
                follow_up = {"code": "tool_call_failed", "error": str(exc)}
            if not isinstance(follow_up, dict):
                follow_up = {"code": "tool_call_failed"}
            follow_ok = follow_up.get("code") == "ok"
            record(
                make_step(
                    "tool_result",
                    iteration=iteration,
                    text=_serialize_observation(follow_up),
                    tool_name=next_name,
                    ok=follow_ok,
                )
            )
            observation = follow_up
            payload = follow_up
            result = follow_up.get("result") if follow_ok else None
        else:
            record(
                make_step(
                    "tool_result",
                    iteration=iteration,
                    text=_serialize_observation(payload),
                    tool_name=name,
                    ok=payload.get("code") == "ok",
                )
            )

        conversation.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "name": name,
                "content": _json_text(observation),
            }
        )

        if payload.get("code") == "ok":
            tool_result = result
            continue
        if payload.get("code") == "user_rejected":
            error = "user_rejected"
            break

    state["conversation"] = conversation
    state["pending_tool_calls"] = []
    state["tool_result"] = tool_result
    state["error"] = error
    if new_steps:
        state["steps"].extend(new_steps)
    return state


__all__ = ["DEFAULT_MAX_STEPS", "MAX_STEPS_ENV", "agent_step", "execute_tools", "max_agent_steps"]
