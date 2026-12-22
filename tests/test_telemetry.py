import os
import subprocess
import sys


def test_app_starts_with_telemetry_enabled(tmp_path):
    """Instrumentation only runs when an OTLP endpoint is set, so boot it that way once.

    A subprocess keeps the global OpenTelemetry providers out of the other tests.
    """
    env = os.environ | {
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:9",  # nothing listens here
        "OTEL_EXPORTER_OTLP_TIMEOUT": "1",
        "UPTIME_DATABASE_URL": f"sqlite:///{tmp_path}/t.db",
    }
    code = (
        "from fastapi.testclient import TestClient; from uptime.api import app; "
        "assert TestClient(app).get('/healthz').status_code == 200"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
