import argparse
import asyncio
import os
import random
import time
from uuid import uuid4

import httpx

SERVICES = ("auth", "payments", "orders", "gateway")
ENVIRONMENTS = ("dev", "staging", "prod")

MESSAGES = {
    7: "Processing incoming request",
    6: "Request completed successfully",
    4: "Request latency exceeded threshold",
    3: "Failed to process request",
}


def generate_message(
    index: int,
    timestamp: float,
    rng: random.Random,
    run_id: str,
) -> dict[str, str | int | float]:
    service = rng.choice(SERVICES)
    level = rng.choices(
        population=[7, 6, 4, 3],
        weights=[15, 65, 15, 5],
    )[0]

    return {
        "version": "1.1",
        "host": f"{service}-{rng.randint(1, 5):02d}",
        "short_message": MESSAGES[level],
        "timestamp": timestamp,
        "level": level,
        "_service": service,
        "_environment": rng.choice(ENVIRONMENTS),
        "_request_id": f"{run_id}-{index}",
        "_seed_run": run_id,
        "_sequence": index,
        "_user_id": rng.randint(1, 1000),
        "_duration_ms": rng.randint(1, 5000),
        "_http_method": rng.choice(["GET", "POST", "PUT", "DELETE"]),
        "_http_status": 500 if level == 3 else 200,
        "_test_dataset": "synthetic",
    }


async def seed(
    count: int,
    days: int,
    concurrency: int,
) -> str:
    rng = random.Random(42)
    run_id = uuid4().hex
    now = time.time()
    start = now - days * 86400

    async with httpx.AsyncClient(
        base_url=os.getenv(
            "GRAYLOG_GELF_URL", f"http://127.0.0.1:{os.getenv('GRAYLOG_GELF_PORT', '12201')}"
        ),
        trust_env=False,
        timeout=30,
        limits=httpx.Limits(
            max_connections=concurrency,
            max_keepalive_connections=concurrency,
        ),
    ) as client:

        async def send(message: dict[str, str | int | float]) -> None:
            response = await client.post(
                "/gelf",
                json=message,
            )
            response.raise_for_status()

        for offset in range(0, count, concurrency):
            batch = [
                generate_message(
                    index=index,
                    timestamp=rng.uniform(start, now),
                    rng=rng,
                    run_id=run_id,
                )
                for index in range(
                    offset,
                    min(offset + concurrency, count),
                )
            ]

            await asyncio.gather(*(send(message) for message in batch))

            sent = min(offset + concurrency, count)

            if sent % 1000 == 0 or sent == count:
                print(f"Sent: {sent}/{count}")

    print(f"Dataset ID: {run_id}")
    return run_id


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=50_000)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--concurrency", type=int, default=50)
    args = parser.parse_args()

    asyncio.run(
        seed(
            count=args.count,
            days=args.days,
            concurrency=args.concurrency,
        )
    )


if __name__ == "__main__":
    main()
