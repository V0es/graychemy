# Graychemy

![Python 3.12–3.15](https://img.shields.io/badge/Python-3.12%E2%80%933.15-3776AB?logo=python&logoColor=white)
![Graylog Open 7.2.x](https://img.shields.io/badge/Graylog_Open-7.2.x-FF6000)
[![Pydantic 2](https://img.shields.io/badge/Pydantic-2-E92063?logo=pydantic&logoColor=white)](#models)
[![Offline test coverage](https://codecov.io/gh/V0es/graychemy/branch/master/graph/badge.svg)](https://app.codecov.io/gh/V0es/graychemy)
[![MIT license](https://img.shields.io/badge/license-MIT-555555)](LICENSE)

**Search Graylog with typed Python expressions and stream results as Pydantic models.**

Graychemy’s query syntax is inspired by [SQLAlchemy](https://www.sqlalchemy.org/).

Define the fields you need once. Use them to build queries with `select()`,
then read validated results one at a time with `async for`.

[Installation](#installation) · [Quick start](#quick-start) · [Models](#models) ·
[Building queries](#building-queries) · [Streaming and limits](#streaming-and-limits) ·
[Error handling](#early-exit-and-errors) · [Batches and export](#batches-and-file-export) ·
[Aggregations](#server-aggregations)

## Installation

Graychemy 0.1 supports Python 3.12–3.15 and targets Graylog Open 7.2.x.
The search, export and aggregation behavior below was verified on Graylog Open
7.2.3. Compatibility with earlier Graylog branches is not guaranteed.

From your application directory, install a local checkout with uv.

```sh
uv add /path/to/graychemy
```

If you already have the wheel, run `uv add ./graychemy-0.1.0-py3-none-any.whl`.

## Quick start

Find the **100 most recent HTTP errors** from the payments service over the
last seven days. Set these environment variables before running the
[example script](examples/quick_start.py).

| Variable | Value |
| --- | --- |
| `GRAYLOG_URL` | Graylog REST API base URL, including `/api` |
| `GRAYLOG_TOKEN` | Access token with search permission for the relevant streams |

Adjust `timestamp`, `service` and `http_status` to match your Graylog fields.

```python
import asyncio
import os
from datetime import datetime, timedelta

from pydantic import Field

from graychemy import GraylogClient, GraylogModel, Mapped, desc, select


class RequestLog(GraylogModel):
    timestamp: Mapped[datetime]
    service: Mapped[str]
    status: Mapped[int] = Field(alias="http_status")


async def main() -> None:
    stmt = (
        select(RequestLog)
        .where(RequestLog.service == "payments", RequestLog.status >= 400)
        .last(timedelta(days=7))
        .order_by(desc(RequestLog.timestamp))
        .limit(100)
    )

    async with GraylogClient(
        url=os.environ["GRAYLOG_URL"],
        token=os.environ["GRAYLOG_TOKEN"],
    ) as client:
        async for log in client.stream(stmt):
            print(log.timestamp, log.status)


if __name__ == "__main__":
    asyncio.run(main())
```

The client reuses HTTP connections within its context. The default HTTP timeout
is 30 seconds. Pass `timeout=60` to the constructor to change it.

## Models

The alias `http_status` connects the Python attribute `status` to the Graylog
field for both searches and validation.

| Access | Python type | Example |
| --- | --- | --- |
| On the model class | `Column[int]` | `RequestLog.status >= 400` builds a filter |
| On a result | `int` | `log.status >= 400` returns a boolean |

Graychemy requests all declared model fields and ignores extra response fields.

### Defaults and nullable fields

Models support inheritance, Pydantic validators and defaults. Use `Annotated`
inside `Mapped` for defaults so the field keeps its descriptor type in Pyright.

```python
from typing import Annotated


class DetailedRequest(RequestLog):
    cached: Mapped[Annotated[bool, Field(default=False)]]
    trace_id: Mapped[str | None]
```

Here `cached` can be omitted during validation. The `trace_id` key is required
but its value may be `None`.

> **Note**
> Graylog can return missing data as a literal `"-"` in JSON or an empty cell
> in CSV. Graychemy preserves both because they can also be real values.
> Validation can therefore fail even for nullable fields.

## Building queries

Each method returns a new `Select[RequestLog]`. You can reuse a base query
and independently refine it for different searches.

```python
base = select(RequestLog).where(RequestLog.service == "payments")
retryable = base.where(RequestLog.status.in_([408, 429]) | RequestLog.status.between(500, 599))
recent = retryable.last(timedelta(minutes=15)).limit(20)
production = retryable.streams("your-stream-id")
```

### Filters

| Intent | Expression |
| --- | --- |
| Match both conditions | `(RequestLog.status >= 400) & (RequestLog.status < 500)` |
| Match either condition | `(RequestLog.status == 408) \| (RequestLog.status == 429)` |
| Exclude a value | `~(RequestLog.service == "health")` |
| Match a set of values | `RequestLog.status.in_([408, 429])` |
| Include both endpoints | `RequestLog.status.between(500, 599)` |
| Check field presence | `RequestLog.status.exists()` or `RequestLog.status.is_missing()` |

Multiple arguments to `where()` and successive calls combine with AND.
Parenthesize each comparison when using `&`, `|` or `~`. Python's `and`, `or`,
`not` and chained comparisons raise `TypeError`. An empty `in_()` raises
`ValueError`. Comparing a column to `None` with `==` or `!=` tests absence or presence.

### Time range, streams and ordering

Searches cover **the last hour** by default. Each setting below replaces its
previous value. The two time range methods share one setting.

| Method | Effect |
| --- | --- |
| `.last(duration)` | Search a positive `timedelta` ending when iteration begins. |
| `.between(start, end)` | Search a fixed range using timezone-aware datetimes in increasing order. |
| `.streams(*ids)` | Restrict the search to stream IDs. Call `.streams()` to clear the selection. |
| `.order_by(asc(column))` or `.order_by(desc(column))` | Sort by one field for [bounded searches](#streaming-and-limits) up to 10,000 results. |
| `.limit(n)` | Cap the entire result set at a positive integer. |

### Inspecting a query

`compile()` runs locally. It resolves aliases, validates field names and escapes
string literals. Supply ordinary Python values without pre-escaping them.

```python
compiled = select(RequestLog).where(RequestLog.status >= 400).limit(10).compile()
assert compiled.query == "http_status:>=400"
assert compiled.fields == ("timestamp", "service", "http_status")
assert compiled.limit == 10
```

A query without filters compiles to `*`. Field names may contain ASCII letters,
digits, underscores, periods and hyphens. A period or hyphen cannot come first.
`_exists_` and `_missing_` are reserved. Invalid names, naive datetimes and
non-finite numbers raise `CompileError`.

## Streaming and limits

The first iteration fixes the time range in UTC and starts the request.

| Requested limit | How Graychemy reads results | Explicit sorting |
| --- | --- | --- |
| 1–10,000 | Buffers one bounded JSON response | Supported |
| Over 10,000 or omitted | Decodes CSV incrementally | Raises `UnsupportedQueryError` |

Without a limit, the client requests every match in the interval. Server order
is unspecified without explicit sorting. A fixed time range does not freeze the
index. Concurrent ingestion or deletion can change which messages are visible.
The client does not restart a failed stream.

Graylog 7.2.3 can reject one-sided string and datetime ranges on the CSV endpoint.
For time filtering, prefer query `between()` or `last()`.

### Early exit and errors

Use `aclosing` when leaving a loop early so the response is released immediately.
Record positions start at one. A validation error stops the stream and preserves
the original Pydantic error as `__cause__`.

```python
from contextlib import aclosing

from graychemy import GraylogAPIError, ResultValidationError, TransportError


async def first_failure(client: GraylogClient) -> RequestLog | None:
    stmt = select(RequestLog).where(RequestLog.status >= 500)
    try:
        async with aclosing(client.stream(stmt)) as rows:
            return await anext(rows, None)
    except ResultValidationError as exc:
        print(f"Invalid record at position {exc.position}")
        raise
    except GraylogAPIError as exc:
        print(f"Graylog returned HTTP {exc.status_code}")
        raise
    except TransportError:
        print("Could not complete the Graylog request")
        raise
```

All library exceptions derive from `GraychemyError`. HTTP 401 and 403 map to
`AuthenticationError` and `PermissionDeniedError`. A timeout raises
`GraylogTimeoutError`. Invalid response data raises `ResponseError`.

## Batches and file export

Each call starts a separate search. The same filters, ordering and total limit
apply to all three operations. The following example uses the quick start model.

```python
async def export_errors(client: GraylogClient) -> None:
    stmt = select(RequestLog).where(RequestLog.status >= 400)
    async for batch in client.batches(stmt, size=500):
        print(len(batch), batch[0].timestamp)

    csv_count = await client.export_csv(stmt, "errors.csv")
    jsonl_count = await client.export_jsonl(stmt, "errors.jsonl", by_alias=True)
    print(csv_count, jsonl_count)
```

`batches()` yields independent lists of validated models. Choose a positive
integer size. Only the last list can be shorter. If validation fails, the
unfinished batch is discarded and the error position counts from the start of
the search. Use `aclosing` for early exit, as with `stream()`.

Both exports accept a string or path-like destination and return the number of
models written. They serialize models in Pydantic JSON mode, using Python
attribute names by default and serialization aliases with `by_alias=True`.

| Format | Output in UTF-8 | Empty search |
| --- | --- | --- |
| CSV | Declared fields in order, nested values as JSON, `None` as an empty cell | Header only |
| JSONL | One JSON object per line | Empty file |

The client writes batches to a temporary file in the destination directory.
It publishes the complete file atomically. By default an existing destination
raises `ExportError`. Set `overwrite=True` to replace it on success. The
default mode requires a filesystem supporting hard links. Serialization or
file errors raise `ExportError` with the original cause. Search errors,
validation errors and cancellation propagate to the caller.

## Server aggregations

Graylog computes the metrics and sends back grouped rows. Use `.to()` to
choose a Pydantic model for those rows. This [runnable example](examples/aggregation.py)
counts HTTP errors and averages their duration over the last seven days.

```python
from datetime import timedelta

from pydantic import BaseModel, Field

from graychemy import GraylogClient, GraylogModel, Mapped, aggregate, func


class PaymentLog(GraylogModel):
    service: Mapped[str]
    status: Mapped[int] = Field(alias="http_status")
    duration: Mapped[int] = Field(alias="duration_ms")


class ServiceStats(BaseModel):
    service: str
    requests: int
    avg_duration: float | None


stmt = (
    aggregate(PaymentLog)
    .to(ServiceStats)
    .group_by(PaymentLog.service, limit=100)
    .metrics(
        requests=func.count(),
        avg_duration=func.avg(PaymentLog.duration),
    )
    .where(PaymentLog.status >= 400)
    .last(timedelta(days=7))
)


async def read_stats(client: GraylogClient) -> list[ServiceStats]:
    return await client.aggregate(stmt)
```

The search supports `where()`, `streams()`, `last()` and `between()` just like
`select()`. Specify at least one group and one metric. The result model's field
names must match the grouping attributes and metric keywords exactly. Source
aliases are resolved for Graylog. The client validates each row by attribute
name and raises `ResultValidationError` at the first invalid row.

| Metric | Python result type |
| --- | --- |
| `func.count()` | `int` |
| `func.sum(column)`, `func.avg(column)`, `func.min(column)`, `func.max(column)` | `float \| None` |

Numeric metrics accept integer and float columns, including nullable ones.
When a group had no numeric values, Graylog Open 7.2.3 returned zero for
`sum` and `avg` and a dash for `min` and `max`. Graychemy preserves zeros and
maps a dash in a numeric metric to `None`. Filter with
`.where(PaymentLog.duration.exists())` to exclude messages missing the field
from **all** metrics, including the count.

### Multiple grouping levels

Repeat `group_by()` to add a level. Include each grouping attribute in the
result model. This query counts requests in up to 10 environments per service.
The [runnable example](examples/multiple_group_by.py) filters for HTTP errors
and also calculates the average duration for each service and environment.

```python
class DeploymentLog(PaymentLog):
    environment: Mapped[str]


class DeploymentStats(BaseModel):
    service: str
    environment: str
    requests: int


by_environment = (
    aggregate(DeploymentLog)
    .to(DeploymentStats)
    .group_by(DeploymentLog.service, limit=100)
    .group_by(DeploymentLog.environment, limit=10)
    .metrics(requests=func.count())
)
```

Each positive limit applies within its parent group.
Graylog can omit groups beyond the limit and return an
extra `(Empty Value)` group for missing keys. Group keys arrive as strings
and Pydantic can convert them to the declared types. Results are buffered
in server order, with no guarantee of ordering or complete group coverage.
Choose limits with the combined number of groups in mind. An empty search
returns `[]`.

## Project

[API documentation](https://v0es.github.io/graychemy/) · [Changelog](CHANGELOG.md) ·
[Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
