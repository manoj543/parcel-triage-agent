import os
import secrets
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from .agent import PlannerError, build_graph, groq_planner
from .records import ORDERS, assess

header = APIKeyHeader(name="X-Service-Key", auto_error=False)


@asynccontextmanager
async def lifespan(app):
    mode = os.getenv("PLANNER_MODE", "demo")
    key = os.getenv("SERVICE_API_KEY", "")
    if mode not in {"groq", "demo"}:
        raise RuntimeError("PLANNER_MODE must be demo or groq")
    if mode == "groq" and not (key and os.getenv("GROQ_API_KEY")):
        raise RuntimeError("Groq mode requires GROQ_API_KEY and SERVICE_API_KEY")
    choose = groq_planner(os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")) if mode == "groq" else None
    app.state.graph = build_graph(choose)
    app.state.mode = mode
    app.state.key = key
    yield


app = FastAPI(title="Parcel Triage", version="1.0.0", lifespan=lifespan)


class Case(BaseModel):
    order_id: str = Field(pattern=r"^HYD-[0-9]{4}$", examples=["HYD-1001"])


class Observation(BaseModel):
    source: str
    status: str


class Report(BaseModel):
    order_id: str
    mode: str
    finding: str
    owner: str
    next_action: str
    evidence: list[Observation]


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/docs")


@app.get("/healthz")
def health():
    return {"status": "ok", "planner": app.state.mode}


@app.post("/v1/investigations", response_model=Report)
async def investigate(case: Case, service_key: Annotated[str | None, Depends(header)]):
    key = app.state.key
    if key and not secrets.compare_digest((service_key or "").encode(), key.encode()):
        raise HTTPException(401, "Valid X-Service-Key required")
    if case.order_id not in ORDERS:
        raise HTTPException(404, "Unknown demo order")
    try:
        result = await app.state.graph.ainvoke({"order_id": case.order_id})
    except PlannerError as exc:
        raise HTTPException(503, str(exc)) from exc
    evidence = result["evidence"]
    finding, owner, action = assess(evidence)
    return Report(order_id=case.order_id, mode=app.state.mode, finding=finding,
                  owner=owner, next_action=action,
                  evidence=[Observation(source=s, status=v) for s, v in evidence.items()])
