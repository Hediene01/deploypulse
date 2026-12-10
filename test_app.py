import io
import json
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

import app as deploypulse

client = TestClient(deploypulse.app)


@pytest.fixture(autouse=True)
def empty_store():
    """Every test starts with no recorded deployments."""
    deploypulse.deployments.clear()


def record(status="success", version="1.0.0"):
    return client.post(
        "/deployments",
        json={"service": "api", "version": version, "status": status},
    )


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("status", ["success", "failed"])
def test_recording_a_deployment_returns_201(status):
    # A failed deployment is still a successful HTTP request.
    response = record(status)
    assert response.status_code == 201
    body = response.json()
    assert body["id"] == 1
    assert body["status"] == status
    assert body["recorded_at"]


def test_unknown_status_is_rejected_and_not_stored():
    assert record("broken").status_code == 422
    assert client.get("/deployments").json() == []


def test_missing_field_is_rejected():
    response = client.post("/deployments", json={"service": "api"})
    assert response.status_code == 422


def test_deployments_are_listed_newest_first():
    record(version="1.0.0")
    record(version="1.1.0")
    versions = [d["version"] for d in client.get("/deployments").json()]
    assert versions == ["1.1.0", "1.0.0"]


def test_stats_with_no_deployments_does_not_divide_by_zero():
    assert client.get("/stats").json() == {
        "total": 0,
        "successful": 0,
        "failed": 0,
        "success_rate": 0,
        "failure_rate": 0,
    }


def test_stats_counts_and_rates():
    for _ in range(8):
        record("success")
    for _ in range(2):
        record("failed")
    stats = client.get("/stats").json()
    assert (stats["total"], stats["successful"], stats["failed"]) == (10, 8, 2)
    assert stats["success_rate"] == pytest.approx(0.8)
    assert stats["failure_rate"] == pytest.approx(0.2)


# --- Metrics and logs ---


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0


def test_failed_deployment_and_http_error_are_counted_separately():
    def counts():
        requests = "deploypulse_http_requests_total"
        post = {"method": "POST", "route": "/deployments"}
        return (
            sample("deploypulse_deployments_total", status="failed"),
            sample(requests, status="201", **post),
            sample(requests, status="422", **post),
        )

    before = counts()
    record("failed")
    record("broken")
    assert tuple(a - b for a, b in zip(counts(), before)) == (1, 1, 1)


def test_metrics_endpoint_exposes_our_series():
    record()
    response = client.get("/metrics")
    assert response.status_code == 200
    assert 'deploypulse_deployments_total{status="failed"}' in response.text
    assert "deploypulse_http_request_duration_seconds_bucket" in response.text


def test_unknown_urls_share_one_metric_label():
    client.get("/nope-123")
    text = client.get("/metrics").text
    assert 'route="unmatched"' in text
    assert "nope-123" not in text


@pytest.fixture
def log_lines():
    stream = io.StringIO()
    original = deploypulse.handler.setStream(stream)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    deploypulse.handler.setStream(original)


def test_logs_are_json_with_the_right_levels(log_lines):
    record("success")
    record("failed")
    record("broken")
    client.get("/health")  # successful health checks are not logged
    lines = log_lines()
    assert [(line["level"], line["message"]) for line in lines] == [
        ("INFO", "deployment succeeded"),
        ("INFO", "request completed"),
        ("ERROR", "deployment failed"),
        ("INFO", "request completed"),
        ("WARNING", "request completed"),
    ]
    assert lines[-1]["status"] == 422


def test_unexpected_error_returns_500_and_is_logged(log_lines, monkeypatch):
    monkeypatch.setattr(deploypulse, "deployments", None)
    response = client.get("/stats")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal Server Error"}
    (line,) = log_lines()
    assert line["level"] == "ERROR"
    assert line["route"] == "/stats"
    assert "TypeError" in line["exception"]


def test_made_up_http_methods_share_one_metric_label():
    assert client.request("MADEUP1", "/deployments").status_code == 405
    text = client.get("/metrics").text
    assert 'method="OTHER"' in text
    assert "MADEUP1" not in text


def test_series_exist_at_zero_before_any_traffic():
    # A fresh process is needed: other tests have already changed the counters.
    code = "import app; print(app.generate_latest().decode())"
    output = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert 'deploypulse_deployments_total{status="failed"} 0.0' in output
    assert (
        'deploypulse_http_requests_total{method="POST",route="/deployments",status="422"} 0.0'
        in output
    )
