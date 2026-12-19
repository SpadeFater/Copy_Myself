from __future__ import annotations

from agent.messages import FINALIZE_SYSTEM_PROMPT, build_model_messages
from agent.state import ButlerState
from agent.trace import StepListener, append_step, make_step
from llm.base import ModelClient


def finalize_response(
    state: ButlerState,
    model_client: ModelClient | None = None,
    on_step: StepListener | None = None,
) -> ButlerState:
    if state.get("response"):
        return state
    iteration = state.get("iteration", 0)
    if state.get("error"):
        append_step(state, make_step("error", iteration=iteration, text=state["error"] or ""), on_step)
        state["response"] = f"Unable to complete the request: {state['error']}"
        return state

    messages = build_model_messages(state)
    messages.append({"role": "system", "content": FINALIZE_SYSTEM_PROMPT})
    if model_client is not None:
        try:
            text = model_client.complete(messages)
        except Exception:
            text = None
        if text:
            state["response"] = text
            append_step(state, make_step("final", iteration=iteration, text=text), on_step)
            return state

    last_result = state.get("tool_result")
    text = str(last_result) if last_result is not None else "I could not complete the request within the step limit."
    state["response"] = text
    append_step(state, make_step("final", iteration=iteration, text=text), on_step)
    return state


__all__ = ["finalize_response"]
