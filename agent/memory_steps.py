from __future__ import annotations

from agent.state import ButlerState
from memory.base import MemoryStore


def load_memory_context(state: ButlerState, memory: MemoryStore) -> ButlerState:
    if hasattr(memory, "retrieve_context"):
        context = memory.retrieve_context(state["user_input"], limit=5)
        state["memory_context"] = [context] if context else []
    else:
        state["memory_context"] = memory.search(state["user_input"], limit=5)
    return state


def save_memory_context(state: ButlerState, memory: MemoryStore) -> ButlerState:
    if state.get("response"):
        if hasattr(memory, "save_exchange"):
            memory.save_exchange(
                state["user_input"],
                state["response"] or "",
                session=state.get("session_id"),
                source="agent",
            )
        else:
            memory.save("user", state["user_input"])
            memory.save("assistant", state["response"] or "")
    return state


__all__ = ["load_memory_context", "save_memory_context"]
