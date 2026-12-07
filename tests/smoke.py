"""Сквозная проверка запущенного Compose-проекта через его HTTP-интерфейсы."""

import argparse
import json
import time
from datetime import datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID

CASES = (
    {
        "forecast_date": "2026-07-14", "hour": 18, "temperature_c": 24,
        "humidity_pct": 45, "wind_mps": 2, "rainfall_mm": 0, "snowfall_cm": 0,
        "holiday": False,
    },
    {
        "forecast_date": "2026-07-14", "hour": 4, "temperature_c": 13,
        "humidity_pct": 87, "wind_mps": 3, "rainfall_mm": 10, "snowfall_cm": 0,
        "holiday": False,
    },
)


def request(url, data=None, expected_status=200):
    body = json.dumps(data).encode() if data is not None else None
    try:
        response = urlopen(
            Request(url, data=body, headers={"Content-Type": "application/json"}), timeout=5
        )
    except HTTPError as error:
        response = error
    with response:
        assert response.status == expected_status, (url, response.status, response.read())
        payload = response.read()
        if response.headers.get_content_type() == "application/json":
            return json.loads(payload)
        return payload


def until(check, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(1)
    raise AssertionError(f"Condition not reached within {timeout}s: {check.__name__}")


def parse_timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def run(api, ui):
    assert request(f"{api}/health") == {"status": "ok"}
    assert "/forecasts" in request(f"{api}/openapi.json")["paths"]
    docs = request(f"{api}/docs")
    assert b"Swagger UI" in docs and b"/static-offline-docs/swagger-ui-bundle.js" in docs
    assert request(f"{api}/static-offline-docs/swagger-ui-bundle.js")
    assert request(f"{ui}/_stcore/health") == b"ok"

    invalid = request(f"{api}/forecasts", {**CASES[0], "hour": 24}, expected_status=422)
    assert invalid["detail"][0]["loc"] == ["body", "hour"]

    jobs = [request(f"{api}/forecasts", case, expected_status=202) for case in (*CASES, CASES[0])]
    ids = {UUID(job["id"]) for job in jobs}
    assert len(ids) == len(jobs)
    assert all(job["status"] == "queued" for job in jobs)

    def finished_forecasts():
        rows = [request(f"{api}/forecasts/{job['id']}") for job in jobs]
        assert all(row["status"] != "failed" for row in rows), rows
        return rows if all(row["status"] == "succeeded" for row in rows) else None

    forecasts = until(finished_forecasts, timeout=30)
    for row in forecasts:
        assert isinstance(row["predicted_rentals"], int) and row["predicted_rentals"] >= 0
        assert row["high_load"] == (row["predicted_rentals"] >= 1000)
        assert row["latency_ms"] >= 0 and row["model_version"]
    assert forecasts[0]["predicted_rentals"] == forecasts[2]["predicted_rentals"]
    assert forecasts[0]["predicted_rentals"] > forecasts[1]["predicted_rentals"]
    for row in forecasts:
        hour = row["inputs"]["hour"]
        history = request(f"{api}/forecasts?days=1&status=succeeded&hour={hour}")
        assert len({item["id"] for item in history}) == len(history)
        assert all(item["inputs"]["hour"] == hour for item in history)
        assert any(item["id"] == row["id"] for item in history)
        print(f"id={row['id']} hour={hour} rentals={row['predicted_rentals']} "
              f"latency_ms={row['latency_ms']:.1f}", flush=True)

    def refreshed_analytics():
        mart = {(item["day"], item["hour"]): item for item in request(f"{api}/analytics?days=2")}
        for row in forecasts:
            day = parse_timestamp(row["created_at"]).date().isoformat()
            metric = mart.get((day, row["inputs"]["hour"]))
            if not metric or parse_timestamp(metric["updated_at"]) <= parse_timestamp(
                row["completed_at"]
            ):
                return None
            assert metric["succeeded"] >= 1
            assert metric["requests"] >= metric["succeeded"] + metric["failed"]
            assert metric["mean_rentals"] >= 0
        return mart

    until(refreshed_analytics, timeout=105)
    print("Smoke OK: validation, forecasts, filtered history, refreshed ETL, Swagger, UI health.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://localhost:18000")
    parser.add_argument("--ui", default="http://localhost:18501")
    args = parser.parse_args()
    run(args.api.rstrip("/"), args.ui.rstrip("/"))
