"""Обновление витрины спроса по поступившим запросам на прогноз."""

import logging
import os
from contextlib import closing
from datetime import timedelta

import pendulum
import psycopg2
from airflow.decorators import dag, task

logger = logging.getLogger(__name__)

# Пересчитываем всю витрину по дате подачи запроса (UTC) и местному часу прогноза
#
# Для каждой группы считаем:
#   requests — все поступившие запросы, включая ожидающие обработки
#   succeeded и failed — число запросов, завершившихся успешно и с ошибкой
#   high_load — число прогнозов, помеченных как пиковые
#   mean_rentals — среднее прогнозируемое число выдач по успешным расчётам (NULL, если их нет)
#   updated_at — время начала SQL-пересчёта
# Число ожидающих запросов равно requests - succeeded - failed
#
# При повторном запуске обновляем строку с тем же ключом (дата, час),
# чтобы учесть запросы, завершившиеся после предыдущего расчёта
REFRESH_SQL = """
    INSERT INTO daily_metrics (
        day, hour, requests, succeeded, failed, high_load, mean_rentals, updated_at
    )
    SELECT
        (created_at AT TIME ZONE 'UTC')::date AS intake_day,
        forecast_hour,
        count(*),
        count(*) FILTER (WHERE status = 'succeeded'),
        count(*) FILTER (WHERE status = 'failed'),
        count(*) FILTER (WHERE high_load),
        avg(predicted_rentals) FILTER (WHERE status = 'succeeded'),
        statement_timestamp()
    FROM forecasts
    GROUP BY intake_day, forecast_hour
    ON CONFLICT (day, hour) DO UPDATE SET
        requests = EXCLUDED.requests,
        succeeded = EXCLUDED.succeeded,
        failed = EXCLUDED.failed,
        high_load = EXCLUDED.high_load,
        mean_rentals = EXCLUDED.mean_rentals,
        updated_at = EXCLUDED.updated_at
"""


# Запускаем расчёт каждую минуту. После простоя достаточно одного запуска:
# запрос пересчитывает всю историю, включая поступившие за это время прогнозы.
@dag(
    dag_id="refresh_daily_demand",
    description="Собирает прогнозы по дате запроса и часу планирования",
    start_date=pendulum.datetime(2025, 1, 1, tz="UTC"),
    schedule="* * * * *",
    catchup=False,
    # Плановые и ручные запуски одного DAG выполняются по очереди.
    max_active_runs=1,
    # Лимит относится ко всему запуску. При ошибке задача может повториться один раз.
    dagrun_timeout=timedelta(seconds=50),
    default_args={"retries": 1, "retry_delay": timedelta(seconds=10)},
    tags=["velopulse", "etl"],
)
def refresh_daily_demand():
    """Пересчитывает группы по дате подачи в UTC и часу прогноза из одного снимка данных."""

    @task
    def refresh_metrics() -> int:
        """Пересчитывает витрину в одной транзакции и возвращает число записанных групп."""
        database_url = os.environ["DATABASE_URL"]
        with closing(psycopg2.connect(database_url, connect_timeout=5)) as connection:
            with connection, connection.cursor() as cursor:
                # Блокировка в БД защищает и от прямого запуска задачи вне расписания.
                # PostgreSQL освобождает её автоматически при завершении транзакции.
                cursor.execute("SET LOCAL statement_timeout = '15s'")
                cursor.execute("SELECT pg_advisory_xact_lock(hashtext('daily_metrics'))")
                cursor.execute(REFRESH_SQL)
                groups = cursor.rowcount
        logger.info("daily_metrics_refreshed groups=%s", groups)
        return groups

    refresh_metrics()


refresh_daily_demand()
