# Developing Graychemy

## Local checks

Use Python 3.14 and uv. Run these commands from the repository root after cloning.

```sh
uv sync --locked
uv run pre-commit install
uv run pre-commit run --all-files
```

The pre-commit hook checks the lockfile, Ruff lint and formatting, strict Pyright, and
offline tests. It reports failures without rewriting staged files. Run
`uv run ruff format .` to apply formatting. Docker is only required at push time.

`uv run pre-commit install` installs both Git hooks. Before a push, the
pre-push hook runs the compiler integration test on one disposable Graylog
7.2.3 stack. It sends four probes and checks filters, sorting, limits,
empty results and early stream closure. A failed check blocks the push.
Run it manually with Docker Compose v2 available:

```sh
uv run --locked pre-commit run --hook-stage pre-push --all-files
```

Branch pushes run Ruff lint and formatting, strict Pyright and the offline unit
and typing suites on Python 3.14. Pull requests targeting `master` and manual
package checks also exercise the installed wheel on Python 3.12 with the exact
lower bounds for httpx and Pydantic. Update those pins in the workflow whenever
the corresponding dependency floors change.

For those pull requests and manual runs, the Python 3.12–3.15 matrix runs strict Pyright, builds and
checks both the wheel and sdist, then runs offline tests against the installed
wheel. A separate uv environment checks public imports and the typing marker
with only the wheel and its runtime dependencies installed. The build uses `uv build --force-pep517` to run the build backend with
the selected interpreter. Ruff and Graylog integration run on Python 3.14.
To check another version locally, use a separate environment so the default
`.venv` stays on 3.14. For example, run the following in a subshell.

```sh
(
  export UV_PYTHON=3.12
  export UV_PROJECT_ENVIRONMENT="$PWD/.pytest_cache/venv-$UV_PYTHON"
  uv run --locked pyright --pythonversion "$UV_PYTHON" --pythonpath "$UV_PROJECT_ENVIRONMENT/bin/python"
  uv run --locked pytest -q tests/unit tests/typing
)
```

## Test coverage

The README badge displays offline statement coverage on `master`. After quick
checks pass on a push to that branch, GitHub Actions measures the unit and
typing suites on Python 3.14 and uploads the XML report to Codecov using OIDC.
To inspect the same coverage locally, run:

```sh
uv run --locked --with coverage coverage run --source=graychemy -m pytest -q tests/unit tests/typing
uv run --locked --with coverage coverage report -m
uv run --locked --with coverage coverage xml -o coverage.xml
```

## API documentation

Build the Sphinx reference from the public API docstrings with:

```sh
uv run --locked --group docs sphinx-build -b html -W docs docs/_build/html
```

The documentation workflow checks this build on pull requests targeting
`master`. A push to `master` publishes the same HTML to GitHub Pages once
Pages is configured to use GitHub Actions as its source.

## Graylog integration

Run the short pre-push check directly with pytest:

```sh
uv run --locked pytest --compose tests/integration/test_compiler.py
```

With `--compose`, the session fixture uses pytest-docker to start MongoDB 7,
OpenSearch 2.19.3 and Graylog Open 7.2.3 in a unique Compose project.
Pytest runs on the host. Docker assigns random loopback ports for REST and GELF.
The session fixture ignores the local `.env`, generates temporary credentials,
creates a GELF HTTP input and API token, and removes the project and its
volumes on teardown. The root `compose.yml` is a separate developer stack.

### Graylog compatibility checks

The [integration workflow](.github/workflows/integration.yml) runs the full
integration suite on pull requests targeting `master`, manual runs and Mondays at 04:17 UTC.
Each row uses a fresh project. Keep required combinations within the
[Graylog Open matrix for self-managed OpenSearch](https://go2docs.graylog.org/current/downloading_and_installing_graylog/compatibility_matrix.htm).

| Graylog Open | MongoDB | OpenSearch | CI |
| --- | --- | --- | --- |
| 7.0.16 | 7 | 2.19.3 | Required |
| 7.1.13 | 7 | 2.19.3 | Required |
| 7.2.3 | 7 | 2.19.3 | Required |
| 7.2 | 8.3 | 3.7.0 | Required |
| 7.2 | latest | latest | Experimental |

The Graylog image has no `latest` tag. The `7.2` tag follows patch releases.
Review the minor tag when Graylog releases a new branch. The experimental
job can fail without blocking CI because the latest database and search
images can move beyond Graylog's supported versions.

To reproduce a row locally, set the three tags for one invocation.
Docker may reuse cached images for minor tags. Pull those images first
when checking for updates.

```sh
TEST_GRAYLOG_TAG=7.2 TEST_MONGO_TAG=8.3 TEST_OPENSEARCH_TAG=3.7.0 uv run --locked pytest --compose tests/integration
```

Only the release tests request the 50,000-record dataset. They verify
sequence coverage and peak Python allocations for streaming, batches, CSV and
JSONL. The grouped metrics check replays the deterministic seed generator
and compares each result with a Python calculation. The search and aggregation
examples run directly in pytest.
The Graylog 7.2.3 job installs the wheel in the test environment before
running the integration suite. Other rows use the editable install. To reproduce the entire suite
on one stack, run `uv run --locked pytest --compose`.

To seed an existing developer stack manually, run
`uv run --env-file .env python -m tests.helpers.seed --count 50000 --days 7`.
Use the printed dataset ID to filter by `seed_run`. The commands
`uv run --locked python -m tests.helpers.stream --help` and `uv run --locked python -m tests.helpers.export --help`
describe the checks available for that dataset.

The Docker setup is in `tests/docker/`. The API bootstrap code lives in
`tests/integration/conftest.py`. These files stay out of both distributions.
On Linux, OpenSearch may require `vm.max_map_count` of at least 262144.
CI sets this on its temporary runner.

For a targeted check against an already configured local server, use
`uv run --env-file .env pytest tests/integration/test_compiler.py`. It writes
four isolated probe messages. It expects an existing GELF HTTP input and
a search token. The full Docker run is independent of this optional check.

## Release checklist

1. Confirm the project author and repository URL in `pyproject.toml`.
   Check the version and date the release entry in `CHANGELOG.md`.
2. Check [test coverage](#test-coverage). Run both Git hooks. Review the GitHub
   Actions checks on the release commit.
3. Build the release and inspect both packages.

   ```sh
   uv build
   uv run --locked python tests/packaging/check_dist.py
   ```

4. Configure the PyPI Trusted Publisher for owner `V0es`, repository
   `graychemy`, workflow `release.yml` and GitHub environment `pypi`. For the
   first release, register a pending publisher on PyPI. Create the matching
   GitHub environment and restrict it to version tags.
5. Tag the verified commit with `git tag -a v0.1.0 -m "Graychemy 0.1.0"` and
   push the tag. The release workflow checks that the tag matches the package
   version and points to a commit on `master`. It runs offline checks, builds
   and verifies wheel and sdist, publishes them to PyPI through OIDC, and
   attaches those same files to a GitHub Release.
