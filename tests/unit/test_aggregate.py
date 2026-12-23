import json
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import BaseModel, Field, ValidationError

from graychemy import (
    GraylogModel,
    Mapped,
    ModelError,
    ResponseError,
    ResultValidationError,
    UnsupportedQueryError,
    aggregate,
    func,
)
from tests.unit.test_client import FIXTURES, Item, client


class Log(GraylogModel):
    app: Mapped[str] = Field(alias="service")
    environment: Mapped[str]
    duration: Mapped[float | None] = Field(alias="duration_ms")


class Counts(BaseModel):
    app: str = Field(alias="service_name")
    requests: int


class Stats(Counts):
    environment: str
    total: float
    average: float | None
    low: float | None
    high: float | None


base = aggregate(Log).to(Counts).group_by(Log.app, limit=2)
counts = base.metrics(requests=func.count())


def test_builder() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(days=1)
    stmt = counts.where(Log.app == "foo").where(Log.duration >= 400).streams("a")
    query = stmt.last(timedelta(days=2)).between(start, end).compile()
    assert query.search.query == '(service:"foo" AND duration_ms:>=400)'
    assert query.search.streams == ("a",)
    assert query.groups == (("app", "service", 2),)
    assert counts.compile().search.query == "*"
    with pytest.raises(FrozenInstanceError):
        stmt.result_model = Stats  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(ValueError):
        counts.group_by(Log.app, limit=2)
    with pytest.raises(ValueError):
        counts.metrics(app=func.count())
    with pytest.raises(ValueError):
        counts.metrics(requests=func.count())
    with pytest.raises(ValueError):
        counts.metrics(other=func.avg(Item.sequence))
    with pytest.raises(ValueError):
        counts.group_by(Item.sequence, limit=1)
    with pytest.raises(ValueError):
        counts.where(Item.sequence == 2)
    with pytest.raises(TypeError):
        counts.group_by(Log.environment, limit=True)
    with pytest.raises(ValueError):
        counts.group_by(Log.environment, limit=0)
    with pytest.raises(ModelError):
        counts.metrics(extra=func.count()).compile()
    with pytest.raises(UnsupportedQueryError):
        base.compile()
    with pytest.raises(UnsupportedQueryError):
        aggregate(Log).to(Counts).metrics(requests=func.count()).compile()
    with pytest.raises(TypeError):
        func.avg(Log.app)  # pyright: ignore[reportArgumentType]


@pytest.mark.asyncio
async def test_contract() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/search/aggregate"
        body = json.loads(request.content)
        expected = json.loads((FIXTURES / "aggregate.request.json").read_text())
        interval = body.pop("timerange")
        expected.pop("timerange")
        assert interval["type"] == "absolute"
        assert datetime.fromisoformat(interval["to"]) - datetime.fromisoformat(
            interval["from"]
        ) == timedelta(minutes=10)
        assert body == expected
        return httpx.Response(200, content=(FIXTURES / "aggregate.response.json").read_bytes())

    stmt = (
        aggregate(Log)
        .to(Stats)
        .group_by(Log.app, limit=10)
        .group_by(Log.environment, limit=10)
        .metrics(requests=func.count(), total=func.sum(Log.duration))
        .metrics(
            average=func.avg(Log.duration), low=func.min(Log.duration), high=func.max(Log.duration)
        )
        .last(timedelta(minutes=10))
    )
    async with client(handler) as api:
        rows = await api.aggregate(stmt)
    assert rows[0].app == "a" and rows[0].low is None and rows[0].average == 0
    assert rows[4].environment == "(Empty Value)" and rows[4].high == 7
    assert sum(row.requests for row in rows) == 8


schema = [
    {"column_type": "metric", "function": "count"},
    {"column_type": "grouping", "field": "service"},
]


@pytest.mark.asyncio
async def test_reorder_and_validation() -> None:
    data: list[list[object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"schema": schema, "datarows": data})

    async with client(handler) as api:
        assert await api.aggregate(counts) == []
        data.append([5, "foo"])
        assert await api.aggregate(counts) == [Counts(service_name="foo", requests=5)]
        data.append(["invalid", "bar"])
        with pytest.raises(ResultValidationError) as caught:
            await api.aggregate(counts)
        assert caught.value.position == 2 and isinstance(caught.value.__cause__, ValidationError)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"schema": schema, "datarows": [[1]]},
        {"schema": [schema[0]] * 2, "datarows": []},
        {"schema": [schema[0], {"column_type": "metric", "field": "service"}], "datarows": []},
        {"schema": [schema[0], {"column_type": "grouping", "field": "wrong"}], "datarows": []},
    ],
)
async def test_bad_response(body: object) -> None:
    async with client(lambda _: httpx.Response(200, json=body)) as api:
        with pytest.raises(ResponseError):
            await api.aggregate(counts)
