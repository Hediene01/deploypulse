"""Generate demo traffic: normal releases, then an incident, then bad requests.

Usage: python demo.py [--url http://127.0.0.1:8000] [--interval 1.0]
The deployments are simulated; nothing is really deployed.

Start Prometheus at least 10 seconds earlier and keep the default interval:
rate() and increase() need a scrape before the traffic and several during it.
"""
import argparse
import json
import time
from collections import Counter
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen

NORMAL = ["success"] * 14 + ["failed"] + ["success"] * 15  # 30 releases, 1 failed
INCIDENT = ["failed", "failed", "failed", "success", "success"] * 4  # 20, 12 failed
INVALID = ["broken"] * 5  # rejected by validation with HTTP 422


def get_stats(url):
    with urlopen(f"{url}/stats", timeout=5) as response:
        return json.load(response)


def send(url, number, status):
    body = {"service": "demo-service", "version": f"1.0.{number}", "status": status}
    request = Request(
        f"{url}/deployments",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status
    except HTTPError as error:
        with error:
            return error.code


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()

    before = get_stats(args.url)
    started = datetime.now(timezone.utc)
    codes = Counter()
    number = 0
    for name, phase in (("normal", NORMAL), ("incident", INCIDENT), ("invalid", INVALID)):
        print(f"{datetime.now(timezone.utc).isoformat()} phase: {name} ({len(phase)} requests)")
        for status in phase:
            number += 1
            codes[send(args.url, number, status)] += 1
            time.sleep(args.interval)
    after = get_stats(args.url)

    added = {key: after[key] - before[key] for key in ("total", "successful", "failed")}
    print(json.dumps({
        "started_at": started.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "http_status_codes": dict(codes),
        "deployments_added": added,
    }, indent=2))

    expected_codes = {201: len(NORMAL) + len(INCIDENT), 422: len(INVALID)}
    expected_added = {"total": 50, "successful": 37, "failed": 13}
    if codes != expected_codes or added != expected_added:
        raise SystemExit(f"Unexpected result, wanted {expected_codes} and {expected_added}")


if __name__ == "__main__":
    main()
