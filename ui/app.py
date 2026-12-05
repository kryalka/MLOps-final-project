"""Интерфейс Streamlit для диспетчера велопроката."""

import os
import time
from datetime import date
from uuid import UUID

import pandas as pd
import requests
import streamlit as st


API_BASE_URL = os.getenv("API_BASE_URL", "http://api:8000").rstrip("/")
SWAGGER_URL = os.getenv("SWAGGER_URL", "http://localhost:18000/docs")
GRAFANA_URL = os.getenv("GRAFANA_URL", "http://localhost:13000/d/velopulse")
WAIT_SECONDS = 8
STATUSES = {
    "queued": "В обработке",
    "succeeded": "Готово",
    "failed": "Ошибка",
}
EXAMPLES = {
    "Летний будний вечер": {
        "forecast_date": date(2026, 7, 14),
        "hour": 18,
        "temperature_c": 24.0,
        "humidity_pct": 45.0,
        "wind_mps": 2.0,
        "rainfall_mm": 0.0,
        "snowfall_cm": 0.0,
        "holiday": False,
    },
    "Зимнее воскресенье": {
        "forecast_date": date(2026, 1, 11),
        "hour": 7,
        "temperature_c": -7.0,
        "humidity_pct": 65.0,
        "wind_mps": 3.0,
        "rainfall_mm": 0.0,
        "snowfall_cm": 1.0,
        "holiday": False,
    },
    "Будний день с дождём": {
        "forecast_date": date(2026, 9, 15),
        "hour": 18,
        "temperature_c": 16.0,
        "humidity_pct": 90.0,
        "wind_mps": 4.0,
        "rainfall_mm": 8.0,
        "snowfall_cm": 0.0,
        "holiday": False,
    },
}


def request_api(method: str, path: str, **kwargs):
    """Возвращает данные API или показывает понятное сообщение об ошибке."""
    try:
        response = requests.request(method, f"{API_BASE_URL}{path}", timeout=2, **kwargs)
    except requests.RequestException:
        st.error("API сейчас недоступен. Повторите попытку после восстановления сервиса.")
        return None

    if response.status_code == 404:
        st.error("Запрос с таким UUID не найден. Проверьте номер в истории.")
        return None
    if response.status_code == 422:
        st.error("API отклонил параметры. Проверьте значения и допустимые диапазоны.")
        return None
    if not response.ok:
        st.error(f"API вернул ошибку HTTP {response.status_code}. Попробуйте ещё раз позже.")
        return None
    try:
        return response.json()
    except ValueError:
        st.error("API вернул ответ в неподдерживаемом формате.")
        return None


def wait_for_forecast(row: dict) -> dict:
    """Опрашивает API в течение короткого окна.

    Если расчёт продолжается, последний ответ содержит UUID для ручной проверки.
    """
    deadline = time.monotonic() + WAIT_SECONDS
    while row["status"] == "queued" and time.monotonic() < deadline:
        result = request_api("GET", f"/forecasts/{row['id']}")
        if result is None:
            break
        row = result
        if row["status"] == "queued":
            time.sleep(0.35)
    return row


def load_example() -> None:
    st.session_state.update(EXAMPLES[st.session_state.example])


def show_forecast(row: dict) -> None:
    inputs = row["inputs"]
    with st.container(border=True):
        st.subheader("Результат")
        st.caption(f"{inputs['forecast_date']} · {inputs['hour']:02d}:00 по местному времени")
        if row["status"] == "succeeded":
            st.metric("Прогноз выдач за час", f"{row['predicted_rentals']:,}".replace(",", " "))
            if row["high_load"]:
                st.warning("Высокая нагрузка. Запланируйте дополнительный рейс перераспределения.")
            else:
                st.success("Обычная нагрузка. Проверьте плановый график смены и рейсов.")
            st.caption(f"Модель {row['model_version']}")
        elif row["status"] == "failed":
            details = row["error"] or "Проверьте журнал обработчика."
            st.error(f"Обработка завершилась ошибкой. {details}")
        else:
            st.info("Запрос принят и ещё обрабатывается. Обновите статус по его UUID.")
        st.code(row["id"], language=None)


def submit_forecast_form() -> dict | None:
    """Заполняет редактируемые поля даты и погоды и передаёт их значения в API."""
    st.selectbox("Готовый сценарий", EXAMPLES.keys(), key="example", on_change=load_example)
    if "forecast_date" not in st.session_state:
        load_example()

    with st.form("forecast"):
        date_column, hour_column, holiday_column = st.columns(3)
        date_column.date_input("Дата", key="forecast_date", format="DD.MM.YYYY")
        hour_column.number_input("Час начала, местное время", 0, 23, key="hour")
        holiday_column.checkbox("Праздничный день", key="holiday")

        temperature, humidity, wind = st.columns(3)
        temperature.number_input("Температура, °C", -30.0, 45.0, step=0.1, key="temperature_c")
        humidity.number_input("Влажность, %", 0.0, 100.0, step=1.0, key="humidity_pct")
        wind.number_input("Ветер, м/с", 0.0, 20.0, step=0.1, key="wind_mps")

        rain, snow = st.columns(2)
        rain.number_input("Дождь за час, мм", 0.0, 40.0, step=0.1, key="rainfall_mm")
        snow.number_input("Снег за час, см", 0.0, 15.0, step=0.1, key="snowfall_cm")
        submitted = st.form_submit_button("Рассчитать спрос", type="primary")

    if not submitted:
        return None
    payload = {field: st.session_state[field] for field in EXAMPLES[st.session_state.example]}
    payload["forecast_date"] = payload["forecast_date"].isoformat()
    return request_api("POST", "/forecasts", json=payload)


def lookup_forecast() -> dict | None:
    """Находит запрос по UUID. По умолчанию использует последний запрос сессии."""
    last_forecast = st.session_state.get("last_forecast")
    with st.form("lookup", border=False):
        request_id = st.text_input(
            "UUID запроса",
            placeholder=last_forecast["id"] if last_forecast else "Скопируйте UUID из истории",
        )
        lookup = st.form_submit_button("Обновить статус")
    if not lookup:
        return None
    request_id = request_id.strip()
    if not request_id and last_forecast:
        request_id = last_forecast["id"]
    try:
        request_id = str(UUID(request_id))
    except ValueError:
        st.error("Введите UUID запроса в формате 8-4-4-4-12.")
        return None
    return request_api("GET", f"/forecasts/{request_id}")


def forecast_page() -> None:
    st.header("Прогноз на час")
    st.caption("Задайте час работы проката и ожидаемую погоду для всего города.")
    form, result = st.columns([1.7, 1])
    with form:
        row = submit_forecast_form()
    with result:
        if row is not None:
            with st.spinner("Ожидаем результат из очереди…"):
                st.session_state.last_forecast = wait_for_forecast(row)
        result_view = st.container()
        row = lookup_forecast()
        if row is not None:
            st.session_state.last_forecast = row
        if st.session_state.get("last_forecast"):
            with result_view:
                show_forecast(st.session_state.last_forecast)


def format_hour(hour: int | None) -> str:
    return "Все часы" if hour is None else f"{hour:02d}:00"


def history_page() -> None:
    st.header("История прогнозов")
    dates, statuses, hours, loads = st.columns(4)
    days = dates.selectbox("Дней по дате подачи (UTC)", [1, 7, 30, 90], index=1, key="history_days")
    status = statuses.selectbox(
        "Статус", [None, *STATUSES], format_func=lambda value: STATUSES.get(value, "Все")
    )
    hour = hours.selectbox("Час прогноза", [None, *range(24)], format_func=format_hour, key="history_hour")
    load = loads.selectbox("Нагрузка", ["Любая", "Высокая", "Обычная"])
    st.button("Обновить историю")

    params = {"days": days, "limit": 100, "status": status, "hour": hour}
    if load != "Любая":
        params["high_load"] = "true" if load == "Высокая" else "false"
    rows = request_api("GET", "/forecasts", params=params)
    if rows is None:
        return
    if not rows:
        st.info("За выбранный период нет запросов с такими фильтрами.")
        return

    st.caption("До 100 последних записей. Скопируйте UUID, чтобы открыть результат в разделе «Прогноз».")
    frame = pd.DataFrame.from_records(
        {
            "Подан, UTC": pd.Timestamp(row["created_at"]).strftime("%d.%m.%Y %H:%M:%S"),
            "Дата и час прогноза": f"{row['inputs']['forecast_date']} · {row['inputs']['hour']:02d}:00",
            "Статус": STATUSES[row["status"]],
            "Выдач": row["predicted_rentals"],
            "Высокая нагрузка": row["high_load"],
            "Модель": row["model_version"],
            "UUID": row["id"],
        }
        for row in rows
    )
    st.dataframe(frame, hide_index=True, use_container_width=True)


def analytics_page() -> None:
    """Показывает счётчики и графики из витрины Airflow за выбранный период."""
    st.header("Аналитика спроса")
    st.caption("Витрина Airflow обновляется каждую минуту. Час прогноза указан по местному времени.")
    period, forecast_hour = st.columns(2)
    days = period.selectbox("Дней по дате подачи (UTC)", [1, 7, 30, 90], index=1, key="analytics_days")
    hour = forecast_hour.selectbox(
        "Час прогноза", [None, *range(24)], format_func=format_hour, key="analytics_hour"
    )
    st.button("Обновить витрину")

    rows = request_api("GET", "/analytics", params={"days": days, "hour": hour})
    if rows is None:
        return
    if not rows:
        st.info("В витрине пока нет данных за этот период. Создайте прогноз и дождитесь расчёта ETL.")
        return

    frame = pd.DataFrame(rows)
    frame["queued"] = frame["requests"] - frame["succeeded"] - frame["failed"]
    requests_count, queued, succeeded, failed, high = frame[
        ["requests", "queued", "succeeded", "failed", "high_load"]
    ].sum()
    share = f"{high / succeeded:.1%}" if succeeded else "—"
    metrics = st.columns(4)
    metrics[0].metric("Запросы", int(requests_count))
    metrics[1].metric("В обработке", int(queued))
    metrics[2].metric("Ошибки", int(failed))
    metrics[3].metric("Высокая нагрузка", share, help="Доля среди успешно обработанных запросов.")

    by_day = frame.groupby("day")[["succeeded", "queued", "failed"]].sum().rename(columns=STATUSES)
    st.subheader("Запросы по дате подачи, UTC")
    st.bar_chart(by_day)

    successful = frame[frame["succeeded"] > 0].copy()
    st.subheader("Средний прогноз по часу")
    if successful.empty:
        st.info("График появится после успешного прогноза и обновления витрины.")
    else:
        # Учитываем размер каждой группы. День с одним прогнозом не должен
        # иметь такой же вес, как день с десятком прогнозов на тот же час.
        successful["rentals"] = successful["mean_rentals"] * successful["succeeded"]
        by_hour = successful.groupby("hour")[["rentals", "succeeded"]].sum()
        mean = (by_hour["rentals"] / by_hour["succeeded"]).rename("Выдач за час")
        mean.index = [format_hour(int(value)) for value in mean.index]
        st.bar_chart(mean)
    updated = pd.to_datetime(frame["updated_at"], utc=True).max()
    st.caption(f"Последнее обновление данных {updated:%d.%m.%Y %H:%M:%S UTC}.")


def main() -> None:
    st.set_page_config(page_title="Велопульс", layout="wide")
    st.title("Велопульс")
    st.markdown("Почасовой прогноз выдач городского велопроката для диспетчера смены.")
    with st.sidebar:
        st.header("Рабочее место")
        pages = {"Прогноз": forecast_page, "История": history_page, "Аналитика": analytics_page}
        page = st.radio("Раздел", pages.keys())
        st.divider()
        st.link_button("Swagger / OpenAPI", SWAGGER_URL)
        st.link_button("Дашборд Grafana", GRAFANA_URL)
        st.caption("Учебная модель на данных велопроката Сеула.")
    pages[page]()


if __name__ == "__main__":
    main()
