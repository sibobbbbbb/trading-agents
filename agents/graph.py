from langgraph.graph import StateGraph, END, START

from agents.state import AgentState, RiskDecisionStatus
from agents.nodes import (
    ta_node, sentiment_node, reasoning_node,
    risk_gate_node, log_node, state_store_node,
)


def _route_risk(state: AgentState) -> str:
    if state.risk_decision and state.risk_decision.status == RiskDecisionStatus.APPROVE:
        return "executor"
    return "log"


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("ta", ta_node)
    g.add_node("sentiment", sentiment_node)
    g.add_node("reasoning", reasoning_node)
    g.add_node("risk_gate", risk_gate_node)
    g.add_node("log", log_node)
    g.add_node("state_store", state_store_node)

    g.add_edge(START, "ta")
    g.add_edge(START, "sentiment")
    g.add_edge("ta", "reasoning")
    g.add_edge("sentiment", "reasoning")
    g.add_edge("reasoning", "risk_gate")
    g.add_conditional_edges("risk_gate", _route_risk, {"executor": "log", "log": "log"})
    g.add_edge("log", "state_store")
    g.add_edge("state_store", END)
    return g.compile()
