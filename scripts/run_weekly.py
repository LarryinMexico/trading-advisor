from __future__ import annotations

import argparse
import webbrowser
from pathlib import Path

from trading_advisor.delivery.service import deliver_generated_report, load_previous_report_payload
from trading_advisor.pipelines.weekly_report import run_weekly_report
from trading_advisor.settings import load_watchlist


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local weekly report workflow.")
    parser.add_argument("--report-date", default=None)
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--llm-provider", default=None)
    parser.add_argument("--llm-model", default=None)
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--db-path", type=Path, default=Path("data/app.db"))
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    parser.add_argument("--send-email", action="store_true")
    parser.add_argument("--open-html", action="store_true")
    parser.add_argument("--calibration-manifest", type=Path, default=None)
    parser.add_argument(
        "--refresh-stale-fundamentals",
        action="store_true",
        help=(
            "Re-fetch SEC fundamentals for watchlist symbols whose stored snapshot is "
            "missing, stale or invalid. This is the weekly run's only network access."
        ),
    )
    args = parser.parse_args()

    result = run_weekly_report(
        report_date=args.report_date,
        use_llm=args.use_llm,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        output_dir=args.output_dir,
        db_path=args.db_path,
        calibration_manifest_path=args.calibration_manifest,
        refresh_stale_fundamentals=args.refresh_stale_fundamentals,
    )
    print(
        build_weekly_command_summary(
            json_path=Path(result.json_path),
            html_path=Path(result.html_path),
            synthesis_status=result.synthesis_status or "Synthesis provider=unknown",
        )
    )
    if args.send_email:
        deliver_generated_report(
            report_type="weekly",
            json_path=Path(result.json_path),
            html_path=Path(result.html_path),
            expected_watchlist=load_watchlist(args.watchlist_path).tickers,
            previous_payload=load_previous_report_payload(
                args.db_path,
                report_type="weekly",
                json_path=Path(result.json_path),
            ),
        )
        print("Email sent.")
    if args.open_html:
        webbrowser.open(Path(result.html_path).resolve().as_uri())


def build_weekly_command_summary(
    *,
    json_path: Path,
    html_path: Path,
    synthesis_status: str,
) -> str:
    return "\n".join(
        [
            f"JSON: {json_path}",
            f"HTML: {html_path}",
            synthesis_status,
        ]
    )


if __name__ == "__main__":
    main()
