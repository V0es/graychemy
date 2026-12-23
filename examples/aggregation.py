import asyncio
import os
from datetime import timedelta

from pydantic import BaseModel, Field

from graychemy import GraylogClient, GraylogModel, Mapped, aggregate, func


class PaymentLog(GraylogModel):
    service: Mapped[str]
    # Use status in Python queries and http_status when searching Graylog.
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
    # Metric names become fields on the result model.
    .metrics(
        requests=func.count(),
        avg_duration=func.avg(PaymentLog.duration),
    )
    # Only errors in the selected time range contribute to the count and mean.
    .where(PaymentLog.status >= 400)
    .last(timedelta(days=7))
)


async def main() -> None:
    async with GraylogClient(
        url=os.environ["GRAYLOG_URL"],
        token=os.environ["GRAYLOG_TOKEN"],
    ) as client:
        # Graylog computes the metrics and the client validates each result row.
        for row in await client.aggregate(stmt):
            print(row.service, row.requests, row.avg_duration)


if __name__ == "__main__":
    asyncio.run(main())
