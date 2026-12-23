"""Run only in the disposable Compose project, never against a developer server."""

import asyncio
import hashlib
import json
import os
import secrets
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pytest_docker.plugin import DockerComposeExecutor, get_docker_services

from tests.helpers.seed import seed
from tests.helpers.stream import COUNT

DOCKER = Path(__file__).parents[1] / "docker"


def provision(url: str, password: str, expected: str) -> str:
    with httpx.Client(
        base_url=url,
        auth=("admin", password),
        headers={"X-Requested-By": "graychemy", "Accept": "application/json"},
        trust_env=False,
    ) as api:
        for _ in range(120):
            try:
                status = api.get("system")
                if status.is_success:
                    break
            except httpx.TransportError:
                pass
            time.sleep(2)
        else:
            raise RuntimeError("Graylog API did not become ready")
        version = status.json()["version"]
        release = version.split("+")[0]
        if release != expected and not release.startswith(f"{expected}."):
            raise RuntimeError(f"Expected Graylog {expected}, got {version}")
        print(f"Graylog {version} ready")
        spec = json.loads((DOCKER / "gelf.json").read_text())
        created = api.post("system/inputs", json=spec).raise_for_status()
        input_id = created.json()["id"]
        for _ in range(60):
            state = api.get(f"system/inputstates/{input_id}")
            if state.is_success and state.json()["state"] == "RUNNING":
                break
            time.sleep(1)
        else:
            raise RuntimeError("GELF input did not become ready")
        user = api.get("users/admin").raise_for_status().json()["id"]
        result = api.post(f"users/{user}/tokens/graychemy", json={}).raise_for_status()
        return result.json()["token"]


@pytest.fixture(scope="session", autouse=True)
def graylog_stack(pytestconfig: pytest.Config) -> Iterator[None]:
    if not pytestconfig.getoption("--compose"):
        yield
        return

    password = secrets.token_hex(32)
    tag = os.getenv("TEST_GRAYLOG_TAG") or "7.2.3"
    command = f"docker compose --env-file {os.devnull}"
    compose_file = str(DOCKER / "compose.yml")
    project = f"graychemy-test-{secrets.token_hex(8)}"
    cleanup = "down --volumes --remove-orphans"

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TEST_GRAYLOG_TAG", tag)
        patch.setenv("TEST_SECRET", secrets.token_hex(48))
        patch.setenv("TEST_HASH", hashlib.sha256(password.encode()).hexdigest())

        started = False
        try:
            with get_docker_services(
                command, compose_file, project, docker_setup="up -d", docker_cleanup=cleanup
            ) as services:
                started = True
                url = f"http://127.0.0.1:{services.port_for('graylog', 9000)}/api"
                gelf = f"http://127.0.0.1:{services.port_for('graylog', 12201)}"
                patch.setenv("GRAYLOG_URL", url)
                patch.setenv("GRAYLOG_GELF_URL", gelf)
                patch.setenv("GRAYLOG_TOKEN", provision(url, password, tag))
                yield
        finally:
            # pytest-docker only registers cleanup after all setup commands succeed.
            if not started:
                DockerComposeExecutor(command, compose_file, project).execute(cleanup)


@pytest.fixture(scope="session")
def compose_dataset(pytestconfig: pytest.Config) -> tuple[str, datetime, datetime]:
    if not pytestconfig.getoption("--compose"):
        pytest.skip("Requires pytest --compose")
    # OpenSearch cannot sort on sequence before the first field mapping exists.
    start = datetime.now(UTC) - timedelta(days=7, seconds=1)
    dataset = asyncio.run(seed(COUNT, days=7, concurrency=50))
    return dataset, start, datetime.now(UTC) + timedelta(seconds=1)
