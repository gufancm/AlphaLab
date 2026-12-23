"""Optional psycopg adapter for the small set of shared parameterized repository queries."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import psycopg

PATH = re.compile(r"json_extract\((body|data|key),'\$\.([a-z_.]+)'\)")


def postgres_sql(sql: str) -> str:
    def field(match: re.Match[str]) -> str:
        column, name = match.groups()
        path = name.replace(".", ",")
        return f"({column}::jsonb #>> '{{{path}}}')"

    sql = sql.replace("json_array_length(json_extract(data,'$.rows'))", "jsonb_array_length(data::jsonb->'rows')")
    return PATH.sub(field, sql).replace("?", "%s")


class Connection:
    def __init__(self, conn: "psycopg.Connection") -> None:
        self.conn = conn

    def execute(self, sql: str, params: tuple = ()) -> "psycopg.Cursor":
        return self.conn.execute(postgres_sql(sql), params)


@contextmanager
def transaction(dsn: str, write: bool) -> Iterator[Connection]:
    import psycopg

    with psycopg.connect(dsn, connect_timeout=5) as conn:
        if write:
            # Serialize short checkpoint mutations, never numerical work, model calls or network fetches.
            conn.execute("SELECT pg_advisory_xact_lock(57810240)")
        yield Connection(conn)
