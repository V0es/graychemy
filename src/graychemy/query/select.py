"""Build immutable searches over a single Graylog model."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Self

from graychemy.compiler.compiler import CompiledQuery
from graychemy.expression.nodes import (
    ColumnInfo,
    Comparison,
    Expression,
    Logical,
    Membership,
    Negation,
    Presence,
)
from graychemy.model.base import GraylogModel
from graychemy.query.sorting import Sort
from graychemy.query.timerange import AbsoluteRange, RelativeRange, TimeRange


def _check_model(model: type) -> None:
    """Validate the source model of a search.

    Args:
        model: Class supplied as the source of mapped fields.

    Raises:
        TypeError: The class does not inherit from GraylogModel.
    """
    if not issubclass(model, GraylogModel):
        raise TypeError("select() requires a GraylogModel subclass")


def check_column(model: type[GraylogModel], column: ColumnInfo) -> None:
    """Check that a query can use a mapped field.

    Args:
        model: Source model selected for the query.
        column: Field declared on the source model or one of its bases.

    Raises:
        ValueError: The field belongs to an unrelated model.
    """
    if not issubclass(model, column.model):
        raise ValueError(
            f"{column.model.__name__}.{column.attribute} cannot filter {model.__name__}"
        )


def _check_predicate(model: type[GraylogModel], predicate: Expression) -> None:
    """Check the fields in a predicate using an explicit traversal stack.

    Args:
        model: Source model for the search.
        predicate: Expression tree supplied to where().

    Raises:
        TypeError: The tree contains an unsupported expression node.
        ValueError: A field belongs to an unrelated model.
    """
    pending = [predicate]
    while pending:
        node = pending.pop()
        match node:
            case Comparison() | Membership() | Presence():
                check_column(model, node.column)
            case Logical():
                pending.extend((node.left, node.right))
            case Negation():
                pending.append(node.operand)
            case _:
                raise TypeError("where() expects search expressions")


@dataclass(frozen=True, slots=True)
class Select[TModel: GraylogModel]:
    """An immutable query that produces validated instances of one model.

    Queries default to the last hour with no result limit. Each builder method
    returns a new query and leaves the original unchanged.

    Attributes:
        model: Model class used to select fields and validate each result.
    """

    model: type[TModel]
    _predicate: Expression | None = None
    _time_range: TimeRange = RelativeRange(timedelta(hours=1))
    _sort: Sort | None = None
    _streams: tuple[str, ...] = ()
    _limit: int | None = None

    def __post_init__(self) -> None:
        """Check the source model when building a search.

        Raises:
            TypeError: The model does not inherit from GraylogModel.
        """
        _check_model(self.model)

    def where(self, *expressions: Expression) -> Self:
        """Add conditions to the query using AND.

        Args:
            *expressions: Predicates built from mapped fields. Use parentheses with
                &, | and ~ to express compound conditions.

        Returns:
            A new query combining existing and supplied conditions with AND.

        Raises:
            TypeError: An argument is not a search expression.
            ValueError: A condition references an unrelated model.
        """
        predicate = self._predicate
        for expression in expressions:
            _check_predicate(self.model, expression)
            predicate = expression if predicate is None else predicate & expression
        return replace(self, _predicate=predicate)

    def order_by(self, sort: Sort) -> Self:
        """Replace the requested result ordering.

        Args:
            sort: A field ordering created with asc() or desc().

        Returns:
            A new query using the supplied ordering.

        Raises:
            ValueError: The field belongs to an unrelated model.

        Note:
            Execution requires a limit of at most 10,000 for sorted queries.
        """
        check_column(self.model, sort.column)
        return replace(self, _sort=sort)

    def streams(self, *ids: str) -> Self:
        """Restrict the search to Graylog streams.

        Args:
            *ids: Stream identifiers. No arguments clear the restriction.

        Returns:
            A new query with the supplied stream selection.

        Raises:
            ValueError: A stream identifier is empty or whitespace.
        """
        if any(not stream.strip() for stream in ids):
            raise ValueError("Stream IDs cannot be blank")
        return replace(self, _streams=ids)

    def limit(self, n: int) -> Self:
        """Set the maximum number of models yielded by the whole query.

        Args:
            n: Positive result count. Boolean values are rejected.

        Returns:
            A new query with the requested total limit.

        Raises:
            TypeError: The limit is not an integer.
            ValueError: The limit is zero or negative.
        """
        if type(n) is not int:
            raise TypeError("limit() requires an integer")
        if n <= 0:
            raise ValueError("limit() requires a positive integer")
        return replace(self, _limit=n)

    def last(self, duration: timedelta) -> Self:
        """Search a duration ending when iteration begins.

        Args:
            duration: Positive lookback interval. Its endpoints are fixed once
                when execution starts.

        Returns:
            A new query using the relative interval.

        Raises:
            ValueError: The duration is zero or negative.
        """
        return replace(self, _time_range=RelativeRange(duration))

    def between(self, start: datetime, end: datetime) -> Self:
        """Search an absolute interval with timezone-aware endpoints.

        Args:
            start: Beginning of the interval.
            end: End of the interval, strictly after start.

        Returns:
            A new query with both endpoints normalized to UTC.

        Raises:
            ValueError: An endpoint has no timezone or start is not before end.
        """
        return replace(self, _time_range=AbsoluteRange(start, end))

    def compile(self) -> CompiledQuery:
        """Compile the query without making a network request.

        Returns:
            An internal representation containing the search string, selected
            fields, time range, ordering, streams and limit.

        Raises:
            CompileError: A field name or literal cannot be represented safely.
        """
        return CompiledQuery.from_model(
            model=self.model,
            predicate=self._predicate,
            time_range=self._time_range,
            sort=self._sort,
            streams=self._streams,
            limit=self._limit,
        )


def select[TModel: GraylogModel](model: type[TModel]) -> Select[TModel]:
    """Start a query for a Graylog model.

    Args:
        model: A GraylogModel subclass describing the requested fields.

    Returns:
        An immutable query over the last hour, with no result limit.

    Raises:
        TypeError: The supplied class is not a GraylogModel subclass.
    """
    return Select(model)
