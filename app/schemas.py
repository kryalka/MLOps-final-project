"""Общие контракты API и модели для почасового прогноза аренд."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

HIGH_LOAD_THRESHOLD = 1000
Status = Literal["queued", "succeeded", "failed"]


class ForecastInput(BaseModel):
    """Календарные и погодные параметры на один час по местному времени."""

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        json_schema_extra={
            "examples": [{
                "forecast_date": "2026-07-14",
                "hour": 18,
                "temperature_c": 24.0,
                "humidity_pct": 45,
                "wind_mps": 2.0,
                "rainfall_mm": 0.0,
                "snowfall_cm": 0.0,
                "holiday": False,
            }]
        },
    )

    forecast_date: date
    hour: int = Field(strict=True, ge=0, le=23)
    temperature_c: float = Field(strict=True, ge=-30, le=45)
    humidity_pct: float = Field(strict=True, ge=0, le=100)
    wind_mps: float = Field(strict=True, ge=0, le=20)
    rainfall_mm: float = Field(strict=True, ge=0, le=40)
    snowfall_cm: float = Field(strict=True, ge=0, le=15)
    holiday: bool = Field(default=False, strict=True)

    @field_validator("forecast_date", mode="before")
    @classmethod
    def require_calendar_date(cls, value: object) -> date:
        if type(value) is date:
            return value
        if isinstance(value, str):
            try:
                parsed = date.fromisoformat(value)
                if value == parsed.isoformat():
                    return parsed
            except ValueError:
                pass
        raise ValueError("Use a calendar date in YYYY-MM-DD format")


class Forecast(BaseModel):
    id: UUID
    inputs: ForecastInput
    status: Status
    created_at: datetime
    completed_at: datetime | None
    predicted_rentals: int | None
    high_load: bool | None
    model_version: str | None
    error: str | None
    latency_ms: float | None


class DailyDemand(BaseModel):
    day: date
    hour: int
    requests: int
    succeeded: int
    failed: int
    high_load: int
    mean_rentals: float | None
    updated_at: datetime
