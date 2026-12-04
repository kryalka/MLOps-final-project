#!/usr/bin/env bash
set -e

# Точка входа образа уже применила миграции БД метаданных и создала администратора.
pid_file=/tmp/velopulse-airflow-webserver.pid
rm -f "$pid_file"
airflow webserver --pid "$pid_file" &
webserver_pid=$!

# Запускаем веб-сервер до планировщика и его исполнителя.
for attempt in {1..60}; do
    if curl -fsS --max-time 2 http://127.0.0.1:8080/health >/dev/null 2>&1; then
        airflow scheduler &
        wait -n
        exit 1
    fi
    kill -0 "$webserver_pid" 2>/dev/null || exit 1
    sleep 2
done

echo "Airflow webserver did not become ready" >&2
exit 1
