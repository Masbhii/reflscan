"""Test detector `reflection-unit-mismatch` pada fixture .sol yang ditulis sendiri.

Test yang memanggil Slither di-skip bila `slither` atau `solc` tidak tersedia, supaya
kegagalan lingkungan tidak menyamar sebagai bug kode.
"""

import os
import shutil
from pathlib import Path

import pytest

from reflscan.static_analysis import slither_runner

FIXTURES = Path(__file__).parent / "fixtures"
VULNERABLE = FIXTURES / "burn_pair_inflation_vulnerable.sol"
PATCHED = FIXTURES / "burn_pair_inflation_patched.sol"

needs_slither = pytest.mark.skipif(
    shutil.which("solc") is None,
    reason="solc tidak terpasang; jalankan `solc-select install 0.8.19 && solc-select use 0.8.19`",
)


def test_pragma_version_reads_fixture() -> None:
    assert slither_runner.pragma_version(VULNERABLE) == "0.8.19"


def test_pragma_version_missing_file_returns_none(tmp_path: Path) -> None:
    empty = tmp_path / "kosong.sol"
    empty.write_text("contract A {}", encoding="utf-8")

    assert slither_runner.pragma_version(empty) is None


def test_registry_exposes_short_and_full_names() -> None:
    registry = slither_runner.registry()

    assert registry["unit_mismatch"] is registry["reflection_unit_mismatch"]


def test_unknown_detector_raises() -> None:
    with pytest.raises(slither_runner.DetectorNotFound):
        slither_runner.run_detector(VULNERABLE, "tidak_ada")


@needs_slither
def test_vulnerable_fixture_is_flagged() -> None:
    pytest.importorskip("slither")

    findings = slither_runner.run_detector(VULNERABLE, "unit_mismatch")

    assert len(findings) == 1
    finding = findings[0]
    assert finding.rule == "reflection-unit-mismatch"
    assert finding.severity == "high"
    assert finding.location == "ReflectionVulnerable._burn(address,uint256)"
    assert finding.evidence["writes_r_total"] is False
    assert finding.evidence["writes_r_owned"] is True
    assert finding.evidence["writes_t_total"] is True
    assert "burn(address,uint256)" in finding.burn_signatures


@needs_slither
def test_patched_fixture_is_clean() -> None:
    pytest.importorskip("slither")

    findings = slither_runner.run_detector(PATCHED, "unit_mismatch")

    assert findings == []


@needs_slither
def test_run_detectors_runs_each_named_detector() -> None:
    pytest.importorskip("slither")

    results = slither_runner.run_detectors(VULNERABLE, ["unit_mismatch"])

    assert set(results) == {"unit_mismatch"}
    assert len(results["unit_mismatch"]) == 1



# ── hasil dict Slither -> StaticFinding (tanpa perlu Slither terpasang) ────────


def test_to_finding_reads_nested_additional_fields() -> None:
    """`Output` menaruh additional_fields bersarang di data["additional_fields"]."""
    result = {
        "check": "reflection-unit-mismatch",
        "impact": "High",
        "confidence": "Medium",
        "description": "deskripsi",
        "elements": [],
        "additional_fields": {
            "location": "ReflectToken._burn(address,uint256)",
            "evidence": {"writes_r_total": False},
            "burn_signatures": ["_burn(address,uint256)"],
        },
    }

    finding = slither_runner._to_finding(result)

    assert finding is not None
    assert finding.location == "ReflectToken._burn(address,uint256)"
    assert finding.evidence == {"writes_r_total": False}
    assert finding.burn_signatures == ["_burn(address,uint256)"]
    assert finding.severity == "high"


def test_to_finding_falls_back_to_description_and_empty_evidence() -> None:
    result = {
        "check": "reflection-unit-mismatch",
        "impact": "Low",
        "description": "hanya deskripsi",
    }

    finding = slither_runner._to_finding(result)

    assert finding is not None
    assert finding.location == "hanya deskripsi"
    assert finding.evidence == {}
    assert finding.burn_signatures == []
    assert finding.severity == "low"


def test_to_finding_rejects_result_without_check() -> None:
    assert slither_runner._to_finding({"impact": "High"}) is None


# ── pemilihan versi solc ──────────────────────────────────────────────────────


def test_exact_solc_version_for_pinned_pragma() -> None:
    assert slither_runner.exact_solc_version(VULNERABLE) == "0.8.19"


def test_exact_solc_version_is_none_for_range_pragma(tmp_path: Path) -> None:
    ranged = tmp_path / "range.sol"
    ranged.write_text(
        "pragma solidity >=0.7.0 <0.9.0;\ncontract A {}\n", encoding="utf-8"
    )

    assert slither_runner.pragma_version(ranged) == ">=0.7.0 <0.9.0"
    assert slither_runner.exact_solc_version(ranged) is None


def test_solc_version_env_sets_and_restores(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SOLC_VERSION", raising=False)

    with slither_runner.solc_version_env("0.8.19"):
        assert os.environ["SOLC_VERSION"] == "0.8.19"

    assert "SOLC_VERSION" not in os.environ


def test_solc_version_env_restores_previous_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLC_VERSION", "0.8.20")

    with slither_runner.solc_version_env("0.8.19"):
        assert os.environ["SOLC_VERSION"] == "0.8.19"

    assert os.environ["SOLC_VERSION"] == "0.8.20"


def test_solc_version_env_with_none_touches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SOLC_VERSION", raising=False)

    with slither_runner.solc_version_env(None):
        assert "SOLC_VERSION" not in os.environ
