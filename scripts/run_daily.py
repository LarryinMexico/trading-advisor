from __future__ import annotations

import argparse
import webbrowser
from pathlib import Path

from trading_advisor.delivery.service import deliver_generated_report, load_previous_report_payload
from trading_advisor.pipelines.daily_report import run_daily_report
from trading_advisor.settings import load_watchlist


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local daily report workflow.")
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--llm-provider", default=None)
    parser.add_argument("--llm-model", default=None)
    parser.add_argument("--use-stooq-live", action="store_true")
    parser.add_argument("--use-sec-live", action="store_true")
    parser.add_argument("--use-config-rss-feeds", action="store_true")
    parser.add_argument("--use-live-data", action="store_true")
    parser.add_argument("--sec-lookback-days", type=int, default=30)
    parser.add_argument("--sec-forms", default="10-K,10-Q,8-K")
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--db-path", type=Path, default=Path("data/app.db"))
    parser.add_argument("--report-date", default=None)
    parser.add_argument("--calibration-manifest", type=Path, default=None)
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    parser.add_argument("--send-email", action="store_true")
    parser.add_argument("--open-html", action="store_true")
    args = parser.parse_args()

    result = run_daily_report(
        use_llm=args.use_llm,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        use_stooq_live=args.use_stooq_live,
        use_sec_live=args.use_sec_live,
        use_config_rss_feeds=args.use_config_rss_feeds,
        use_live_data=args.use_live_data,
        sec_lookback_days=args.sec_lookback_days,
        sec_forms=_parse_forms(args.sec_forms),
        output_dir=args.output_dir,
        db_path=args.db_path,
        report_date=args.report_date,
        calibration_manifest_path=args.calibration_manifest,
    )
    print(
        build_daily_command_summary(
            json_path=Path(result.json_path),
            html_path=Path(result.html_path),
            synthesis_status=result.synthesis_status or "Synthesis provider=unknown",
        )
    )
    if args.send_email:
        deliver_generated_report(
            report_type="daily",
            json_path=Path(result.json_path),
            html_path=Path(result.html_path),
            expected_watchlist=load_watchlist(args.watchlist_path).tickers,
            previous_payload=load_previous_report_payload(
                args.db_path,
                report_type="daily",
                json_path=Path(result.json_path),
            ),
        )
        print("Email sent.")
    if args.open_html:
        webbrowser.open(Path(result.html_path).resolve().as_uri())


def build_daily_command_summary(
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


def _parse_forms(value: str) -> tuple[str, ...]:
    forms = tuple(form.strip().upper() for form in value.split(",") if form.strip())
    return forms or ("10-K", "10-Q", "8-K")


if __name__ == "__main__":
    main()
