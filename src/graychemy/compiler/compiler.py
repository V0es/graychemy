"""Compile typed search predicates and model fields into Graylog queries."""

from dataclasses import dataclass
from typing import Self

from graychemy.compiler.escaping import field_name, literal
from graychemy.exceptions import CompileError
from graychemy.expression.nodes import (
    Comparison,
    Expression,
    Logical,
    Membership,
    Negation,
    Presence,
)
from graychemy.model.base import GraylogModel
from graychemy.query.sorting import Sort
from graychemy.query.timerange import TimeRange


@dataclass(frozen=True, slots=True)
class CompiledQuery:
    """Store compiled search parameters without performing HTTP requests.

    Attributes:
        query: Escaped Graylog search string.
        fields: Graylog field names in requested order.
        predicate: Original expression tree, or None for an unfiltered search.
        time_range: Absolute endpoints or a duration resolved at execution.
        sort: Requested ordering, or None.
        streams: Stream identifiers, or an empty tuple for no restriction.
        limit: Maximum total results, or None to read all matches.
    """

    query: str
    fields: tuple[str, ...]
    predicate: Expression | None
    time_range: TimeRange
    sort: Sort | None
    streams: tuple[str, ...]
    limit: int | None

    @classmethod
    def from_model(
        cls,
        model: type[GraylogModel],
        predicate: Expression | None,
        time_range: TimeRange,
        sort: Sort | None,
        streams: tuple[str, ...],
        limit: int | None,
    ) -> Self:
        """Resolve model aliases and compile the query.

        Args:
            model: Model whose fields determine the response projection.
            predicate: Conditions to render, or None to match all messages.
            time_range: Search interval retained for execution.
            sort: Optional result ordering.
            streams: Stream identifiers to search.
            limit: Maximum result count, or None for all matches.

        Returns:
            Immutable parameters ready for the Graylog adapter.

        Raises:
            CompileError: A field, literal or expression cannot be compiled.
        """
        fields = tuple(
            field_name(field.alias if field.alias is not None else name)
            for name, field in model.model_fields.items()
        )
        if sort is not None:
            field_name(sort.column.name)
        query = "*" if predicate is None else _render(predicate)
        return cls(query, fields, predicate, time_range, sort, streams, limit)


def _comparison(node: Comparison) -> str:
    """Render one field comparison in Graylog search syntax.

    Args:
        node: Field, operator and unescaped Python literal.

    Returns:
        A search fragment with the field alias and escaped value. One-sided
        numeric ranges use compact operators supported by the CSV endpoint.

    Raises:
        CompileError: The field name or literal cannot be represented safely.
    """
    name = field_name(node.column.name)
    op = node.operator
    value = literal(node.literal.value, in_range=op not in ("==", "!="))
    # Graylog 7.2 CSV rejects Lucene ranges with an unbounded endpoint.
    if op not in ("==", "!=") and type(node.literal.value) in (int, float):
        return f"{name}:{op}{value}"
    match op:
        case "==":
            return f"{name}:{value}"
        case "!=":
            return f"(* AND NOT {name}:{value})"
        case ">":
            return f"{name}:{{{value} TO *]"
        case ">=":
            return f"{name}:[{value} TO *]"
        case "<":
            return f"{name}:[* TO {value}}}"
        case "<=":
            return f"{name}:[* TO {value}]"


def _render(predicate: Expression) -> str:
    # Repeated where() calls can build a tree deeper than the Python recursion limit.
    """Render a predicate tree without recursive Python calls.

    Args:
        predicate: Root expression containing the search conditions.

    Returns:
        A Graylog search string with parentheses preserving logical grouping.

    Raises:
        CompileError: A field name, literal or expression node is unsupported.
    """
    pending: list[Expression | str] = [predicate]
    parts: list[str] = []
    while pending:
        node = pending.pop()
        match node:
            case str():
                parts.append(node)
            case Logical():
                parts.append("(")
                pending.extend((")", node.right, f" {node.operator.upper()} ", node.left))
            case Negation():
                parts.append("(* AND NOT ")
                pending.extend((")", node.operand))
            case Comparison():
                parts.append(_comparison(node))
            case Presence():
                exists = f"_exists_:{field_name(node.column.name)}"
                parts.append(exists if node.exists else f"(* AND NOT {exists})")
            case Membership():
                values = " OR ".join(literal(item.value) for item in node.values)
                parts.append(f"{field_name(node.column.name)}:({values})")
            case _:
                raise CompileError("Unknown search expression")
    return "".join(parts)
