"""Check Graylog's interpretation of compiled queries on isolated synthetic records."""

import asyncio
import os
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import Field

from graychemy import GraylogClient, GraylogModel, Mapped, SearchError, Select, asc, select


class Probe(GraylogModel):
    timestamp: Mapped[datetime]
    seed_run: Mapped[str]
    sequence: Mapped[int]
    status: Mapped[int] = Field(alias="http_status")
    duration: Mapped[int] = Field(alias="duration_ms")


async def _search(client: GraylogClient, stmt: Select[Probe]) -> list[int]:
    ordered = stmt.order_by(asc(Probe.sequence)).limit(10)
    return [row.sequence async for row in client.stream(ordered)]


@pytest.mark.asyncio
async def test_compiled_boundaries() -> None:
    url = os.getenv("GRAYLOG_URL")
    token = os.getenv("GRAYLOG_TOKEN")
    if not url or not token:
        pytest.skip("Set GRAYLOG_URL and GRAYLOG_TOKEN for the local Graylog test")
    run = uuid4().hex
    base = select(Probe).where(Probe.seed_run == run)
    port = int(os.getenv("GRAYLOG_GELF_PORT", "12201"))
    async with (
        GraylogClient(url=url, token=token) as client,
        httpx.AsyncClient(
            base_url=os.getenv("GRAYLOG_GELF_URL", f"http://127.0.0.1:{port}"), trust_env=False
        ) as gelf,
    ):
        instant = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
        samples = [(399, 1001), (400, 1000), (400, 1001), (401, 999)]
        for index, (status, duration) in enumerate(samples):
            response = await gelf.post(
                "/gelf",
                json={
                    "timestamp": instant.timestamp(),
                    "version": "1.1",
                    "host": "graychemy",
                    "short_message": "compiler probe",
                    "_seed_run": run,
                    "_sequence": index,
                    "_http_status": status,
                    "_duration_ms": duration,
                },
            )
            response.raise_for_status()
        for attempt in range(30):
            try:
                if await _search(client, base) == [0, 1, 2, 3]:
                    break
            except SearchError as exc:
                # Graylog can reject sorting until the fresh index exposes sequence.
                if exc.status_code != 400 or attempt == 29:
                    raise
            await asyncio.sleep(1)
        else:
            pytest.fail("Graylog did not index all four compiler probes within 30 seconds")

        empty = base.where(Probe.sequence < 0)
        assert await _search(client, empty) == []
        assert [row async for row in client.stream(empty)] == []
        status = Probe.status >= 400
        duration = Probe.duration > 1000
        assert await _search(client, base.where(status)) == [1, 2, 3]
        assert await _search(client, base.where(duration)) == [0, 2]
        assert await _search(client, base.where(status, duration)) == [2]
        assert await _search(client, base.where(~status | ~duration)) == [0, 1, 3]
        assert await _search(client, base.where(Probe.status.between(399, 400))) == [0, 1, 2]
        assert await _search(client, base.where(Probe.duration < 1000)) == [3]
        assert await _search(client, base.where(Probe.sequence.in_([0, 3]))) == [0, 3]
        assert await _search(client, base.where(Probe.duration.is_missing())) == []
        for expr, expected in [
            (status & duration, [2]),
            (Probe.duration < 1000, [3]),
            (Probe.status <= 400, [0, 1, 2]),
        ]:
            assert (
                sorted([row.sequence async for row in client.stream(base.where(expr))]) == expected
            )
        rows = [row async for row in client.stream(base)]
        assert sorted((row.sequence, row.status, row.duration) for row in rows) == [
            (index, status, duration) for index, (status, duration) in enumerate(samples)
        ]

        assert {row.timestamp for row in rows} == {instant}
        absolute = base.between(instant - timedelta(seconds=1), instant + timedelta(seconds=1))
        async with aclosing(client.stream(absolute)) as stream:
            first = await anext(stream)
            assert first.timestamp == instant
        single = absolute.order_by(asc(Probe.sequence)).limit(1)
        assert [row.sequence async for row in client.stream(single)] == [0]
