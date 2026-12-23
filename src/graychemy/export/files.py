"""Bounded model serialization and atomic file publication."""

import asyncio
import csv
import json
import os
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import ExitStack, aclosing
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import IO, Literal

from graychemy.exceptions import ExportError
from graychemy.model.base import GraylogModel

type Format = Literal["csv", "jsonl"]


def _header(model: type[GraylogModel], by_alias: bool) -> list[str]:
    """Determine the CSV columns before the first record arrives.

    Args:
        model: Source model whose declared fields determine column order.
        by_alias: Prefer serialization aliases where available.

    Returns:
        Column names in declaration order, omitting fields marked for exclusion.

    Raises:
        ValueError: Two included fields resolve to the same column name.
    """
    names = [
        field.serialization_alias if by_alias and field.serialization_alias is not None else key
        for key, field in model.model_fields.items()
        if not field.exclude
    ]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate CSV column names")
    return names


def _cell(value: object) -> object:
    """Prepare one JSON-mode value for the CSV writer.

    Args:
        value: Field value produced by Pydantic serialization.

    Returns:
        Compact JSON for lists and objects. Scalars pass through unchanged,
        including None, which the CSV writer represents as an empty cell.
    """
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def _write(
    file: IO[str], batch: Sequence[GraylogModel], header: list[str] | None, by_alias: bool
) -> None:
    """Serialize one batch into an open text file.

    Args:
        file: UTF-8 output stream positioned after any previous batches.
        batch: Validated models in search order.
        header: Ordered CSV keys, or None to write a JSON object per line.
        by_alias: Use Pydantic serialization aliases for output keys.

    Raises:
        ValueError: A JSONL model serializer produced a non-object value.
        OSError: The file could not be written.
        csv.Error: A row could not be encoded as CSV.
    """
    if header is None:
        for model in batch:
            line = model.model_dump_json(by_alias=by_alias)
            if not line.startswith("{"):
                raise ValueError("JSONL requires an object per model")
            file.write(line + "\n")
    else:
        writer = csv.writer(file)
        for model in batch:
            data = model.model_dump(mode="json", by_alias=by_alias)
            writer.writerow(_cell(data.get(name)) for name in header)


async def _io[T](operation: Callable[[], T]) -> T:
    """Run a blocking export operation in a worker thread.

    Args:
        operation: Zero-argument callable for serialization or filesystem work.

    Returns:
        The value returned by the worker.

    Raises:
        ExportError: The worker failed. The original exception is chained.
        asyncio.CancelledError: The caller cancelled the operation. The worker
            finishes before cleanup can close or remove its file.
    """
    task = asyncio.create_task(asyncio.to_thread(operation))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise
    except Exception as exc:
        raise ExportError("Could not serialize or write export") from exc


def _prepare(
    stack: ExitStack, target: Path, overwrite: bool, header: list[str] | None
) -> tuple[Path, IO[str]]:
    """Create a temporary output file beside the requested destination.

    Args:
        stack: Cleanup stack that closes the file and removes its temporary name.
        target: Destination used to select the output directory.
        overwrite: Allow an existing destination to be replaced at publication.
        header: CSV column names to write immediately, or None for JSONL.

    Returns:
        The temporary path and its open UTF-8 text stream.

    Raises:
        FileExistsError: The destination exists and overwrite is false.
        OSError: File creation or header writing failed.
    """
    if not overwrite and target.exists():
        raise FileExistsError(target)
    raw = NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=target.parent, delete=False
    )
    temporary = Path(raw.name)
    stack.callback(temporary.unlink, missing_ok=True)
    stack.callback(raw.close)
    if header is not None:
        csv.writer(raw).writerow(header)
    return temporary, raw.file


async def export[T: GraylogModel](
    batches: AsyncGenerator[list[T]],
    model: type[T],
    path: str | os.PathLike[str],
    format: Format,
    *,
    by_alias: bool,
    overwrite: bool,
) -> int:
    """Write validated batches to a temporary file and publish it atomically.

    The generator is closed on exit from iteration. A hard link creates a
    new destination without overwriting a concurrent writer. When replacement
    is allowed, os.replace publishes the completed file in a single operation.

    Args:
        batches: Lazy source of model lists in the requested search order.
        model: Model defining the CSV header, including for empty searches.
        path: Destination in an existing directory.
        format: Output format, either csv or jsonl.
        by_alias: Use serialization aliases for model keys and CSV columns.
        overwrite: Permit atomic replacement of an existing destination.

    Returns:
        Total number of models written across all batches.

    Raises:
        ExportError: Serialization or filesystem work failed, including an
            attempt to overwrite a protected destination.
        asyncio.CancelledError: The caller cancelled the export. Cleanup runs
            after any active worker finishes.
        GraychemyError: Search or validation fails in the batch generator.
            The original exception propagates unchanged.
    """
    target = Path(path)
    stack = ExitStack()
    count = 0
    try:
        header = await _io(partial(_header, model, by_alias)) if format == "csv" else None
        temporary, file = await _io(partial(_prepare, stack, target, overwrite, header))
        async with aclosing(batches):
            async for batch in batches:
                await _io(partial(_write, file, batch, header, by_alias))
                count += len(batch)
        await _io(file.close)
        if overwrite:
            await _io(partial(os.replace, temporary, target))
        else:
            # Atomic create protects against another writer winning the race.
            await _io(partial(os.link, temporary, target))
        return count
    finally:
        await _io(stack.close)
