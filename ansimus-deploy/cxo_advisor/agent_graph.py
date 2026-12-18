"""
LangGraph orchestration for the chat agent.

Why this exists: chat() had grown into a hand-rolled state machine —
a pending-clarification dict checked at the top, a for-loop standing in for
the tool-calling cycle, a side-channel dict (chart_sink) smuggled through
call signatures to get data out of a nested loop, forced-tool-choice logic
for one call only, and manual bookkeeping (committed/revision/rounds) — all
inside one function. That's exactly the shape of problem LangGraph exists
for: a graph of nodes with explicit conditional edges reads as what it is,
instead of as nested state flags. Bolting a whole new subsystem (MAGMA
memory retrieval, below) onto the old version would have meant one more
concern threaded through the same function; as a graph, it's one more node.

Graph shape:

    START -> check_clarification --clarify--> END
                    |
                 continue
                    v
             prepare_context (MAGMA retrieval + system/user messages)
                    v
              call_model <------------------+
                 |     |                    |
              no tools  tool_calls          |
                 |         v                |
                 |      run_tools ----------+
                 v
             finalize (writes memory, syncs SQL history) -> END

Dependencies (Groq client, tool dispatch, the ambiguity checker, etc.) are
injected via AgentDeps rather than imported directly, so this module has no
circular dependency on main.py and stays independently testable.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, TypedDict

from langgraph.graph import StateGraph, START, END

from magma_memory import WorkspaceMemory


@dataclass
class AgentDeps:
    groq_client: Any
    model: str
    tools: list
    dispatch_tool: Callable[..., str]           # (name, args, workspace_id, chart_sink) -> str
    system_prompt: str
    ambiguity_check: Callable[[str, str], dict]  # (message, history_text) -> {ambiguous, ...}
    get_history: Optional[Callable[[str], Any]]  # (session_id) -> langchain history obj | None
    csv_metadata: Callable[[], dict]
    rule_context: Callable[[str, int], str]
    wants_projection: Callable[[str], bool]
    pending_clarifications: Dict[str, dict]
    get_memory: Callable[[str], WorkspaceMemory]  # (workspace_id) -> WorkspaceMemory
    consolidate_llm_infer: Callable[[str, List[dict]], List[dict]]
    entity_vocab_extractor: Callable[[str], List[str]]  # (text) -> known entity strings
    max_history: int = 12
    max_rounds: int = 8
    # (message) -> name of the tool the first round must call, or None. Replaces the single hard-wired
    # 'run_causal_pipeline' so a projection question about an ingested business can use its own model.
    forced_tool: Optional[Callable[[str], Optional[str]]] = None


class AgentState(TypedDict, total=False):
    workspace_id: str
    session_id: str
    user_message: str
    effective_message: str
    messages: List[dict]
    pending_tool_calls: List[dict]
    rounds: int
    done: bool
    final_reply: Optional[str]
    clarification_needed: bool
    options: List[str]
    reason: str
    committed: bool
    revision: Optional[int]
    chart: Optional[dict]
    memory_context: str
    retrieved_ids: List[str]
    intent: str
    background_tasks: Any  # a FastAPI BackgroundTasks instance, or None
    user_node_id: Optional[str]
    tool_trace: List[dict]   # every tool call this turn: name, arguments, result (for a structured answer)


def build_agent_graph(deps: AgentDeps):
    def check_clarification(state: AgentState) -> dict:
        session_id = state["session_id"]
        message = state["user_message"]
        pending = deps.pending_clarifications.pop(session_id, None)
        if pending:
            return {"effective_message": f"{pending['original_message']} [User clarified: {message}]"}

        history = deps.get_history(session_id) if deps.get_history else None
        hist_msgs = history.messages[-deps.max_history:] if history else []
        hist_text = " ".join(m.content for m in hist_msgs if getattr(m, "content", None))
        check = deps.ambiguity_check(message, hist_text)
        if check.get("ambiguous"):
            deps.pending_clarifications[session_id] = {"original_message": message, "reason": check.get("reason", "")}
            if history:
                history.add_user_message(message)
                history.add_ai_message(check["clarification_question"])
            return {
                "final_reply": check["clarification_question"], "clarification_needed": True,
                "options": check.get("options", []), "reason": check.get("reason", ""), "done": True,
            }
        return {"effective_message": message}

    def route_after_clarification(state: AgentState) -> str:
        return "clarified" if state.get("clarification_needed") else "continue"

    def prepare_context(state: AgentState) -> dict:
        workspace_id, effective_message = state["workspace_id"], state["effective_message"]

        # ── MAGMA retrieval (Sec 3.3) — replaces flat "last N chat turns" ──
        memory = deps.get_memory(workspace_id)
        mem_context, retrieved_ids, intent = memory.retrieve(effective_message)

        history = deps.get_history(state["session_id"]) if deps.get_history else None
        hist_msgs = history.messages[-deps.max_history:] if history else []

        csv_meta = deps.csv_metadata()
        rule_ctx = deps.rule_context(effective_message, 6)
        sys_content = deps.system_prompt
        if rule_ctx:
            sys_content += f"\n\n{rule_ctx}\nThe guidelines above are BINDING."
        sys_content += f"\n\nAvailable SQL tables: {[v['table_name'] for v in csv_meta.values()]}"
        if mem_context:
            sys_content += (
                "\n\nRELEVANT MEMORY (retrieved via multi-graph traversal, most relevant first — "
                "each line is <t:timestamp> fact <ref:id>; cite these facts rather than guessing, "
                "and if something isn't in this list, say you don't have a record of it):\n" + mem_context
            )

        messages = [{"role": "system", "content": sys_content}]
        for m in hist_msgs:
            messages.append({"role": "user" if m.type == "human" else "assistant", "content": m.content})
        messages.append({"role": "user", "content": effective_message})

        user_node_id = memory.add_event(
            "chat_user", effective_message,
            attributes={"workspace_id": workspace_id},
            entities=deps.entity_vocab_extractor(effective_message),
        )

        return {
            "messages": messages, "memory_context": mem_context, "retrieved_ids": retrieved_ids,
            "intent": intent, "rounds": 0, "committed": False, "revision": None, "chart": None,
            "user_node_id": user_node_id, "tool_trace": [],
        }

    def call_model(state: AgentState) -> dict:
        messages = list(state["messages"])
        tool_choice = "auto"
        forced = (deps.forced_tool(state["effective_message"]) if deps.forced_tool
                  else ("run_causal_pipeline" if deps.wants_projection(state["effective_message"]) else None))
        if state["rounds"] == 0 and forced:
            # Force a real model on the first round rather than letting the LLM hand-compute a
            # plausible-looking (and ungrounded) curve.
            tool_choice = {"type": "function", "function": {"name": forced}}

        resp = deps.groq_client.chat.completions.create(
            model=deps.model, messages=messages, tools=deps.tools, tool_choice=tool_choice,
            temperature=0.1, max_tokens=2048)
        msg_obj = resp.choices[0].message

        if not msg_obj.tool_calls:
            return {"final_reply": msg_obj.content or "", "done": True, "rounds": state["rounds"] + 1}

        messages.append({"role": "assistant", "content": msg_obj.content or "",
                          "tool_calls": [tc.model_dump() for tc in msg_obj.tool_calls]})
        pending_calls = [{"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
                          for tc in msg_obj.tool_calls]
        return {"messages": messages, "pending_tool_calls": pending_calls, "rounds": state["rounds"] + 1}

    def route_after_model(state: AgentState) -> str:
        if state.get("done"):
            return "finalize"
        if state["rounds"] >= deps.max_rounds:
            return "finalize"
        return "tools"

    def run_tools(state: AgentState) -> dict:
        messages = list(state["messages"])
        chart_sink: Dict[str, Any] = {}
        committed, revision = state.get("committed", False), state.get("revision")
        trace = list(state.get("tool_trace", []))

        for call in state.get("pending_tool_calls", []):
            try:
                fn_args = json.loads(call["arguments"])
            except Exception:
                fn_args = {}
            result = deps.dispatch_tool(call["name"], fn_args, state["workspace_id"], chart_sink)
            trace.append({"tool": call["name"], "args": fn_args, "result": str(result)[:3000]})
            if call["name"] == "apply_decision":
                try:
                    parsed = json.loads(result)
                    if parsed.get("status") == "applied":
                        committed, revision = True, parsed.get("revision")
                        # NOTE: the ground-truth causal memory edge (decision -> observed
                        # outcome) is written inside push_decision() itself, not here —
                        # that function is the one place every decision entry point
                        # (this tool, the /workspace/{wid}/decision REST endpoint, and
                        # the frontend's regex-parsed path) converges, so it's the right
                        # place for it. Nothing further to do here.
                except Exception:
                    pass
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": str(result)[:2500]})

        update: Dict[str, Any] = {"messages": messages, "pending_tool_calls": [], "committed": committed, "revision": revision, "tool_trace": trace}
        if "quarterly_projection" in chart_sink:
            update["chart"] = chart_sink["quarterly_projection"]
        return update

    def finalize(state: AgentState) -> dict:
        final_reply = state.get("final_reply") or "Analysis complete. Ask a follow-up to go deeper."

        history = deps.get_history(state["session_id"]) if deps.get_history else None
        if history:
            history.add_user_message(state["user_message"])
            history.add_ai_message(final_reply)

        # ── Fast Path write (Sec 3.4, Algorithm 2): sync, no LLM ──────────
        memory = deps.get_memory(state["workspace_id"])
        assistant_node_id = memory.add_event(
            "chat_assistant", final_reply,
            attributes={"workspace_id": state["workspace_id"], "intent": state.get("intent", "WHAT")},
            entities=deps.entity_vocab_extractor(final_reply),
        )
        user_node_id = state.get("user_node_id")
        if user_node_id:
            memory.add_causal_edge(user_node_id, assistant_node_id, weight=0.5, source="ground_truth")

        # ── Slow Path (Sec 3.4, Algorithm 3): async, LLM-inferred ─────────
        bg = state.get("background_tasks")
        if bg is not None:
            bg.add_task(memory.consolidate_node, user_node_id, deps.consolidate_llm_infer)
            bg.add_task(memory.consolidate_node, assistant_node_id, deps.consolidate_llm_infer)

        return {"final_reply": final_reply}

    graph = StateGraph(AgentState)
    graph.add_node("check_clarification", check_clarification)
    graph.add_node("prepare_context", prepare_context)
    graph.add_node("call_model", call_model)
    graph.add_node("run_tools", run_tools)
    graph.add_node("finalize", finalize)

    graph.add_edge(START, "check_clarification")
    graph.add_conditional_edges("check_clarification", route_after_clarification,
                                 {"clarified": END, "continue": "prepare_context"})
    graph.add_edge("prepare_context", "call_model")
    graph.add_conditional_edges("call_model", route_after_model, {"tools": "run_tools", "finalize": "finalize"})
    graph.add_edge("run_tools", "call_model")
    graph.add_edge("finalize", END)

    return graph.compile()
