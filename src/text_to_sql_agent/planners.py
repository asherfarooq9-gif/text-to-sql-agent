"""Offline question planner and opt-in model integration."""

import json
import re

import httpx

from .database import Schema
from .policy import QueryPlan, QueryRejected

OPENAI_URL = "https://api.openai.com/v1/chat/completions"
_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": "string"},
        "parameters": {
            "type": "array",
            "items": {
                "anyOf": [
                    {"type": "string"},
                    {"type": "number"},
                    {"type": "boolean"},
                    {"type": "null"},
                ]
            },
        },
    },
    "required": ["sql", "parameters"],
    "additionalProperties": False,
}


class DemoPlanner:
    """Map known demo questions deterministically for offline development and tests."""

    def plan(self, question: str, schema: Schema) -> QueryPlan:
        if {"customers", "orders"} - schema.tables.keys():
            raise QueryRejected("the demo planner requires the sample customer and order schema")
        normalized = " ".join(question.lower().rstrip("?").split())
        if normalized in {"how many orders are there", "count orders"}:
            return QueryPlan("SELECT COUNT(*) AS order_count FROM orders")
        if normalized in {"show paid revenue by region", "paid revenue by region"}:
            return QueryPlan(
                """
                SELECT customers.region, SUM(orders.total_cents) AS revenue_cents
                FROM orders INNER JOIN customers ON orders.customer_id = customers.customer_id
                WHERE orders.status = ?
                GROUP BY customers.region
                ORDER BY revenue_cents DESC, customers.region
                """,
                ("paid",),
            )

        if match := re.fullmatch(r"(?:list|show) (?:the )?customers in (.{1,40})", normalized):
            return QueryPlan(
                """
                SELECT display_name, region FROM customers
                WHERE region = ? ORDER BY display_name
                """,
                (match[1],),
            )

        raise QueryRejected(
            "demo planner supports order counts, paid revenue by region, and customers by region"
        )


class OpenAIPlanner:
    """Request a typed plan without exposing rows or granting database access."""

    def __init__(self, client: httpx.Client, api_key: str, model: str = "gpt-4o-mini") -> None:
        self.client = client
        self.api_key = api_key
        self.model = model

    def plan(self, question: str, schema: Schema) -> QueryPlan:
        instructions = (
            "Draft one read-only SQLite SELECT for the question. Only reference tables and "
            "columns from the schema provided below. Use ? for every literal value and "
            "supply positional parameters in SQL order. LIMIT, if used, binds an integer "
            "from 1 to 100. Name result columns explicitly. COUNT(*) is allowed. "
            "Use explicit INNER JOIN with ON for joins. Avoid CTEs, subqueries, and "
            "window functions. Available aggregate functions are AVG, COUNT, MAX, MIN, SUM. "
            "Return an empty SQL string and empty parameters if the schema cannot answer."
        )
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "system", "content": f"Available schema:\n{schema.describe()}"},
                {"role": "user", "content": question},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "sqlite_query",
                    "strict": True,
                    "schema": _RESPONSE_SCHEMA,
                },
            },
            "max_completion_tokens": 512,
        }

        body = bytearray()
        try:
            with self.client.stream(
                "POST",
                OPENAI_URL,
                headers={"Authorization": f"Bearer {self.api_key}", "Accept-Encoding": "identity"},
                json=payload,
                timeout=10.0,
                follow_redirects=False,
            ) as response:
                response.raise_for_status()
                encoding = response.headers.get("content-encoding", "identity").strip().lower()
                if encoding != "identity":
                    raise QueryRejected("model response used unsupported content encoding")
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > 65_536:
                        raise QueryRejected("model response exceeded its size limit")
                    body.extend(chunk)
            choice = json.loads(body)["choices"][0]
            if choice["finish_reason"] != "stop" or choice["message"].get("refusal"):
                raise QueryRejected("model did not return a complete query plan")
            plan = json.loads(choice["message"]["content"])
            if set(plan) != {"sql", "parameters"} or not isinstance(plan["parameters"], list):
                raise QueryRejected("model returned an invalid query plan")
            return QueryPlan(plan["sql"], tuple(plan["parameters"]))
        except httpx.HTTPError as exc:
            raise QueryRejected("model request failed") from exc
        except (KeyError, IndexError, TypeError, UnicodeError, json.JSONDecodeError) as exc:
            raise QueryRejected("model returned an invalid query plan") from exc
