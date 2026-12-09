"""Uji sinyal screening `desync_bps`.

Dari skill `defi-attack-patterns` §7.3 (fee-on-transfer: ukur saldo, jangan percaya
jumlah) dan §7.4 (rebasing): `balanceOf(pair)` yang berbeda dari `getReserves()`
berarti accounting token tidak terikat pada transfer. Itu **sinyal screening**, bukan
verdict — fork test tetap satu-satunya sumber kebenaran.
"""

import pytest

from reflscan.liquidity.pancakeswap import (
    DESYNC_CAP_BPS,
    desync_bps,
    pair_token_balance,
    read_pair,
)

TOKEN = "0x1111111111111111111111111111111111111111"
PAIR = "0x2222222222222222222222222222222222222222"
WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"


# ── desync_bps: fungsi murni ────────────────────────────────────────────────


def test_desync_zero_when_balanced() -> None:
    assert desync_bps(1_000, 1_000) == 0.0


def test_desync_counts_ratio_in_bps() -> None:
    # |1000 - 900| * 10_000 / 900 = 1111.11
    assert desync_bps(1_000, 900) == pytest.approx(1_111.11, abs=0.01)


def test_desync_symmetric() -> None:
    assert desync_bps(900, 1_000) == desync_bps(1_000, 900)


def test_desync_capped_for_huge_gap() -> None:
    assert desync_bps(10**30, 1) == DESYNC_CAP_BPS


def test_desync_zero_when_both_zero() -> None:
    assert desync_bps(0, 0) == 0.0


def test_desync_capped_when_reserve_zero_but_balance_positive() -> None:
    assert desync_bps(5, 0) == DESYNC_CAP_BPS


@pytest.mark.parametrize("bad", [(-1, 10), (10, -1)])
def test_desync_rejects_negative(bad: tuple[int, int]) -> None:
    with pytest.raises(ValueError, match="tidak boleh negatif"):
        desync_bps(*bad)


# ── Web3 palsu ──────────────────────────────────────────────────────────────


class _Call:
    def __init__(self, value: object) -> None:
        self._value = value

    def call(self) -> object:
        return self._value


class _Functions:
    def __init__(self, data: dict[str, object]) -> None:
        self._data = data

    def __getattr__(self, name: str):
        if name not in self._data:
            raise AttributeError(name)

        def call(*_args: object, **_kwargs: object) -> _Call:
            return _Call(self._data[name])

        return call


class _Contract:
    def __init__(self, data: dict[str, object]) -> None:
        self.functions = _Functions(data)


class _Eth:
    def __init__(self, contracts: dict[str, _Contract]) -> None:
        self._contracts = contracts

    def contract(self, address: object, abi: object) -> _Contract:
        return self._contracts[str(address).lower()]


class FakeW3:
    def __init__(self, contracts: dict[str, dict[str, object]]) -> None:
        self.eth = _Eth(
            {address.lower(): _Contract(data) for address, data in contracts.items()}
        )


def _w3(token_balance: int, reserve_token: int = 1_000) -> FakeW3:
    return FakeW3(
        {
            PAIR: {
                "token0": TOKEN,
                "token1": WBNB,
                "getReserves": (reserve_token, 5 * 10**18, 0),
            },
            TOKEN: {"balanceOf": token_balance},
        }
    )


# ── pair_token_balance ─────────────────────────────────────────────────────


def test_pair_token_balance_reads_pair_balance() -> None:
    assert pair_token_balance(_w3(4_200), TOKEN, PAIR) == 4_200


# ── read_pair ──────────────────────────────────────────────────────────────


def test_read_pair_reports_zero_desync_when_balanced() -> None:
    pair = read_pair(_w3(1_000), pair=PAIR, token=TOKEN, wbnb=WBNB, chain="bsc")
    assert pair.desync_bps == 0.0


def test_read_pair_reports_desync_when_balance_drifts() -> None:
    pair = read_pair(_w3(500), pair=PAIR, token=TOKEN, wbnb=WBNB, chain="bsc")
    assert pair.desync_bps == pytest.approx(5_000.0, abs=0.01)


def test_read_pair_keeps_reserve_and_direction() -> None:
    pair = read_pair(_w3(1_000), pair=PAIR, token=TOKEN, wbnb=WBNB, chain="bsc")
    assert pair.reserve_token == 1_000
    assert pair.reserve_wbnb == 5.0
    assert pair.token_is_token0 is True
    assert pair.chain == "bsc"
