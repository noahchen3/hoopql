"""Database location and connections."""

from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "hoopql.duckdb"


def connect(read_only: bool = True) -> duckdb.DuckDBPyConnection:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"{DB_PATH} not found. Run: uv run python etl/load_pbpstats.py")
    return duckdb.connect(str(DB_PATH), read_only=read_only)
