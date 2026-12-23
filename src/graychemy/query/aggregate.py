"""Build immutable grouped queries with separate source and result models."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Self

from pydantic import BaseModel

from graychemy.compiler.aggregate import CompiledAggregate, Group, compile_aggregate
from graychemy.exceptions import ModelError
from graychemy.expression.column import Column
from graychemy.expression.metrics import Metric
from graychemy.expression.nodes import Expression
from graychemy.model.base import GraylogModel
from graychemy.query.select import Select, check_column, select


def _check_result(model: type) -> None:
    """Check that a concrete Pydantic model describes the output.

    Args:
        model: Candidate row model supplied by the caller.

    Raises:
        TypeError: The class is BaseModel itself or does not inherit from it.
    """
    if not issubclass(model, BaseModel) or model is BaseModel:
        raise TypeError("to() requires a Pydantic model subclass")


@dataclass(frozen=True, slots=True)
class Aggregate[TModel: GraylogModel, TResult: BaseModel]:
    """Describe an immutable grouped search with a typed output model.

    Create a query with aggregate(Source).to(Result). Each builder method
    returns a new query. Filters apply to source messages before grouping,
    regardless of where they appear in the chain.

    Attributes:
        result_model: Pydantic model used to validate each grouped row.
    """

    _source: Select[TModel]
    result_model: type[TResult]
    _groups: tuple[Group, ...] = ()
    _metrics: tuple[tuple[str, Metric[object]], ...] = ()

    def __post_init__(self) -> None:
        """Validate the output model when constructing or branching a query.

        Raises:
            TypeError: The result model is not a subclass of BaseModel.
        """
        _check_result(self.result_model)

    def where(self, *expressions: Expression) -> Self:
        """Filter source messages before Graylog calculates any metrics.

        Args:
            *expressions: Conditions built from fields of the source model or its
                bases. Combine alternatives with the | operator and parentheses.

        Returns:
            A new query combining all supplied and previous conditions with AND.

        Raises:
            TypeError: An argument is not a search expression.
            ValueError: A condition references a field of an unrelated model.
        """
        return replace(self, _source=self._source.where(*expressions))

    def last(self, duration: timedelta) -> Self:
        """Replace the time range with a lookback interval.

        Args:
            duration: Positive interval ending when the aggregation executes.

        Returns:
            A new query with the relative interval in place of any earlier range.

        Raises:
            ValueError: The duration is zero or negative.
        """
        return replace(self, _source=self._source.last(duration))

    def between(self, start: datetime, end: datetime) -> Self:
        """Replace the time range with fixed endpoints.

        Args:
            start: Timezone-aware start of the search interval.
            end: Timezone-aware end strictly after the start.

        Returns:
            A new query with both endpoints normalized to UTC.

        Raises:
            ValueError: An endpoint is naive or the interval is empty or reversed.
        """
        return replace(self, _source=self._source.between(start, end))

    def streams(self, *ids: str) -> Self:
        """Select the Graylog streams to aggregate.

        Args:
            *ids: Stream identifiers. Pass no arguments to clear the restriction.

        Returns:
            A new query that replaces the previous stream selection.

        Raises:
            ValueError: An identifier is empty or contains only whitespace.
        """
        return replace(self, _source=self._source.streams(*ids))

    def _names(self) -> set[str]:
        """Collect the names already assigned to result fields.

        Returns:
            Grouping attribute names and metric keywords in a single set.
        """
        return {g.column.attribute for g in self._groups} | {name for name, _ in self._metrics}

    def group_by[T](self, column: Column[T], *, limit: int) -> Self:
        """Append a grouping level within each existing group.

        The first call defines the outer groups. Later calls subdivide each
        parent group. Graylog may omit values beyond a level's limit and return
        an additional "(Empty Value)" group for missing keys.

        Args:
            column: Source field to group by. Its Python attribute name identifies
                the result field, and its alias identifies the field in Graylog.
            limit: Positive number of groups to request per parent at this level.

        Returns:
            A new query with the grouping level appended in call order.

        Raises:
            TypeError: The limit is a boolean or another non-integer value.
            ValueError: The limit is nonpositive, the field belongs to an unrelated
                model, or its attribute name is already used by a group or metric.

        Examples:
            .. code-block:: python

                grouped = (
                    aggregate(PaymentLog)
                    .to(DeploymentStats)
                    .group_by(PaymentLog.service, limit=100)
                    .group_by(PaymentLog.environment, limit=10)
                )
        """
        check_column(self._source.model, column)
        if type(limit) is not int:
            raise TypeError("Group limit must be an integer")
        if limit <= 0:
            raise ValueError("Group limit must be positive")
        if column.attribute in self._names():
            raise ValueError(f"Duplicate result name: {column.attribute}")
        return replace(self, _groups=(*self._groups, Group(column, limit)))

    def metrics(self, **metrics: Metric[object]) -> Self:
        """Add named calculations to every group.

        Args:
            **metrics: Pairs of result model attribute names and metrics built
                with func. Each name must be unique across all groups and metrics.

        Returns:
            A new query retaining earlier metrics and adding the supplied ones.

        Raises:
            ValueError: A name is already in use or a metric references a column
                from an unrelated model.

        Examples:
            .. code-block:: python

                stmt = grouped.metrics(
                    requests=func.count(),
                    avg_duration=func.avg(PaymentLog.duration),
                )
        """
        names = self._names()
        for name, metric in metrics.items():
            if name in names:
                raise ValueError(f"Duplicate result name: {name}")
            if metric.column is not None:
                check_column(self._source.model, metric.column)
        return replace(self, _metrics=(*self._metrics, *metrics.items()))

    def compile(self) -> CompiledAggregate:
        """Resolve field aliases and check the complete output schema locally.

        Returns:
            The compiled search, grouping levels and metrics. Relative intervals
            remain unresolved until the client executes the query.

        Raises:
            CompileError: A field name or filter literal cannot be represented.
            UnsupportedQueryError: The query lacks groups or metrics, or two
                grouping levels resolve to the same Graylog field.
            ModelError: The result model's declared field names do not exactly
                match the grouping attributes and metric keywords.
        """
        query = compile_aggregate(self._source.compile(), self._groups, self._metrics)
        if self._names() != set(self.result_model.model_fields):
            raise ModelError("Result fields must match grouping attributes and metric names")
        return query


@dataclass(frozen=True, slots=True)
class _Source[TModel: GraylogModel]:
    """Retain the selected source type until the caller chooses a result model.

    Attributes:
        source: Immutable search providing the source model and default interval.
    """

    source: Select[TModel]

    def to[TResult: BaseModel](self, result_model: type[TResult]) -> Aggregate[TModel, TResult]:
        """Choose the Pydantic model for each grouped row.

        Args:
            result_model: BaseModel subclass with one field per group and metric.
                Graychemy matches Python attribute names and checks them at compile
                time, once all outputs have been defined.

        Returns:
            An immutable query carrying both the source and result model types.

        Raises:
            TypeError: The supplied class is not a BaseModel subclass or is
                BaseModel itself.
        """
        return Aggregate(self.source, result_model)


def aggregate[TModel: GraylogModel](model: type[TModel]) -> _Source[TModel]:
    """Start a grouped search over the last hour.

    Args:
        model: GraylogModel subclass defining the available source fields.

    Returns:
        A builder whose to() method selects the Pydantic result model.

    Raises:
        TypeError: The supplied class does not inherit from GraylogModel.

    Examples:
        .. code-block:: python

            stmt = (
                aggregate(PaymentLog)
                .to(ServiceStats)
                .group_by(PaymentLog.service, limit=100)
                .metrics(requests=func.count(), avg_duration=func.avg(PaymentLog.duration))
            )
            rows = await client.aggregate(stmt)
    """
    return _Source(select(model))
