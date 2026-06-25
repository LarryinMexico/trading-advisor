from __future__ import annotations

import argparse
from pathlib import Path

from trading_advisor.delivery.service import deliver_generated_report
from trading_advisor.settings import load_env_file, load_watchlist


def main() -> None:
    parser = argparse.ArgumentParser(description="Email a generated report after validation.")
    parser.add_argument("--report-type", choices=["daily", "weekly"], required=True)
    parser.add_argument("--json-path", type=Path, required=True)
    parser.add_argument("--html-path", type=Path, required=True)
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    args = parser.parse_args()

    load_env_file(Path(".env"))
    deliver_generated_report(
        report_type=args.report_type,
        json_path=args.json_path,
        html_path=args.html_path,
        expected_watchlist=load_watchlist(args.watchlist_path).tickers,
    )
    print("Email sent.")


if __name__ == "__main__":
    main()
