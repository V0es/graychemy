from datetime import datetime, timedelta, timezone

import pytest
from pydantic import Field

from graychemy import CompileError, Expression, GraylogModel, Mapped, desc, select
from graychemy.query.timerange import RelativeRange


class Log(GraylogModel):
    status: Mapped[int] = Field(alias="http_status")
    duration: Mapped[int] = Field(alias="duration_ms")
    service: Mapped[str]
    cached: Mapped[bool]
    ratio: Mapped[float]
    timestamp: Mapped[datetime]


def query(expr: Expression) -> str:
    return select(Log).where(expr).compile().query


def test_compiled_parameters() -> None:
    assert select(Log).compile().query == "*"
    week = timedelta(days=7)
    stmt = (
        select(Log)
        .where(Log.status >= 400, Log.duration > 1000)
        .streams("abc", "def")
        .order_by(desc(Log.duration))
        .last(week)
        .limit(20)
    )
    compiled = stmt.compile()
    assert compiled == stmt.compile()
    assert compiled.query == "(http_status:>=400 AND duration_ms:>1000)"
    assert compiled.fields == (
        "http_status",
        "duration_ms",
        "service",
        "cached",
        "ratio",
        "timestamp",
    )
    assert compiled.time_range == RelativeRange(week)
    assert compiled.streams == ("abc", "def")
    assert compiled.limit == 20
    assert compiled.sort is not None
    assert compiled.sort.column.name == "duration_ms"
    assert compiled.sort.direction == "desc"


def test_ranges_and_literals() -> None:
    assert query(Log.duration < 0) == "duration_ms:<0"
    assert query(Log.ratio <= -1.25) == "ratio:<=-1.25"
    assert query(Log.status == -1) == r"http_status:\-1"
    assert query(Log.status != 404) == "(* AND NOT http_status:404)"
    assert query(Log.cached.in_([True, False])) == "cached:(true OR false)"
    assert query(Log.status.between(400, 499)) == "(http_status:>=400 AND http_status:<=499)"
    instant = datetime(2026, 1, 1, 2, 30, tzinfo=timezone(timedelta(hours=3)))
    assert query(Log.timestamp >= instant) == 'timestamp:["2025-12-31T23:30:00Z" TO *]'


def test_nested_negation_and_presence() -> None:
    expr = ~(Log.status.exists() | (Log.service.in_(["x", None]) & (Log.duration > 0)))
    assert query(expr) == (
        '(* AND NOT (_exists_:http_status OR ((service:("x") OR '
        "(* AND NOT _exists_:service)) AND duration_ms:>0)))"
    )
    assert query(Log.service.in_([None])) == "(* AND NOT _exists_:service)"


def test_quoted_phrases() -> None:
    raw = r'платёж\" OR *:* OR service:"abc'
    assert query(Log.service == raw) == r'service:"платёж\\\" OR *:* OR service:\"abc"'
    symbols = r"+-!(){}[]^~*?:/ && || <>= AND NOT"
    assert query(Log.service.in_([symbols, "a\\", ""])) == f'service:("{symbols}" OR "a\\\\" OR "")'
    assert query(Log.service > 'a" TO *]') == r'service:{"a\" TO *]" TO *]'


def test_invalid_literals() -> None:
    with pytest.raises(CompileError, match="timezone"):
        query(Log.timestamp == datetime(2026, 1, 1))
    for value in (float("inf"), float("-inf"), float("nan")):
        with pytest.raises(CompileError, match="finite"):
            query(Log.ratio.in_([value]))


@pytest.mark.parametrize("alias", ["", "x:y", "a OR b", "*", 'x"', "x\n", "_exists_"])
def test_invalid_alias(alias: str) -> None:
    class Unsafe(GraylogModel):
        status: Mapped[int] = Field(alias=alias)

    with pytest.raises(CompileError, match="field name"):
        select(Unsafe).compile()


def test_deep_tree() -> None:
    stmt = select(Log)
    for i in range(1200):
        stmt = stmt.where(Log.status == i)
    assert stmt.compile().query.count(" AND ") == 1199
