"""Read-only, sandboxed SQL execution for the agent's fallback tool."""

from __future__ import annotations

import re
import threading

import duckdb
import pandas as pd

from hoopql.db import DB_PATH

MAX_ROWS = 200
TIMEOUT_S = 10.0

_FORBIDDEN = re.compile(
    r"\b(attach|detach|copy|export|import|install|load|pragma|set|reset|call|create|insert|"
    r"update|delete|drop|alter|checkpoint|vacuum|read_csv\w*|read_parquet|read_json\w*|"
    r"read_text|read_blob|glob|parquet_scan|sniff_csv)\b",
    re.IGNORECASE,
)


class SQLError(Exception):
    pass


def _sandboxed_connection() -> duckdb.DuckDBPyConnection:
    """Read-only connection with file/URL/extension access off and settings locked.

    DuckDB shares one database instance per file within a process, so these
    settings persist (and stay locked) for later connections in the same process.
    """
    con = duckdb.connect(str(DB_PATH), read_only=True)
    external, locked = con.execute(
        "SELECT current_setting('enable_external_access'), current_setting('lock_configuration')"
    ).fetchone()
    if not locked:
        if external:
            con.execute("SET enable_external_access = false")  # no files, URLs or extensions
        con.execute("SET lock_configuration = true")  # queries cannot undo the above
    elif external:
        con.close()
        raise SQLError("SQL sandbox is unavailable: configuration is locked with external access on.")
    return con


def run_select(query: str, max_rows: int = MAX_ROWS) -> tuple[pd.DataFrame, bool]:
    """Run one SELECT query. Returns (rows, truncated)."""
    q = query.strip().rstrip(";").strip()
    if ";" in q:
        raise SQLError("Only one statement is allowed.")
    if not re.match(r"^(select|with|from)\b", q, re.IGNORECASE):
        raise SQLError("Only SELECT queries are allowed.")
    if _FORBIDDEN.search(q):
        raise SQLError("Query uses a statement or function that is not allowed.")

    con = _sandboxed_connection()
    timer = threading.Timer(TIMEOUT_S, con.interrupt)
    timer.start()
    try:
        df = con.execute(f"SELECT * FROM ({q}) AS _q LIMIT {max_rows + 1}").df()
    except duckdb.InterruptException as e:
        raise SQLError(f"Query took longer than {TIMEOUT_S:.0f}s and was stopped.") from e
    except duckdb.Error as e:
        raise SQLError(str(e).split("\n")[0]) from e
    finally:
        timer.cancel()
        con.close()
    truncated = len(df) > max_rows
    return df.head(max_rows), truncated
