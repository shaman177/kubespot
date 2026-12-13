"""Node Lab service: create nodes, submit workloads, watch the allocation.

Run it next to the dashboard:

    uvicorn node_service:app --port 8100

The service keeps a small capacity model in ``lab_state.json`` (override with
``KUBESOPT_LAB_STATE``) and allocates replicas with the same filters and score
as ``scheduler.py``. It also exposes an SSE stream so a terminal can follow the
allocation live.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Any

import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from config import settings
from simulation import Simulator, format_event, momentum_prediction

app = FastAPI(title="KubeSopt Node Lab", version="1.0.0")

simulator = Simulator(settings.lab_state_path, predictor=None)

_ml_cache: dict[str, Any] = {"checked": 0.0, "usable": False}


def ml_predictor(metrics: dict[str, float]) -> tuple[float, str]:
    """Use the trained model when it is reachable, otherwise momentum."""
    now = time.monotonic()
    if now - _ml_cache["checked"] > 20:
        try:
            response = requests.get(
                settings.ml_service_url.replace("/predict", "/health"), timeout=2
            )
            _ml_cache["usable"] = response.status_code == 200
        except requests.RequestException:
            _ml_cache["usable"] = False
        _ml_cache["checked"] = now

    if not _ml_cache["usable"]:
        return momentum_prediction(metrics)

    try:
        response = requests.post(
            settings.ml_service_url,
            json={
                "node_name": "node-lab",
                "cpu_now": metrics["cpu_now"],
                "cpu_1m_ago": metrics["cpu_1m_ago"],
                "cpu_5m_avg": metrics["cpu_5m_avg"],
                "ram_avail_mb": metrics["ram_avail_mb"],
                "pod_count": int(metrics["pod_count"]),
            },
            timeout=min(settings.http_timeout, 3),
        )
        response.raise_for_status()
        return float(response.json()["predicted_cpu_5m"]), "ml"
    except (requests.RequestException, KeyError, TypeError, ValueError):
        _ml_cache["usable"] = False
        return momentum_prediction(metrics)


simulator.predictor = ml_predictor


class TaintIn(BaseModel):
    key: str
    value: str | None = None
    effect: str = "NoSchedule"


class TolerationIn(BaseModel):
    key: str | None = None
    operator: str = "Equal"
    value: str | None = None
    effect: str | None = None


class NodeIn(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    cpu_cores: float = Field(gt=0, le=512)
    memory_mb: float = Field(gt=0, le=4_194_304)
    labels: dict[str, str] = Field(default_factory=dict)
    taints: list[TaintIn] = Field(default_factory=list)
    idle_cpu: float = Field(default=5.0, ge=0, le=100)


class CordonIn(BaseModel):
    cordon: bool = True


class WorkloadIn(BaseModel):
    name: str = Field(default="", max_length=63)
    cpu_cores: float = Field(gt=0, le=512)
    memory_mb: float = Field(gt=0, le=4_194_304)
    replicas: int = Field(default=1, ge=1, le=50)
    labels: dict[str, str] = Field(default_factory=dict)
    tolerations: list[TolerationIn] = Field(default_factory=list)
    node_selector: dict[str, str] = Field(default_factory=dict)


def _snapshot() -> dict:
    data = simulator.snapshot()
    data["ml_service"] = {
        "url": settings.ml_service_url,
        "usable": bool(_ml_cache["usable"]),
    }
    return data


@app.get("/health")
def health() -> dict:
    summary = simulator.snapshot()["summary"]
    return {
        "status": "healthy",
        "nodes": summary["nodes"],
        "workloads": summary["workloads"],
        "pending_replicas": summary["pending_replicas"],
        "ml": bool(_ml_cache["usable"]),
        "state_path": str(simulator.path),
    }


@app.get("/state")
def state() -> dict:
    return _snapshot()


@app.get("/nodes")
def list_nodes() -> dict:
    return {"nodes": simulator.nodes()}


@app.post("/nodes", status_code=201)
def create_node(payload: NodeIn) -> dict:
    try:
        node = simulator.add_node(
            name=payload.name,
            cpu_cores=payload.cpu_cores,
            memory_mb=payload.memory_mb,
            labels=payload.labels,
            taints=[taint.model_dump() for taint in payload.taints],
            idle_cpu=payload.idle_cpu,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"node": node}


@app.delete("/nodes/{name}")
def delete_node(name: str) -> dict:
    if not simulator.remove_node(name):
        raise HTTPException(status_code=404, detail=f"node {name!r} not found")
    return {"deleted": name}


@app.post("/nodes/{name}/cordon")
def cordon_node(name: str, payload: CordonIn) -> dict:
    try:
        node = simulator.set_cordon(name, payload.cordon)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"node {name!r} not found") from exc
    return {"node": node}


@app.post("/workloads", status_code=201)
def create_workload(payload: WorkloadIn) -> dict:
    try:
        workload = simulator.submit(
            name=payload.name,
            cpu_cores=payload.cpu_cores,
            memory_mb=payload.memory_mb,
            replicas=payload.replicas,
            labels=payload.labels,
            tolerations=[toleration.model_dump() for toleration in payload.tolerations],
            node_selector=payload.node_selector,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workload": workload}


@app.get("/workloads")
def list_workloads() -> dict:
    return {"workloads": simulator.workloads()}


@app.delete("/workloads/{workload_id}")
def delete_workload(workload_id: str) -> dict:
    if not simulator.delete_workload(workload_id):
        raise HTTPException(
            status_code=404, detail=f"workload {workload_id!r} not found"
        )
    return {"deleted": workload_id}


@app.post("/rebalance")
def rebalance() -> dict:
    return {"placed": simulator.rebalance()}


@app.post("/reset")
def reset() -> dict:
    simulator.reset()
    return {"status": "reset"}


@app.get("/events")
def events(since: int = 0) -> dict:
    return {"events": simulator.events_since(since)}


@app.get("/stream")
def stream(request: Request, since: int = 0) -> StreamingResponse:
    """Server-sent events: one ``data:`` line per lab event."""

    def generate() -> Iterator[str]:
        cursor = int(since)
        idle = 0
        while True:
            if request.is_disconnected():
                break
            batch = simulator.events_since(cursor)
            if batch:
                cursor = int(batch[-1]["id"])
                idle = 0
                for event in batch:
                    payload = json.dumps(event, ensure_ascii=False)
                    yield f"id: {event['id']}\ndata: {payload}\n\n"
            else:
                idle += 1
                if idle % 15 == 0:
                    yield ": keepalive\n\n"
            time.sleep(1)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/terminal")
def terminal(limit: int = 60) -> dict:
    """Pre-formatted lines for the dashboard terminal pane."""
    events = simulator.state["events"][-max(1, limit):]
    return {
        "lines": [format_event(event) for event in events],
        "last_id": events[-1]["id"] if events else 0,
    }


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=settings.lab_port)


if __name__ == "__main__":
    main()
