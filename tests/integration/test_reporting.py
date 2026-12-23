"""Release checks over the same fixed 50,000 indexed messages."""

import csv
import gc
import json
import os
import random
import tracemalloc
from collections import defaultdict
from datetime import datetime
from itertools import product
from pathlib import Path

import pytest
import pytest_asyncio

from examples import multiple_group_by
from examples.aggregation import PaymentLog, ServiceStats
from graychemy import GraylogClient, Mapped, Select, aggregate, func, select
from tests.helpers.seed import ENVIRONMENTS, SERVICES, generate_message
from tests.helpers.stream import COUNT, Entry, verify

pytestmark = pytest.mark.asyncio


def _client() -> GraylogClient:
    return GraylogClient(
        url=os.environ["GRAYLOG_URL"], token=os.environ["GRAYLOG_TOKEN"], timeout=90
    )


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def indexed_dataset(
    compose_dataset: tuple[str, datetime, datetime],
) -> tuple[str, datetime, datetime]:
    dataset, start, end = compose_dataset
    async with _client() as client:
        await verify(
            client, select(Entry).where(Entry.seed_run == dataset).between(start, end), dataset
        )
    return compose_dataset


def _read(path: Path) -> list[int]:
    with path.open(encoding="utf-8", newline="") as file:
        if path.suffix == ".csv":
            return [int(row["sequence"]) for row in csv.DictReader(file)]
        return [json.loads(line)["sequence"] for line in file]


async def _run(
    client: GraylogClient,
    stmt: Select[Entry],
    mode: str,
    path: Path,
    sequences: list[int] | None = None,
) -> int:
    if mode == "batches":
        count = 0
        async for batch in client.batches(stmt, size=500):
            count += len(batch)
            if sequences is not None:
                sequences.extend(row.sequence for row in batch)
        return count
    export = client.export_csv if mode == "csv" else client.export_jsonl
    count = await export(stmt, path, overwrite=True)
    if sequences is not None:
        sequences.extend(_read(path))
    return count


@pytest.mark.parametrize("mode", ["batches", "csv", "jsonl"])
async def test_complete_output(
    indexed_dataset: tuple[str, datetime, datetime], tmp_path: Path, mode: str
) -> None:
    dataset, start, end = indexed_dataset
    stmt = select(Entry).where(Entry.seed_run == dataset).between(start, end)
    path = tmp_path / f"records.{mode}"
    async with _client() as client:
        sequences: list[int] = []
        assert await _run(client, stmt, mode, path, sequences) == COUNT
        assert len(sequences) == COUNT and set(sequences) == set(range(COUNT))
        del sequences
        peaks: list[int] = []
        for size in (5000, COUNT):
            subset = stmt.where(Entry.sequence < size)
            gc.collect()
            tracemalloc.start()
            try:
                assert await _run(client, subset, mode, path) == size
                peaks.append(tracemalloc.get_traced_memory()[1])
            finally:
                tracemalloc.stop()
        print(mode, peaks)
        assert peaks[1] < peaks[0] * 5


@pytest.mark.usefixtures("indexed_dataset")
async def test_multiple_group_by_example(capsys: pytest.CaptureFixture[str]) -> None:
    await multiple_group_by.main()
    lines = capsys.readouterr().out.splitlines()
    groups: list[tuple[str, str]] = []
    for line in lines:
        service, environment, requests, average = line.split()
        assert int(requests) > 0 and 1 <= float(average) <= 5000
        groups.append((service, environment))
    assert sorted(groups) == sorted(product(SERVICES, ENVIRONMENTS))


class DatasetLog(PaymentLog):
    seed_run: Mapped[str]
    environment: Mapped[str]


class Stats(ServiceStats):
    environment: str
    total: float
    shortest: float
    longest: float


async def test_server_metrics(indexed_dataset: tuple[str, datetime, datetime]) -> None:
    dataset, start, end = indexed_dataset
    # Replay the deterministic generator, including its timestamp draw.
    rng = random.Random(42)
    durations: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index in range(COUNT):
        message = generate_message(index, rng.random(), rng, dataset)
        key = (str(message["_service"]), str(message["_environment"]))
        durations[key].append(int(message["_duration_ms"]))
    stmt = (
        aggregate(DatasetLog)
        .to(Stats)
        .group_by(DatasetLog.service, limit=100)
        .group_by(DatasetLog.environment, limit=10)
        .metrics(
            requests=func.count(),
            avg_duration=func.avg(DatasetLog.duration),
            total=func.sum(DatasetLog.duration),
            shortest=func.min(DatasetLog.duration),
            longest=func.max(DatasetLog.duration),
        )
        .where(DatasetLog.seed_run == dataset)
        .between(start, end)
    )
    async with _client() as client:
        rows = await client.aggregate(stmt)
        for row in rows:
            values = durations.pop((row.service, row.environment))
            assert row.requests == len(values)
            assert row.total == sum(values)
            assert row.avg_duration == pytest.approx(sum(values) / len(values))
            assert row.shortest == min(values)
            assert row.longest == max(values)
        assert not durations
        assert await client.aggregate(stmt.where(DatasetLog.status < 0)) == []
        errors = (
            aggregate(DatasetLog)
            .to(ServiceStats)
            .group_by(DatasetLog.service, limit=2)
            .metrics(requests=func.count(), avg_duration=func.avg(DatasetLog.duration))
            .where(DatasetLog.seed_run == dataset, DatasetLog.status >= 400)
            .between(start, end)
        )
        assert len(await client.aggregate(errors)) == 2
