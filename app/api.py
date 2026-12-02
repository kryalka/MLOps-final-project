"""Приём запросов на прогноз и выдача сохранённых прогнозов и метрик спроса."""

import logging
from typing import Annotated
from uuid import UUID, uuid4

import psycopg
from fastapi import HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi_offline import FastAPIOffline
from psycopg.types.json import Jsonb

from app.db import connect
from app.schemas import DailyDemand, Forecast, ForecastInput, Status

logger = logging.getLogger("uvicorn.error")
app = FastAPIOffline(
    title="Велопульс",
    description="Асинхронный прогноз числа аренд городского велопроката за час.",
    version="1.0.0",
    redoc_url=None,
    swagger_ui_parameters={"validatorUrl": None},
)

FORECAST_COLUMNS = """
    id, inputs, status, created_at, completed_at, predicted_rentals,
    high_load, model_version, error, latency_ms
"""
Days = Annotated[int, Query(ge=1, le=90)]
Hour = Annotated[int | None, Query(ge=0, le=23)]


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    logger.info("validation_failed method=%s path=%s", request.method, request.url.path)
    detail = [{key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(psycopg.Error)
async def database_error(request: Request, error: psycopg.Error) -> JSONResponse:
    logger.error(
        "database_error method=%s path=%s",
        request.method,
        request.url.path,
        exc_info=error,
    )
    return JSONResponse(status_code=503, content={"detail": "База данных недоступна"})


@app.get("/health", tags=["Система"])
def health() -> dict[str, str]:
    with connect() as connection:
        connection.execute("SELECT id FROM forecasts LIMIT 1")
    return {"status": "ok"}


@app.post("/forecasts", response_model=Forecast, status_code=202, tags=["Прогнозы"])
def submit_forecast(forecast: ForecastInput) -> dict:
    """Принимает запрос и возвращает его UUID и статус «в очереди».

    Публикатор заберёт сохранённое задание из PostgreSQL и отправит его в RabbitMQ.
    """
    forecast_id = uuid4()
    with connect() as connection:
        row = connection.execute(
            f"""
            INSERT INTO forecasts (id, inputs) VALUES (%s, %s)
            RETURNING {FORECAST_COLUMNS}
            """,
            (forecast_id, Jsonb(forecast.model_dump(mode="json"))),
        ).fetchone()
    logger.info("forecast_accepted id=%s", forecast_id)
    return row


@app.get("/forecasts/{forecast_id}", response_model=Forecast, tags=["Прогнозы"])
def get_forecast(forecast_id: UUID) -> dict:
    """Возвращает текущий статус запроса и добавляет прогноз или ошибку по завершении."""
    with connect() as connection:
        row = connection.execute(
            f"SELECT {FORECAST_COLUMNS} FROM forecasts WHERE id = %s",
            (forecast_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Прогноз с таким идентификатором не найден")
    return row


@app.get("/forecasts", response_model=list[Forecast], tags=["Прогнозы"])
def list_forecasts(
    days: Days = 7,
    status: Status | None = None,
    high_load: bool | None = None,
    hour: Hour = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[dict]:
    """Возвращает запросы по дате подачи в UTC, начиная с самых новых.

    Фильтр по часу относится к местному часу прогноза.
    """
    conditions = ["created_at >= (CURRENT_DATE - (%s - 1))::timestamptz"]
    values = [days]
    for column, value in (("status", status), ("high_load", high_load), ("forecast_hour", hour)):
        if value is not None:
            conditions.append(f"{column} = %s")
            values.append(value)
    values.append(limit)
    with connect() as connection:
        return connection.execute(
            f"""
            SELECT {FORECAST_COLUMNS} FROM forecasts
            WHERE {" AND ".join(conditions)}
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            values,
        ).fetchall()


@app.get("/analytics", response_model=list[DailyDemand], tags=["Аналитика"])
def analytics(days: Days = 7, hour: Hour = None) -> list[dict]:
    """Возвращает данные последнего расчёта Airflow по дате подачи и часу прогноза."""
    with connect() as connection:
        return connection.execute(
            """
            SELECT day, hour, requests, succeeded, failed, high_load, mean_rentals, updated_at
            FROM daily_metrics
            WHERE day >= CURRENT_DATE - (%s - 1)
              AND (%s::smallint IS NULL OR hour = %s)
            ORDER BY day, hour
            """,
            (days, hour, hour),
        ).fetchall()
