# DeployPulse

A small FastAPI service that records software deployments and reports how many
failed. It is packaged with Docker, tested and published by GitHub Actions, and
observed with Prometheus, Grafana and Loki. Built for ESOF401, Software
Deployment and Maintenance.

The deployments are simulated records sent to the API. Nothing is really deployed.

## Start everything

Requires Docker with Compose.

```sh
cp .env.example .env      # then put your student ID in .env
docker compose up -d --build --wait
```

| What | Address |
| --- | --- |
| API documentation | http://127.0.0.1:8000/docs |
| Grafana dashboard | http://127.0.0.1:3000/d/deploypulse |
| Prometheus targets | http://127.0.0.1:9090/targets |
| Prometheus alerts | http://127.0.0.1:9090/alerts |

## Run the demo

Wait until the Prometheus target is UP, then run (Python 3, no packages needed):

```sh
python demo.py
```

It sends 30 normal releases, 20 releases during a simulated incident and 5
invalid requests, about one per second. Expected result: 50 deployments, 13 of
them failed (26%), and five HTTP 422 responses. The `HighDeploymentFailureRate`
alert then fires, and the errors appear in the dashboard's log panel, where they
can be filtered by level and searched.

Run it once per 5 minutes: earlier traffic stays in the alert's time window.

Stop with `docker compose down`. Add `-v` to also delete stored metrics and logs.

## API

| Method and path | Purpose |
| --- | --- |
| `POST /deployments` | Record a deployment: `service`, `version`, `status` (`success` or `failed`) |
| `GET /deployments` | List deployments, newest first |
| `GET /stats` | Totals, success rate and failure rate |
| `GET /health` | Health of the application |
| `GET /metrics` | Metrics for Prometheus |

A failed deployment is valid data, so it returns HTTP 201. Only an invalid
request returns an HTTP error (422). The two are measured separately.

## Tests

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt      # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest                         # Windows: .venv\Scripts\python
```

## Where the configuration is

| File | Role |
| --- | --- |
| `Dockerfile`, `docker-compose.yml` | Package the app and start the five services |
| `.github/workflows/ci.yml` | Build, test, package, then push the image to GHCR |
| `monitoring/prometheus.yml`, `monitoring/alerts.yml` | Scraping and alert rules |
| `monitoring/grafana/` | Data sources and dashboard |
| `monitoring/config.alloy` | Sends the app's logs to Loki |

## Limitations

- Deployments are kept in memory and are lost when the app restarts.
- The pipeline publishes an image but does not update a running server.
- Alerts are shown in Prometheus and Grafana; no notification is sent.
- Alloy reads logs through the Docker socket, which suits a local demo only.
