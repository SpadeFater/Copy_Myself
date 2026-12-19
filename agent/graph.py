from __future__ import annotations

import asyncio

from langgraph.graph import END, StateGraph

from agent.dependencies import build_model_client, create_default_memory_store
from agent.memory_steps import load_memory_context, save_memory_context
from agent.react import agent_step, execute_tools, max_agent_steps
from agent.response import finalize_response
from agent.state import ButlerState
from agent.tool_execution import ToolExecutionCoordinator
from agent.trace import StepListener
from llm.base import ModelClient
from memory.base import MemoryStore


def _route_after_step(state: ButlerState) -> str:
    if state.get("response") is not None:
        return "save_memory"
    if state.get("pending_tool_calls"):
        return "execute_tools"
    return "finalize"


def _route_after_tools(state: ButlerState) -> str:
    if state.get("error"):
        return "finalize"
    if state.get("iteration", 0) >= max_agent_steps():
        return "finalize"
    return "agent_step"


def build_graph(
    memory: MemoryStore | None = None,
    coordinator: ToolExecutionCoordinator | None = None,
    model_client: ModelClient | None = None,
    checkpointer=None,
    on_step: StepListener | None = None,
):
    memory_store = memory or create_default_memory_store()
    tools = coordinator or ToolExecutionCoordinator()
    model = model_client if model_client is not None else build_model_client()
    graph = StateGraph(ButlerState)

    async def load_memory(state):
        return load_memory_context(state, memory_store)

    async def step(state):
        return await agent_step(state, model, tools, on_step)

    async def run_tools(state):
        return await execute_tools(state, tools, on_step)

    async def finalize(state):
        return await asyncio.to_thread(finalize_response, state, model, on_step)

    async def save_memory(state):
        return save_memory_context(state, memory_store)

    graph.add_node("load_memory", load_memory)
    graph.add_node("agent_step", step)
    graph.add_node("execute_tools", run_tools)
    graph.add_node("finalize", finalize)
    graph.add_node("save_memory", save_memory)
    graph.set_entry_point("load_memory")
    graph.add_edge("load_memory", "agent_step")
    graph.add_conditional_edges(
        "agent_step",
        _route_after_step,
        {"execute_tools": "execute_tools", "finalize": "finalize", "save_memory": "save_memory"},
    )
    graph.add_conditional_edges(
        "execute_tools",
        _route_after_tools,
        {"agent_step": "agent_step", "finalize": "finalize"},
    )
    graph.add_edge("finalize", "save_memory")
    graph.add_edge("save_memory", END)
    return graph.compile(checkpointer=checkpointer)
