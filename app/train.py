"""Обучение и оценка модели спроса на данных UCI из репозитория."""

import argparse
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, precision_score, recall_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer

from app.ml import (
    ARTIFACTS_DIR,
    INPUT_COLUMNS,
    MODEL_FILENAME,
    MODEL_VERSION,
    build_features,
    rental_counts,
)
from app.schemas import HIGH_LOAD_THRESHOLD


DEFAULT_DATA = Path(__file__).resolve().parents[1] / "data" / "SeoulBikeData.csv"
TEST_START = pd.Timestamp("2018-09-01")
TARGET = "rentals"
COLUMN_NAMES = {
    "Date": "forecast_date",
    "Hour": "hour",
    "Temperature(°C)": "temperature_c",
    "Humidity(%)": "humidity_pct",
    "Wind speed (m/s)": "wind_mps",
    "Rainfall(mm)": "rainfall_mm",
    "Snowfall (cm)": "snowfall_cm",
    "Holiday": "holiday",
    "Rented Bike Count": TARGET,
}


def read_observations(path: Path) -> pd.DataFrame:
    """Читает исходный CSV и оставляет наблюдения за часы работы проката."""
    raw = pd.read_csv(path, encoding="latin-1")
    observations = raw.loc[raw["Functioning Day"] == "Yes"].rename(
        columns=COLUMN_NAMES,
    )[INPUT_COLUMNS + [TARGET]].copy()
    observations["forecast_date"] = pd.to_datetime(
        observations["forecast_date"], format="%d/%m/%Y",
    )
    observations["holiday"] = observations["holiday"].map(
        {"Holiday": True, "No Holiday": False},
    )
    if observations.isna().any().any():
        raise ValueError("Missing values in source observations")
    if observations.duplicated(["forecast_date", "hour"]).any():
        raise ValueError("Duplicate date/hour in source observations")
    return observations.sort_values(["forecast_date", "hour"], ignore_index=True)


def calendar_baseline(train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    """Использует медиану обучающей выборки для того же часа и типа дня."""
    fields = ["hour", "weekend"]
    train_features = build_features(train).assign(rentals=train[TARGET])
    medians = train_features.groupby(fields)[TARGET].median()
    test_keys = pd.MultiIndex.from_frame(build_features(test)[fields])
    # Если сочетания часа и типа дня не было, используем общую медиану обучения.
    fallback = train[TARGET].median()
    return rental_counts(medians.reindex(test_keys).fillna(fallback).to_numpy())


def evaluate(actual: pd.Series, predicted: np.ndarray) -> dict[str, float]:
    """Оценивает ошибку в числе выдач и качество предупреждений о пиковых часах."""
    mae = mean_absolute_error(actual, predicted)
    actual_high = actual >= HIGH_LOAD_THRESHOLD
    predicted_high = predicted >= HIGH_LOAD_THRESHOLD
    return {
        "mae": round(mae, 3),
        # Отношение средних равно отношению суммы ошибок к сумме фактических выдач.
        "wape_pct": round(100 * mae / float(actual.mean()), 3),
        "high_load_precision": round(
            precision_score(actual_high, predicted_high, zero_division=0), 4,
        ),
        "high_load_recall": round(
            recall_score(actual_high, predicted_high, zero_division=0), 4,
        ),
    }


def train_model(data: Path, output_dir: Path) -> dict:
    """Обучает модель на данных с зимы по лето и оценивает на отложенных осенних данных."""
    observations = read_observations(data)
    # Прогноз проверяем на более позднем периоде, как при работе после обучения.
    train = observations.loc[observations["forecast_date"] < TEST_START]
    test = observations.loc[observations["forecast_date"] >= TEST_START]
    if train.empty or test.empty:
        raise ValueError("The source must cover both training and evaluation periods")

    # Сохраняем подготовку признаков вместе с моделью для того же расчёта в обработчике.
    pipeline = Pipeline([
        ("features", FunctionTransformer(build_features)),
        ("regressor", HistGradientBoostingRegressor(
            loss="poisson",
            max_iter=180,
            learning_rate=0.08,
            l2_regularization=1.0,
            early_stopping=False,
            random_state=42,
        )),
    ])
    pipeline.fit(train[INPUT_COLUMNS], train[TARGET])
    predictions = rental_counts(pipeline.predict(test[INPUT_COLUMNS]))
    report = {
        "model_version": MODEL_VERSION,
        "data_sha256": hashlib.sha256(data.read_bytes()).hexdigest(),
        "train_from": train["forecast_date"].min().date().isoformat(),
        "train_through": train["forecast_date"].max().date().isoformat(),
        "train_rows": len(train),
        "test_from": test["forecast_date"].min().date().isoformat(),
        "test_through": test["forecast_date"].max().date().isoformat(),
        "test_rows": len(test),
        "high_load_threshold": HIGH_LOAD_THRESHOLD,
        "high_load_test_rows": int((test[TARGET] >= HIGH_LOAD_THRESHOLD).sum()),
        "model": evaluate(test[TARGET], predictions),
        "calendar_baseline": evaluate(test[TARGET], calendar_baseline(train, test)),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {"version": MODEL_VERSION, "pipeline": pipeline},
        output_dir / MODEL_FILENAME,
        compress=3,
    )
    (output_dir / "metrics.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8",
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--output-dir", type=Path, default=ARTIFACTS_DIR)
    args = parser.parse_args()
    report = train_model(args.data, args.output_dir)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
