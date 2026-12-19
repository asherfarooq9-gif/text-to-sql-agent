"""Parse generated SQL and enforce the supported SELECT subset."""

from dataclasses import dataclass
from math import isfinite

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

SqlValue = str | int | float | bool | None
MAX_SQL_BYTES = 4_096
MAX_PARAMETERS = 24
MAX_PARAMETER_BYTES = 512

FUNCTION_NAMES = frozenset({"avg", "count", "max", "min", "sum"})
FUNCTION_TYPES = (exp.Avg, exp.Count, exp.Max, exp.Min, exp.Sum)
EXPRESSION_TYPES = (
    exp.Add,
    exp.Alias,
    exp.And,
    exp.Between,
    exp.Column,
    exp.Distinct,
    exp.Div,
    exp.EQ,
    exp.From,
    exp.Group,
    exp.GT,
    exp.GTE,
    exp.Having,
    exp.Identifier,
    exp.In,
    exp.Is,
    exp.Join,
    exp.Limit,
    exp.Like,
    exp.LT,
    exp.LTE,
    exp.Mul,
    exp.NEQ,
    exp.Not,
    exp.Null,
    exp.Or,
    exp.Order,
    exp.Ordered,
    exp.Paren,
    exp.Placeholder,
    exp.Star,
    exp.Sub,
    exp.Table,
    exp.TableAlias,
    exp.Where,
)


class QueryRejected(ValueError):
    """The question, query plan, or database operation violated the query contract."""


@dataclass(frozen=True)
class QueryPlan:
    sql: str
    parameters: tuple[SqlValue, ...] = ()


def validate(plan: QueryPlan, table_names: frozenset[str]) -> QueryPlan:
    if not isinstance(plan, QueryPlan) or not isinstance(plan.sql, str):
        raise QueryRejected("the planner must return a query plan")
    if not plan.sql.strip() or not _fits_in_utf8(plan.sql, MAX_SQL_BYTES):
        raise QueryRejected("SQL must be between 1 and 4096 bytes")
    _validate_parameters(plan.parameters)

    try:
        statements = sqlglot.parse(plan.sql, read="sqlite")
        if len(statements) != 1 or not isinstance(statements[0], exp.Select):
            raise QueryRejected("expected exactly one SELECT statement")
        statement = statements[0]
        placeholders = 0
        tables = 0
        for node in statement.walk():
            if node is statement:
                continue
            if not isinstance(node, (*EXPRESSION_TYPES, *FUNCTION_TYPES)):
                raise QueryRejected(f"SQL expression is outside the allowed subset: {node.key}")
            if isinstance(node, exp.Table):
                if node.db or node.catalog or node.name.lower() not in table_names:
                    raise QueryRejected("query references an unapproved table")
                tables += 1
            elif isinstance(node, exp.Placeholder):
                if node.this:
                    raise QueryRejected("use positional ? placeholders")
                placeholders += 1
            elif isinstance(node, exp.Star) and not isinstance(node.parent, exp.Count):
                raise QueryRejected("name the requested columns explicitly")
            elif isinstance(node, exp.Join) and (
                node.side
                or node.method
                or node.kind not in {"", "INNER"}
                or node.args.get("on") is None
                or isinstance(node.args.get("on"), exp.Boolean)
            ):
                raise QueryRejected("only INNER JOIN with an explicit ON condition is supported")

        if not tables:
            raise QueryRejected("SELECT must read an approved table")
        if placeholders != len(plan.parameters):
            raise QueryRejected("placeholder count must match the number of parameters")

        limit = statement.args.get("limit")
        sql = statement.sql(dialect="sqlite", comments=False)
        if limit is not None and not isinstance(limit.expression, exp.Placeholder):
            raise QueryRejected("LIMIT requires a bound integer")
        if limit is not None:
            # LIMIT is emitted last in the supported subset, which excludes OFFSET.
            value = plan.parameters[-1]
            if type(value) is not int or not 1 <= value <= 100:
                raise QueryRejected("LIMIT must be an integer between 1 and 100")
    except (SqlglotError, RecursionError) as exc:
        raise QueryRejected("SQL could not be parsed or rendered") from exc

    return QueryPlan(sql, plan.parameters)


def _validate_parameters(parameters: tuple[SqlValue, ...]) -> None:
    if not isinstance(parameters, tuple) or len(parameters) > MAX_PARAMETERS:
        raise QueryRejected("expected a tuple of at most 24 bound parameters")
    for value in parameters:
        if value is None or type(value) is bool:
            continue
        if type(value) is int and -(2**63) <= value < 2**63:
            continue
        if type(value) is float and isfinite(value):
            continue
        if type(value) is str and _fits_in_utf8(value, MAX_PARAMETER_BYTES):
            continue
        raise QueryRejected(
            "bound parameters must be short strings, finite numbers, booleans or null"
        )


def _fits_in_utf8(value: str, byte_limit: int) -> bool:
    try:
        return len(value.encode("utf-8")) <= byte_limit
    except UnicodeEncodeError:
        return False
