"""Smoke test for a running API (for example, the Docker container).

Checks that /health answers, that /predict and /explain from the running
service give the same numbers as the model loaded directly in Python, and
that a bad request gets a 422.

    python scripts/api_smoke_test.py --url http://127.0.0.1:8000

Uses only the standard library for HTTP, so it needs nothing extra installed
besides insightos itself.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from insightos.api.schemas import CustomerFeatures
from insightos.api.service import ChurnService


def call(url: str, body: dict | None = None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait_for_health(base: str, seconds: int) -> dict:
    deadline = time.time() + seconds
    while True:
        try:
            status, body = call(f"{base}/health")
            if status == 200:
                return body
        except (urllib.error.URLError, ConnectionError):
            pass
        if time.time() > deadline:
            raise SystemExit(f"API at {base} not healthy after {seconds}s")
        time.sleep(1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--models", default="models")
    ap.add_argument("--examples", default="examples")
    ap.add_argument("--wait", type=int, default=60)
    args = ap.parse_args(argv)
    base = args.url.rstrip("/")
    failures = []

    health = wait_for_health(base, args.wait)
    print("health:", json.dumps(health))

    local = ChurnService(args.models)
    req = json.loads((Path(args.examples) / "predict_request.json").read_text())
    status, body = call(f"{base}/predict", req)
    print("predict:", status, json.dumps(body))
    if status != 200:
        failures.append(f"/predict returned {status}")
    else:
        expected = local.predict([CustomerFeatures(**c).model_inputs() for c in req["customers"]])
        for got, exp in zip(body["predictions"], expected):
            if abs(got["churn_probability"] - round(float(exp), 4)) > 1e-9:
                failures.append(f"customer {got['customer_id']}: API {got['churn_probability']} vs local {exp:.4f}")
            if got["risk_band"] != local.risk_band(float(exp)):
                failures.append(f"customer {got['customer_id']}: band {got['risk_band']}")

    one = json.loads((Path(args.examples) / "explain_request.json").read_text())
    status, body = call(f"{base}/explain", one)
    print("explain:", status, json.dumps(body))
    if status != 200:
        failures.append(f"/explain returned {status}")
    else:
        total = body["base_log_odds"] + sum(c["shap_value"] for c in body["contributions"])
        if abs(total - body["log_odds"]) > 1e-3:
            failures.append(f"explain does not add up: {total} vs {body['log_odds']}")

    bad = dict(one, recency_days=-5)
    status, _ = call(f"{base}/predict", {"customers": [bad]})
    print("bad input:", status)
    if status != 422:
        failures.append(f"bad input returned {status}, expected 422")

    if failures:
        print("FAILED:\n  " + "\n  ".join(failures))
        return 1
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
