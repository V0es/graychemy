import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--compose",
        action="store_true",
        help="Start a disposable Graylog stack for integration tests.",
    )
