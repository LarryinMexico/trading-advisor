from pathlib import Path
from runpy import run_path

CHECKER = run_path(str(Path(__file__).resolve().parents[1] / "scripts/check_live_sources.py"))
_check = CHECKER["_check"]


def test_live_source_check_does_not_expose_provider_error_or_secret() -> None:
    secret = "private-provider-key"
    failures: dict[str, str] = {}
    output: list[str] = []

    def fail() -> None:
        raise RuntimeError(f"request failed with {secret}")

    _check("provider", fail, failures, output.append)

    assert failures == {"provider": "來源未通過連線或資料格式檢查。"}
    assert output == []
    assert secret not in str(failures)


def test_live_source_check_reports_success_without_credentials() -> None:
    failures: dict[str, str] = {}
    output: list[str] = []

    _check("provider", lambda: {"ok": True}, failures, output.append)

    assert failures == {}
    assert output == ["PASS provider"]
