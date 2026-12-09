"""Gate detektor: burn publik pada pair yang di-exclude -> inflasi balance pair.

Token hanya dikirim ke fork test bila kelima kondisi benar bersamaan:

1. `burn` menulis `*rOwned*` + `*tTotal*` tanpa `*rTotal*`
2. ada mapping exclusion/reward
3. `balanceOf` bercabang (cache `_tOwned` vs pembagian rate)
4. ada jalur publik tak-terjaga (burn / deliver / reflect / transfer ke alamat mati)
5. pair didaftarkan ke exclusion di constructor

Guard kepemilikan dinilai dari nama modifier, isi fungsi, lalu `is_protected()` —
bukan dari penulisan `onlyOwner` yang persis. Rentang baris tidak diisi
(`SourceMapping.lines` belum diverifikasi); `location` hanya memuat signature.
"""

import re
from typing import Any

from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output

R_TOTAL_RE = re.compile(r"^_?rTotal$", re.IGNORECASE)
T_TOTAL_RE = re.compile(r"^_?tTotal$", re.IGNORECASE)
R_OWNED_RE = re.compile(r"rOwned", re.IGNORECASE)
T_OWNED_RE = re.compile(r"tOwned", re.IGNORECASE)

# TIDAK ter-anchor: nama kanonik `_isExcludedFromFee` harus ikut cocok.
EXCLUSION_RE = re.compile(r"excluded|reward|isblacklist|isbot", re.IGNORECASE)

GUARD_MODIFIERS = frozenset({
    "onlyowner", "onlyadmin", "onlyrole", "onlygovernance", "onlygovernor",
    "onlycontroller", "onlymanager", "onlyoperator", "onlyminter", "auth",
    "onlydao", "onlytreasury", "onlyrouter",
})
GUARD_CALLS = ("checkowner", "ensurerole", "checkrole", "hasrole")

EXTERNAL_VIS = frozenset({"public", "external"})
TRANSFER_NAMES = frozenset({"transfer", "transferfrom", "_transfer"})

# Dijalankan pada teks yang sudah di-`_norm` (huruf kecil, tanpa `_` dan spasi).
ZERO_SINK_RE = re.compile(r"to==(?:address\(0\)|0x0+|dead)|burn\(|reflect\(", re.IGNORECASE)

MAX_BRANCH_DEPTH = 3


class BurnPairInflation(AbstractDetector):
    ARGUMENT = "reflection-burn-pair-inflation"
    HELP = "burn publik pada pair yang di-exclude menulis rOwned+tTotal tanpa rTotal"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/phonecathez-design/challenge"
    WIKI_TITLE = "Reflection burn -> pair inflation"
    WIKI_DESCRIPTION = (
        "Pair yang di-exclude dari mekanisme refleksi memakai jalur `_tOwned` pada "
        "`balanceOf`, bukan `_rOwned` yang dibagi rate. `burn` yang mengurangi "
        "`_rOwned[x]` dan `_tTotal` tanpa `_rTotal` membuat rasio `rTotal/tTotal` "
        "melonjak; `balanceOf(pair)` tetap terbaca dari cache, lalu `sync()` menimpa "
        "reserve pair dengan saldo yang menggelembung."
    )
    WIKI_EXPLOIT_SCENARIO = (
        "1) burn publik dikirim ke alamat pair sampai `balanceOf(pair)` ~1 wei; "
        "2) `sync()`; 3) burn kedua dengan jumlah kecil menaikkan `balanceOf(pair)` "
        "jauh melewati hasil kali reserve; 4) `sync()` lagi; 5) `swap()` mengeluarkan "
        "reserve WBNB/WETH ke penyerang. Seluruhnya di fork."
    )
    WIKI_RECOMMENDATION = (
        "Jangan exclude pair dari mekanisme refleksi, atau kurangi `_rTotal` bersama "
        "`_rOwned`/`_tTotal`, dan batasi `burn` dengan kontrol akses serta ikat "
        "jumlahnya pada saldo pemanggil."
    )

    def _detect(self) -> list[Output]:
        results: list[Output] = []

        for contract in self.contracts:
            names = [variable.name for variable in contract.state_variables]
            if not _has_reflection_variables(names):
                continue

            exclusion_vars = sorted(name for name in names if EXCLUSION_RE.search(name))
            if not exclusion_vars:
                continue

            burn_functions = [
                function
                for function in contract.functions
                if "burn" in (function.name or "").lower()
            ]
            mismatched = [f for f in burn_functions if _writes_mismatched(f)]
            if not mismatched:
                continue

            balanceof = [
                function
                for function in contract.functions
                if (function.name or "").lower() == "balanceof"
            ]
            if not any(_has_double_path(function) for function in balanceof):
                continue

            public_paths = _public_paths(contract)
            if not public_paths:
                continue

            pair_excluded, pair_hardcoded = _pair_exclusion(contract, exclusion_vars)
            if not pair_excluded:
                continue

            clamped = [
                function.solidity_signature
                for function in mismatched
                if not _amount_unclamped(function)
            ]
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

            info: DETECTOR_INFO = [
                f"{contract.name}: burn publik pada pair yang di-exclude dari refleksi "
                f"menulis rOwned+tTotal tanpa rTotal: {', '.join(locations)}; "
                f"exclusion: {', '.join(exclusion_vars)}; "
                f"pair_hardcoded={pair_hardcoded}\n"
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
                            "written_variables": written,
                            "has_excluded_mapping": True,
                            "exclusion_var": exclusion_vars[0],
                            "balanceof_cache_path": True,
                            "burn_amount_unclamped": not clamped,
                            "callable_paths": public_paths,
                            "public_burn_signatures": public_paths,
                            "amount_clamped_signatures": clamped,
                            "pair_excluded_in_constructor": True,
                            "pair_hardcoded": pair_hardcoded,
                            "checked_by": "expression_text+guard_inspection",
                        },
                    },
                )
            )

        return results


def _norm(text: str) -> str:
    """Normalisasi teks ekspresi: huruf kecil, tanpa garis bawah dan spasi."""
    return text.lower().replace("_", "").replace(" ", "")


def _has_reflection_variables(names: list[str]) -> bool:
    has_r_total = any(R_TOTAL_RE.match(name) for name in names)
    has_t_total = any(T_TOTAL_RE.match(name) for name in names)
    has_r_owned = any(R_OWNED_RE.search(name) for name in names)
    return has_r_total and has_t_total and has_r_owned


def _writes_mismatched(function: Any) -> bool:
    """Kondisi #1: menulis `*rOwned*` dan `*tTotal*`, tidak menulis `*rTotal*`."""
    names = [variable.name for variable in function.state_variables_written]
    writes_r_owned = any(R_OWNED_RE.search(name) for name in names)
    writes_t_total = any(T_TOTAL_RE.match(name) for name in names)
    writes_r_total = any(R_TOTAL_RE.match(name) for name in names)
    return writes_r_owned and writes_t_total and not writes_r_total


def _branch_text(node: Any, depth: int = 0) -> str:
    if node is None or depth > MAX_BRANCH_DEPTH:
        return ""
    parts = [str(node.expression or "")]
    for son in node.sons:
        parts.append(_branch_text(son, depth + 1))
    return " ".join(part for part in parts if part)


def _is_cache_path(text: str) -> bool:
    return ("towned" in text or "rowned" in text) and "div" not in text


def _is_rate_path(text: str) -> bool:
    return (
        "div" in text
        or "tokenfromreflection" in text
        or "reflectionfromtoken" in text
        or "getrate" in text
        or "rate" in text
    )


def _has_double_path(function: Any) -> bool:
    """Kondisi #3: `balanceOf` bercabang pada mapping exclusion/reward."""
    for node in function.nodes:
        if not node.contains_if(include_loop=False):
            continue
        if not any(EXCLUSION_RE.search(variable.name) for variable in node.variables_read):
            continue
        true_text = _norm(_branch_text(node.son_true))
        false_text = _norm(_branch_text(node.son_false))
        if _is_cache_path(true_text) and _is_rate_path(false_text):
            return True
    return False


def _amount_unclamped(function: Any) -> bool:
    """Kondisi bantu: tidak ada require/assert yang mengikat `amount` ke saldo."""
    for node in function.all_nodes():
        if not node.contains_require_or_assert():
            continue
        text = _norm(str(node.expression or ""))
        if "amount" in text and ("balanceof" in text or "rowned" in text):
            return False
    return True


def _visibility(function: Any) -> str:
    return str(getattr(function, "visibility", "")).lower()


def _is_guarded(function: Any) -> bool:
    """Dijaga guard kepemilikan? Dinilai dari modifier, isi, lalu `is_protected()`."""
    for modifier in getattr(function, "modifiers", ()):
        if _norm(getattr(modifier, "name", "") or "") in GUARD_MODIFIERS:
            return True
    for node in function.all_nodes():
        text = _norm(str(node.expression or ""))
        if "msgsender==owner" in text or "msgsender!=owner" in text:
            return True
        if any(call in text for call in GUARD_CALLS):
            return True
    try:
        return bool(function.is_protected())
    except Exception:  # pragma: no cover
        return False


def _public_paths(contract: Any) -> list[str]:
    """Kondisi #4: jalur yang bisa memicu burn dari luar tanpa hak khusus."""
    paths: list[str] = []
    for function in contract.functions:
        name = (function.name or "").lower()

        if name in TRANSFER_NAMES:
            text = " ".join(
                _norm(str(node.expression or "")) for node in function.all_nodes()
            )
            if ZERO_SINK_RE.search(text):
                paths.append(function.solidity_signature)
            continue

        if _visibility(function) not in EXTERNAL_VIS:
            continue
        if "burn" in name and _writes_mismatched(function) and not _is_guarded(function):
            paths.append(function.solidity_signature)
        elif name in ("deliver", "reflect") and not _is_guarded(function):
            paths.append(function.solidity_signature)
    return paths


def _resolves_pair(constructor: Any) -> bool:
    """Pair di-resolve lewat `factory.getPair(...)`, bukan alamat hardcode."""
    for called in constructor.solidity_calls:
        if "getpair" in _norm(getattr(called, "name", "") or ""):
            return True
    for _, called in constructor.high_level_calls:
        if "getpair" in _norm(getattr(called, "name", "") or ""):
            return True
    for node in constructor.all_nodes():
        if "getpair" in _norm(str(node.expression or "")):
            return True
    return False


def _pair_exclusion(contract: Any, exclusion_names: list[str]) -> tuple[bool, bool]:
    """Kondisi #5: pair didaftarkan ke exclusion di constructor."""
    constructor = contract.constructor
    if constructor is None:
        return False, False

    written = {variable.name for variable in constructor.all_state_variables_written()}
    excluded = bool(written & set(exclusion_names))

    if not excluded:
        wanted = [_norm(name) for name in exclusion_names]
        for node in constructor.all_nodes():
            text = _norm(str(node.expression or ""))
            if any(name in text for name in wanted):
                excluded = True
                break

    if not excluded:
        return False, False
    return True, not _resolves_pair(constructor)