"""Test likuiditas V2-style memakai provider palsu (tanpa node) + satu test live.

Provider palsu meniru satu-satunya bagian web3 yang dipakai modul:
`eth.contract(...)`, `contract.functions.<nama>(...).call()`, dan `eth.chain_id`.
"""

import os
from typing import Any

import pytest
from web3 import Web3

from reflscan.liquidity import pancakeswap, uniswap

TOKEN = "0x1111111111111111111111111111111111111111"
PAIR = "0x2222222222222222222222222222222222222222"
ZERO = "0x0000000000000000000000000000000000000000"
BSC_USD = "0x55d398326f99059fF775485246999027B3197955"


class _Call:
    def __init__(self, value: Any) -> None:
        self._value = value

    def call(self) -> Any:
        return self._value


class _Functions:
    def __init__(
        self, values: dict[str, Any], log: list[tuple[str, tuple[Any, ...]]]
    ) -> None:
        self._values = values
        self._log = log

    def __getattr__(self, name: str) -> Any:
        def invoke(*args: Any) -> _Call:
            self._log.append((name, args))
            return _Call(self._values[name])

        return invoke


class _Contract:
    def __init__(
        self, values: dict[str, Any], log: list[tuple[str, tuple[Any, ...]]]
    ) -> None:
        self.functions = _Functions(values, log)


class _Eth:
    def __init__(
        self,
        values: dict[str, Any],
        log: list[tuple[str, tuple[Any, ...]]],
        addresses: list[str],
    ) -> None:
        self._values = values
        self._log = log
        self._addresses = addresses

    def contract(self, address: str | None = None, abi: Any = None) -> _Contract:
        if address is not None:
            self._addresses.append(address)
        return _Contract(self._values, self._log)


class FakeWeb3:
    """Cukup untuk modul liquidity; bukan pengganti web3 sungguhan."""

    def __init__(self, **values: Any) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.contract_addresses: list[str] = []
        self.eth = _Eth(values, self.calls, self.contract_addresses)


def test_specification_addresses_are_used() -> None:
    assert (
        pancakeswap.PANCAKESWAP_V2_FACTORY
        == "0xcA143Ce32Fe78f1f7019d7d551a6402fC5350c73"
    )
    assert (
        pancakeswap.PANCAKESWAP_V2_ROUTER
        == "0x10ED43C718714eb63d5aA57B78B54704E256024E"
    )
    assert pancakeswap.WBNB_BSC == "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"
    assert uniswap.UNISWAP_V2_FACTORY == "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f"
    assert uniswap.UNISWAP_V2_ROUTER == "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
    assert uniswap.WETH_ETH == "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"


def test_get_pair_returns_checksummed_address() -> None:
    w3 = FakeWeb3(getPair=PAIR.lower())

    pair = pancakeswap.get_pair(
        w3, pancakeswap.PANCAKESWAP_V2_FACTORY, TOKEN.lower(), pancakeswap.WBNB_BSC
    )

    assert pair == Web3.to_checksum_address(PAIR.lower())
    assert w3.calls[0] == (
        "getPair",
        (
            Web3.to_checksum_address(TOKEN.lower()),
            Web3.to_checksum_address(pancakeswap.WBNB_BSC.lower()),
        ),
    )


def test_get_pair_returns_none_when_factory_has_no_pair() -> None:
    w3 = FakeWeb3(getPair=ZERO)

    assert (
        pancakeswap.get_pair(
            w3, pancakeswap.PANCAKESWAP_V2_FACTORY, TOKEN, pancakeswap.WBNB_BSC
        )
        is None
    )


def test_get_reserves_returns_two_ints() -> None:
    w3 = FakeWeb3(getReserves=(1000, 2000, 1700000000))

    assert pancakeswap.get_reserves(w3, PAIR) == (1000, 2000)


def test_reserve_in_wbnb_when_wbnb_is_token0() -> None:
    w3 = FakeWeb3(token0=pancakeswap.WBNB_BSC, getReserves=(10**18, 5 * 10**18, 0))

    assert pancakeswap.reserve_in_wbnb(w3, PAIR) == 1.0


def test_reserve_in_wbnb_when_wbnb_is_token1() -> None:
    w3 = FakeWeb3(token0=TOKEN, getReserves=(7 * 10**18, 3 * 10**18, 0))

    assert pancakeswap.reserve_in_wbnb(w3, PAIR) == 3.0


def test_token_is_token0() -> None:
    assert pancakeswap.token_is_token0(
        FakeWeb3(token0=pancakeswap.WBNB_BSC), PAIR, pancakeswap.WBNB_BSC.lower()
    )
    assert not pancakeswap.token_is_token0(
        FakeWeb3(token0=TOKEN), PAIR, pancakeswap.WBNB_BSC
    )


def test_read_pair_maps_reserves_by_direction() -> None:
    w3 = FakeWeb3(
        token0=TOKEN,
        token1=pancakeswap.WBNB_BSC,
        getReserves=(10**24, 7 * 10**18, 0),
    )

    pair = pancakeswap.read_pair(
        w3, pair=PAIR, token=TOKEN, wbnb=pancakeswap.WBNB_BSC, chain="bsc"
    )

    assert pair.reserve_token == 10**24
    assert pair.reserve_wbnb == 7.0
    assert pair.token_is_token0 is True
    assert pair.address == Web3.to_checksum_address(PAIR.lower())


def test_read_pair_flips_direction_when_token_is_token1() -> None:
    w3 = FakeWeb3(
        token0=pancakeswap.WBNB_BSC,
        token1=TOKEN,
        getReserves=(4 * 10**18, 10**23, 0),
    )

    pair = pancakeswap.read_pair(
        w3, pair=PAIR, token=TOKEN, wbnb=pancakeswap.WBNB_BSC, chain="bsc"
    )

    assert pair.reserve_wbnb == 4.0
    assert pair.reserve_token == 10**23
    assert pair.token_is_token0 is False


def test_read_pair_rejects_pair_of_other_tokens() -> None:
    w3 = FakeWeb3(token0=BSC_USD, token1=pancakeswap.WBNB_BSC, getReserves=(1, 1, 0))

    with pytest.raises(ValueError, match="bukan pasangan token/wbnb"):
        pancakeswap.read_pair(
            w3, pair=PAIR, token=TOKEN, wbnb=pancakeswap.WBNB_BSC, chain="bsc"
        )


def test_get_wbnb_pair_uses_pancake_factory_by_default() -> None:
    w3 = FakeWeb3(getPair=PAIR)

    pancakeswap.get_wbnb_pair(w3, TOKEN)

    assert w3.contract_addresses[0] == Web3.to_checksum_address(
        pancakeswap.PANCAKESWAP_V2_FACTORY.lower()
    )


def test_get_weth_pair_uses_uniswap_factory_and_weth() -> None:
    w3 = FakeWeb3(getPair=PAIR)

    uniswap.get_weth_pair(w3, TOKEN)

    assert w3.contract_addresses[0] == Web3.to_checksum_address(
        uniswap.UNISWAP_V2_FACTORY.lower()
    )
    assert w3.calls[0] == (
        "getPair",
        (
            Web3.to_checksum_address(TOKEN.lower()),
            Web3.to_checksum_address(uniswap.WETH_ETH.lower()),
        ),
    )


def test_reserve_in_weth_delegates_to_wbnb_helper() -> None:
    w3 = FakeWeb3(token0=uniswap.WETH_ETH, getReserves=(4 * 10**18, 9 * 10**18, 0))

    assert uniswap.reserve_in_weth(w3, PAIR) == 4.0


@pytest.mark.skipif(
    os.getenv("RUN_INTEGRATION") != "1",
    reason="set RUN_INTEGRATION=1 + BSC_RPC_URL untuk memanggil node sungguhan",
)
def test_wbnb_pair_live_on_bsc() -> None:
    from reflscan.liquidity import connect

    w3 = connect(os.environ["BSC_RPC_URL"])

    assert w3.eth.chain_id == 56

    pair = pancakeswap.get_wbnb_pair(w3, BSC_USD)
    assert pair is not None

    info = pancakeswap.read_pair(
        w3, pair=pair, token=BSC_USD, wbnb=pancakeswap.WBNB_BSC, chain="bsc"
    )
    assert info.reserve_wbnb > 0
    assert info.reserve_token > 0
