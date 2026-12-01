"""Загрузка обученной модели и прогноз почасового числа аренд."""

import os
from pathlib import Path
from typing import TYPE_CHECKING

import joblib
import numpy as np
import pandas as pd
from sklearn.pipeline import Pipeline

if TYPE_CHECKING:
    from app.schemas import ForecastInput


MODEL_VERSION = "seoul-hgb-v1"
ARTIFACTS_DIR = Path(__file__).resolve().parents[1] / "artifacts"
MODEL_FILENAME = "model.joblib"
INPUT_COLUMNS = [
    "forecast_date",
    "hour",
    "temperature_c",
    "humidity_pct",
    "wind_mps",
    "rainfall_mm",
    "snowfall_cm",
    "holiday",
]


def build_features(observations: pd.DataFrame) -> pd.DataFrame:
    """Формирует календарные и погодные признаки, известные до часа прогноза."""
    features = observations[INPUT_COLUMNS[1:]].copy()
    features["weekend"] = observations["forecast_date"].map(
        lambda day: day.weekday() >= 5,
    )
    return features


def rental_counts(predictions: np.ndarray) -> np.ndarray:
    """Округляет прогнозы до целых и ограничивает их снизу нулём.

    Применяется при оценке и инференсе. NaN и бесконечность считаются ошибкой модели.
    """
    if not np.isfinite(predictions).all():
        raise ValueError("Demand model returned a non-finite prediction")
    return np.rint(np.maximum(0, predictions)).astype(np.int64)


def load_model() -> Pipeline:
    """Загружает артефакт модели, созданный при сборке образа."""
    path = Path(os.getenv("MODEL_PATH", ARTIFACTS_DIR / MODEL_FILENAME))
    artifact = joblib.load(path)
    if artifact["version"] != MODEL_VERSION:
        raise ValueError(f"Expected model version {MODEL_VERSION} at {path}")
    return artifact["pipeline"]


def predict_demand(model: Pipeline, forecast: "ForecastInput") -> int:
    """Прогнозирует число аренд по всему городу за один час работы проката."""
    frame = pd.DataFrame([forecast.model_dump()], columns=INPUT_COLUMNS)
    return int(rental_counts(model.predict(frame))[0])
