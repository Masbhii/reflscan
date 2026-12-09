"""Uji gate `reflection-burn-pair-inflation`: 1 / 0 / 0 finding.

Tiga uji fixture membutuhkan `slither` + `solc` (di-skip bila tidak ada). Uji helper
memakai objek palsu, jadi berjalan tanpa Slither.
"""

from pathlib import Path

import pytest

from reflscan.static_analysis.detectors.burn_pair_inflation import (
    BurnPairInflation,
    _amount_unclamped,
    _has_double_path,
    _has_reflection_variables,
    _pair_exclusion,
    _writes_mismatched,
)

FIXTURES = Path(__file__).parent / "fixtures"
VULNERABLE = FIXTURES / "burn_pair_inflation_vulnerable.sol"
PATCHED = FIXTURES / "burn_pair_inflation_patched.sol"
NO_EXCLUSION = FIXTURES / "burn_pair_inflation_no_exclusion.sol"


# ── helper palsu ──────────────────────────────────────────────────────────────


class Var:
    def __init__(self, name: str) -> None:
        self.name = name


class Node:
    def __init__(
        self,
        expression: str = "",
        variables_read: list[Var] | None = None,
        conditional: bool = False,
        require: bool = False,
        son_true: "Node | None" = None,
        son_false: "Node | None" = None,
    ) -> None:
        self.expression = expression
        self.variables_read = variables_read or []
        self._conditional = conditional
        self._require = require
        self.son_true = son_true
        self.son_false = son_false
        self.sons = [s for s in (son_true, son_false) if s is not None]

    def contains_if(self, include_loop: bool = True) -> bool:
        return self._conditional

    def contains_require_or_assert(self) -> bool:
        return self._require


class Function:
    def __init__(
        self,
        name: str,
        nodes: list[Node] | None = None,
        written: list[Var] | None = None,
        solidity_calls: list[object] | None = None,
        high_level_calls: list[tuple[object, object]] | None = None,
    ) -> None:
        self.name = name
        self.nodes = nodes or []
        self.state_variables_written = written or []
        self.state_variables_read = written or []
        self.solidity_signature = f"{name}()"
        self.solidity_calls = solidity_calls or []
        self.high_level_calls = high_level_calls or []

    def all_nodes(self) -> list[Node]:
        return list(self.nodes)

    def all_state_variables_written(self) -> list[Var]:
        return list(self.state_variables_written)

    def is_protected(self) -> bool:
        return False


class Contract:
    def __init__(self, constructor: Function | None = None) -> None:
        self.constructor = constructor


class Call:
    def __init__(self, name: str) -> None:
        self.name = name


# ── helper: kondisi #1 ────────────────────────────────────────────────────────


def test_writes_mismatched_true_when_r_total_untouched() -> None:
    function = Function("_burn", written=[Var("_rOwned"), Var("_tTotal")])
    assert _writes_mismatched(function) is True


def test_writes_mismatched_false_when_r_total_adjusted() -> None:
    function = Function("_burn", written=[Var("_rOwned"), Var("_tTotal"), Var("_rTotal")])
    assert _writes_mismatched(function) is False


def test_has_reflection_variables_requires_all_three() -> None:
    assert _has_reflection_variables(["_rTotal", "_tTotal", "_rOwned"]) is True
    assert _has_reflection_variables(["_rTotal", "_tTotal"]) is False


# ── helper: kondisi #3 ────────────────────────────────────────────────────────


def _double_path_function(cache: str, rate: str) -> Function:
    node = Node(
        expression="",
        variables_read=[Var("_isExcludedFromReward")],
        conditional=True,
        son_true=Node(expression=cache),
        son_false=Node(expression=rate),
    )
    return Function("balanceOf", nodes=[node])


def test_double_path_true_for_cache_and_rate_branches() -> None:
    function = _double_path_function(
        "return _tOwned[account]",
        "return rAmount.div(_getRate())",
    )
    assert _has_double_path(function) is True


def test_double_path_false_when_true_branch_divides() -> None:
    function = _double_path_function(
        "return _rOwned[account].div(_getRate())",
        "return rAmount.div(_getRate())",
    )
    assert _has_double_path(function) is False


def test_double_path_false_without_exclusion_condition() -> None:
    node = Node(
        expression="",
        variables_read=[Var("_balances")],
        conditional=True,
        son_true=Node(expression="return _tOwned[account]"),
        son_false=Node(expression="return rAmount.div(rate)"),
    )
    assert _has_double_path(Function("balanceOf", nodes=[node])) is False


# ── helper: kondisi #4 ────────────────────────────────────────────────────────


def test_amount_unclamped_true_without_require() -> None:
    function = Function("burn", nodes=[Node(expression="_rOwned[from] -= amount")])
    assert _amount_unclamped(function) is True


def test_amount_unclamped_false_when_require_binds_balance() -> None:
    node = Node(
        expression="require(amount <= balanceOf(msg.sender))",
        require=True,
    )
    assert _amount_unclamped(Function("burn", nodes=[node])) is False


# ── helper: kondisi #5 ────────────────────────────────────────────────────────


def test_pair_exclusion_true_and_resolved_through_get_pair() -> None:
    constructor = Function(
        "constructor",
        nodes=[Node(expression="_isExcludedFromReward[pair] = true")],
        written=[Var("_isExcludedFromReward")],
        high_level_calls=[(object(), Call("getPair"))],
    )
    excluded, hardcoded = _pair_exclusion(Contract(constructor), ["_isExcludedFromReward"])
    assert excluded is True
    assert hardcoded is False


def test_pair_exclusion_true_but_hardcoded_when_get_pair_missing() -> None:
    constructor = Function(
        "constructor",
        nodes=[Node(expression="_isExcludedFromReward[0x1234] = true")],
        written=[Var("_isExcludedFromReward")],
    )
    excluded, hardcoded = _pair_exclusion(Contract(constructor), ["_isExcludedFromReward"])
    assert excluded is True
    assert hardcoded is True


def test_pair_exclusion_false_without_constructor() -> None:
    assert _pair_exclusion(Contract(None), ["_isExcludedFromReward"]) == (False, False)


# ── fixture: 1 / 0 / 0 ───────────────────────────────────────────────────────


def _run(path: Path) -> list[object]:
    pytest.importorskip("slither")
    from reflscan.static_analysis import SlitherRunError, run_detector

    try:
        return run_detector(path, "burn_pair_inflation")
    except SlitherRunError as exc:
        pytest.skip(str(exc))


def test_vulnerable_fixture_triggers_gate() -> None:
    findings = _run(VULNERABLE)
    assert len(findings) == 1
    finding = findings[0]
    assert finding.rule == "reflection-burn-pair-inflation"
    assert finding.severity == "high"
    assert finding.evidence["has_excluded_mapping"] is True
    assert finding.evidence["pair_excluded_in_constructor"] is True
    assert finding.evidence["pair_hardcoded"] is False
    assert finding.evidence["balanceof_cache_path"] is True
    assert finding.evidence["burn_amount_unclamped"] is True


def test_patched_fixture_does_not_trigger_gate() -> None:
    assert _run(PATCHED) == []


def test_no_exclusion_fixture_does_not_trigger_gate() -> None:
    assert _run(NO_EXCLUSION) == []


def test_detector_argument_is_registered_rule_name() -> None:
    assert BurnPairInflation.ARGUMENT == "reflection-burn-pair-inflation"
