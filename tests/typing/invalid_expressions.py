# pyright: reportUnnecessaryTypeIgnoreComment=error
from tests.typing.test_model_types import Log


def invalid_expressions() -> None:
    _ = Log.status >= "400"  # pyright: ignore[reportOperatorIssue, reportUnknownVariableType]
    Log.status.in_(["slow"])  # pyright: ignore[reportArgumentType]
