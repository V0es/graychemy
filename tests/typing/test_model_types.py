from typing import assert_type

from pydantic import Field

from graychemy import Column, GraylogModel, Mapped


class Log(GraylogModel):
    status: Mapped[int] = Field(alias="http_status")
    service: Mapped[str]


def test_mapped_types() -> None:
    log = Log(http_status=200, service="payments")
    assert_type(Log.status, Column[int])
    assert_type(log.status, int)
    assert_type(Log.service, Column[str])
    assert_type(log.service, str)
