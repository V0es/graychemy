"""Verify public imports and the typing marker with runtime dependencies only."""

from importlib.resources import files

import graychemy

if __name__ == "__main__":
    assert files(graychemy).joinpath("py.typed").is_file()
    for name in graychemy.__all__:
        getattr(graychemy, name)
