"""Saves call measurements to Postgres (Neon) so hosted calls survive restarts.

Used only when DATABASE_URL is set. Latency, cost and the call transcript are stored
(shown on the results page); phone numbers are not.
"""

from __future__ import annotations

import os
from typing import Any

import psycopg
from psycopg.types.json import Json

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id          text PRIMARY KEY,
    direction   text NOT NULL,
    model       text NOT NULL,
    settings    jsonb NOT NULL,
    started_at  timestamptz NOT NULL,
    duration_s  double precision NOT NULL,
    dial_failed boolean NOT NULL,
    turns       jsonb NOT NULL,
    cost        jsonb NOT NULL,
    transcript  jsonb
)
"""
# tables created before transcripts were stored
ADD_TRANSCRIPT = "ALTER TABLE calls ADD COLUMN IF NOT EXISTS transcript jsonb"
TURN_KEYS = ("turn", "e2e_sdk_ms", "e2e_state_ms", "end_of_turn_ms", "response_ms")


def database_url() -> str:
    return os.getenv("DATABASE_URL", "").strip()


def save(record: dict[str, Any]) -> None:
    with psycopg.connect(database_url(), connect_timeout=5) as conn:
        conn.execute(SCHEMA)
        conn.execute(ADD_TRANSCRIPT)
        conn.execute(
            "INSERT INTO calls (id, direction, model, settings, started_at, duration_s, dial_failed,"
            " turns, cost, transcript)"
            " VALUES (%s, %s, %s, %s, to_timestamp(%s), %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (
                f"{record['call_id']}-{int(record['started_at'])}",
                record["direction"],
                record["model"],
                Json(record["settings"]),
                record["started_at"],
                record["duration_s"],
                "dial_error" in record["events"],
                Json([{k: t[k] for k in TURN_KEYS} for t in record["turns"]]),
                Json(record["cost"]),
                Json(record.get("transcript", [])),
            ),
        )


def load() -> list[dict[str, Any]]:
    """Stored calls, in the shape scripts/report.py reads."""
    with psycopg.connect(database_url(), connect_timeout=5) as conn:
        conn.execute(SCHEMA)
        rows = conn.execute(
            "SELECT direction, model, settings, extract(epoch FROM started_at)::float8, dial_failed, turns, cost "
            "FROM calls ORDER BY started_at"
        ).fetchall()
    return [
        {"direction": d, "model": m, "settings": st, "started_at": s, "turns": t, "cost": c,
         "events": {"dial_error": {}} if failed else {}}
        for d, m, st, s, failed, t, c in rows
    ]
