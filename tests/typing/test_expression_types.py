from typing import assert_type

from graychemy import Expression
from tests.typing.test_model_types import Log


def test_expression_types() -> None:
    assert_type(Log.status == 400, Expression)
    assert_type(Log.service != "payments", Expression)
    assert_type(Log.status >= 400, Expression)
    assert_type(Log.status.in_([400, 500]), Expression)
    assert_type(Log.status.between(400, 499), Expression)
    assert_type((Log.status.exists() & ~Log.service.is_missing()) | (Log.status < 300), Expression)
    assert_type(Log.status == None, Expression)  # noqa: E711
    assert_type(Log.status != None, Expression)  # noqa: E711
