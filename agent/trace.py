from __future__ import annotations

from typing import Any, Callable, Literal, TypedDict


StepKind = Literal["thought", "tool_call", "tool_result", "final", "error"]
StepListener = Callable[[dict[str, Any]], None]


class ReasoningStep(TypedDict):
    iteration: int
    kind: StepKind
    text: str
    tool_name: str | None
    arguments: dict[str, Any] | None
    ok: bool | None


def make_step(
    kind: StepKind,
    *,
    iteration: int = 0,
    text: str = "",
    tool_name: str | None = None,
    arguments: dict[str, Any] | None = None,
    ok: bool | None = None,
) -> ReasoningStep:
    return {
        "iteration": iteration,
        "kind": kind,
        "text": text,
        "tool_name": tool_name,
        "arguments": arguments,
        "ok": ok,
    }


def append_step(state: dict[str, Any], step: ReasoningStep, on_step: StepListener | None = None) -> None:
    state.setdefault("steps", []).append(step)
    notify_step(step, on_step)


def notify_step(step: ReasoningStep, on_step: StepListener | None = None) -> None:
    if on_step is None:
        return
    try:
        on_step(dict(step))
    except Exception:
        pass


__all__ = ["ReasoningStep", "StepKind", "StepListener", "append_step", "make_step", "notify_step"]
