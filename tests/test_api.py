"""Проверка валидации HTTP-запросов и контракта сохранения без запущенной БД."""

from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import api

client = TestClient(api.app)
VALID_INPUT = {
    "forecast_date": "2026-07-14",
    "hour": 18,
    "temperature_c": 24.0,
    "humidity_pct": 45,
    "wind_mps": 2.0,
    "rainfall_mm": 0.0,
    "snowfall_cm": 0.0,
    "holiday": False,
}


@pytest.mark.parametrize(
    "field,value",
    [
        ("hour", 24),
        ("hour", "9"),
        ("forecast_date", "2026-02-29"),
        ("humidity_pct", 101),
        ("rainfall_mm", -1),
        ("holiday", "false"),
        ("unexpected_field", 1),
    ],
)
def test_invalid_input_never_reaches_database(monkeypatch, field, value):
    connect = MagicMock()
    monkeypatch.setattr(api, "connect", connect)
    response = client.post("/forecasts", json={**VALID_INPUT, field: value})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]
    connect.assert_not_called()


def test_non_finite_weather_returns_json_validation_error():
    response = client.post(
        "/forecasts",
        headers={"content-type": "application/json"},
        content='{"temperature_c": NaN}',
    )
    assert response.status_code == 422
    assert ["body", "temperature_c"] in [item["loc"] for item in response.json()["detail"]]


def test_submission_returns_the_inserted_uuid(monkeypatch):
    connection = MagicMock()

    def insert(query, params):
        forecast_id, inputs = params
        assert "INSERT INTO forecasts" in query
        assert isinstance(forecast_id, UUID)
        assert inputs.obj == VALID_INPUT
        result = MagicMock()
        result.fetchone.return_value = {
            "id": forecast_id,
            "inputs": inputs.obj,
            "status": "queued",
            "created_at": datetime.now(timezone.utc),
            "completed_at": None,
            "predicted_rentals": None,
            "high_load": None,
            "model_version": None,
            "error": None,
            "latency_ms": None,
        }
        return result

    connection.__enter__.return_value = connection
    connection.execute.side_effect = insert
    monkeypatch.setattr(api, "connect", lambda: connection)

    response = client.post("/forecasts", json=VALID_INPUT)
    assert response.status_code == 202
    UUID(response.json()["id"])
    assert response.json()["status"] == "queued"
    assert response.json()["predicted_rentals"] is None
    connection.__exit__.assert_called_once()


def test_missing_forecast_and_invalid_history_filters(monkeypatch):
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.execute.return_value.fetchone.return_value = None
    monkeypatch.setattr(api, "connect", lambda: connection)
    assert client.get(f"/forecasts/{uuid4()}").status_code == 404
    assert client.get("/forecasts?days=91").status_code == 422
    assert client.get("/analytics?hour=24").status_code == 422


def test_unavailable_database_is_reported_as_503(monkeypatch):
    monkeypatch.setattr(api, "connect", MagicMock(side_effect=psycopg.OperationalError))
    assert client.get("/health").status_code == 503


def test_swagger_assets_are_available_locally():
    docs = client.get("/docs")
    assert docs.status_code == 200
    for asset in ("swagger-ui-bundle.js", "swagger-ui.css"):
        path = f"/static-offline-docs/{asset}"
        assert path in docs.text
        assert client.get(path).status_code == 200
