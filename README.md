# Text-to-SQL Agent

Ask a question about a SQLite dataset and receive the generated SQL, its bound parameters, and
the query result as JSON. The offline demo uses a synthetic commerce dataset with four customers
and six orders. It requires no model credentials and sends no data over the network after setup.

## Run the demo

Install [uv](https://docs.astral.sh/uv/) and use Python 3.11+ with SQLite 3.37+.

~~~bash
uv sync --locked
uv run --locked text-to-sql "Show paid revenue by region"
uv run --locked text-to-sql "How many orders are there?"
uv run --locked text-to-sql "List customers in north" --max-rows 1
~~~

The first question returns the following result. Currency is stored as integer cents.

~~~json
{
  "columns": ["region", "revenue_cents"],
  "rows": [["north", 10000], ["south", 8200], ["east", 3100]],
  "truncated": false
}
~~~

The offline planner implements the three question patterns above. Use a different region to see
an empty result or pass an unsupported question to see a clear error. A rejected question exits
with code 2 and writes its message to stderr. Successful results go to stdout for scripting.

## How it works

~~~mermaid
flowchart LR
    Q[Question] --> P[Planner]
    S[Allowlisted schema] --> P
    P --> V[SQL and bound parameters]
    V --> A[SQLGlot validation]
    A --> R[SQLite read-only execution]
    R --> J[Rows and truncation as JSON]
~~~

1. The application introspects explicitly exposed tables and columns. The fixture contains an
   internal notes column that stays out of the planner schema and query results.
2. The planner returns a SQL template and positional parameters. SQLGlot parses a single SELECT
   against a small allowlist of expressions and approved tables. The subset covers filters,
   explicit inner joins, grouping, aggregation, ordering, and bounded limits.
3. SQLite opens the file with `mode=ro` and sets `query_only`. A separate authorizer denies
   unapproved actions, tables, columns, and functions. The execution path sets a VM instruction
   budget, checks elapsed time periodically, sizes values, and caps returned rows.
4. Results include column names and a truncation flag. An explicit smaller SQL LIMIT expresses
   a limit in the query itself. The truncation flag reports additional rows beyond the CLI cap.

## Optional live planner

Set `OPENAI_API_KEY` in your environment and choose a model that supports structured outputs.

~~~bash
uv run --locked text-to-sql --provider openai --model gpt-4o-mini \
  "What was the average value of paid orders in February?"
~~~

The configured provider receives the question and names and types of exposed columns. SQLite rows
stay local. The live provider integration has HTTP mock coverage. The test suite needs no API
key and makes no live model requests. The provider adapter refuses redirects and compressed
responses, bounds response size, and sets a 10-second HTTP operation timeout.

Pass `--database /path/to/commerce.sqlite` to use a local file with the demo schema. To query a
different schema, construct `ReadOnlyDatabase` in Python with your own exposed-column policy
and choose a planner implementing the `Planner` protocol. Use an application-controlled database
path and exposure policy.

## Verification

~~~bash
uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked bandit -r src
~~~

The tests exercise offline answers, parameter handling, column-level authorization, truncation,
the SQLite instruction budget, and model response handling.

This project is a local, single-database reference implementation. Real deployments need
authentication, data access rules at the user or tenant level, and a trusted process that
controls the database file. Schema constraints and runtime authorization protect the database.
They cannot determine whether a valid query answers the user’s question. Review query semantics
before relying on results. The HTTP timeout covers individual network operations, not a total
wall-clock deadline. Live provider behavior, database provisioning, deployment monitoring, and
multi-tenant isolation require validation in the intended environment. See the
[interview notes](docs/interview-notes.md) for design trade-offs.

See the [local verification report](docs/verification.md) for the recorded checks.
