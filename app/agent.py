import json
import logging
from typing import Literal, TypedDict

from groq import APIConnectionError, APIStatusError, APITimeoutError
from langchain_core.exceptions import OutputParserException
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ValidationError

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


def groq_error(exc):
    if isinstance(exc, APITimeoutError):
        return "Groq timed out. Retry the investigation."
    if isinstance(exc, APIConnectionError):
        return "Connection to Groq failed. Check outbound connectivity from Render."
    if isinstance(exc, APIStatusError):
        status = exc.status_code
        body = exc.body if isinstance(exc.body, dict) else {}
        error = body.get("error", body)
        code = error.get("code") if isinstance(error, dict) else None
        remedies = {
            401: "Check GROQ_API_KEY in Render and redeploy.",
            403: "Check Groq project and model permissions.",
            404: "Check GROQ_MODEL against the models available to your Groq project.",
            429: "Check your Groq project limits and retry after the limit resets.",
        }
        if code in ("model_decommissioned", "model_not_found"):
            remedy = f"{code}. Select an available Groq model and update GROQ_MODEL."
        elif status >= 500 or status == 498:
            remedy = "Provider unavailable. Retry later."
        else:
            remedy = remedies.get(status, "Check the Groq project request logs for the rejected request.")
        return f"Groq HTTP {status}. {remedy}"
    if isinstance(exc, (OutputParserException, ValidationError)):
        return "Groq returned an invalid planner response. Retry the investigation."
    return "Groq integration failed. Inspect the exception type in the Render logs."


def demo_choice(evidence, options):
    if "finish" in options:
        return "finish"
    preferred = "warehouse" if evidence["order"] == "processing" else "carrier"
    return preferred if preferred in options else options[0]


def groq_planner(model_name):
    from langchain_groq import ChatGroq

    model = ChatGroq(model=model_name, temperature=0, timeout=12, max_retries=0)
    router = model.with_structured_output(Choice, method="json_mode")

    async def choose(evidence, options):
        try:
            reply = await router.ainvoke([
                ("system", "Investigate an overdue parcel. Choose one allowed action. "
                 "For dispatched parcels prefer carrier scans. For processing orders prefer "
                 "warehouse records. Finish once a delay or delivery is documented. "
                 'If evidence is unclear, consult the remaining source. Return only a JSON object '
                 'with one field named "action" containing one allowed action string.'),
                ("human", json.dumps({"observations": evidence, "allowed_actions": options})),
            ])
        except Exception as exc:
            detail = groq_error(exc)
            logging.getLogger(__name__).warning("Planner failure (%s): %s", type(exc).__name__, detail)
            raise PlannerError(detail) from exc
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
