"""Guard, prepare and run one suite; reports never go into application folders."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

from testing.safety import validate_test_target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", choices=("unit", "integration", "migration", "balancer"))
    args = parser.parse_args()
    selection = os.environ.get("TEST_SELECTION", "all")
    if selection not in ("all", "baseline", "reproduce", "installation", "acceptance", "redis", "observability", "mfa", "live", "storage"):
        raise RuntimeError("Selección de pruebas no reconocida")
    database_suite = "integration" if args.suite == "balancer" else args.suite
    if os.getenv("APP_ENV") != "test" or os.getenv("TEST_SUITE") != database_suite:
        raise RuntimeError("El ejecutor necesita APP_ENV=test y TEST_SUITE explícitos")
    if args.suite != "unit":
        validate_test_target("test", os.environ.get("DATABASE_URL", ""), database_suite)

    report = Path(os.environ.get("TEST_REPORT_DIR", "/reports"))
    report.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sistec-tests-") as scratch:
        os.environ["STATIC_DIR"] = str(Path(scratch) / "static")
        os.environ["SISTEC_ENV_FILE"] = ""
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        os.environ["TEST_REPORT_PREFIX"] = args.suite
        metrics_directory = Path(scratch) / "metrics"
        metrics_directory.mkdir()
        os.environ["PROMETHEUS_MULTIPROC_DIR"] = str(metrics_directory)
        if args.suite != "unit":
            from app.core.redis_client import get_redis
            get_redis().ping()
            from app.db.session import engine
            from testing.safety import assert_test_database
            assert_test_database(engine, database_suite)
            if args.suite == "balancer":
                from app.db.startup import verify_schema
                verify_schema()
            if args.suite == "integration":
                from app.db.startup import main as prepare_database
                prepare_database()
            engine.dispose()

        command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "testing.reporting", "--color=no",
                   f"--basetemp={scratch}/pytest", f"--junitxml={report / (args.suite + '.xml')}",
                   str(Path("tests") / args.suite)]
        if args.suite == "integration" and selection == "baseline":
            command.extend(["-m", "not concurrency"])
        elif args.suite == "integration" and selection == "reproduce":
            command.extend(["-m", "concurrency", "--runxfail"])
        elif args.suite == "migration" and selection == "installation":
            command.extend(["-m", "installation"])
        elif args.suite == "integration" and selection == "acceptance":
            command.extend(["-m", "acceptance"])
        elif args.suite == "integration" and selection == "redis":
            command.extend(["-m", "redis"])
        elif args.suite == "integration" and selection == "observability":
            command.extend(["-m", "observability"])
        elif args.suite == "integration" and selection == "mfa":
            command.extend(["-m", "mfa"])
        elif args.suite == "integration" and selection == "live":
            command.extend(["-m", "live"])
        elif args.suite == "integration" and selection == "storage":
            command.extend(["-m", "storage"])
        started = datetime.now(timezone.utc).isoformat()
        with (report / (args.suite + ".log")).open("w", encoding="utf-8") as log:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, encoding="utf-8", errors="replace")
            for line in process.stdout:
                print(line, end="", flush=True)
                log.write(line)
            code = process.wait()
        detail = json.loads((report / (args.suite + "-cases.json")).read_text(encoding="utf-8"))
        if args.suite == "integration" and selection in ("all", "acceptance"):
            from testing.acceptance import acceptance_manifest
            accepted = acceptance_manifest(report)["passed"]
            if selection == "acceptance" and not accepted and code == 0:
                code = 1
        (report / (args.suite + "-result.json")).write_text(json.dumps({
            "suite": args.suite, "started_utc": started,
            "finished_utc": datetime.now(timezone.utc).isoformat(), "exit_code": code,
            "selection": selection, "summary": detail["summary"],
            "acceptance_passed": code == 0 and not detail["summary"].get("xfailed", 0),
        }, indent=2), encoding="utf-8")
        return code


if __name__ == "__main__":
    raise SystemExit(main())
