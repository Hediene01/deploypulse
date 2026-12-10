import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel

# Student ID, shown in logs and on the dashboard as evidence.
OWNER = os.getenv("OWNER", "not-set")


# --- Structured logs: one JSON object per line on stdout -------------------


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "owner": OWNER,
            "message": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
logger = logging.getLogger("deploypulse")
logger.setLevel(logging.INFO)
logger.handlers = [handler]
# Our middleware already logs each request as JSON.
logging.getLogger("uvicorn.access").disabled = True


# --- Metrics ---------------------------------------------------------------

HTTP_REQUESTS = Counter(
    "deploypulse_http_requests_total",
    "HTTP requests handled",
    ["method", "route", "status"],
)
HTTP_DURATION = Histogram(
    "deploypulse_http_request_duration_seconds",
    "Time spent handling an HTTP request",
    ["method", "route"],
)
DEPLOYMENTS = Counter(
    "deploypulse_deployments_total",
    "Deployments recorded, by result",
    ["status"],
)
Gauge("deploypulse_app_info", "Information about this instance", ["owner"]).labels(OWNER).set(1)

KNOWN_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
# Create these series at 0. Otherwise a short burst between two scrapes would
# first appear at its final value and increase() would report nothing.
for result in ("success", "failed"):
    DEPLOYMENTS.labels(status=result)
for code in ("201", "422"):
    HTTP_REQUESTS.labels("POST", "/deployments", code)


# --- Application -----------------------------------------------------------

app = FastAPI(title="DeployPulse")
deployments = []  # in-memory: data is lost when the app restarts


class DeploymentIn(BaseModel):
    service: str
    version: str
    status: Literal["success", "failed"]


@app.middleware("http")
async def observe_request(request: Request, call_next):
    started = time.perf_counter()
    error = None
    try:
        response = await call_next(request)
    except Exception as exc:
        error = exc
        response = JSONResponse({"detail": "Internal Server Error"}, status_code=500)
    duration = time.perf_counter() - started

    # Use the route template, not the raw URL, so unknown URLs cannot create
    # an unlimited number of metric series. Same idea for made-up methods.
    route = getattr(request.scope.get("route"), "path", "unmatched")
    method = request.method if request.method in KNOWN_METHODS else "OTHER"
    status = response.status_code
    if route != "/metrics":
        HTTP_REQUESTS.labels(method, route, str(status)).inc()
        HTTP_DURATION.labels(method, route).observe(duration)

    # Successful health checks and scrapes repeat every few seconds: skip them.
    if status >= 400 or route not in ("/health", "/metrics"):
        if status >= 500:
            level = logging.ERROR
        elif status >= 400:
            level = logging.WARNING
        else:
            level = logging.INFO
        logger.log(
            level,
            "request completed",
            exc_info=error,
            extra={
                "fields": {
                    "method": request.method,
                    "route": route,
                    "status": status,
                    "duration_ms": round(duration * 1000, 2),
                }
            },
        )
    return response


# The endpoints are "async" and never await, so requests cannot interleave
# while the list is being read or changed.


@app.post("/deployments", status_code=201)
async def add_deployment(deployment: DeploymentIn):
    item = {
        "id": len(deployments) + 1,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        **deployment.model_dump(),
    }
    deployments.append(item)
    DEPLOYMENTS.labels(status=deployment.status).inc()
    failed = deployment.status == "failed"
    logger.log(
        logging.ERROR if failed else logging.INFO,
        "deployment failed" if failed else "deployment succeeded",
        extra={"fields": {"deployment_id": item["id"], **deployment.model_dump()}},
    )
    return item


@app.get("/deployments")
async def list_deployments():
    return deployments[::-1]  # newest first


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/stats")
async def stats():
    total = len(deployments)
    successful = sum(1 for d in deployments if d["status"] == "success")
    failed = sum(1 for d in deployments if d["status"] == "failed")
    return {
        "total": total,
        "successful": successful,
        "failed": failed,
        # "if total else 0" avoids dividing by zero when nothing is recorded
        "success_rate": successful / total if total else 0,
        "failure_rate": failed / total if total else 0,
    }


@app.get("/metrics", include_in_schema=False)
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
