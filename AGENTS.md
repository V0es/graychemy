# Working on Graychemy

Graychemy is a typed, asynchronous Python library for declarative, read-only
Graylog REST searches. The query syntax follows SQLAlchemy 2 conventions and
models use Pydantic 2. Keep ORM sessions, CRUD, units of work and change tracking
outside the library's scope.

## Documentation and scope

- Follow the current public
  API and its tests when updating examples. Version 0.1 includes model streams,
  public batches, CSV and JSONL export, and server-side grouped aggregations
  through `aggregate(Model).to(ResultModel)`.
- Document available behavior and verified examples in English in [README.md](README.md).
  Keep contributor and release procedures in [CONTRIBUTING.md](CONTRIBUTING.md),
  release changes in [CHANGELOG.md](CHANGELOG.md), and engineering conventions here.
  Keep Graylog deployment configuration outside the Python package.
- Write English Google-style docstrings for classes, functions and methods in
  `src/graychemy/`. Explain behavior and use Args, Returns, Yields, Raises,
  Attributes and Examples sections where applicable. Describe generator output
  under Yields and leave types in annotations. In `examples/`, explain key
  steps with short English comments next to the code.

## Implementation boundaries

- Export the stable API from `graychemy`. Keep AST nodes, HTTP transport and
  wire formats internal. Preserve `py.typed` and the inferred model type from
  query construction through iteration. Resolve public typing issues without
  `Any`, casts or global suppressions.
- Isolate descriptors and Pydantic integration in the model layer.
  For `status: Mapped[int] = Field(alias="http_status")`, verify class access
  as `Column[int]` and instance access as `int`, at runtime and with Pyright.
  Preserve inheritance, aliases, validators, defaults and the distinction
  between a missing field and a nullable value. Ignore extra response fields.
- Build expressions from original Python values. Use frozen, slotted
  dataclasses and immutable collections for queries and AST nodes. Each
  builder method returns a new query. Combine conditions within and across
  `where()` calls with AND. Support parenthesized expressions with `&`, `|`
  and `~`. Boolean coercion must raise an error.
- Keep compilation free of network calls. Centralize field-name validation,
  alias resolution, parentheses and literal escaping in the compiler.
- The Graylog adapter selects endpoints and decodes responses. The transport
  owns authentication, connections and timeouts through `httpx.AsyncClient`.
  The client coordinates execution and model validation.
- Resolve the default one-hour interval once when iteration starts. Require
  timezone-aware absolute bounds and normalize them to UTC. Apply the limit
  across the entire result set, including when Graylog returns an oversized
  CSV chunk. Read all matches when the limit is omitted.
- Use bounded JSON for limits up to 10,000 and incremental CSV beyond that
  window. Reject unsupported sorting. Consume results on demand without
  local sorting or restarting a stream after yielding a model. On validation
  failure, report the one-based record position and chain the original error.
  Release resources on exhaustion, cancellation, failure and explicit closure.
- Batch validated models and publish completed exports atomically. Compute
  grouped metrics on the server and validate returned rows with the result model.

## Development and verification

Use uv and Python 3.14 for development. Keep pyproject.toml and uv.lock in
sync. When changing Python compatibility, run strict Pyright and the offline
unit and typing suites on Python 3.12 through 3.15. Use `assert_type` and
negative Pyright cases for public types and `httpx.MockTransport` for offline
HTTP tests.

Run applicable checks from the repository root.

```sh
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ruff check --select D --config 'lint.pydocstyle.convention="google"' src
uv run --locked pyright
uv run --locked pytest tests/unit tests/typing
uv run --locked pytest --compose
uv build
uv run --locked python tests/packaging/check_dist.py
```

Target Graylog Open 7.2.x. The isolated Compose suite defaults to 7.2.3.
The [contract fixtures](tests/fixtures/graylog72/README.md) record observed
endpoint behavior and supply synthetic responses for offline tests. Use these
fixtures for established behavior. For manual checks use the existing Graylog
instance configured in `.env`. Preserve its Docker volumes when changing
versions. Use the disposable Compose project for automated integration tests.

For a manual completeness check, run
`uv run python -m tests.helpers.seed --count 50000 --days 7` against the
local GELF HTTP input. Filter by the printed dataset ID in `seed_run`, wait
for indexing and cover the entire run with the query interval. Verify both
the record count and the set of sequence numbers to catch gaps and duplicates.

Keep secrets in the local `.env` and use placeholders in `.env.example`.
Exclude tokens, passwords, authorization headers and full log messages from
diagnostics, fixtures and documentation. Use synthetic records for examples.
