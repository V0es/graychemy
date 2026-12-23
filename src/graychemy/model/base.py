"""Integrate mapped field declarations with Pydantic model construction."""

import sys
from types import UnionType
from typing import ClassVar, Unpack, get_args, get_origin

from pydantic import BaseModel, ConfigDict

from graychemy.expression.column import Column
from graychemy.model.mapped import Mapped

if sys.version_info >= (3, 14):
    from annotationlib import Format, ForwardRef, get_annotations

    def _annotations(cls: type) -> dict[str, object]:
        """Resolve annotations declared directly on a model class.

        Args:
            cls: Model being prepared for Pydantic field discovery.

        Returns:
            A mapping from declared attribute names to their annotations, with
            string annotations evaluated in the context of the class.
        """
        annotations: dict[str, object] = dict(get_annotations(cls, format=Format.FORWARDREF))
        for name, annotation in annotations.items():
            if isinstance(annotation, str):
                annotations[name] = ForwardRef(annotation, owner=cls).evaluate(
                    format=Format.FORWARDREF
                )
        return annotations

else:
    from inspect import get_annotations

    def _annotations(cls: type) -> dict[str, object]:
        """Resolve annotations declared directly on a model class.

        Args:
            cls: Model being prepared for Pydantic field discovery.

        Returns:
            A mapping from declared attribute names to their annotations, with
            string annotations evaluated in the context of the class.
        """
        return get_annotations(cls, eval_str=True)


class GraylogModel(BaseModel):
    """Describe requested fields and validate records returned by Graylog.

    Declare searchable fields with Mapped[T]. Class access produces a Column[T]
    for query building, while instance access returns the validated T value.
    Pydantic aliases define the corresponding Graylog field names.

    Unknown response fields are ignored. Pydantic defaults, validators and
    required versus nullable fields retain their usual behavior.

    Example:
        class RequestLog(GraylogModel):
            status: Mapped[int] = Field(alias="http_status")
    """

    model_config = ConfigDict(
        hide_input_in_errors=True, extra="ignore", validate_by_alias=True, validate_by_name=True
    )
    _mapped_fields: ClassVar[frozenset[str]] = frozenset()

    def __init_subclass__(cls, **kwargs: Unpack[ConfigDict]) -> None:
        """Expose the value type of each Mapped field to Pydantic.

        Inherited fields stay mapped unless the subclass redeclares them with
        an ordinary annotation.

        Args:
            **kwargs: Model configuration options forwarded to the base class.
        """
        super().__init_subclass__(**kwargs)
        # Pydantic collects fields after __init_subclass__. Give it the value types.
        annotations = _annotations(cls)
        mapped = {
            name
            for base in cls.__bases__
            if issubclass(base, GraylogModel)
            for name in base._mapped_fields
        }
        for name, annotation in annotations.items():
            if get_origin(annotation) is Mapped:
                (annotations[name],) = get_args(annotation)
                mapped.add(name)
            else:
                mapped.discard(name)
        cls.__annotations__ = annotations
        cls._mapped_fields = frozenset(mapped)

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: object) -> None:
        """Install column descriptors once Pydantic has resolved field metadata.

        Args:
            **kwargs: Class creation options forwarded to Pydantic.

        Raises:
            TypeError: A mapped name does not correspond to a public model field.
        """
        super().__pydantic_init_subclass__(**kwargs)
        # Field aliases and defaults are now resolved, including inherited ones.
        for name in cls._mapped_fields:
            if name not in cls.model_fields:
                raise TypeError(f"Mapped attribute {name!r} must be a public model field")
            field = cls.model_fields[name]
            annotation = field.annotation
            types = get_args(annotation) if get_origin(annotation) is UnionType else (annotation,)
            value_types = tuple(t for t in types if isinstance(t, type) and t is not type(None))
            if float in value_types:
                value_types += (int,)
            column = Column[object](
                cls, name, field.alias if field.alias is not None else name, value_types
            )
            setattr(cls, name, Mapped(column))
