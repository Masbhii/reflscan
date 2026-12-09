"""Detector penyaring: ketidaksesuaian unit pada fungsi burn token refleksi.

Sifatnya **indikator**, bukan gate. Finding dari sini hanya berarti "layak diuji di
fork"; token tidak pernah ditandai vulnerable dari sini.
"""

import re
from typing import Any

from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output

from reflscan.static_analysis.detectors.burn_pair_inflation import (
    R_OWNED_RE,
    R_TOTAL_RE,
    T_TOTAL_RE,
    _public_paths,
    _writes_mismatched,
)


class ReflectionUnitMismatch(AbstractDetector):
    ARGUMENT = "reflection-unit-mismatch"
    HELP = "Fungsi burn menulis rOwned dan tTotal tanpa menyesuaikan rTotal"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/phonecathez-design/challenge"
    WIKI_TITLE = "Reflection unit mismatch pada burn"
    WIKI_DESCRIPTION = (
        "Token bergaya SafeMoon menyimpan saldo dalam unit refleksi (rOwned) yang "
        "dikonversi menjadi unit token (tOwned) lewat rasio rTotal/tTotal. Fungsi burn "
        "yang mengurangi rOwned dan tTotal tanpa mengurangi rTotal membuat rasio tidak "
        "lagi konsisten dengan saldo yang benar-benar dipegang pair."
    )
    WIKI_EXPLOIT_SCENARIO = (
        "Penyerang memanggil burn publik sehingga rOwned sebuah address menjadi sangat "
        "kecil, lalu memanfaatkan rasio yang bergeser untuk menggelembungkan hasil "
        "balanceOf(pair) sebelum pool di-sync dan di-swap."
    )
    WIKI_RECOMMENDATION = (
        "Kurangi rTotal bersamaan dengan rOwned dan tTotal, atau batasi burn dengan "
        "kontrol akses dan ikat jumlahnya pada saldo pemanggil."
    )

    def _detect(self) -> list[Output]:
        results: list[Output] = []

        for contract in self.contracts:
            names = [variable.name for variable in contract.state_variables]
            if not _has_reflection_variables(names):
                continue

            burn_functions = [
                function
                for function in contract.functions
                if "burn" in (function.name or "").lower()
            ]
            if not burn_functions:
                continue

            mismatched = [
                function for function in burn_functions if _writes_mismatched(function)
            ]
            if not mismatched:
                continue

            locations = [
                f"{contract.name}.{function.solidity_signature}" for function in mismatched
            ]
            written = sorted(
                {
                    variable.name
                    for function in mismatched
                    for variable in function.state_variables_written
                }
            )
            paths = _public_paths(contract)

            info: DETECTOR_INFO = [
                f"{contract.name} memiliki fungsi burn yang menulis rOwned dan tTotal "
                f"tanpa menyesuaikan rTotal: {', '.join(locations)}\n"
            ]
            results.append(
                self.generate_result(
                    info,
                    {
                        "location": ", ".join(locations),
                        "burn_signatures": [
                            function.solidity_signature for function in mismatched
                        ],
                        "evidence": {
                            "writes_r_owned": True,
                            "writes_t_total": True,
                            "writes_r_total": False,
                            "burn_functions": locations,
                            "written_variables": written,
                            "callable_paths": paths,
                            "public_burn_signatures": paths,
                            "reflection_variables": sorted(
                                name
                                for name in names
                                if R_TOTAL_RE.match(name)
                                or T_TOTAL_RE.match(name)
                                or R_OWNED_RE.search(name)
                            ),
                        },
                    },
                )
            )

        return results


def _has_reflection_variables(names: list[str]) -> bool:
    has_r_total = any(R_TOTAL_RE.match(name) for name in names)
    has_t_total = any(T_TOTAL_RE.match(name) for name in names)
    has_r_owned = any(R_OWNED_RE.search(name) for name in names)
    return has_r_total and has_t_total and has_r_owned