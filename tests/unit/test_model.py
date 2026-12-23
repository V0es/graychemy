from datetime import UTC, datetime
from typing import Annotated

import pytest
from pydantic import Field, ValidationError, field_validator

from graychemy import GraylogModel, Mapped


class BaseLog(GraylogModel):
    timestamp: Mapped[datetime]
    service: Mapped[str]


class PaymentLog(BaseLog):
    status: Mapped[int] = Field(alias="http_status", ge=100, le=599)
    duration: Mapped[Annotated[float, Field(default=0.0, alias="duration_ms")]]
    cached: Mapped[Annotated[bool, Field(default=False)]]
    trace: Mapped[Annotated[str | None, Field(default=None)]]
    message: str = "OK"

    @field_validator("service")
    @classmethod
    def normalize_service(cls, value: str) -> str:
        return value.strip()


def test_record_validation_and_serialization() -> None:
    log = PaymentLog.model_validate(
        {
            "timestamp": "2026-12-22T10:00:00Z",
            "service": " payments ",
            "http_status": "500",
            "duration_ms": "14.5",
            "cached": "false",
            "extra_field": "ignored",
        }
    )
    assert log.timestamp == datetime(2026, 12, 22, 10, tzinfo=UTC)
    assert log.service == "payments"
    assert log.status == 500
    assert log.duration == 14.5
    assert log.cached is False
    assert log.trace is None
    assert log.message == "OK"
    assert "extra_field" not in log.model_dump()
    assert log.model_dump(by_alias=True)["http_status"] == 500
    assert PaymentLog.model_validate(log.model_dump()) == log


def test_column_metadata_and_schema() -> None:
    assert PaymentLog.status.attribute == "status"
    assert PaymentLog.status.name == "http_status"
    assert PaymentLog.status.model is PaymentLog
    assert BaseLog.service.model is BaseLog
    assert PaymentLog.service.model is PaymentLog
    assert PaymentLog.service.name == "service"
    assert PaymentLog.model_fields["status"].annotation is int
    assert PaymentLog.model_json_schema()["properties"]["http_status"]["type"] == "integer"


def test_inherited_fields_stay_required() -> None:
    with pytest.raises(ValidationError) as error:
        PaymentLog.model_validate({"http_status": 42})
    assert {issue["loc"] for issue in error.value.errors()} == {
        ("service",),
        ("timestamp",),
        ("http_status",),
    }


def test_defaults_and_assignment() -> None:
    log = PaymentLog.model_validate(
        {"timestamp": "2026-12-22T10:00:00Z", "status": 200, "service": "payments"}
    )
    assert log.duration == 0.0
    assert log.cached is False
    log.status = 201
    assert log.model_dump()["status"] == 201
    assert PaymentLog.status.name == "http_status"


def test_string_annotation_and_required_nullable_field() -> None:
    class Log(GraylogModel):
        trace: "Mapped[str | None]"  # noqa: UP037 - exercise string annotations

    with pytest.raises(ValidationError):
        Log.model_validate({})
    assert Log.model_validate({"trace": None}).trace is None
    assert Log.trace.name == "trace"
