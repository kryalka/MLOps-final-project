"""Проверка элементов интерфейса и контракта API через Streamlit AppTest."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import requests


AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
APP = Path(__file__).resolve().parents[1] / "ui" / "app.py"
REQUEST_ID = "7d97b47f-f086-43a8-828b-86a3bd351c96"


def response(data, status_code=200):
    return SimpleNamespace(
        ok=status_code < 400,
        status_code=status_code,
        json=lambda: data,
    )


def test_forecast_recovers_status_and_opens_swagger(monkeypatch):
    forecast = {"id": REQUEST_ID, "status": "queued"}
    lookup_count = 0

    def api_request(method, url, **kwargs):
        nonlocal lookup_count
        if method == "POST":
            assert url.endswith("/forecasts")
            forecast["inputs"] = kwargs["json"]
            assert forecast["inputs"]["hour"] == 7
            assert forecast["inputs"]["forecast_date"] == "2026-01-11"
            return response(forecast, 202)
        assert url.endswith(f"/forecasts/{REQUEST_ID}")
        lookup_count += 1
        if lookup_count == 1:
            raise requests.Timeout()
        return response(
            {
                **forecast,
                "status": "succeeded",
                "predicted_rentals": 125,
                "high_load": False,
                "model_version": "test-model",
            }
        )

    monkeypatch.setattr(requests, "request", api_request)
    monkeypatch.delenv("SWAGGER_URL", raising=False)
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    assert "http://localhost:18000/docs" in [link.proto.url for link in app.get("link_button")]
    app.selectbox[0].select("Зимнее воскресенье").run()
    app.button[0].click().run()
    assert not app.exception
    assert app.error[0].value.startswith("API сейчас недоступен")
    assert "ещё обрабатывается" in app.info[0].value
    assert app.code[0].value == REQUEST_ID

    app.button[1].click().run()
    assert not app.exception
    assert app.metric[0].value == "125"
    assert "Обычная нагрузка" in app.success[0].value


def test_history_and_analytics_apply_filters(monkeypatch):
    calls = []

    def api_request(method, url, **kwargs):
        assert method == "GET"
        calls.append(kwargs["params"])
        if url.endswith("/forecasts"):
            return response([])
        assert url.endswith("/analytics")
        return response(
            [
                {
                    "day": "2026-12-07",
                    "hour": 18,
                    "requests": 5,
                    "succeeded": 4,
                    "failed": 0,
                    "high_load": 2,
                    "mean_rentals": 890.5,
                    "updated_at": "2026-12-07T12:15:00Z",
                }
            ]
        )

    monkeypatch.setattr(requests, "request", api_request)
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    app.radio[0].set_value("История").run()
    app.selectbox[1].select("succeeded")
    app.selectbox[2].select(18)
    app.selectbox[3].select("Высокая").run()
    assert not app.exception
    assert calls[-1] == {
        "days": 7,
        "limit": 100,
        "status": "succeeded",
        "hour": 18,
        "high_load": "true",
    }
    assert "нет запросов" in app.info[0].value

    app.radio[0].set_value("Аналитика").run()
    assert calls[-1] == {"days": 7, "hour": None}
    app.selectbox[1].select(18).run()
    assert not app.exception
    assert calls[-1] == {"days": 7, "hour": 18}
    assert [metric.value for metric in app.metric] == ["5", "1", "0", "50.0%"]
    assert sum(element.type.endswith("vega_lite_chart") for element in app) == 2
