"""Expose typed columns on model classes and field values on instances."""

from typing import overload

from graychemy.expression.column import Column


class Mapped[T]:
    """Provide typed class and instance access to a searchable model field.

    Use Mapped[T] in model annotations. GraylogModel installs the descriptor
    after Pydantic resolves field metadata.

    Attributes:
        column: Queryable field associated with this descriptor.
    """

    def __init__(self, column: Column[T]) -> None:
        """Bind this descriptor to a model field.

        Args:
            column: Metadata returned when the field is accessed on its model class.
        """
        self.column = column

    @overload
    def __get__(self, instance: None, owner: type) -> Column[T]: ...

    @overload
    def __get__(self, instance: object, owner: type) -> T: ...

    def __get__(self, instance: object | None, owner: type) -> Column[T] | T:
        """Resolve descriptor access through a model or record.

        Args:
            instance: Model instance, or None for class access.
            owner: Class through which the descriptor is accessed.

        Returns:
            The column for class access, or the stored field value for a record.

        Raises:
            AttributeError: The instance has no stored value or the owner differs
                from the declaring model during subclass construction.
        """
        if instance is not None:
            try:
                return vars(instance)[self.column.attribute]
            except KeyError:
                raise AttributeError(self.column.attribute) from None
        # Pydantic checks inherited attributes for defaults while building a subclass.
        if owner is not self.column.model:
            raise AttributeError(self.column.attribute)
        return self.column

    def __set__(self, instance: object, value: T) -> None:
        """Store a field value under its Python attribute name.

        Args:
            instance: Record receiving the value.
            value: Field value to store for subsequent instance access.
        """
        vars(instance)[self.column.attribute] = value
