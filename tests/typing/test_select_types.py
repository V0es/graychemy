# pyright: reportUnnecessaryTypeIgnoreComment=error
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import assert_type

from graychemy import GraylogClient, Select, asc, desc, select
from tests.typing.test_model_types import Log


def test_select_types() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    day = timedelta(days=1)
    stmt = assert_type(select(Log), Select[Log])
    branch = stmt.where(Log.status >= 400).streams("a").order_by(desc(Log.status)).limit(10)
    assert_type(branch.last(day), Select[Log])
    assert_type(branch.between(start, start + day).order_by(asc(Log.service)), Select[Log])
    assert_type(branch.model, type[Log])


def invalid_limit() -> None:
    select(Log).limit("100")  # pyright: ignore[reportArgumentType]


async def check_stream_types(client: GraylogClient) -> None:
    stmt = select(Log).where(Log.status >= 400).limit(100)
    rows = assert_type(client.stream(stmt), AsyncGenerator[Log])
    async for row in rows:
        assert_type(row, Log)
        assert_type(row.status, int)
