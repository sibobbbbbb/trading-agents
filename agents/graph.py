from langgraph.graph import END, START, StateGraph

from agents.nodes import log_node, risk_gate_node, signal_node
from agents.state import AgentState


def build_graph():
    """signal -> risk_gate -> log (TASK_REPO_CLEANUP.md §3). Execution is NOT a
    graph node: main.py acts on the risk decision so the LLM-era invariant holds
    structurally — nothing inside the graph can place an order."""
    g = StateGraph(AgentState)
    g.add_node("signal", signal_node)
    g.add_node("risk_gate", risk_gate_node)
    g.add_node("log", log_node)

    g.add_edge(START, "signal")
    g.add_edge("signal", "risk_gate")
    g.add_edge("risk_gate", "log")
    g.add_edge("log", END)
    return g.compile()
