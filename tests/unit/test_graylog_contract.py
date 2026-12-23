import csv
import json
from pathlib import Path

import pytest

from tests.helpers.export import physical_lines

FIXTURES = Path(__file__).parents[1] / "fixtures" / "graylog72"


@pytest.mark.parametrize("size", [1, 7, 65536])
def test_csv_matches_json(size: int) -> None:
    raw = (FIXTURES / "export.response.csv").read_bytes()
    chunks = (raw[i : i + size] for i in range(0, len(raw), size))
    header, *rows = csv.reader(physical_lines(chunks), strict=True)
    search = json.loads((FIXTURES / "search.response.json").read_text())
    request = json.loads((FIXTURES / "export.request.json").read_text())
    assert header == request["fields_in_order"] == [col["field"] for col in search["schema"]]
    assert len(rows) == 2
    assert rows[0][-2:] == ["", ""]
    assert rows[1][-2] == 'Тест, "CSV"\nстрока'
    for row, values in zip(rows, search["datarows"], strict=True):
        assert row == [str(value) if value != "-" else "" for value in values]


def test_unterminated_last_line() -> None:
    assert list(physical_lines([b"a\r", b"\nb"])) == ["a\r\n", "b"]
