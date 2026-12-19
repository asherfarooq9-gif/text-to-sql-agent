import pytest

from text_to_sql_agent import QueryPlan, QueryRejected
from text_to_sql_agent.policy import validate

TABLES = frozenset({"customers", "orders"})


@pytest.mark.parametrize(
    ("sql", "params", "message"),
    [
        ("", (), "between 1 and 4096"),
        ("SELECT x FROM orders " + " " * 4_096, (), "between 1 and 4096"),
        ("SELECT name FROM products", (), "unapproved table"),
        ("SELECT * FROM orders", (), "name the requested columns"),
        ("SELECT DISTINCT region FROM customers LIMIT ?", (101,), "LIMIT must be an integer"),
        ("SELECT order_id FROM orders LIMIT ?", (True,), "LIMIT must be an integer"),
        ("SELECT order_id FROM orders WHERE status = ?", (), "placeholder count"),
        ("SELECT order_id FROM orders WHERE status = 'paid'", (), "outside the allowed subset"),
        ("SELECT order_id FROM orders WHERE status = :status", ("paid",), "positional"),
        (
            "SELECT order_id FROM orders JOIN customers",
            (),
            "explicit ON",
        ),
        ("SELECT order_id FROM orders WHERE status = ?", ("x" * 513,), "short strings"),
        ("SELECT order_id FROM orders WHERE order_id = ?", (float("inf"),), "finite numbers"),
        ("SELECT order_id FROM orders WHERE order_id = ?", (2**63,), "finite numbers"),
        ("SELECT ( FROM orders", (), "could not be parsed"),
        ("UPDATE orders SET status = ?", ("paid",), "exactly one SELECT"),
    ],
)
def test_validation_policy_denials(sql: str, params: tuple, message: str) -> None:
    with pytest.raises(QueryRejected, match=message):
        validate(QueryPlan(sql, params), TABLES)


def test_accepts_parameterized_aggregate_with_ordering() -> None:
    draft = QueryPlan(
        "SELECT status, COUNT(*) AS number FROM orders "
        "WHERE ordered_on >= ? GROUP BY status ORDER BY number DESC",
        ("2025-01-01",),
    )
    approved = validate(draft, TABLES)
    assert approved.parameters == draft.parameters
    assert approved.sql == draft.sql
