"""Test untuk reflscan.models v2: validasi pydantic dan field STEP0–STEP3."""

import pytest
from pydantic import ValidationError

from reflscan.models import (
    ExploitProof,
    Pair,
    SourceResult,
    StaticFinding,
    Token,
)

TOKEN = "0xabc"
PAIR = "0xpair"
WBNB = "0xwbnb"


def test_token_accepts_minimal_fields() -> None:
    token = Token(address=TOKEN, chain="bsc")

    assert token.symbol is None
    assert token.model_dump()["chain"] == "bsc"


def test_token_rejects_unknown_chain() -> None:
    with pytest.raises(ValidationError):
        Token(address=TOKEN, chain="polygon")


def test_pair_requires_direction_and_reserves() -> None:
    pair = Pair(
        address=PAIR,
        chain="bsc",
        token=TOKEN,
        wbnb=WBNB,
        reserve_wbnb=12.5,
        reserve_token=10**30,
        token_is_token0=False,
    )

    assert pair.reserve_token == 10**30
    assert pair.token_is_token0 is False


def test_pair_missing_field_raises() -> None:
    with pytest.raises(ValidationError):
        Pair(address=PAIR, chain="bsc", token=TOKEN, wbnb=WBNB, reserve_wbnb=1.0)


def test_source_result_requires_abi_string() -> None:
    result = SourceResult(
        verified=True,
        source_code="contract A {}",
        abi="[]",
        contract_name="A",
        multi_file=False,
    )

    assert result.verified is True


def test_static_finding_requires_evidence() -> None:
    finding = StaticFinding(
        rule="reflection-unit-mismatch",
        severity="high",
        location="burn()",
        evidence={"writes_r_total": False},
        burn_signatures=["burn(uint256)"],
    )

    assert finding.burn_signatures == ["burn(uint256)"]


def test_static_finding_severity_is_restricted() -> None:
    with pytest.raises(ValidationError):
        StaticFinding(
            rule="r", severity="info", location="x()", evidence={}
        )


def test_static_finding_burn_signatures_default_empty() -> None:
    finding = StaticFinding(rule="r", severity="low", location="x()", evidence={})

    assert finding.burn_signatures == []


def test_exploit_proof_step_fields_default() -> None:
    proof = ExploitProof(token=TOKEN, pair=PAIR, chain="bsc", block=1, passed=False)

    assert proof.failure_reason is None
    assert proof.pair_excluded is False
    assert proof.pair_balance_wei == 0
    assert proof.reserve_token_wei == 0
    assert proof.reserve_wbnb_wei == 0
    assert proof.burn_variant is None
    assert proof.inflation_factor is None
    assert proof.pair_poisoned is False
    assert proof.stdout == ""
    assert proof.stdout_path == ""


def test_exploit_proof_full_pass_roundtrip() -> None:
    proof = ExploitProof(
        token=TOKEN,
        pair=PAIR,
        chain="bsc",
        block=28_000_000,
        passed=True,
        pair_excluded=True,
        pair_balance_wei=10**24,
        reserve_token_wei=10**23,
        reserve_wbnb_wei=10**19,
        token_is_token0=True,
        burn1_amount=10**24 - 1,
        pair_balance_after_burn1=1,
        burn_variant=0,
        burn2_amount=3 * 10**9,
        inflated_pair_balance=10**34,
        inflation_factor=2.0e9,
        amount0_in_verified=10**32,
        wbnb_received_wei=10**19 - 1,
        profit_ratio_vs_reserve=0.9999,
        pair_poisoned=True,
        swap_direction="token1",
        stdout="[PASS] testTwoBurnDrain",
        stdout_path="logs/validate_1.log",
    )

    assert proof.swap_direction == "token1"
    assert ExploitProof.model_validate(proof.model_dump()) == proof


def test_exploit_proof_rejects_unknown_chain() -> None:
    with pytest.raises(ValidationError):
        ExploitProof(token=TOKEN, pair=PAIR, chain="polygon", block=1, passed=False)


def test_exploit_proof_rejects_unknown_swap_direction() -> None:
    with pytest.raises(ValidationError):
        ExploitProof(
            token=TOKEN,
            pair=PAIR,
            chain="bsc",
            block=1,
            passed=False,
            swap_direction="token2",
        )
