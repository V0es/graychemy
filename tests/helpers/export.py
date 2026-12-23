"""Standalone Graylog Open 7.2 CSV experiment, independent of the library."""

import argparse
import csv
import os
import re
import tracemalloc
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta

import httpx


def physical_lines(chunks: Iterable[bytes]) -> Iterator[str]:
    """Keep embedded newlines and decode UTF-8 only after joining byte fragments."""
    pending = bytearray()
    for chunk in chunks:
        start = 0
        while (end := chunk.find(b"\n", start)) >= 0:
            pending.extend(chunk[start : end + 1])
            yield pending.decode()
            pending.clear()
            start = end + 1
        pending.extend(chunk[start:])
    if pending:
        yield pending.decode()


def sequences(response: httpx.Response) -> Iterator[int]:
    rows = csv.reader(physical_lines(response.iter_bytes(65536)), strict=True)
    if next(rows, None) != ["sequence", "timestamp", "http_status", "request_id"]:
        raise ValueError("Unexpected CSV schema")
    for sequence, _, _, _ in rows:
        yield int(sequence)


def check(dataset: str, expected: int, days: int) -> None:
    if not re.fullmatch("[0-9a-f]{32}", dataset) or expected < 1 or days < 1:
        raise ValueError("Expected a seed.py Dataset ID and positive count and days")
    now = datetime.now(UTC)
    query = {
        "query_string": {"type": "elasticsearch", "query_string": f"seed_run:{dataset}"},
        "timerange": {
            "type": "absolute",
            "from": (now - timedelta(days=days + 1)).isoformat(timespec="milliseconds"),
            "to": now.isoformat(timespec="milliseconds"),
        },
        "streams": [],
        "fields_in_order": ["sequence", "timestamp", "http_status", "request_id"],
        "chunk_size": 500,
    }
    # The verification bitmap is separate from the streaming decoder.
    seen = bytearray(expected)
    with httpx.Client(
        base_url=os.environ["GRAYLOG_URL"],
        auth=(os.environ["GRAYLOG_TOKEN"], "token"),
        headers={"Accept": "text/csv", "X-Requested-By": "graychemy"},
        timeout=90,
        trust_env=False,
    ) as client:
        tracemalloc.start()
        with client.stream("POST", "views/search/messages", json=query) as response:
            response.raise_for_status()
            count = 0
            for index in sequences(response):
                if not 0 <= index < expected or seen[index]:
                    raise ValueError(f"Unexpected or duplicate sequence {index}")
                seen[index] = 1
                count += 1
            peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    if count != expected:
        raise ValueError(f"Received {count}/{expected} records. Check indexing and time range.")
    print(f"{count} unique records, peak traced allocations {peak} bytes, bitmap {len(seen)} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset")
    parser.add_argument("--count", type=int, default=50_000)
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    check(args.dataset, args.count, args.days)
