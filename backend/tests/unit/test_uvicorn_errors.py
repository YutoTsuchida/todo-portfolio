"""REQ-SEC-010: capture both streams outside FastAPI, using only dummy data."""

import json
import re
import subprocess
import sys
import time
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tests.unit.test_http_errors import INVALID_PASSWORD, PRIVATE_DETAIL, VALID_PASSWORD


def test_uvicorn_error_logs(tmp_path: Path) -> None:
    stdout, stderr = tmp_path / "stdout", tmp_path / "stderr"
    with stdout.open("wb") as out, stderr.open("wb") as err:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "--factory",
                "tests.unit.test_http_errors:make_test_app",
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--no-use-colors",
            ],
            stdout=out,
            stderr=err,
        )
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and process.poll() is None:
                match = re.search(
                    rb"Uvicorn running on (http://127\.0\.0\.1:\d+)",
                    stderr.read_bytes(),
                )
                if match:
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("Uvicorn did not start")
            base = match[1].decode()
            with urlopen(base + "/partial", timeout=5) as partial:
                assert partial.status == 200
                partial_id = partial.headers["X-Request-ID"]
                with pytest.raises(IncompleteRead) as incomplete:
                    partial.read()
                assert incomplete.value.partial == b"partial"
            for path, data, status in (
                (
                    "/credentials",
                    {"username": "alice", "password": INVALID_PASSWORD},
                    422,
                ),
                ("/credentials", {"password": VALID_PASSWORD}, 422),
                ("/broken?probe=dummy-query-marker", None, 500),
            ):
                request = Request(
                    base + path,
                    data=json.dumps(data).encode() if data else None,
                    headers={"Content-Type": "application/json"},
                )
                try:
                    with urlopen(request, timeout=5):
                        raise AssertionError("Expected HTTP error")
                except HTTPError as exc:
                    with exc:
                        body = exc.read().decode()
                        assert exc.code == status
                        request_id = exc.headers["X-Request-ID"]
                        assert request_id == json.loads(body)["error"]["request_id"]
                        for secret in (
                            VALID_PASSWORD,
                            INVALID_PASSWORD,
                            PRIVATE_DETAIL,
                        ):
                            assert secret not in body + str(exc.headers)
        finally:
            process.terminate()
            process.wait(timeout=10)
    logs = stdout.read_text() + stderr.read_text()
    assert logs.count("INTERNAL_ERROR request_id=" + partial_id) == 1
    assert logs.count("GET /partial HTTP/1.1") == 1
    assert "INTERNAL_ERROR request_id=" + request_id in logs
    for secret in (VALID_PASSWORD, INVALID_PASSWORD, PRIVATE_DETAIL, "Traceback"):
        assert secret not in logs
