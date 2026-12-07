"""Server-side wiring for the migrated Homework 5 checkpoint schema."""

from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Error as PostgresError, connect
from psycopg.rows import dict_row


@contextmanager
def open_checkpointer(dsn: str) -> Iterator[PostgresSaver]:
    """Open the pinned saver after checking the pre-applied migration ledger."""
    try:
        connection = connect(
            dsn,
            autocommit=True,
            row_factory=dict_row,
            prepare_threshold=None,
            connect_timeout=10,
        )
    except (PostgresError, ValueError):
        raise RuntimeError("Could not connect to the checkpoint database. Check the pooler URI and permissions.") from None
    with connection:
        try:
            connection.execute("SET statement_timeout = '15s'")
            connection.execute("SET search_path TO inventory_checkpoints")
            schema = connection.execute("SELECT current_schema() AS name").fetchone()["name"]
            versions = tuple(row["v"] for row in connection.execute(
                "SELECT v FROM inventory_checkpoints.checkpoint_migrations ORDER BY v"
            ))
        except PostgresError:
            raise RuntimeError("The pre-applied inventory checkpoint migration is required.") from None
        if schema != "inventory_checkpoints" or versions != tuple(range(10)) or len(PostgresSaver.MIGRATIONS) != 10:
            raise RuntimeError("Checkpoint schema or versions differ from the pinned migration (0 through 9).")
        yield PostgresSaver(connection)
