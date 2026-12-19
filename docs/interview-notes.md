# Interview notes

## Two-minute walkthrough

Run `uv run --locked text-to-sql "Show paid revenue by region"`. Trace the bound
parameter `paid` through the generated join, aggregation and JSON result. For the sample
data, Cedar Studio contributes 4,500 cents and Elm Works contributes 5,500 cents to north.
Cedar Studio’s pending order is excluded. Then run
`uv run --locked text-to-sql "List customers in north" --max-rows 1` and explain how
the service detects a truncated result without issuing a separate count.

## Design questions

- **Where is the trust boundary?** The planner can be anywhere from a rule set to a hosted
  LLM. It returns a proposal. Application-owned configuration controls the database path and
  exposed schema. The SQL parser checks permitted syntax, SQLite checks access at execution,
  and SQLite binds values independently of the query text.
- **Why keep both the parser and SQLite authorizer?** The parser defines the SQL subset and
  gives understandable rejection reasons. SQLite resolves aliases, joins, columns and function
  calls against the actual schema. Its authorizer enforces access with those resolved names.
  Read-only opening and `query_only` also constrain the database connection.
- **How are expensive reads controlled?** The SQLite progress handler checks the VM work and
  elapsed time once per operation interval. The output cap protects consumers and the size cap
  bounds individual values. A busy database can fail a query without changing state.
- **What does the offline fake validate?** Known questions run through schema inspection,
  validation and real SQLite queries. A separate mock exercises the hosted planner’s HTTP
  contract. These checks validate application behavior. Model accuracy needs a labeled set
  of diverse questions and held-out schemas.
- **What would you measure next?** Compare execution results with hand-labeled answers,
  measure incorrect acceptance and rejection on separate policy fixtures, and capture
  provider and database latency independently. Review order-sensitive results, explicit limits,
  empty result sets and ambiguous questions separately.
- **What changes for a shared service?** Bind each authenticated principal to a server-defined
  dataset and permission policy, add per-tenant query quotas, and record operational metadata
  with retention rules. Enforce row-level access in the data layer where the application can
  test and track it. Keep customer data out of diagnostic logs.
