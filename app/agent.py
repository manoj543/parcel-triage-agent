import json
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from .records import ORDERS, SOURCES, assess


class State(TypedDict):
    order_id: str
    evidence: dict[str, str]
    action: str


class Choice(BaseModel):
    """Select the next evidence source or finish the investigation."""
    action: Literal["carrier", "warehouse", "finish"]


class PlannerError(Exception):
    pass


def demo_choice(evidence, options):
    if "finish" in options:
        return "finish"
    preferred = "warehouse" if evidence["order"] == "processing" else "carrier"
    return preferred if preferred in options else options[0]


def groq_planner(model_name):
    from langchain_groq import ChatGroq

    model = ChatGroq(model=model_name, temperature=0, timeout=12, max_retries=0)
    router = model.with_structured_output(Choice, method="function_calling")

    async def choose(evidence, options):
        try:
            reply = await router.ainvoke([
                ("system", "Investigate an overdue parcel. Choose one allowed action. "
                 "For dispatched parcels prefer carrier scans. For processing orders prefer "
                 "warehouse records. Finish once a delay or delivery is documented. "
                 "If evidence is unclear, consult the remaining source."),
                ("human", json.dumps({"observations": evidence, "allowed_actions": options})),
            ])
        except Exception as exc:
            raise PlannerError("Groq request failed. Check model, key, quota and connectivity.") from exc
        if reply is None or reply.action not in options:
            raise PlannerError("Groq returned an unavailable action. Retry the investigation.")
        return reply.action

    return choose


def build_graph(choose=None):
    def load_order(state):
        return {"evidence": {"order": ORDERS[state["order_id"]]}}

    async def plan(state):
        evidence = state["evidence"]
        options = [source for source in SOURCES if source not in evidence]
        if assess(evidence):
            options.append("finish")
        if len(options) == 1:
            action = options[0]
        elif choose is None:
            action = demo_choice(evidence, options)
        else:
            action = await choose(evidence, options)
        return {"action": action}

    def lookup(state):
        source = state["action"]
        value = SOURCES[source][state["order_id"]]
        return {"evidence": {**state["evidence"], source: value}}

    graph = StateGraph(State)
    graph.add_node("order", load_order)
    graph.add_node("plan", plan)
    graph.add_node("lookup", lookup)
    graph.add_edge(START, "order")
    graph.add_edge("order", "plan")
    graph.add_conditional_edges("plan", lambda s: s["action"],
                                {"finish": END, "warehouse": "lookup", "carrier": "lookup"})
    graph.add_edge("lookup", "plan")
    return graph.compile()
