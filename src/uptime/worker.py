"""Background worker: checks every monitor, stores the results, sleeps, repeats."""

import asyncio
import logging
from dataclasses import asdict

import httpx
from opentelemetry import metrics, trace
from sqlalchemy import select

from uptime.checker import CheckOutcome, check_url
from uptime.config import settings
from uptime.db import SessionLocal
from uptime.models import CheckResult, Monitor
from uptime.telemetry import setup_telemetry

log = logging.getLogger("uptime.worker")

# These are no-ops until setup_telemetry() installs real providers.
tracer = trace.get_tracer("uptime.worker")
meter = metrics.get_meter("uptime.worker")
checks_total = meter.create_counter("uptime.checks", description="Checks performed")
check_duration = meter.create_histogram(
    "uptime.check.duration",
    unit="s",
    description="Latency of checks that got a response",
    # the SDK's default buckets assume milliseconds
    explicit_bucket_boundaries_advisory=[0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10],
)
check_cycles = meter.create_counter("uptime.check.cycles", description="Check cycles run")
monitor_up = meter.create_gauge("uptime.monitor.up", description="1 if the last check passed")


def record_metrics(name: str, outcome: CheckOutcome) -> None:
    attributes = {"monitor": name}
    checks_total.add(1, {**attributes, "result": "up" if outcome.is_up else "down"})
    monitor_up.set(int(outcome.is_up), attributes)
    if outcome.latency_ms is not None:
        check_duration.record(outcome.latency_ms / 1000, attributes)


async def run_once(client: httpx.AsyncClient) -> int:
    with SessionLocal() as session:
        monitors = session.scalars(select(Monitor)).all()

    outcomes = await asyncio.gather(*(check_url(client, m.url) for m in monitors))

    with SessionLocal() as session:
        for monitor, outcome in zip(monitors, outcomes, strict=True):
            session.add(CheckResult(monitor_id=monitor.id, **asdict(outcome)))
            record_metrics(monitor.name, outcome)
            level = logging.INFO if outcome.is_up else logging.WARNING
            log.log(level, "%s %s -> %s", "UP  " if outcome.is_up else "DOWN", monitor.url, outcome)
        session.commit()
    return len(monitors)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    setup_telemetry()
    log.info("worker started, interval=%ss", settings.check_interval_seconds)
    # start both series at zero, so the error ratio exists before the first failure
    for result in ("success", "error"):
        check_cycles.add(0, {"result": result})
    async with httpx.AsyncClient(
        timeout=settings.check_timeout_seconds, headers={"User-Agent": "uptime-monitor/0.1"}
    ) as client:
        while True:
            # One trace per cycle: the SQL queries and HTTP checks show up as its children.
            with tracer.start_as_current_span("check_cycle") as span:
                try:
                    count = await run_once(client)
                    span.set_attribute("uptime.monitors", count)
                    check_cycles.add(1, {"result": "success"})
                    log.info("checked %d monitors", count)
                except Exception as exc:
                    check_cycles.add(1, {"result": "error"})
                    span.record_exception(exc)
                    span.set_status(trace.StatusCode.ERROR)
                    log.exception("check cycle failed")
            await asyncio.sleep(settings.check_interval_seconds)


if __name__ == "__main__":
    asyncio.run(main())
