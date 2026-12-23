import asyncio
import os
from datetime import timedelta

from pydantic import BaseModel, Field

from graychemy import GraylogClient, GraylogModel, Mapped, aggregate, func


class PaymentLog(GraylogModel):
    service: Mapped[str]
    environment: Mapped[str]
    # Use status in Python queries and http_status when searching Graylog.
    status: Mapped[int] = Field(alias="http_status")
    duration: Mapped[int] = Field(alias="duration_ms")


class DeploymentStats(BaseModel):
    service: str
    environment: str
    requests: int
    avg_duration: float | None


stmt = (
    aggregate(PaymentLog)
    .to(DeploymentStats)
    .group_by(PaymentLog.service, limit=100)
    # This limit applies separately within each service.
    .group_by(PaymentLog.environment, limit=10)
    # Metric names become fields on the result model.
    .metrics(
        requests=func.count(),
        avg_duration=func.avg(PaymentLog.duration),
    )
    # Include only errors with both grouping keys present.
    .where(PaymentLog.status >= 400, PaymentLog.service.exists(), PaymentLog.environment.exists())
    .last(timedelta(days=7))
)


async def main() -> None:
    async with GraylogClient(
        url=os.environ["GRAYLOG_URL"],
        token=os.environ["GRAYLOG_TOKEN"],
    ) as client:
        # Graylog computes the metrics and the client validates each result row.
        for row in await client.aggregate(stmt):
            print(row.service, row.environment, row.requests, row.avg_duration)


if __name__ == "__main__":
    asyncio.run(main())
