"""Check release contents without extracting archives."""

import gzip
import tarfile
import tomllib
import zipfile
from pathlib import Path


def check() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    name = f"graychemy-{project['version']}"
    files = {path.relative_to("src").as_posix() for path in Path("src/graychemy").rglob("*.py")}
    files.add("graychemy/py.typed")
    with zipfile.ZipFile(f"dist/{name}-py3-none-any.whl") as wheel:
        expected = files | {
            f"{name}.dist-info/{item}"
            for item in ("METADATA", "RECORD", "WHEEL", "licenses/LICENSE")
        }
        actual = {entry.filename for entry in wheel.infolist() if not entry.is_dir()}
        if actual != expected:
            raise ValueError(f"Unexpected wheel contents: {actual ^ expected}")
    with tarfile.open(f"dist/{name}.tar.gz") as archive:
        expected = {f"{name}/src/{file}" for file in files} | {
            f"{name}/{file}"
            for file in (
                "PKG-INFO",
                "LICENSE",
                "README.md",
                "pyproject.toml",
                "pyproject.toml.orig",
            )
        }
        actual = {entry.name for entry in archive if not entry.isdir()}
        if actual != expected:
            raise ValueError(f"Unexpected sdist contents: {actual ^ expected}")
    with gzip.open(f"dist/{name}.tar.gz", "rb") as archive:
        header = archive.read(512)
        if header[257:265] != b"ustar\x0000" or header[156:157] != b"x":
            raise ValueError("Source distribution must use pax tar headers")
    print(f"{name} wheel and sdist verified")


if __name__ == "__main__":
    check()
