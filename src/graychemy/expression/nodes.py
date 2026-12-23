"""Represent search conditions as immutable expression trees."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Never

Scalar = str | int | float | bool | datetime
type Comparator = Literal["==", "!=", ">", ">=", "<", "<="]


@dataclass(frozen=True, slots=True, eq=False)
class ColumnInfo:
    """Identify a field independently of its comparison operators.

    Attributes:
        model: Declaring model class.
        attribute: Python attribute name.
        name: Graylog field name after alias resolution.
    """

    model: type
    attribute: str
    name: str


@dataclass(frozen=True, slots=True, eq=False)
class Expression:
    """An immutable search condition combined with &, | and ~.

    Parenthesize comparisons before combining them. Python bool(), and, or
    and not are unsupported because predicates are evaluated by Graylog.
    """

    def __bool__(self) -> Never:
        """Reject Python truth testing of a search condition.

        Raises:
            TypeError: Always raised. Use &, | and ~ with parenthesized comparisons
                to combine conditions for evaluation in Graylog.
        """
        raise TypeError("Use parentheses around each comparison and combine them with &, | or ~")

    def __and__(self, other: Expression) -> Expression:
        """Combine two search conditions with AND.

        Args:
            other: Expression on the right side of the operator.

        Returns:
            A new predicate requiring both conditions to match.

        Raises:
            TypeError: The right operand is not a search expression.
        """
        return Logical("and", self, _require_expression(other))

    def __or__(self, other: Expression) -> Expression:
        """Combine two search conditions with OR.

        Args:
            other: Expression on the right side of the operator.

        Returns:
            A new predicate requiring at least one condition to match.

        Raises:
            TypeError: The right operand is not a search expression.
        """
        return Logical("or", self, _require_expression(other))

    def __invert__(self) -> Expression:
        """Negate this condition with the ~ operator.

        Returns:
            A new predicate that excludes matches of the original expression.
        """
        return Negation(self)


def _require_expression(value: object) -> Expression:
    """Validate an operand before constructing a logical expression.

    Args:
        value: Right operand of the & or | operator.

    Returns:
        The original expression, ready to attach to the logical node.

    Raises:
        TypeError: The operand is not a search expression.
    """
    if not isinstance(value, Expression):
        raise TypeError("Expected an Expression on the right side")
    return value


@dataclass(frozen=True, slots=True, eq=False)
class Logical(Expression):
    """Combine two expressions with the specified logical operator."""

    operator: Literal["and", "or"]
    left: Expression
    right: Expression


@dataclass(frozen=True, slots=True, eq=False)
class Negation(Expression):
    """Represent the logical negation of an expression."""

    operand: Expression


@dataclass(frozen=True, slots=True, eq=False)
class Value:
    """Retain an original Python literal until query compilation."""

    value: Scalar


@dataclass(frozen=True, slots=True, eq=False)
class Comparison(Expression):
    """Compare a field with a literal using the specified operator."""

    column: ColumnInfo
    operator: Comparator
    literal: Value


@dataclass(frozen=True, slots=True, eq=False)
class Presence(Expression):
    """Represent a field-presence or field-absence condition."""

    column: ColumnInfo
    exists: bool


@dataclass(frozen=True, slots=True, eq=False)
class Membership(Expression):
    """Match a field against an immutable collection of literals."""

    column: ColumnInfo
    values: tuple[Value, ...]
