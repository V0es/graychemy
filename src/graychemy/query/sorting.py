"""Describe ascending and descending order for a mapped field."""

from dataclasses import dataclass
from typing import Literal

from graychemy.expression.column import Column
from graychemy.expression.nodes import ColumnInfo


@dataclass(frozen=True, slots=True, eq=False)
class Sort:
    """Describe ordering for a single field.

    Attributes:
        column: Field metadata used to construct the sort request.
        direction: Either asc or desc.

    Note:
        Equality compares column identity without invoking query operators.
    """

    column: ColumnInfo
    direction: Literal["asc", "desc"]

    def __eq__(self, other: object) -> bool:
        # Column equality builds a predicate. Compare the descriptors by identity.
        """Compare sort specifications without invoking column equality.

        Args:
            other: Object to compare with this ordering.

        Returns:
            True if both specifications use the same column instance and direction.
        """
        return (
            isinstance(other, Sort)
            and self.column is other.column
            and self.direction == other.direction
        )


def asc[T](column: Column[T]) -> Sort:
    """Order results by a mapped field in ascending order.

    Args:
        column: Mapped field accessed through the model class.

    Returns:
        An ordering accepted by Select.order_by().
    """
    return Sort(column, "asc")


def desc[T](column: Column[T]) -> Sort:
    """Order results by a mapped field in descending order.

    Args:
        column: Mapped field accessed through the model class.

    Returns:
        An ordering accepted by Select.order_by().
    """
    return Sort(column, "desc")
