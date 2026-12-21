"""SQLite connection, schema inspection and independent execution policy."""

import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from .policy import FUNCTION_NAMES, QueryPlan, QueryRejected

Exposure = dict[str, frozenset[str]]
Cell = str | int | float | None
MAX_ROWS = 100
PROGRESS_INTERVAL = 100
MAX_CELL_BYTES = 16_384
_RESULT_TYPES = (str, int, float, type(None))


@dataclass(frozen=True)
class Column:
    name: str
    datatype: str


@dataclass(frozen=True)
class Schema:
    tables: dict[str, tuple[Column, ...]]

    def describe(self) -> str:
        return "\n".join(
            f"{name}({', '.join(f'{column.name} {column.datatype}' for column in columns)})"
            for name, columns in self.tables.items()
        )


@dataclass(frozen=True)
class Rows:
    columns: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]
    truncated: bool


class ReadOnlyDatabase:
    def __init__(
        self,
        path: Path,
        exposure: Exposure,
        *,
        max_rows: int = 25,
        max_instructions: int = 200_000,
        timeout_seconds: float = 0.25,
    ) -> None:
        if type(max_rows) is not int or not 1 <= max_rows <= MAX_ROWS:
            raise ValueError("max_rows must be between 1 and 100")
        if (
            type(max_instructions) is not int
            or max_instructions < PROGRESS_INTERVAL
            or not isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("SQLite query budgets must be positive")
        if not exposure or any(not columns for columns in exposure.values()):
            raise ValueError("configure at least one exposed column per table")
        self.path = path.resolve()
        self.exposure = {
            table.lower(): frozenset(column.lower() for column in columns)
            for table, columns in exposure.items()
        }
        self.max_rows = max_rows
        self.max_instructions = max_instructions
        self.timeout_seconds = timeout_seconds

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.1)
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("PRAGMA trusted_schema = OFF")
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_CELL_BYTES)
            connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 8_192)
        except sqlite3.Error:
            connection.close()
            raise
        return connection

    def schema(self) -> Schema:
        tables = {}
        try:
            with closing(self._connect()) as connection:
                available = set(
                    name.lower()
                    for (name,) in connection.execute(
                        "SELECT name FROM pragma_table_list "
                        "WHERE schema = 'main' AND type = 'table'"
                    )
                )
                for name, exposed in sorted(self.exposure.items()):
                    if name not in available:
                        raise QueryRejected(f"configured table {name} is missing or unsupported")
                    columns = tuple(
                        Column(column, datatype)
                        for column, datatype in connection.execute(
                            "SELECT name, type FROM pragma_table_xinfo(?, 'main') WHERE hidden = 0",
                            (name,),
                        )
                        if column.lower() in exposed
                    )
                    if {column.name.lower() for column in columns} != exposed:
                        raise QueryRejected(f"configured columns for {name} are unavailable")
                    tables[name] = columns
        except sqlite3.Error as exc:
            raise QueryRejected("could not inspect the read-only database") from exc
        return Schema(tables)

    def _authorize(
        self,
        action: int,
        table: str | None,
        detail: str | None,
        database: str | None,
        source: str | None,
    ) -> int:
        if source is not None:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and detail and detail.lower() in FUNCTION_NAMES:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and table:
            allowed = self.exposure.get(table.lower())
            # An unqualified COUNT(*) can report an empty column and no database name.
            if allowed and detail == "" and database in {"main", None}:
                return sqlite3.SQLITE_OK
            if allowed and database == "main" and detail and detail.lower() in allowed:
                return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def execute(self, plan: QueryPlan) -> Rows:
        operations = 0
        deadline = time.monotonic() + self.timeout_seconds

        def stop() -> int:
            nonlocal operations
            operations += PROGRESS_INTERVAL
            return int(operations >= self.max_instructions or time.monotonic() >= deadline)

        try:
            with closing(self._connect()) as connection:
                connection.set_authorizer(self._authorize)
                connection.set_progress_handler(stop, PROGRESS_INTERVAL)
                cursor = connection.execute(plan.sql, plan.parameters)
                columns = tuple(column[0] for column in cursor.description)
                values = cursor.fetchmany(self.max_rows + 1)
        except sqlite3.Error as exc:
            raise QueryRejected("SQLite denied or interrupted the query") from exc

        values_to_return = values[: self.max_rows]
        if any(
            not isinstance(cell, _RESULT_TYPES) or (isinstance(cell, float) and not isfinite(cell))
            for row in values_to_return
            for cell in row
        ):
            raise QueryRejected("result contains unsupported SQLite values")
        return Rows(columns, tuple(values_to_return), len(values) > self.max_rows)
