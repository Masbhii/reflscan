"""Test modul plan: calldata, builder, simulator — tanpa jaringan."""

import pytest
from types import SimpleNamespace

from reflscan.models import ExecutionPlan
from reflscan.plan import calldata, simulator
from reflscan.plan.builder import PlanError, build_plan
from reflscan.plan.calldata import BURN_FROM_SIG, BURN_SIG, SYNC_SIG, SWAP_SIG, selector

TOKEN = "0x" + "11" * 20
PAIR = "0x" + "22" * 20
WBNB = "0x" + "33" * 20
EXECUTOR = "0x" + "44" * 20


# ── calldata ─────────────────────────────────────────────────────────────────


def test_selector_matches_known_constant():
    # transfer(address,uint256) = 0xa9059cbb — konstanta yang dikenal luas; ini
    # membuktikan jalur keccak(text=...) benar tanpa mengarang konstanta lain.
    assert selector("transfer(address,uint256)") == "0xa9059cbb"


def test_burn_variant0_layout():
    data = calldata.encode_burn(0, 12345, PAIR)
    assert data.startswith(selector(BURN_FROM_SIG))
    assert len(data) == 2 + 8 + 64 * 2
    assert data[10:34] == "00" * 12  # 12 byte kosong kiri dari word alamat
    assert data[34:74] == PAIR[2:]  # alamat target burn
    assert int(data[74:138], 16) == 12345


def test_burn_variant1_layout():
    data = calldata.encode_burn(1, 999, None)
    assert data.startswith(selector(BURN_SIG))
    assert len(data) == 2 + 8 + 64
    assert int(data[10:], 16) == 999
    assert PAIR[2:] not in data


def test_burn_variant0_requires_from_address():
    with pytest.raises(ValueError):
        calldata.encode_burn(0, 1, None)


def test_burn_unknown_variant_rejected():
    with pytest.raises(ValueError):
        calldata.encode_burn(2, 1, PAIR)


def test_sync_is_selector_only():
    data = calldata.encode_sync()
    assert data == selector(SYNC_SIG)
    assert len(data) == 10


def test_swap_word_layout_token0():
    data = calldata.encode_swap(True, 500, EXECUTOR)
    assert data.startswith(selector(SWAP_SIG))
    assert len(data) == 2 + 8 + 64 * 4
    assert data[10:74] == "0" * 64  # amount0Out = 0 (token keluar sisi token0)
    assert int(data[74:138], 16) == 500
    assert data[138:162] == "00" * 12 and data[162:202] == EXECUTOR[2:]
    assert data[202:266] == "0" * 64  # bytes kosong


def test_swap_word_layout_token1():
    data = calldata.encode_swap(False, 500, EXECUTOR)
    assert int(data[10:74], 16) == 500
    assert data[74:138] == "0" * 64


def test_build_calls_order_and_targets():
    calls = calldata.build_calls(
        token=TOKEN,
        pair=PAIR,
        burn_variant=0,
        burn1_amount=999,
        burn2_amount=123,
        wbnb_out_wei=500,
        executor=EXECUTOR,
        token_is_token0=True,
    )
    assert [call.order for call in calls] == [1, 2, 3, 4]
    assert calls[0].to == TOKEN and PAIR[2:] in calls[0].data
    assert calls[1].to == PAIR and calls[1].data == calldata.encode_sync()
    assert calls[2].to == TOKEN and PAIR[2:] in calls[2].data
    assert calls[3].to == PAIR and EXECUTOR[2:] in calls[3].data


def test_build_calls_variant1_burns_executor_side():
    calls = calldata.build_calls(
        token=TOKEN,
        pair=PAIR,
        burn_variant=1,
        burn1_amount=999,
        burn2_amount=123,
        wbnb_out_wei=500,
        executor=EXECUTOR,
        token_is_token0=True,
    )
    assert calls[0].data.startswith(selector(BURN_SIG))
    assert calls[2].data.startswith(selector(BURN_SIG))


# ── simulator ────────────────────────────────────────────────────────────────


def test_read_pre_state_token0(monkeypatch):
    from reflscan.liquidity import pancakeswap as ps

    monkeypatch.setattr(ps, "get_reserves", lambda w3, p: (10, 20))
    monkeypatch.setattr(ps, "token_is_token0", lambda w3, p, t: True)
    monkeypatch.setattr(ps, "pair_token_balance", lambda w3, t, p: 15)

    state = simulator.read_pre_state(None, token=TOKEN, pair=PAIR, wbnb=WBNB)
    assert state == {
        "pair_balance_wei": 15,
        "reserve_token_wei": 10,
        "reserve_wbnb_wei": 20,
        "token_is_token0": 1,
    }


def test_read_pre_state_token1(monkeypatch):
    from reflscan.liquidity import pancakeswap as ps

    monkeypatch.setattr(ps, "get_reserves", lambda w3, p: (10, 20))
    monkeypatch.setattr(ps, "token_is_token0", lambda w3, p, t: False)
    monkeypatch.setattr(ps, "pair_token_balance", lambda w3, t, p: 15)

    state = simulator.read_pre_state(None, token=TOKEN, pair=PAIR, wbnb=WBNB)
    assert state["reserve_token_wei"] == 20
    assert state["reserve_wbnb_wei"] == 10
    assert state["token_is_token0"] == 0


class FakeEth:
    """eth.call gagal untuk sync(), estimate_gas selalu 21000 kecuali sync()."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def call(self, tx: dict) -> None:
        self.calls.append(tx)
        if tx["data"] == calldata.encode_sync():
            raise RuntimeError("INSUFFICIENT")

    def estimate_gas(self, tx: dict) -> int:
        if tx["data"] == calldata.encode_sync():
            raise RuntimeError("gas fail")
        return 21000


def _fake_w3() -> SimpleNamespace:
    return SimpleNamespace(eth=FakeEth())


def _fake_state(monkeypatch, pair_balance=1000, reserve_token=900, reserve_wbnb=500):
    def read(w3, *, token, pair, wbnb):
        assert (token, pair, wbnb) == (TOKEN, PAIR, WBNB)
        return {
            "pair_balance_wei": pair_balance,
            "reserve_token_wei": reserve_token,
            "reserve_wbnb_wei": reserve_wbnb,
            "token_is_token0": 1,
        }

    monkeypatch.setattr(simulator, "read_pre_state", read)


# ── builder ──────────────────────────────────────────────────────────────────


def test_build_plan_happy_path_no_simulate(monkeypatch):
    _fake_state(monkeypatch)
    plan = build_plan(
        None,
        token=TOKEN,
        pair=PAIR,
        wbnb=WBNB,
        chain="bsc",
        executor=EXECUTOR,
        burn_variant=0,
        burn2_amount=123,
        simulate=False,
        fork_passed=True,
        fork_block=99,
        fork_profit_ratio=0.97,
    )
    assert plan.burn1_amount == 999  # balance - 1, exact
    assert plan.wbnb_out_wei == 499  # reserve - 1, exact
    assert plan.swap_direction == "token0"
    assert len(plan.calls) == 4
    assert plan.simulated is None
    assert plan.fork_passed is True and plan.fork_block == 99
    assert plan.pre_state["pair_balance_wei"] == 1000
    assert plan.warnings  # peringatan tidak boleh kosong
    assert any("penyedia likuiditas" in risk for risk in plan.risks)
    assert any("balanceOf(pair) di blok eksekusi" in p for p in plan.prerequisites)


def test_build_plan_json_round_trip(monkeypatch):
    _fake_state(monkeypatch)
    plan = build_plan(
        None,
        token=TOKEN,
        pair=PAIR,
        wbnb=WBNB,
        chain="eth",
        executor=EXECUTOR,
        burn_variant=1,
        burn2_amount=123,
        simulate=False,
    )
    parsed = ExecutionPlan.model_validate_json(plan.model_dump_json())
    assert parsed == plan


def test_build_plan_simulates_each_call(monkeypatch):
    _fake_state(monkeypatch)
    w3 = _fake_w3()
    plan = build_plan(
        w3,
        token=TOKEN,
        pair=PAIR,
        wbnb=WBNB,
        chain="bsc",
        executor=EXECUTOR,
        burn_variant=0,
        burn2_amount=123,
        simulate=True,
    )
    assert plan.simulated is not None and len(plan.simulated) == 4
    assert all(sim.success for sim in plan.simulated if sim.order != 2)
    assert plan.simulated[1].success is False
    assert plan.simulated[1].error is not None
    assert plan.total_gas_estimate == 63000  # 3 panggilan sukses × 21000
    # fake eth.call menerima semua 4 panggilan (sync baru gagal di dalamnya)
    assert len(w3.eth.calls) == 4


def test_build_plan_rejects_tiny_pair_balance(monkeypatch):
    _fake_state(monkeypatch, pair_balance=1)
    with pytest.raises(PlanError):
        build_plan(
            None,
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB,
            chain="bsc",
            executor=EXECUTOR,
            burn_variant=0,
            burn2_amount=123,
            simulate=False,
        )


def test_build_plan_rejects_empty_pool(monkeypatch):
    _fake_state(monkeypatch, reserve_wbnb=1)
    with pytest.raises(PlanError):
        build_plan(
            None,
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB,
            chain="bsc",
            executor=EXECUTOR,
            burn_variant=0,
            burn2_amount=123,
            simulate=False,
        )


def test_build_plan_requires_w3_for_simulate(monkeypatch):
    _fake_state(monkeypatch)
    with pytest.raises(PlanError):
        build_plan(
            None,
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB,
            chain="bsc",
            executor=EXECUTOR,
            burn_variant=0,
            burn2_amount=123,
            simulate=True,
        )


def test_build_plan_validates_addresses(monkeypatch):
    _fake_state(monkeypatch)
    with pytest.raises(PlanError):
        build_plan(
            None,
            token="0x1234",
            pair=PAIR,
            wbnb=WBNB,
            chain="bsc",
            executor=EXECUTOR,
            burn_variant=0,
            burn2_amount=123,
            simulate=False,
        )


def test_build_plan_rejects_same_token_and_pair(monkeypatch):
    _fake_state(monkeypatch)
    with pytest.raises(PlanError):
        build_plan(
            None,
            token=TOKEN,
            pair=TOKEN,
            wbnb=WBNB,
            chain="bsc",
            executor=EXECUTOR,
            burn_variant=0,
            burn2_amount=123,
            simulate=False,
        )


def test_build_plan_rejects_bad_variant(monkeypatch):
    _fake_state(monkeypatch)
    with pytest.raises(PlanError):
        build_plan(
            None,
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB,
            chain="bsc",
            executor=EXECUTOR,
            burn_variant=7,
            burn2_amount=123,
            simulate=False,
        )


def test_build_plan_requires_burn2(monkeypatch):
    _fake_state(monkeypatch)
    with pytest.raises(PlanError):
        build_plan(
            None,
            token=TOKEN,
            pair=PAIR,
            wbnb=WBNB,
            chain="bsc",
            executor=EXECUTOR,
            burn_variant=0,
            burn2_amount=None,
            simulate=False,
        )


def test_build_plan_variant1_gets_warning(monkeypatch):
    _fake_state(monkeypatch)
    plan = build_plan(
        None,
        token=TOKEN,
        pair=PAIR,
        wbnb=WBNB,
        chain="bsc",
        executor=EXECUTOR,
        burn_variant=1,
        burn2_amount=123,
        simulate=False,
    )
    assert any("msg.sender" in warning for warning in plan.warnings)
