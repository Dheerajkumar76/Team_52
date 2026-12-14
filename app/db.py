"""Database connection helper. Use parameterised queries only (%s placeholders)."""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from app.config import database_url


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    """Open a connection that commits on success and rolls back on an exception.

    Example:
        with get_conn() as conn:
            conn.execute("SELECT * FROM claims WHERE claim_id = %s", (claim_id,))
    """
    with psycopg.connect(database_url(), row_factory=dict_row) as conn:
        yield conn
