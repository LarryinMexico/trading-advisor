from __future__ import annotations

import argparse
from pathlib import Path

from trading_advisor.delivery.readiness import validate_report_for_email
from trading_advisor.delivery.service import deliver_generated_report, load_previous_report_payload
from trading_advisor.settings import load_env_file, load_watchlist


def main() -> None:
    parser = argparse.ArgumentParser(description="Email a generated report after validation.")
    parser.add_argument("--report-type", choices=["daily", "weekly"], required=True)
    parser.add_argument("--json-path", type=Path, required=True)
    parser.add_argument("--html-path", type=Path, required=True)
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    parser.add_argument("--db-path", type=Path, default=Path("data/app.db"))
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--require-live-synthesis", action="store_true")
    parser.add_argument("--expected-llm-model", default=None)
    args = parser.parse_args()

    watchlist = load_watchlist(args.watchlist_path).tickers
    if args.validate_only:
        validate_report_for_email(
            json_path=args.json_path,
            html_path=args.html_path,
            expected_report_type=args.report_type,
            expected_watchlist=watchlist,
            require_live_synthesis=args.require_live_synthesis,
            expected_synthesis_model=args.expected_llm_model,
        )
        print("Report readiness validated.")
        return

    load_env_file(Path(".env"))
    previous_payload = load_previous_report_payload(
        args.db_path,
        report_type=args.report_type,
        json_path=args.json_path,
    )
    deliver_generated_report(
        report_type=args.report_type,
        json_path=args.json_path,
        html_path=args.html_path,
        expected_watchlist=watchlist,
        require_live_synthesis=args.require_live_synthesis,
        expected_synthesis_model=args.expected_llm_model,
        previous_payload=previous_payload,
    )
    print("Email sent.")


if __name__ == "__main__":
    main()
