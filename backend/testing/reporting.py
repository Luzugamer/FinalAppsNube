"""Keep expected defects distinct from skips and successful acceptance."""

from collections import Counter
import json
import os
from pathlib import Path

cases = []


def pytest_runtest_logreport(report):
    if report.when != "call" and not report.failed:
        return
    outcome = report.outcome
    if hasattr(report, "wasxfail"):
        outcome = "xfailed" if report.skipped else "xpassed"
    elif report.when != "call":
        outcome = "error"
    reason = getattr(report, "wasxfail", "")
    if report.failed and report.longrepr:
        reason = str(report.longrepr).splitlines()[-1]
    cases.append({"test": report.nodeid, "phase": report.when,
                  "outcome": outcome, "reason": reason, "duration_seconds": report.duration})


def pytest_sessionfinish(session, exitstatus):
    directory = Path(os.environ["TEST_REPORT_DIR"])
    directory.mkdir(parents=True, exist_ok=True)
    summary = dict(Counter(case["outcome"] for case in cases))
    result = {"summary": summary, "exit_code": int(exitstatus), "cases": cases}
    prefix = os.environ["TEST_REPORT_PREFIX"]
    (directory / f"{prefix}-cases.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8",
    )
