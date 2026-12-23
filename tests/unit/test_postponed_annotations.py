from __future__ import annotations

from pydantic import Field

from graychemy import GraylogModel, Mapped


class Log(GraylogModel):
    status: Mapped[int] = Field(alias="http_status")
    trace: Mapped[str | None]


def test_postponed_mapped_annotations() -> None:
    log = Log.model_validate({"http_status": "200", "trace": None})
    assert log.status == 200
    assert log.trace is None
    assert Log.status.name == "http_status"
    assert Log.trace.name == "trace"
