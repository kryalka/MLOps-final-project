"""Подключение к базе данных прогнозов."""

import os

import psycopg
from psycopg.rows import dict_row


def connect() -> psycopg.Connection:
    return psycopg.connect(
        os.getenv("DATABASE_URL", "postgresql://velopulse:velopulse-local@localhost/velopulse"),
        connect_timeout=3,
        options="-c timezone=UTC -c statement_timeout=15000",
        row_factory=dict_row,
    )
