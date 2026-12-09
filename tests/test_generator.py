"""Uji generator: `infer_burn_variant()` dan `render_test()`.

Semua test di sini murni Python: tidak butuh `forge`, `slither`, atau jaringan.
"""

import json

import pytest

from reflscan.fork import infer_burn_variant, render_test
from reflscan.fork.generator import write_test

TOKEN = "0x1111111111111111111111111111111111111111"
PAIR = "0x2222222222222222222222222222222222222222"
WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"


def _abi(*entries: dict) -> str:
    return json.dumps(list(entries))


def _burn(*types: str) -> dict:
    return {
        "type": "function",
        "name": "burn",
        "inputs": [{"name": f"a{i}", "type": t} for i, t in enumerate(types)],
        "outputs": [],
        "stateMutability": "nonpayable",
    }


# ── infer_burn_variant ───────────────────────────────────────────────────────


def test_infer_variant_zero_for_burn_with_address() -> None:
    assert infer_burn_variant(_abi(_burn("address", "uint256"))) == 0


def test_infer_variant_one_for_burn_amount_only() -> None:
    assert infer_burn_variant(_abi(_burn("uint256"))) == 1


def test_infer_variant_prefers_address_when_both_exist() -> None:
    abi = _abi(_burn("uint256"), _burn("address", "uint256"))
    assert infer_burn_variant(abi) == 0


def test_infer_variant_accepts_decoded_list() -> None:
    assert infer_burn_variant([_burn("uint256")]) == 1


def test_infer_variant_ignores_events_named_burn() -> None:
    entry = dict(_burn("address", "uint256"), type="event")
    with pytest.raises(ValueError, match="tidak memuat burn"):
        infer_burn_variant(_abi(entry))


def test_infer_variant_raises_without_burn() -> None:
    with pytest.raises(ValueError, match="tidak memuat burn"):
        infer_burn_variant(_abi({"type": "function", "name": "transfer", "inputs": []}))


def test_infer_variant_raises_for_invalid_json() -> None:
    with pytest.raises(ValueError, match="bukan JSON"):
        infer_burn_variant("{not json")


def test_infer_variant_raises_for_non_list_abi() -> None:
    with pytest.raises(ValueError, match="harus berupa list"):
        infer_burn_variant(json.dumps({"abi": []}))


def test_infer_variant_tolerates_missing_type_field() -> None:
    entry = {"name": "burn", "inputs": [{"type": "uint256"}]}
    assert infer_burn_variant(_abi(entry)) == 1


# ── render_test ──────────────────────────────────────────────────────────────


def _render(variant: int = 0, **overrides: object) -> str:
    kwargs: dict[str, object] = {
        "token": TOKEN,
        "pair": PAIR,
        "wbnb": WBNB,
        "chain": "bsc",
        "block": 12_345_678,
        "burn_variant": variant,
    }
    kwargs.update(overrides)
    return render_test(**kwargs)  # type: ignore[arg-type]


def test_render_has_no_todo_marker() -> None:
    assert "TODO" not in _render()


def test_render_does_not_transfer_token_into_pair() -> None:
    assert "transfer(PAIR" not in _render()


def test_render_does_not_use_router() -> None:
    source = _render()
    assert "router" not in source
    assert "swapExactTokens" not in source


def test_render_uses_pair_swap_with_reserve_minus_one() -> None:
    source = _render()
    assert ".swap(" in source
    assert "reserveWbnb0 - 1" in source


def test_render_emits_all_step_logs() -> None:
    source = _render()
    for name in (
        "STEP0_PAIR_EXCLUDED",
        "STEP1_PAIR_BAL_AFTER_BURN1",
        "STEP2_INFLATION_FACTOR",
        "STEP3_RESERVE_WBNB_BEFORE_SWAP",
        "STEP3_PROFIT_WBNB",
        "STEP3_K_CHECK_PASSED",
        "STEP3_PAIR_POISONED",
    ):
        assert f'"{name}"' in source


def test_render_embeds_addresses_block_and_variant() -> None:
    source = _render(variant=1)
    assert f"address constant TOKEN = {TOKEN};" in source
    assert f"address constant PAIR = {PAIR};" in source
    assert f"address constant WBNB = {WBNB};" in source
    assert "uint256 constant FORK_BLOCK = 12345678;" in source
    assert "uint8 constant BURN_VARIANT = 1;" in source


def test_render_lowercases_checksummed_input() -> None:
    source = _render(token="0x111111111111111111111111111111111111111A")
    assert "0x111111111111111111111111111111111111111a" in source


def test_render_uses_env_rpc_and_fork_block() -> None:
    source = _render()
    assert 'vm.createSelectFork(vm.envString("FORK_RPC_URL"), FORK_BLOCK)' in source


@pytest.mark.parametrize("bad", ["0x1234", "1111111111111111111111111111111111111111", 5])
def test_render_rejects_bad_address(bad: object) -> None:
    with pytest.raises(ValueError, match="bukan alamat 20 byte"):
        _render(token=bad)


def test_render_rejects_same_token_and_pair() -> None:
    with pytest.raises(ValueError, match="alamat yang sama"):
        _render(pair=TOKEN)


def test_render_rejects_wbnb_equal_to_token() -> None:
    with pytest.raises(ValueError, match="wbnb tidak boleh sama"):
        _render(wbnb=TOKEN)


@pytest.mark.parametrize("bad_chain", ["sol", "", "BSC"])
def test_render_rejects_unknown_chain(bad_chain: str) -> None:
    with pytest.raises(ValueError, match="chain harus"):
        _render(chain=bad_chain)


@pytest.mark.parametrize("bad_block", [0, -1, True, "1"])
def test_render_rejects_bad_block(bad_block: object) -> None:
    with pytest.raises(ValueError, match="block harus"):
        _render(block=bad_block)


def test_render_rejects_unknown_burn_variant() -> None:
    with pytest.raises(ValueError, match="burn_variant harus"):
        _render(burn_variant=2)


def test_write_test_overwrites_target(tmp_path) -> None:
    target = tmp_path / "foundry" / "test" / "ReflectionExploit.t.sol"
    target.parent.mkdir(parents=True)
    target.write_text("// lama\n", encoding="utf-8")

    written = write_test(TOKEN, PAIR, WBNB, "bsc", 42, 0, path=target)

    assert written == target
    assert "// lama" not in target.read_text(encoding="utf-8")
    assert "contract ReflectionTwoBurnExploit" in target.read_text(encoding="utf-8")
