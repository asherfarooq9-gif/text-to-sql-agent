"""Orchestrate question validation, planning, policy checks and execution."""

from dataclasses import dataclass
from typing import Protocol

from .database import ReadOnlyDatabase, Rows, Schema
from .policy import QueryPlan, QueryRejected, validate


class Planner(Protocol):
    def plan(self, question: str, schema: Schema) -> QueryPlan: ...


@dataclass(frozen=True)
class Answer:
    query: QueryPlan
    result: Rows


class TextToSqlAgent:
    def __init__(self, database: ReadOnlyDatabase, planner: Planner) -> None:
        self.database = database
        self.planner = planner

    def ask(self, question: str) -> Answer:
        question = question.strip()
        if not question or len(question) > 400:
            raise QueryRejected("question must contain between 1 and 400 characters")
        try:
            question.encode("utf-8")
        except UnicodeEncodeError:
            raise QueryRejected("question must be valid UTF-8 text") from None
        schema = self.database.schema()
        draft = self.planner.plan(question, schema)
        query = validate(draft, frozenset(schema.tables))
        return Answer(query, self.database.execute(query))
