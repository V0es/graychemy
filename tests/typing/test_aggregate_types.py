# pyright: reportUnnecessaryTypeIgnoreComment=error
from collections.abc import AsyncGenerator
from typing import assert_type

from pydantic import BaseModel

from graychemy import Aggregate, GraylogClient, Metric, aggregate, func, select
from tests.typing.test_model_types import Log


class Stats(BaseModel):
    service: str
    requests: int
    average: float | None


def test_aggregate_types() -> None:
    assert_type(func.count(), Metric[int])
    assert_type(func.avg(Log.status), Metric[float | None])
    assert_type(func.sum(Log.status), Metric[float | None])
    assert_type(func.min(Log.status), Metric[float | None])
    assert_type(func.max(Log.status), Metric[float | None])
    assert_type(query, Aggregate[Log, Stats])


query = (
    aggregate(Log)
    .to(Stats)
    .group_by(Log.service, limit=100)
    .metrics(requests=func.count(), average=func.avg(Log.status))
    .where(Log.status >= 400)
)


async def check_client(client: GraylogClient) -> None:
    assert_type(await client.aggregate(query), list[Stats])
    assert_type(client.batches(select(Log), size=50), AsyncGenerator[list[Log]])
    assert_type(await client.export_csv(select(Log), "out.csv"), int)
    assert_type(await client.export_jsonl(select(Log), "out.jsonl"), int)
    func.sum(Log.service)  # pyright: ignore[reportArgumentType]
    func.avg(Log.service)  # pyright: ignore[reportArgumentType]
    func.min(Log.service)  # pyright: ignore[reportArgumentType]
    func.max(Log.service)  # pyright: ignore[reportArgumentType]
    aggregate(Log).to(str)  # pyright: ignore[reportArgumentType]
