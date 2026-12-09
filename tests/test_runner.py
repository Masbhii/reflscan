"""Uji `fork/runner.py`: parse log STEP, gate `is_passed`, dan `run_fork_test`.

Tidak butuh `forge` maupun RPC: `subprocess.run` diganti fungsi palsu, dan template
dirender ke direktori sementara.
"""

import subprocess
from pathlib import Path

import pytest

from reflscan.fork import runner as runner_module
from reflscan.fork.runner import (
    ForkRunError,
    is_passed,
    parse_step_logs,
    run_fork_test,
)

WBNB = 10 * 10**18
GAS_PRICE = 5 * 10**9
TOKEN = "0x1111111111111111111111111111111111111111"
PAIR = "0x2222222222222222222222222222222222222222"
WBNB_ADDR = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"

DEFAULT_LOGS: dict[str, int] = {
    "STEP0_PAIR_EXCLUDED": 1,
    "STEP0_PAIR_BAL": 10**21,
    "STEP0_RESERVE_TOKEN": 10**21,
    "STEP0_RESERVE_WBNB": WBNB,
    "STEP0_TOKEN_IS_TOKEN0": 1,
    "STEP1_BURN1_AMOUNT": 10**21 - 1,
    "STEP1_PAIR_BAL_AFTER_BURN1": 1,
    "STEP2_SEARCH_STEPS": 8,
    "STEP2_BURN2_AMOUNT": 3 * 10**18,
    "STEP2_INFLATED_BAL": 10**24,
    "STEP2_INFLATION_FACTOR": 10**9,
    "STEP3_WBNB_OUT": WBNB - 1,
    "STEP3_WBNB_RECEIVED": WBNB - 1,
    "STEP3_RESERVE_WBNB_BEFORE_SWAP": WBNB,
    "STEP3_PAIR_BAL_WBNB_AFTER": 1,
    "STEP3_GAS_USED": 500_000,
    "STEP3_AMOUNT0IN_VERIFIED": 10**21,
    "STEP3_K_CHECK_PASSED": 1,
    "STEP3_PAIR_POISONED": 1,
    "STEP3_DONE": 1,
}


def _forge_output(**overrides: int | None) -> str:
    logs = dict(DEFAULT_LOGS)
    for key, value in overrides.items():
        if value is None:
            logs.pop(key, None)
        else:
            logs[key] = value
    body = "\n".join(f"  {key} {value}" for key, value in logs.items())
    return (
        "Ran 1 test for test/ReflectionExploit.t.sol:ReflectionTwoBurnExploit\n"
        "[PASS] testTwoBurnDrain() (gas: 812345)\n"
        "Logs:\n"
        f"{body}\n"
    )


# ── parse_step_logs ─────────────────────────────────────────────────────────


def test_parse_returns_keys_with_step_prefix() -> None:
    logs = parse_step_logs(_forge_output())
    assert logs["STEP0_PAIR_EXCLUDED"] == 1
    assert logs["STEP2_INFLATION_FACTOR"] == 10**9
    assert logs["STEP3_GAS_USED"] == 500_000


def test_parse_handles_small_numbers_and_whitespace() -> None:
    text = "  STEP3_K_CHECK_PASSED   1\nSTEP3_PAIR_POISONED 1\n"
    assert parse_step_logs(text) == {
        "STEP3_K_CHECK_PASSED": 1,
        "STEP3_PAIR_POISONED": 1,
    }


def test_parse_ignores_non_step_lines() -> None:
    text = "[PASS] testTwoBurnDrain()\nSTEPX_BAD 1\nSTEP0_PAIR_EXCLUDED abc\n"
    assert parse_step_logs(text) == {}


def test_parse_empty_output() -> None:
    assert parse_step_logs("") == {}


# ── is_passed: jalur lulus ──────────────────────────────────────────────────


def test_is_passed_happy_path() -> None:
    output = _forge_output()
    assert is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE) == (
        True,
        None,
    )


# ── is_passed: setiap gate punya alasannya sendiri ───────────────────────────


def test_is_passed_fails_without_pass_marker() -> None:
    output = _forge_output().replace("[PASS] testTwoBurnDrain", "[FAIL] testTwoBurnDrain")
    assert is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE) == (
        False,
        "forge_test_failed",
    )


def test_is_passed_fails_when_pair_not_excluded() -> None:
    output = _forge_output(STEP0_PAIR_EXCLUDED=0)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step0_pair_not_excluded"


def test_is_passed_fails_when_burn1_not_collapsed() -> None:
    output = _forge_output(STEP1_PAIR_BAL_AFTER_BURN1=5)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step1_burn1_not_collapsed"


def test_is_passed_uses_default_when_burn1_log_missing() -> None:
    output = _forge_output(STEP1_PAIR_BAL_AFTER_BURN1=None)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step1_burn1_not_collapsed"


def test_is_passed_fails_when_inflation_small() -> None:
    output = _forge_output(STEP2_INFLATION_FACTOR=10**6)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step2_inflation_too_small"


def test_is_passed_fails_when_k_check_missing() -> None:
    output = _forge_output(STEP3_K_CHECK_PASSED=0)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step3_k_check_failed"


def test_is_passed_fails_when_pair_not_poisoned() -> None:
    output = _forge_output(STEP3_PAIR_POISONED=0)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step3_pair_not_poisoned"


def test_is_passed_fails_without_profit() -> None:
    output = _forge_output(STEP3_WBNB_RECEIVED=0)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step3_no_profit"


def test_is_passed_fails_without_reserve() -> None:
    output = _forge_output(STEP3_RESERVE_WBNB_BEFORE_SWAP=0)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step3_reserve_missing"


def test_is_passed_fails_below_95_percent_reserve() -> None:
    output = _forge_output(STEP3_WBNB_RECEIVED=WBNB * 90 // 100)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step3_profit_below_95pct_reserve"


def test_is_passed_fails_without_gas_log() -> None:
    output = _forge_output(STEP3_GAS_USED=None)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step3_gas_missing"


def test_is_passed_fails_when_gas_eats_profit() -> None:
    # 100 juta gas pada 2000 gwei = 100e6 * 2e12 = 2e20 wei = 200 BNB,
    # sedangkan profit 10 BNB: profit bersih negatif, jadi gate harus menolak.
    output = _forge_output(STEP3_GAS_USED=100_000_000)
    _, reason = is_passed(
        parse_step_logs(output), output, gas_price_wei=2_000 * 10**9
    )
    assert reason == "step3_profit_below_gas"


def test_is_passed_fails_when_liquidity_remains() -> None:
    output = _forge_output(STEP3_PAIR_BAL_WBNB_AFTER=WBNB // 20)  # 5% = 500 bps
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step3_liquidity_remains"


def test_is_passed_fails_without_remaining_liquidity_log() -> None:
    output = _forge_output(STEP3_PAIR_BAL_WBNB_AFTER=None)
    _, reason = is_passed(parse_step_logs(output), output, gas_price_wei=GAS_PRICE)
    assert reason == "step3_remaining_liquidity_missing"


# ── run_fork_test ───────────────────────────────────────────────────────────


def _fake_run(monkeypatch, output: str, calls: list[dict]) -> None:
    def fake(command, **kwargs):
        calls.append({"command": command, **kwargs})
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(runner_module.subprocess, "run", fake)


def _run(tmp_path: Path, output: str = "", monkeypatch=None, **overrides):
    calls: list[dict] = []
    _fake_run(monkeypatch, output or _forge_output(), calls)
    kwargs = {
        "token": TOKEN,
        "pair": PAIR,
        "wbnb": WBNB_ADDR,
        "block": 12_345_678,
        "burn_variant": 0,
        "rpc_url": "https://rpc.example.invalid",
        "gas_price_gwei": 5.0,
        "project_root": tmp_path,
    }
    kwargs.update(overrides)
    proof = run_fork_test("bsc", **kwargs)  # type: ignore[arg-type]
    return proof, calls


def test_run_fork_test_returns_passed_proof(tmp_path, monkeypatch) -> None:
    proof, _ = _run(tmp_path, monkeypatch=monkeypatch)
    assert proof.passed is True
    assert proof.failure_reason is None
    assert proof.token_is_token0 is True
    assert proof.swap_direction == "token0"
    assert proof.burn1_amount == 10**21 - 1
    assert proof.burn2_amount == 3 * 10**18
    assert proof.gas_used == 500_000
    assert proof.gas_cost_wei == 500_000 * GAS_PRICE
    assert proof.net_profit_wei == (WBNB - 1) - 500_000 * GAS_PRICE
    assert proof.slippage_bps == 0
    assert proof.remaining_liquidity_bps == 0
    assert proof.profit_ratio_vs_reserve is not None
    assert proof.profit_ratio_vs_reserve > 0.99


def test_run_fork_test_sets_fork_rpc_env_and_match_path(tmp_path, monkeypatch) -> None:
    _, calls = _run(tmp_path, monkeypatch=monkeypatch)
    call = calls[0]
    assert call["env"]["FORK_RPC_URL"] == "https://rpc.example.invalid"
    assert "--match-path" in call["command"]
    index = call["command"].index("--match-path")
    assert call["command"][index + 1] == "test/ReflectionExploit.t.sol"
    assert call["cwd"].endswith("foundry")


def test_run_fork_test_writes_sol_and_log(tmp_path, monkeypatch) -> None:
    proof, _ = _run(tmp_path, monkeypatch=monkeypatch)
    sol = tmp_path / "foundry" / "test" / "ReflectionExploit.t.sol"
    assert sol.exists()
    assert "contract ReflectionTwoBurnExploit" in sol.read_text(encoding="utf-8")
    log_path = Path(proof.stdout_path)
    assert log_path.exists()
    assert "[PASS] testTwoBurnDrain" in log_path.read_text(encoding="utf-8")


def test_run_fork_test_reports_failure_reason(tmp_path, monkeypatch) -> None:
    output = _forge_output(STEP0_PAIR_EXCLUDED=0)
    proof, _ = _run(tmp_path, output=output, monkeypatch=monkeypatch)
    assert proof.passed is False
    assert proof.failure_reason == "step0_pair_not_excluded"


def test_run_fork_test_raises_when_forge_missing(tmp_path, monkeypatch) -> None:
    def fake(command, **kwargs):
        raise FileNotFoundError(command)

    monkeypatch.setattr(runner_module.subprocess, "run", fake)
    with pytest.raises(ForkRunError, match="tidak ditemukan"):
        run_fork_test(
            "bsc",
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB_ADDR,
            block=1,
            burn_variant=0,
            rpc_url="https://rpc.example.invalid",
            gas_price_gwei=5.0,
            project_root=tmp_path,
        )


def test_run_fork_test_raises_on_timeout(tmp_path, monkeypatch) -> None:
    def fake(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(runner_module.subprocess, "run", fake)
    with pytest.raises(ForkRunError, match="melewati batas"):
        run_fork_test(
            "bsc",
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB_ADDR,
            block=1,
            burn_variant=0,
            rpc_url="https://rpc.example.invalid",
            gas_price_gwei=5.0,
            project_root=tmp_path,
        )


@pytest.mark.parametrize("chain", ["eth", "polygon"])
def test_run_fork_test_rejects_unknown_chain(tmp_path, chain: str) -> None:
    with pytest.raises(ForkRunError, match="chain harus"):
        run_fork_test(
            chain,  # type: ignore[arg-type]
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB_ADDR,
            block=1,
            burn_variant=0,
            rpc_url="https://rpc.example.invalid",
            gas_price_gwei=5.0,
            project_root=tmp_path,
        )


def test_run_fork_test_rejects_empty_rpc() -> None:
    with pytest.raises(ForkRunError, match="RPC URL"):
        run_fork_test(
            "bsc",
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB_ADDR,
            block=1,
            burn_variant=0,
            rpc_url="",
            gas_price_gwei=5.0,
        )
