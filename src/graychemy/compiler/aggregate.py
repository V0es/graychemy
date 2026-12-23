"""Compile grouping levels and metric expressions into named result columns."""

from dataclasses import dataclass

from graychemy.compiler.compiler import CompiledQuery
from graychemy.compiler.escaping import field_name
from graychemy.exceptions import UnsupportedQueryError
from graychemy.expression.metrics import Metric
from graychemy.expression.nodes import ColumnInfo


@dataclass(frozen=True, slots=True)
class Group:
    """Represent one level of a grouped search before compilation.

    Attributes:
        column: Source field with its Python name and Graylog alias.
        limit: Requested group count within each parent at this level.
    """

    column: ColumnInfo
    limit: int


@dataclass(frozen=True, slots=True)
class CompiledAggregate:
    """Store the parameters needed to execute and decode a grouped search.

    Attributes:
        search: Compiled source filters, stream selection and time range.
        groups: Tuples of result attribute, Graylog field and per-parent limit,
            ordered from the outermost to the innermost level.
        metrics: Tuples of result attribute, function and optional Graylog field.
            Message counts have no source field.
    """

    search: CompiledQuery
    groups: tuple[tuple[str, str, int], ...]
    metrics: tuple[tuple[str, str, str | None], ...]


def compile_aggregate(
    search: CompiledQuery,
    groups: tuple[Group, ...],
    metrics: tuple[tuple[str, Metric[object]], ...],
) -> CompiledAggregate:
    """Resolve grouping and metric names for the Graylog adapter.

    Args:
        search: Compiled query defining which source messages to aggregate.
        groups: Ordered grouping levels with their individual limits.
        metrics: Result attribute names paired with metric expressions.

    Returns:
        Immutable parameters retaining both result names and Graylog aliases.

    Raises:
        UnsupportedQueryError: Groups or metrics are missing, or grouping
            levels resolve to duplicate Graylog field names.
        CompileError: A field name fails Graylog name validation.
    """
    if not groups or not metrics:
        raise UnsupportedQueryError("Graylog requires at least one group and one metric")
    levels = tuple((g.column.attribute, field_name(g.column.name), g.limit) for g in groups)
    if len({field for _, field, _ in levels}) != len(levels):
        raise UnsupportedQueryError("Grouping fields must be distinct")
    operations = tuple(
        (name, metric.function, field_name(metric.column.name) if metric.column else None)
        for name, metric in metrics
    )
    return CompiledAggregate(search, levels, operations)
