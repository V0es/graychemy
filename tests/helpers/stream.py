"""Verify the public streaming API against a 50,000-record seed.py dataset."""

import argparse
import asyncio
import gc
import os
import re
import tracemalloc
from datetime import datetime

from graychemy import GraylogClient, GraylogModel, Mapped, Select, select

COUNT = 50_000


class Entry(GraylogModel):
    seed_run: Mapped[str]
    sequence: Mapped[int]
    timestamp: Mapped[datetime]
    request_id: Mapped[str]


async def verify(client: GraylogClient, stmt: Select[Entry], dataset: str) -> None:
    expected = set(range(COUNT))
    for attempt in range(12):
        seen: set[int] = set()
        count = 0
        async for row in client.stream(stmt):
            if row.seed_run != dataset or row.request_id != f"{dataset}-{row.sequence}":
                raise ValueError("Unexpected dataset or request identifier")
            seen.add(row.sequence)
            count += 1
        if count != len(seen) or not seen <= expected:
            raise ValueError(f"Invalid sequences: {count} records, {len(seen)} distinct")
        if seen == expected:
            print(f"Verified {count} distinct sequences and request IDs")
            return
        print(f"Indexed {count}/{COUNT}")
        if attempt < 11:
            await asyncio.sleep(5)
    raise ValueError("Incomplete dataset after waiting for indexing")


async def measure(client: GraylogClient, stmt: Select[Entry], expected: int) -> int:
    # Keep both queries on the CSV route. limit(5000) would select buffered JSON.
    subset = stmt.where(Entry.sequence < expected)
    gc.collect()
    count = 0
    tracemalloc.start()
    try:
        async for _ in client.stream(subset):
            count += 1
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    if count != expected:
        raise ValueError(f"Read {count} of {expected} during memory measurement")
    print(f"{count} records: peak {peak} bytes")
    return peak


async def check(dataset: str, start: datetime, end: datetime) -> float:
    if not re.fullmatch("[a-f0-9]{32}", dataset):
        raise ValueError("Expected a seed.py Dataset ID")
    stmt = select(Entry).where(Entry.seed_run == dataset).between(start, end)
    async with GraylogClient(
        url=os.environ["GRAYLOG_URL"], token=os.environ["GRAYLOG_TOKEN"], timeout=90
    ) as client:
        await verify(client, stmt, dataset)
        small = await measure(client, stmt, 5000)
        large = await measure(client, stmt, COUNT)
        print(f"Peak ratio: {large / small:.2f}")
        return large / small


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset")
    parser.add_argument("start", type=datetime.fromisoformat)
    parser.add_argument("end", type=datetime.fromisoformat)
    args = parser.parse_args()
    asyncio.run(check(args.dataset, args.start, args.end))
