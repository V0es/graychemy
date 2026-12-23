from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import Field

from graychemy import GraylogModel, Mapped, asc, desc, select
from graychemy.expression.nodes import Logical
from graychemy.query.timerange import AbsoluteRange, RelativeRange


class BaseLog(GraylogModel):
    timestamp: Mapped[datetime]


class Payment(BaseLog):
    status: Mapped[int] = Field(alias="http_status")


class Other(BaseLog):
    status: Mapped[int]


def test_defaults_and_branching() -> None:
    base = select(Payment)
    initial = base.compile()
    assert initial.fields == ("timestamp", "http_status")
    assert initial.predicate is initial.limit is initial.sort is None
    assert initial.streams == ()
    assert initial.time_range == RelativeRange(timedelta(hours=1))
    common = base.where(Payment.status.exists()).streams("a", "b").limit(100)
    first = common.order_by(desc(BaseLog.timestamp)).limit(10)
    second = common.order_by(asc(Payment.status)).streams("c")
    assert first.compile().sort == desc(BaseLog.timestamp)
    assert first.compile().streams == ("a", "b")
    assert first.compile().limit == 10
    assert second.compile().sort == asc(Payment.status)
    assert second.compile().streams == ("c",)
    assert second.compile().limit == 100
    assert common.compile().sort is None
    assert initial == base.compile()
    assert common.where() is not common
    assert first.compile() == first.compile()
    assert first.compile() != second.compile()
    for obj, attr in ((base, "model"), (initial, "limit")):
        with pytest.raises(FrozenInstanceError):
            setattr(obj, attr, None)


def test_where_preserves_groups() -> None:
    a = BaseLog.timestamp.exists()
    b = (Payment.status == 400) | (Payment.status == 500)
    c = ~Payment.status.in_([401, 403])
    node = select(Payment).where(a, b).where(c).compile().predicate
    assert isinstance(node, Logical) and node.operator == "and"
    assert node.right is c
    assert isinstance(node.left, Logical) and node.left.operator == "and"
    assert node.left.left is a and node.left.right is b


def test_unrelated_columns() -> None:
    stmt = select(Payment)
    for expr in (Other.status == 1, Other.status.in_([1]), Other.status.exists()):
        with pytest.raises(ValueError, match="Other.status"):
            stmt.where(~(Payment.status.exists() | expr))
    with pytest.raises(ValueError, match="Other.timestamp"):
        stmt.order_by(desc(Other.timestamp))
    with pytest.raises(ValueError, match="Payment.status"):
        select(BaseLog).where(Payment.status == 1)


def test_intervals() -> None:
    start = datetime(2026, 1, 1, 3, tzinfo=timezone(timedelta(hours=3)))
    midnight = datetime(2026, 1, 1, tzinfo=UTC)
    end = midnight + timedelta(hours=1)
    day = timedelta(days=1)
    absolute = select(Payment).last(day).between(start, end)
    interval = absolute.compile().time_range
    assert isinstance(interval, AbsoluteRange)
    assert interval.start == midnight and interval.end == end
    assert interval.start.tzinfo is interval.end.tzinfo is UTC
    assert absolute.last(day).compile().time_range == RelativeRange(day)
    assert absolute.compile().time_range == interval
    naive = start.replace(tzinfo=None)
    for left, right in ((naive, end), (start, naive), (end, start), (start, midnight)):
        with pytest.raises(ValueError):
            absolute.between(left, right)


def test_invalid_parameters() -> None:
    stmt = select(Payment)
    for n in (0, -1):
        with pytest.raises(ValueError):
            stmt.limit(n)
        with pytest.raises(ValueError):
            stmt.last(timedelta(seconds=n))
    with pytest.raises(TypeError):
        stmt.limit(True)
    with pytest.raises(ValueError):
        stmt.streams("a", " ")
