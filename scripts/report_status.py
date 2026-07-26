from __future__ import annotations

import argparse
import json
from pathlib import Path

from trading_advisor.reports.status import run_telemetry_line, synthesis_status_line


def main() -> None:
    parser = argparse.ArgumentParser(description="Print report synthesis provider status.")
    parser.add_argument("report_json", type=Path)
    args = parser.parse_args()

    payload = json.loads(args.report_json.read_text())
    if not isinstance(payload, dict):
        raise SystemExit("report JSON must contain an object")
    print(synthesis_status_line(payload))
    print(run_telemetry_line(payload))


if __name__ == "__main__":
    main()
