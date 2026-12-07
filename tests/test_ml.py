"""Проверка расчёта признаков, временного разделения и инференса из сохранённой модели."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.ml import MODEL_FILENAME, build_features, load_model, predict_demand, rental_counts
from app.schemas import HIGH_LOAD_THRESHOLD, ForecastInput
from app.train import DEFAULT_DATA, train_model


def test_features_use_local_weekday_and_prediction_inputs() -> None:
    forecast = ForecastInput(
        forecast_date=date(2026, 12, 5), hour=18, temperature_c=20,
        humidity_pct=45, wind_mps=1.5, rainfall_mm=0, snowfall_cm=0,
    )
    frame = pd.DataFrame([forecast.model_dump()])
    frame["rentals"] = 9999

    features = build_features(frame)

    assert features.iloc[0]["weekend"]
    assert features.iloc[0]["hour"] == 18
    assert features.iloc[0]["temperature_c"] == 20
    assert "rentals" not in features and "forecast_date" not in features

    frame.loc[0, "forecast_date"] = date(1, 1, 1)
    assert not build_features(frame).iloc[0]["weekend"]


def test_count_rounding_and_invalid_model_output() -> None:
    assert rental_counts(np.array([-12, 0.1, 21.8])).tolist() == [0, 0, 22]
    with pytest.raises(ValueError, match="non-finite"):
        rental_counts(np.array([np.nan]))


def test_train_evaluate_and_serve_saved_model(tmp_path, monkeypatch) -> None:
    report = train_model(DEFAULT_DATA, tmp_path)
    assert report["train_through"] < report["test_from"]
    assert report["train_rows"] == 6528
    assert report["test_rows"] == 1937
    assert report["model"]["mae"] < report["calendar_baseline"]["mae"]

    monkeypatch.setenv("MODEL_PATH", str(tmp_path / MODEL_FILENAME))
    model = load_model()
    dry_commute = ForecastInput(
        forecast_date=date(2026, 8, 24), hour=18, temperature_c=23,
        humidity_pct=48, wind_mps=1.3, rainfall_mm=0, snowfall_cm=0,
    )
    wet_night = ForecastInput(
        forecast_date=date(2026, 8, 24), hour=3, temperature_c=9,
        humidity_pct=90, wind_mps=4, rainfall_mm=8, snowfall_cm=0,
    )
    assert predict_demand(model, dry_commute) >= HIGH_LOAD_THRESHOLD
    assert 0 <= predict_demand(model, wet_night) < HIGH_LOAD_THRESHOLD
