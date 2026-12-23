import asyncio
import csv
import json
import threading
from contextlib import aclosing
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from pydantic import Field, field_serializer

from graychemy import ExportError, GraylogModel, Mapped, ResultValidationError, SearchError, select
from graychemy.export import files
from tests.unit.test_client import Chunks, Item, client

pytestmark = pytest.mark.asyncio


def _contents(directory: Path) -> list[Path]:
    return list(directory.iterdir())


@pytest.mark.parametrize(
    "count,size,expected",
    [
        (0, 2, []),
        (1, 2, [[0]]),
        (4, 2, [[0, 1], [2, 3]]),
        (3, 2, [[0, 1], [2]]),
    ],
)
async def test_batches(count: int, size: int, expected: list[list[int]]) -> None:
    data = Chunks(b"sequence\n", *(f"{i}\n".encode() for i in range(count)))
    async with client(lambda _: httpx.Response(200, stream=data)) as api:
        stream = api.batches(select(Item), size=size)
        assert not data.read
        batches = [batch async for batch in stream]
        assert [[row.sequence for row in batch] for batch in batches] == expected
        assert data.closed


async def test_limits_and_errors() -> None:
    data = Chunks(b"sequence\n", b"1\n2\n", b"3\nbad\n")
    async with client(lambda _: httpx.Response(200, stream=data)) as api:
        for size, error in [(True, TypeError), (0, ValueError), (-1, ValueError)]:
            with pytest.raises(error):
                await anext(api.batches(select(Item), size=size))
        assert not data.read
        stream = api.batches(select(Item), size=2)
        assert len(await anext(stream)) == 2 and data.read == 2
        with pytest.raises(ResultValidationError) as caught:
            await anext(stream)
        assert caught.value.position == 4 and data.closed

    data = Chunks(b"sequence\n", b"1\n", b"2\n")
    async with client(lambda _: httpx.Response(200, stream=data)) as api:
        async with aclosing(api.batches(select(Item), size=1)) as batches:
            await anext(batches)
        assert data.closed and data.read == 2

    body = {"schema": [{"field": "sequence"}], "datarows": [[1], [2], [3]]}
    async with client(lambda _: httpx.Response(200, json=body)) as api:
        assert [len(b) async for b in api.batches(select(Item).limit(2), size=5)] == [2]


class Record(GraylogModel):
    when: Mapped[datetime] = Field(alias="timestamp")
    note: Mapped[str]
    optional: Mapped[int | None]
    tags: Mapped[list[str]]

    @field_serializer("note")
    def format_note(self, value: str) -> str:
        return value.upper()


@pytest.mark.parametrize("alias", [True, False])
async def test_formats(tmp_path: Path, alias: bool) -> None:
    stamp = "2026-01-01T00:00:00Z"
    note = 'тест, "csv"\nстрока'
    tags = ["one", "два"]
    name = "timestamp" if alias else "when"
    body = {
        "schema": [{"field": field} for field in ("timestamp", "note", "optional", "tags")],
        "datarows": [[stamp, note, None, tags]],
    }
    stmt = select(Record).limit(1)
    path = tmp_path / "out"
    async with client(lambda _: httpx.Response(200, json=body)) as api:
        assert await api.export_csv(stmt, path, by_alias=alias) == 1
        with path.open(encoding="utf-8", newline="") as file:
            header, row = csv.reader(file)
        assert header == [name, "note", "optional", "tags"]
        assert row[:3] == [stamp, note.upper(), ""]
        assert json.loads(row[3]) == tags
        with pytest.raises(ExportError) as caught:
            await api.export_jsonl(stmt, path)
        assert isinstance(caught.value.__cause__, FileExistsError)
        assert path.read_text().startswith(name)
        assert await api.export_jsonl(stmt, str(path), by_alias=alias, overwrite=True) == 1
        (line,) = path.read_text().splitlines()
        assert json.loads(line) == {
            name: stamp,
            "note": note.upper(),
            "optional": None,
            "tags": tags,
        }
    assert _contents(tmp_path) == [path]


async def test_empty(tmp_path: Path) -> None:
    path = tmp_path / "empty"
    async with client(lambda _: httpx.Response(200, text="sequence\n")) as api:
        assert await api.export_csv(select(Item), path) == 0
        assert path.read_text() == "sequence\n"
        assert await api.export_jsonl(select(Item), path, overwrite=True) == 0
        assert path.read_bytes() == b""


async def test_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "old"
    path.write_text("old")
    data = Chunks(b"sequence\n" + b"1\n" * 501 + b"bad\n")
    async with client(lambda _: httpx.Response(200, stream=data)) as api:
        with pytest.raises(ResultValidationError) as caught:
            await api.export_csv(select(Item), path, overwrite=True)
        assert caught.value.position == 502 and data.closed
    async with client(lambda _: httpx.Response(400)) as api:
        with pytest.raises(SearchError):
            await api.export_jsonl(select(Item), path, overwrite=True)

    def fail(*args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(files, "_write", fail)
    async with client(lambda _: httpx.Response(200, text="sequence\n1\n")) as api:
        with pytest.raises(ExportError) as failure:
            await api.export_jsonl(select(Item), path, overwrite=True)
        assert isinstance(failure.value.__cause__, OSError)
    assert _contents(tmp_path) == [path] and path.read_text() == "old"


async def test_cancel_during_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    finish = threading.Event()
    loop = asyncio.get_running_loop()

    def pause(*args: object) -> None:
        loop.call_soon_threadsafe(started.set)
        assert finish.wait(timeout=5)

    monkeypatch.setattr(files, "_write", pause)
    data = Chunks(b"sequence\n" + b"1\n" * 500, b"2\n")
    path = tmp_path / "old"
    path.write_text("old")
    async with client(lambda _: httpx.Response(200, stream=data)) as api:
        task = asyncio.create_task(api.export_csv(select(Item), path, overwrite=True))
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert data.closed and data.read == 1
    assert _contents(tmp_path) == [path] and path.read_text() == "old"


async def test_serialization_error(tmp_path: Path) -> None:
    class Invalid(Item):
        @field_serializer("sequence")
        def fail(self, value: int) -> int:
            raise ValueError("cannot serialize")

    async with client(lambda _: httpx.Response(200, text="sequence\n1\n")) as api:
        with pytest.raises(ExportError) as caught:
            await api.export_jsonl(select(Invalid), tmp_path / "output")
        assert caught.value.__cause__ is not None
    assert not _contents(tmp_path)


async def test_target_created_during_search(tmp_path: Path) -> None:
    path = tmp_path / "output"

    def handler(request: httpx.Request) -> httpx.Response:
        path.write_text("other")
        return httpx.Response(200, text="sequence\n1\n")

    async with client(handler) as api:
        with pytest.raises(ExportError) as caught:
            await api.export_csv(select(Item), path)
        assert isinstance(caught.value.__cause__, FileExistsError)
    assert _contents(tmp_path) == [path] and path.read_text() == "other"
