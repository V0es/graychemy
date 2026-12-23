from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from operator import eq, ne

import pytest
from pydantic import Field

from graychemy import Expression, GraylogModel, Mapped
from graychemy.expression.nodes import Comparison, Logical, Membership, Negation, Presence


class Log(GraylogModel):
    status: Mapped[int] = Field(alias="http_status")
    service: Mapped[str]
    trace: Mapped[str | None]
    timestamp: Mapped[datetime]


def test_comparisons() -> None:
    field = Log.status
    comparisons = (field == 400, field != 400, field > 400, field >= 400, field < 400, field <= 400)
    for node, op in zip(comparisons, ("==", "!=", ">", ">=", "<", "<="), strict=True):
        assert isinstance(node, Comparison)
        assert node.operator == op
        assert node.column is field
        assert node.literal.value == 400


def test_nested_predicates_preserve_literals() -> None:
    raw = 'платежи:"a\\b"'
    now = datetime.now(UTC)
    node = ~(Log.status.between(400, 499) | ((Log.service == raw) & (Log.timestamp < now)))
    assert isinstance(node, Negation)
    group = node.operand
    assert isinstance(group, Logical) and group.operator == "or"
    bounds = group.left
    assert isinstance(bounds, Logical) and bounds.operator == "and"
    assert isinstance(bounds.left, Comparison) and bounds.left.operator == ">="
    assert bounds.left.literal.value == 400
    assert isinstance(bounds.right, Comparison) and bounds.right.operator == "<="
    assert bounds.right.literal.value == 499
    pair = group.right
    assert isinstance(pair, Logical) and pair.operator == "and"
    assert isinstance(pair.left, Comparison) and pair.left.literal.value is raw
    assert isinstance(pair.right, Comparison) and pair.right.literal.value is now


def test_membership_and_missing() -> None:
    for node in (eq(Log.trace, None), Log.trace.is_missing(), Log.trace.in_([None])):
        assert isinstance(node, Presence) and node.exists is False
    for node in (ne(Log.trace, None), Log.trace.exists()):
        assert isinstance(node, Presence) and node.exists is True
    values = ["abc", None]
    group = Log.trace.in_(values)
    values.clear()
    assert isinstance(group, Logical) and group.operator == "or"
    assert isinstance(group.left, Membership)
    assert tuple(item.value for item in group.left.values) == ("abc",)
    assert isinstance(group.right, Presence) and group.right.exists is False


def test_invalid_literals() -> None:
    with pytest.raises(ValueError, match="at least one"):
        Log.status.in_([])
    with pytest.raises(TypeError, match="collection"):
        Log.service.in_("abc")
    with pytest.raises(TypeError, match="status"):
        eq(Log.status, "400")
    with pytest.raises(TypeError, match="trace"):
        _ = Log.trace > None


def test_frozen_nodes() -> None:
    node = Log.status == 200
    assert isinstance(node, Comparison)
    for item in (Log.status, node, node.literal, ~node, node & node):
        assert not hasattr(item, "__dict__")
        with pytest.raises(FrozenInstanceError):
            setattr(item, next(iter(item.__slots__)), None)


def test_truthiness() -> None:
    first: Expression = Log.status >= 400
    second = Log.status < 500
    with pytest.raises(TypeError, match="parentheses"):
        bool(first)
    with pytest.raises(TypeError, match="parentheses"):
        _ = first and second
    with pytest.raises(TypeError, match="parentheses"):
        _ = first or second
    with pytest.raises(TypeError, match="parentheses"):
        _ = 400 <= Log.status < 500
