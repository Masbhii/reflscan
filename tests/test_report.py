"""Uji `report/builder.py`: narasi dari `ExploitProof`, tanpa model bahasa."""

import pytest

from reflscan.models import ExploitProof
from reflscan.report import build_report, render_markdown, write_report

GWEI = 10**9
WBNB = 10**18


def _proof(**overrides: object) -> ExploitProof:
    values: dict[str, object] = {
        "token": "0x1111111111111111111111111111111111111111",
        "pair": "0x2222222222222222222222222222222222222222",
        "chain": "bsc",
        "block": 12_345_678,
        "passed": True,
        "pair_excluded": True,
        "pair_balance_wei": 10**21,
        "reserve_token_wei": 10**21,
        "reserve_wbnb_wei": 10 * WBNB,
        "token_is_token0": True,
        "burn1_amount": 10**21 - 1,
        "pair_balance_after_burn1": 1,
        "burn_variant": 0,
        "burn2_amount": 3 * WBNB,
        "inflated_pair_balance": 10**24,
        "inflation_factor": 1e9,
        "wbnb_received_wei": 10 * WBNB - 1,
        "amount0_in_verified": 10**21,
        "profit_ratio_vs_reserve": 0.9999999,
        "pair_poisoned": True,
        "swap_direction": "token0",
        "gas_used": 500_000,
        "gas_cost_wei": 500_000 * 5 * GWEI,
        "net_profit_wei": (10 * WBNB - 1) - 500_000 * 5 * GWEI,
        "slippage_bps": 0,
        "remaining_liquidity_bps": 0,
        "stdout": "STEP0_PAIR_EXCLUDED 1\nSTEP3_DONE 1\n",
        "stdout_path": "logs/validate_bsc_0x22222222.log",
    }
    values.update(overrides)
    return ExploitProof(**values)  # type: ignore[arg-type]


def test_passed_report_has_no_none_fields() -> None:
    report = build_report(_proof())
    for key, value in report.items():
        assert value is not None, f"{key} None pada report passed=True"


def test_passed_report_fills_economics() -> None:
    report = build_report(_proof())
    assert report["gas_used"] == "500000"
    assert report["slippage_bps"] == "0"
    assert report["remaining_liquidity_bps"] == "0"
    assert report["net_profit_wei"] != "-"


def test_report_has_four_exploit_steps() -> None:
    steps = build_report(_proof())["exploit_steps"]
    assert len(steps) == 4
    assert "Burn #1" in steps[1]
    assert "Burn #2" in steps[2]
    assert "Swap" in steps[3]


def test_report_steps_contain_measured_numbers() -> None:
    steps = build_report(_proof())
    assert "1000000000000000000" in steps["exploit_steps"][1] or "999999999999999999" in steps["exploit_steps"][1]
    assert "1000000000000000000000000" in steps["exploit_steps"][2]
    assert "9999999999999999999" in steps["exploit_steps"][3]


def test_failing_report_keeps_failure_reason() -> None:
    report = build_report(_proof(passed=False, failure_reason="step0_pair_not_excluded"))
    assert report["passed"] is False
    assert report["failure_reason"] == "step0_pair_not_excluded"
    assert report["wbnb_received_wei"] == str(10 * WBNB - 1)


def test_missing_numbers_render_as_dash() -> None:
    report = build_report(
        _proof(passed=False, burn2_amount=None, inflation_factor=None, wbnb_received_wei=None)
    )
    assert report["burn2_amount"] == "-"
    assert report["inflation_factor"] == "-"
    assert report["wbnb_received"] == "-"


def test_markdown_contains_key_sections() -> None:
    markdown = render_markdown(_proof())
    assert "# Laporan exploit:" in markdown
    assert "Empat langkah yang dibuktikan di fork" in markdown
    assert "Biaya dan sisa" in markdown
    assert "LULUS" in markdown
    assert "TODO" not in markdown


def test_markdown_is_deterministic() -> None:
    assert render_markdown(_proof()) == render_markdown(_proof())


def test_markdown_reports_failure() -> None:
    markdown = render_markdown(_proof(passed=False, failure_reason="step3_k_check_failed"))
    assert "GAGAL" in markdown
    assert "step3_k_check_failed" in markdown


def test_write_report_overwrites(tmp_path) -> None:
    path = tmp_path / "report.md"
    path.write_text("// lama\n", encoding="utf-8")
    written = write_report(_proof(), path)
    assert written == path
    assert "// lama" not in path.read_text(encoding="utf-8")
    assert "# Laporan exploit:" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("stdout", ["", "satu baris"])
def test_markdown_handles_short_stdout(stdout: str) -> None:
    markdown = render_markdown(_proof(stdout=stdout))
    assert "Log lengkap:" in markdown
