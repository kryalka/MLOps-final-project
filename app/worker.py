"""Публикация сохранённых заданий и обработка сообщений с ручным подтверждением."""

import argparse
import logging
import os
from pathlib import Path
from time import sleep
from uuid import UUID

import pika
import psycopg

from app.db import connect
from app.schemas import HIGH_LOAD_THRESHOLD, ForecastInput

logger = logging.getLogger(__name__)
QUEUE = "velopulse.forecasts"
HEARTBEAT = Path("/tmp/velopulse-worker.ready")


def broker_connection() -> pika.BlockingConnection:
    return pika.BlockingConnection(pika.ConnectionParameters(
        host=os.getenv("RABBITMQ_HOST", "localhost"),
        credentials=pika.PlainCredentials(
            os.getenv("RABBITMQ_USER", "velopulse"),
            os.getenv("RABBITMQ_PASSWORD", "rabbit-local"),
        ),
        heartbeat=20,
        blocked_connection_timeout=8,
        socket_timeout=5,
        stack_timeout=8,
    ))


def publish_batch(channel) -> None:
    """Публикует UUID ожидающих заданий. Входные данные остаются в PostgreSQL."""
    # SKIP LOCKED позволяет другому публикатору пропустить уже занятые строки.
    with connect() as connection:
        jobs = connection.execute(
            """
            SELECT id FROM forecasts
            WHERE published_at IS NULL AND status = 'queued'
            ORDER BY created_at, id
            LIMIT 16 FOR UPDATE SKIP LOCKED
            """
        ).fetchall()
        for job in jobs:
            forecast_id = job["id"]
            channel.basic_publish(
                exchange="",
                routing_key=QUEUE,
                body=str(forecast_id).encode("ascii"),
                properties=pika.BasicProperties(
                    content_type="text/plain", delivery_mode=2, message_id=str(forecast_id)
                ),
                mandatory=True,
            )
            # Канал настроен на подтверждения от RabbitMQ. Если коммит не состоится
            # после подтверждения, UUID может быть отправлен повторно.
            connection.execute(
                "UPDATE forecasts SET published_at = clock_timestamp() WHERE id = %s",
                (forecast_id,),
            )
    for job in jobs:
        logger.info("forecast_published id=%s", job["id"])


def consume_forecast(channel, method, properties, body: bytes, model) -> None:
    """Блокирует запись запроса и подтверждает доставку после сохранения результата."""
    from app.ml import MODEL_VERSION, predict_demand

    try:
        forecast_id = UUID(body.decode("ascii"))
    except ValueError:
        logger.warning("invalid_message delivery_tag=%s", method.delivery_tag)
        channel.basic_reject(method.delivery_tag, requeue=False)
        return

    with connect() as connection:
        job = connection.execute(
            "SELECT status, inputs FROM forecasts WHERE id = %s FOR UPDATE",
            (forecast_id,),
        ).fetchone()
        # При повторной доставке результат уже может лежать в БД.
        if job is None or job["status"] != "queued":
            logger.info("forecast_skipped id=%s reason=%s", forecast_id,
                        job["status"] if job else "unknown_id")
        else:
            logger.info("forecast_processing id=%s redelivered=%s", forecast_id,
                        method.redelivered)
            predicted_rentals, high_load, error = None, None, None
            try:
                predicted_rentals = predict_demand(
                    model, ForecastInput.model_validate(job["inputs"])
                )
                high_load = predicted_rentals >= HIGH_LOAD_THRESHOLD
                status = "succeeded"
            except Exception:
                logger.exception("inference_error id=%s", forecast_id)
                predicted_rentals = None
                status = "failed"
                error = "Не удалось рассчитать прогноз. Идентификатор запроса доступен в логах."
            # Задержка считается от приёма запроса и включает ожидание в очереди.
            latency = connection.execute(
                """
                WITH finished AS (SELECT clock_timestamp() AS ts)
                UPDATE forecasts SET status = %s, predicted_rentals = %s, high_load = %s,
                    model_version = %s, error = %s, completed_at = ts,
                    latency_ms = GREATEST(0, EXTRACT(EPOCH FROM ts - created_at) * 1000)
                FROM finished WHERE id = %s RETURNING latency_ms
                """,
                (status, predicted_rentals, high_load, MODEL_VERSION, error, forecast_id),
            ).fetchone()["latency_ms"]
    if job is not None and job["status"] == "queued":
        logger.info("forecast_saved id=%s status=%s latency_ms=%.1f model=%s",
                    forecast_id, status, latency, MODEL_VERSION)
    # Подтверждаем доставку после коммита, чтобы сбой записи оставил сообщение в очереди.
    channel.basic_ack(method.delivery_tag)


def run_worker(role: str) -> None:
    """Запускает публикатор или обработчик и восстанавливает связь при временном сбое."""
    if role == "consume":
        from app.ml import load_model

        model = load_model()
    while True:
        HEARTBEAT.unlink(missing_ok=True)
        try:
            with broker_connection() as broker:
                channel = broker.channel()
                channel.queue_declare(queue=QUEUE, durable=True)
                if role == "publish":
                    channel.confirm_delivery()
                else:
                    channel.basic_qos(prefetch_count=1)
                    channel.basic_consume(
                        queue=QUEUE,
                        on_message_callback=lambda ch, method, props, body: consume_forecast(
                            ch, method, props, body, model
                        ),
                        auto_ack=False,
                    )
                logger.info("broker_connected role=%s queue=%s", role, QUEUE)
                while True:
                    if role == "publish":
                        publish_batch(channel)
                    HEARTBEAT.touch()
                    # Принимаем сообщения и сигналы активности AMQP между операциями с БД.
                    broker.process_data_events(time_limit=0.5)
        except (pika.exceptions.AMQPError, psycopg.OperationalError):
            HEARTBEAT.unlink(missing_ok=True)
            logger.exception("dependency_unavailable role=%s retry_seconds=2", role)
            sleep(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["publish", "consume"])
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("pika").setLevel(logging.WARNING)
    run_worker(args.role)
