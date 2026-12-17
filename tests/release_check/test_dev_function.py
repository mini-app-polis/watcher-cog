"""The release check: the development function starts and loads its settings.

Run by the pipeline's release-check stage on a push to dev, after verify has
shown development runs this build (mini-app-polis/.github README,
"Release-check stage"), as the development deploy role:

    uv run --with boto3 pytest tests/release_check

This is a smoke check. It invokes the development function with
``{"check": "settings"}``, which the handler answers once its settings have
loaded, before any watcher or job runs. No folder is read, nothing is queued
and the heartbeat is not pinged, so it is safe while some development values
still match production's. A function that cannot load its settings raises,
which Lambda reports as a function error.

Outside the release check (no development function named) it skips, and
pyproject's testpaths leave it out of `uv run pytest`.
"""

from __future__ import annotations

import base64
import json
import os

import pytest

FUNCTION = os.environ.get("RELEASE_CHECK_FUNCTION_NAME", "")

pytestmark = pytest.mark.skipif(
    not FUNCTION,
    reason="Not in a release check: no development function is named.",
)


def test_the_development_function_starts_and_loads_its_settings() -> None:
    import boto3

    client = boto3.client("lambda", region_name=os.environ.get("AWS_REGION"))
    response = client.invoke(
        FunctionName=FUNCTION,
        InvocationType="RequestResponse",
        LogType="Tail",
        Payload=json.dumps({"check": "settings"}).encode(),
    )
    payload = json.loads(response["Payload"].read() or b"{}")
    log = base64.b64decode(response.get("LogResult", "")).decode(errors="replace")

    assert response["StatusCode"] == 200
    assert "FunctionError" not in response, f"{payload}\n{log}"
    assert payload == {"check": "settings", "loaded": True}, f"{payload}\n{log}"
    assert "[ERROR]" not in log and "Traceback" not in log, log
