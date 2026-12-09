from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, cast

VALID = "valid"
INVALID = "invalid"
COULD_NOT_RUN = "could_not_run"


def service_reports(report: str) -> list[dict[str, Any]] | None:
    reports: list[dict[str, Any]] = []
    for line in report.splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not (
            isinstance(parsed, dict)
            and isinstance(parsed.get("service"), str)
            and isinstance(parsed.get("total_collections"), int)
            and isinstance(parsed.get("total_records_validated"), int)
            and isinstance(parsed.get("errors"), list)
        ):
            return None
        reports.append(cast(dict[str, Any], parsed))
    return reports


def outcome(hook_exit_code: int, report: str) -> dict[str, Any]:
    reports = service_reports(report)
    errors = sum(len(service["errors"]) for service in reports or [])
    if reports is None or hook_exit_code not in (0, 1):
        result = COULD_NOT_RUN
    elif errors:
        result = INVALID
    elif hook_exit_code == 0:
        result = VALID
    else:
        result = COULD_NOT_RUN
    return {
        "outcome": result,
        "hook_exit_code": hook_exit_code,
        "services": len(reports or []),
        "total_collections": sum(service["total_collections"] for service in reports or []),
        "total_records_validated": sum(service["total_records_validated"] for service in reports or []),
        "total_errors": errors,
    }


def main() -> None:
    hook_exit_code = int(sys.argv[1])
    report = Path(sys.argv[2]).read_text() if len(sys.argv) > 2 else ""
    summary = outcome(hook_exit_code, report)
    print(json.dumps(summary))
    sys.exit(0 if summary["outcome"] == VALID else 1)


if __name__ == "__main__":
    main()
