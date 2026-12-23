"""Build typed comparisons and presence checks from mapped fields."""

from collections.abc import Iterable
from dataclasses import dataclass

from graychemy.expression.nodes import (
    ColumnInfo,
    Comparison,
    Expression,
    Membership,
    Presence,
    Scalar,
    Value,
)


@dataclass(frozen=True, slots=True, eq=False)
class Column[T](ColumnInfo):
    """Build search conditions for a mapped model field.

    Comparison operators produce expressions. Equality with None matches a
    missing field, and inequality with None matches an existing field.

    Attributes:
        model: Model declaring the field.
        attribute: Python attribute name.
        name: Graylog field name, including any Pydantic alias.
        value_types: Allowed runtime literal types, or an empty tuple when
            no additional type restriction is available.
    """

    value_types: tuple[type, ...] = ()

    def _literal(self, value: object) -> Value:
        """Validate a field literal before adding it to the expression tree.

        Args:
            value: Python scalar supplied to a field comparison.

        Returns:
            An unescaped literal for the query compiler.

        Raises:
            TypeError: The scalar type is unsupported or incompatible with the field.
        """
        if not isinstance(value, Scalar):
            raise TypeError(f"Unsupported literal for {self.attribute}: {type(value).__name__}")
        if self.value_types and type(value) not in self.value_types:
            raise TypeError(f"Invalid value type for {self.attribute}: {type(value).__name__}")
        return Value(value)

    # Unlike object equality, column comparisons build predicates.
    def __eq__(self, other: T | None) -> Expression:  # pyright: ignore[reportIncompatibleMethodOverride]
        """Match a field value or test for absence.

        Args:
            other: Value to match, or None to select missing fields.

        Returns:
            An equality predicate, or an is_missing() condition for None.

        Raises:
            TypeError: The literal is unsupported or incompatible with the field.
        """
        if other is None:
            return self.is_missing()
        return Comparison(self, "==", self._literal(other))

    def __ne__(self, other: T | None) -> Expression:  # pyright: ignore[reportIncompatibleMethodOverride]
        """Exclude a field value or test for presence.

        Args:
            other: Value to exclude, or None to select existing fields.

        Returns:
            An inequality predicate, or an exists() condition for None.

        Raises:
            TypeError: The literal is unsupported or incompatible with the field.
        """
        if other is None:
            return self.exists()
        return Comparison(self, "!=", self._literal(other))

    def __gt__(self, other: T) -> Expression:
        """Match values above an exclusive lower bound.

        Args:
            other: Lower bound, excluded from the result.

        Returns:
            A greater-than predicate for this field.

        Raises:
            TypeError: The literal is unsupported or incompatible with the field.
        """
        return Comparison(self, ">", self._literal(other))

    def __ge__(self, other: T) -> Expression:
        """Match values at or above a lower bound.

        Args:
            other: Lower bound, included in the result.

        Returns:
            A greater-than-or-equal predicate for this field.

        Raises:
            TypeError: The literal is unsupported or incompatible with the field.
        """
        return Comparison(self, ">=", self._literal(other))

    def __lt__(self, other: T) -> Expression:
        """Match values below an exclusive upper bound.

        Args:
            other: Upper bound, excluded from the result.

        Returns:
            A less-than predicate for this field.

        Raises:
            TypeError: The literal is unsupported or incompatible with the field.
        """
        return Comparison(self, "<", self._literal(other))

    def __le__(self, other: T) -> Expression:
        """Match values at or below an upper bound.

        Args:
            other: Upper bound, included in the result.

        Returns:
            A less-than-or-equal predicate for this field.

        Raises:
            TypeError: The literal is unsupported or incompatible with the field.
        """
        return Comparison(self, "<=", self._literal(other))

    def between(self, lower: T, upper: T) -> Expression:
        """Match values within an inclusive range.

        Args:
            lower: Inclusive lower bound.
            upper: Inclusive upper bound.

        Returns:
            An expression combining both comparisons with AND.

        Raises:
            TypeError: A bound has an unsupported or incompatible type.
        """
        return (self >= lower) & (self <= upper)

    def in_(self, values: Iterable[T | None]) -> Expression:
        """Match any of the supplied values.

        Args:
            values: Iterable of compatible literals. None also matches messages
                where the field is missing.

        Returns:
            A membership expression, optionally combined with a missing-field check.

        Raises:
            TypeError: The iterable is a string or contains incompatible values.
            ValueError: The iterable is empty.
        """
        if isinstance(values, (str, bytes)):
            raise TypeError("in_() expects a collection of values")
        literals: list[Value] = []
        missing = False
        for value in values:
            if value is None:
                missing = True
            else:
                literals.append(self._literal(value))
        if not literals:
            if missing:
                return self.is_missing()
            raise ValueError("in_() requires at least one value")
        predicate = Membership(self, tuple(literals))
        return predicate | self.is_missing() if missing else predicate

    def exists(self) -> Expression:
        """Match messages containing this field.

        Returns:
            A field-presence expression.
        """
        return Presence(self, True)

    def is_missing(self) -> Expression:
        """Match messages where this field is absent.

        Returns:
            A field-absence expression.
        """
        return Presence(self, False)
