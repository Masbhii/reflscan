"""Uji hitungan ekonomi: gas, slippage, sisa likuiditas."""

import pytest

from reflscan.fork.economics import (
    BPS,
    EconomicsError,
    gas_cost_wei,
    gwei_to_wei,
    is_profitable,
    net_profit_wei,
    remaining_liquidity_bps,
    slippage_bps,
    take_ratio_ok,
)

GWEI = 10**9
WBNB = 10**18


def test_gwei_to_wei_exact() -> None:
    assert gwei_to_wei(5) == 5 * GWEI
    assert gwei_to_wei(0.5) == GWEI // 2


def test_gwei_to_wei_rejects_negative() -> None:
    with pytest.raises(EconomicsError, match="negatif"):
        gwei_to_wei(-1)


def test_gas_cost_multiplies() -> None:
    assert gas_cost_wei(450_000, 5 * GWEI) == 450_000 * 5 * GWEI


def test_gas_cost_rejects_negative_inputs() -> None:
    with pytest.raises(EconomicsError):
        gas_cost_wei(-1, GWEI)
    with pytest.raises(EconomicsError):
        gas_cost_wei(1, -GWEI)


def test_net_profit_subtracts_gas() -> None:
    profit = 2 * WBNB
    assert net_profit_wei(profit, 300_000, 5 * GWEI) == profit - 300_000 * 5 * GWEI


def test_net_profit_can_be_negative() -> None:
    assert net_profit_wei(1000, 1_000_000, 5 * GWEI) < 0


def test_net_profit_rejects_negative_profit() -> None:
    with pytest.raises(EconomicsError, match="profit"):
        net_profit_wei(-1, 1, 1)


def test_slippage_zero_when_taking_reserve_minus_one() -> None:
    reserve = 10 * WBNB
    assert slippage_bps(reserve - 1, reserve) == 0


def test_slippage_half_reserve() -> None:
    reserve = 10 * WBNB
    assert slippage_bps(reserve // 2, reserve) == 5_000


def test_slippage_rejects_out_of_range() -> None:
    with pytest.raises(EconomicsError, match="di 0..reserve"):
        slippage_bps(11, 10)
    with pytest.raises(EconomicsError):
        slippage_bps(-1, 10)


def test_slippage_rejects_zero_reserve() -> None:
    with pytest.raises(EconomicsError, match="reserve harus"):
        slippage_bps(0, 0)


def test_remaining_liquidity_bps_after_drain() -> None:
    reserve = 10 * WBNB
    assert remaining_liquidity_bps(2, reserve) == 0
    assert remaining_liquidity_bps(reserve, reserve) == BPS


def test_remaining_liquidity_rejects_negative() -> None:
    with pytest.raises(EconomicsError, match="tidak boleh negatif"):
        remaining_liquidity_bps(-1, 10)


def test_is_profitable_true_when_net_positive() -> None:
    assert is_profitable(1 * WBNB, 200_000, 5 * GWEI) is True


def test_is_profitable_false_when_gas_eats_profit() -> None:
    assert is_profitable(1000, 1_000_000, 50 * GWEI) is False


def test_is_profitable_respects_margin() -> None:
    profit = 1 * WBNB
    gas = 200_000 * 5 * GWEI
    assert is_profitable(profit, 200_000, 5 * GWEI, margin_bps=0) is True
    # margin 99% butuh net >= 99% profit bruto; dengan gas ini tidak tercapai
    assert is_profitable(profit, 200_000, 5 * GWEI, margin_bps=9_900) is False


def test_is_profitable_rejects_bad_margin() -> None:
    with pytest.raises(EconomicsError, match="margin_bps"):
        is_profitable(1, 1, 1, margin_bps=10_001)


def test_take_ratio_ok_matches_95_percent_gate() -> None:
    reserve = 10 * WBNB
    assert take_ratio_ok(reserve - 1, reserve) is True
    assert take_ratio_ok(reserve * 90 // 100, reserve) is False


def test_take_ratio_rejects_zero_reserve() -> None:
    with pytest.raises(EconomicsError, match="reserve harus"):
        take_ratio_ok(0, 0)
