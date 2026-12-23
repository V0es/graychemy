"""Define typed metric expressions for server-side aggregation."""

from dataclasses import dataclass
from typing import Literal

from graychemy.expression.column import Column

type NumericColumn = Column[int] | Column[float] | Column[int | None] | Column[float | None]
type Operation = Literal["sum", "avg", "min", "max"]


@dataclass(frozen=True, slots=True)
class Metric[T]:
    """Describe a server calculation and its result type.

    Use the func factories to create metrics and pass them to Aggregate.metrics()
    under the desired result field names.

    Attributes:
        function: Graylog operation to execute for each group.
        column: Source field for numeric operations, or None for message counts.
    """

    function: Literal["count"] | Operation
    column: NumericColumn | None = None

    def __post_init__(self) -> None:
        """Check that the source column matches the metric operation.

        Raises:
            TypeError: Count received a column or a numeric operation lacks a
                supported integer or floating-point field.
            ValueError: The metric function is unknown.
        """
        if self.function == "count":
            if self.column is not None:
                raise TypeError("count() takes no column")
        elif self.function not in ("sum", "avg", "min", "max"):
            raise ValueError("Unknown metric function")
        elif (
            self.column is None
            or not self.column.value_types
            or not set(self.column.value_types) <= {int, float}
        ):
            raise TypeError("This metric requires a numeric column")


class _Functions:
    """Create typed metric expressions for use in grouped queries."""

    def count(self) -> Metric[int]:
        """Count matching messages within each group.

        Returns:
            An integer metric that counts messages even when a field used by
            another metric is missing.
        """
        return Metric("count")

    def sum(self, column: NumericColumn) -> Metric[float | None]:
        """Build a metric for the sum of numeric values in each group.

        Args:
            column: Integer or floating-point field, optionally nullable.

        Returns:
            A metric with a float or None result. Graylog 7.2.3 returned 0.0
            for groups with no values in the requested field.

        Raises:
            TypeError: The field has no supported numeric type.
        """
        return Metric("sum", column)

    def avg(self, column: NumericColumn) -> Metric[float | None]:
        """Build a metric for the arithmetic mean in each group.

        Args:
            column: Integer or floating-point field, optionally nullable.

        Returns:
            A metric with a float or None result. Graylog 7.2.3 returned 0.0
            for groups with no values in the requested field. Use a field presence
            filter to exclude those messages from every metric.

        Raises:
            TypeError: The field has no supported numeric type.
        """
        return Metric("avg", column)

    def min(self, column: NumericColumn) -> Metric[float | None]:
        """Build a metric for the smallest numeric value in each group.

        Args:
            column: Integer or floating-point field, optionally nullable.

        Returns:
            A metric with a float or None result. The adapter maps Graylog's
            missing numeric value marker to None.

        Raises:
            TypeError: The field has no supported numeric type.
        """
        return Metric("min", column)

    def max(self, column: NumericColumn) -> Metric[float | None]:
        """Build a metric for the largest numeric value in each group.

        Args:
            column: Integer or floating-point field, optionally nullable.

        Returns:
            A metric with a float or None result. The adapter maps Graylog's
            missing numeric value marker to None.

        Raises:
            TypeError: The field has no supported numeric type.
        """
        return Metric("max", column)


func = _Functions()
