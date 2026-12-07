"""Operator-only notebook helpers for the Stage 1 private database functions."""

from uuid import UUID

import psycopg
from pydantic import TypeAdapter

from inventory_tools import Scenario, _config_value  # notebook-inline


def _operator_call(statement, args, dsn):
    try:
        with psycopg.connect(dsn or _config_value("SUPABASE_DB_URL"), connect_timeout=10) as connection:
            connection.execute("SET LOCAL statement_timeout = '15s'")
            result = connection.execute(statement, args).fetchone()
            return result[0]
    except (psycopg.Error, ValueError):
        raise RuntimeError("Operator outcome is unconfirmed. Inspect the current run and clock before retrying.") from None


def reset_scenario(scenario: Scenario, *, dsn: str | None = None) -> UUID:
    """Restore the selected demo fixtures and return the new run UUID."""
    value = TypeAdapter(Scenario).validate_python(scenario)
    return _operator_call("SELECT inventory.reset_demo(%s)", (value,), dsn)


def receive_due(run_id: UUID | str, *, dsn: str | None = None) -> int:
    """Receive due orders after the operator has separately advanced the clock."""
    return _operator_call("SELECT inventory.receive_due(%s)", (UUID(str(run_id)),), dsn)


def advance_clock(run_id: UUID | str, days: int, *, dsn: str | None = None):
    """Advance the simulation without receiving orders automatically."""
    if type(days) is not int or not 1 <= days <= 365:
        raise ValueError("Advance by 1 to 365 whole days.")
    return _operator_call("SELECT inventory.advance_clock(%s,%s)", (UUID(str(run_id)), days), dsn)


def north_paper_master_lead(*, dsn: str | None = None) -> int:
    """Read the North paper master lead for the disruption acceptance check."""
    return _operator_call(
        "SELECT lead_days FROM inventory.supplier_products WHERE supplier = %s AND sku = %s",
        ("NORTH", "PAPER"), dsn,
    )
