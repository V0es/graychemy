"""Full release checks against the disposable Compose dataset."""

import os
from datetime import datetime, timedelta

import pytest
from pydantic import Field

from examples import aggregation, quick_start
from graychemy import GraylogClient, GraylogModel, Mapped, desc, select
from tests.helpers.stream import check

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("compose_dataset")]


class BaseLog(GraylogModel):
    timestamp: Mapped[datetime]
    service: Mapped[str]
    environment: Mapped[str]


class PaymentLog(BaseLog):
    status: Mapped[int] = Field(alias="http_status")
    duration: Mapped[int] = Field(alias="duration_ms")
    request_id: Mapped[str]


async def test_complete_stream(
    compose_dataset: tuple[str, datetime, datetime],
) -> None:
    peak_ratio = await check(*compose_dataset)
    # Ten times the rows should not require ten times the peak memory.
    assert peak_ratio < 10


async def test_release_example() -> None:
    stmt = (
        select(PaymentLog)
        .where(
            PaymentLog.service == "payments",
            PaymentLog.environment == "prod",
            PaymentLog.status >= 400,
            PaymentLog.duration > 1000,
        )
        .last(timedelta(days=7))
        .order_by(desc(PaymentLog.timestamp))
        .limit(1000)
    )
    count = 0
    previous = None
    async with GraylogClient(
        url=os.environ["GRAYLOG_URL"], token=os.environ["GRAYLOG_TOKEN"]
    ) as api:
        async for row in api.stream(stmt):
            assert row.service == "payments" and row.environment == "prod"
            assert row.status >= 400 and row.duration > 1000
            assert previous is None or previous >= row.timestamp
            previous = row.timestamp
            count += 1
    assert 0 < count <= 1000


async def test_quick_start(capsys: pytest.CaptureFixture[str]) -> None:
    await quick_start.main()
    assert capsys.readouterr().out


async def test_aggregation_example(capsys: pytest.CaptureFixture[str]) -> None:
    await aggregation.main()
    assert capsys.readouterr().out
