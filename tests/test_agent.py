import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from text_to_sql_agent import QueryPlan, QueryRejected, ReadOnlyDatabase, TextToSqlAgent
from text_to_sql_agent.database import Schema
from text_to_sql_agent.planners import DemoPlanner
from text_to_sql_agent.sample import DEMO_EXPOSURE


class FixedPlanner:
    def __init__(self, query: QueryPlan) -> None:
        self.query = query

    def plan(self, question: str, schema: Schema) -> QueryPlan:
        return self.query


@pytest.mark.parametrize(
    ("question", "columns", "rows"),
    [
        ("How many orders are there?", ("order_count",), ((6,),)),
        (
            "Show paid revenue by region",
            ("region", "revenue_cents"),
            (("north", 10_000), ("south", 8_200), ("east", 3_100)),
        ),
        (
            "List customers in north",
            ("display_name", "region"),
            (("Cedar Studio", "north"), ("Elm Works", "north")),
        ),
        ("List customers in west", ("display_name", "region"), ()),
    ],
)
def test_offline_questions(
    sample_path: Path, question: str, columns: tuple[str, ...], rows: tuple
) -> None:
    agent = TextToSqlAgent(ReadOnlyDatabase(sample_path, DEMO_EXPOSURE), DemoPlanner())
    result = agent.ask(question).result
    assert result.columns == columns
    assert result.rows == rows
    assert result.truncated is False


def test_schema_contains_only_configured_columns(sample_path: Path) -> None:
    description = ReadOnlyDatabase(sample_path, DEMO_EXPOSURE).schema().describe()
    assert "customers(customer_id INTEGER, display_name TEXT, region TEXT)" in description
    assert "internal_note" not in description


def test_configured_columns_must_exist(sample_path: Path) -> None:
    db = ReadOnlyDatabase(sample_path, {"customers": frozenset({"newsletter"})})
    with pytest.raises(QueryRejected, match="configured columns"):
        db.schema()


def test_missing_file_does_not_create_database(tmp_path: Path) -> None:
    path = tmp_path / "missing.sqlite"
    with pytest.raises(QueryRejected, match="inspect"):
        ReadOnlyDatabase(path, DEMO_EXPOSURE).schema()
    assert not path.exists()


def test_rows_indicate_truncation(sample_path: Path) -> None:
    agent = TextToSqlAgent(ReadOnlyDatabase(sample_path, DEMO_EXPOSURE, max_rows=1), DemoPlanner())
    result = agent.ask("List customers in north").result
    assert result.rows == (("Cedar Studio", "north"),)
    assert result.truncated is True


def test_bind_order_and_explicit_limit(sample_path: Path) -> None:
    db = ReadOnlyDatabase(sample_path, DEMO_EXPOSURE)
    planner = FixedPlanner(
        QueryPlan(
            "SELECT display_name FROM customers WHERE region = ? ORDER BY display_name LIMIT ?",
            ("north", 1),
        )
    )
    result = TextToSqlAgent(db, planner).ask("First northern customer").result
    assert result.rows == (("Cedar Studio",),)
    assert result.truncated is False


def test_database_denies_unexposed_column(sample_path: Path) -> None:
    db = ReadOnlyDatabase(sample_path, DEMO_EXPOSURE)
    planner = FixedPlanner(QueryPlan("SELECT internal_note FROM customers"))
    with pytest.raises(QueryRejected, match="SQLite denied"):
        TextToSqlAgent(db, planner).ask("Show notes")


def test_database_instruction_budget(sample_path: Path) -> None:
    with closing(sqlite3.connect(sample_path)) as connection, connection:
        connection.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
            ((order_id, 1, "paid", 100, "2025-03-01") for order_id in range(7, 1_007)),
        )
    db = ReadOnlyDatabase(sample_path, DEMO_EXPOSURE, max_instructions=100)
    planner = FixedPlanner(QueryPlan("SELECT SUM(total_cents) FROM orders"))
    with pytest.raises(QueryRejected, match="interrupted"):
        TextToSqlAgent(db, planner).ask("Sum order totals")


@pytest.mark.parametrize("question", ["", " " * 30, "x" * 401])
def test_invalid_question_is_rejected_before_planning(sample_path: Path, question: str) -> None:
    agent = TextToSqlAgent(ReadOnlyDatabase(sample_path, DEMO_EXPOSURE), DemoPlanner())
    with pytest.raises(QueryRejected, match="question must contain"):
        agent.ask(question)


def test_demo_declines_unknown_question(sample_path: Path) -> None:
    agent = TextToSqlAgent(ReadOnlyDatabase(sample_path, DEMO_EXPOSURE), DemoPlanner())
    with pytest.raises(QueryRejected, match="demo planner supports"):
        agent.ask("What is the weather like?")


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), float("-inf"), 0])
def test_invalid_timeout_is_rejected(sample_path: Path, timeout: float) -> None:
    with pytest.raises(ValueError, match="budgets"):
        ReadOnlyDatabase(sample_path, DEMO_EXPOSURE, timeout_seconds=timeout)


@pytest.mark.parametrize("budget", [float("nan"), float("inf"), True, 100.0])
def test_instruction_budget_requires_integer(sample_path: Path, budget: float) -> None:
    with pytest.raises(ValueError, match="budgets"):
        ReadOnlyDatabase(sample_path, DEMO_EXPOSURE, max_instructions=budget)


@pytest.mark.parametrize("max_rows", [True, 1.5, float("nan")])
def test_max_rows_requires_integer(sample_path: Path, max_rows: float) -> None:
    with pytest.raises(ValueError, match="max_rows"):
        ReadOnlyDatabase(sample_path, DEMO_EXPOSURE, max_rows=max_rows)


def test_invalid_unicode_question_is_rejected(sample_path: Path) -> None:
    agent = TextToSqlAgent(ReadOnlyDatabase(sample_path, DEMO_EXPOSURE), DemoPlanner())
    with pytest.raises(QueryRejected, match="UTF-8"):
        agent.ask("Count \ud800 orders")
