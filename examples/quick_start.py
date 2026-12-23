import asyncio
import os
from datetime import datetime, timedelta

from pydantic import Field

from graychemy import GraylogClient, GraylogModel, Mapped, desc, select


class RequestLog(GraylogModel):
    timestamp: Mapped[datetime]
    service: Mapped[str]
    # Use status in Python queries and http_status when searching Graylog.
    status: Mapped[int] = Field(alias="http_status")


async def main() -> None:
    stmt = (
        select(RequestLog)
        .where(RequestLog.service == "payments", RequestLog.status >= 400)
        .last(timedelta(days=7))
        # Sorting before applying the limit selects the 100 most recent errors.
        .order_by(desc(RequestLog.timestamp))
        .limit(100)
    )

    async with GraylogClient(
        url=os.environ["GRAYLOG_URL"],
        token=os.environ["GRAYLOG_TOKEN"],
    ) as client:
        # Iteration starts the search and yields validated RequestLog instances.
        async for log in client.stream(stmt):
            print(log.timestamp, log.status)


if __name__ == "__main__":
    asyncio.run(main())
