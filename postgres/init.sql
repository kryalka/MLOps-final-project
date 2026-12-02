-- Одна строка хранит входные данные, состояние обработки и итог запроса.
CREATE TABLE forecasts (
    id uuid PRIMARY KEY,
    inputs jsonb NOT NULL,
    forecast_hour smallint GENERATED ALWAYS AS ((inputs->>'hour')::smallint) STORED NOT NULL
        CHECK (forecast_hour BETWEEN 0 AND 23),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'succeeded', 'failed')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    published_at timestamptz,
    completed_at timestamptz,
    predicted_rentals integer CHECK (predicted_rentals >= 0),
    high_load boolean,
    model_version text,
    error text,
    latency_ms double precision CHECK (latency_ms >= 0),
    CHECK (
        (status = 'queued' AND completed_at IS NULL AND predicted_rentals IS NULL
            AND high_load IS NULL AND model_version IS NULL AND error IS NULL AND latency_ms IS NULL)
        OR
        (status = 'succeeded' AND completed_at IS NOT NULL AND predicted_rentals IS NOT NULL
            AND high_load IS NOT NULL AND model_version IS NOT NULL AND error IS NULL
            AND latency_ms IS NOT NULL)
        OR
        (status = 'failed' AND completed_at IS NOT NULL AND predicted_rentals IS NULL
            AND high_load IS NULL AND model_version IS NOT NULL AND error IS NOT NULL
            AND latency_ms IS NOT NULL)
    )
);

CREATE INDEX forecasts_history_idx ON forecasts (created_at DESC, id DESC);
-- Индекс содержит только задания, которые публикатору ещё предстоит отправить.
CREATE INDEX forecasts_unpublished_idx ON forecasts (created_at, id)
    WHERE published_at IS NULL AND status = 'queued';

-- Витрина Airflow. Ключ объединяет дату подачи в UTC и местный час прогноза.
CREATE TABLE daily_metrics (
    day date NOT NULL,
    hour smallint NOT NULL CHECK (hour BETWEEN 0 AND 23),
    requests integer NOT NULL CHECK (requests > 0),
    succeeded integer NOT NULL CHECK (succeeded >= 0),
    failed integer NOT NULL CHECK (failed >= 0),
    high_load integer NOT NULL CHECK (high_load BETWEEN 0 AND succeeded),
    mean_rentals double precision,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (day, hour),
    CHECK (succeeded + failed <= requests)
);

\getenv grafana_password GRAFANA_DB_PASSWORD
CREATE ROLE grafana_reader WITH LOGIN PASSWORD :'grafana_password';
GRANT CONNECT ON DATABASE velopulse TO grafana_reader;
GRANT USAGE ON SCHEMA public TO grafana_reader;
GRANT SELECT ON forecasts, daily_metrics TO grafana_reader;

CREATE DATABASE airflow OWNER velopulse;
