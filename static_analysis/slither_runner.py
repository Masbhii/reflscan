"""Menjalankan detector Slither dan mengubah hasilnya menjadi `StaticFinding`.

API yang dipakai diverifikasi dari source Slither 0.10.4 (lihat VERIFY.md):

- `Slither(target)` — target berupa path file/direktori.
- `Slither.register_detector(detector_class)` menerima **class**, bukan instance.
- `Slither.run_detectors()` mengembalikan `list[list[dict]]`.
- `AbstractDetector.generate_result(info, additional_fields)` mengisi `data["check"]`,
  `data["impact"]`, `data["confidence"]`, dan menaruh `additional_fields` bersarang.

Catatan: `slither.core.cfg.node.If` tidak ada di 0.10.4; percabangan dikenali lewat
`node.contains_if(include_loop=...)`.

Semua hasil di sini hanya *kandidat*: `passed` tetap hanya boleh datang dari fork test.
"""

import logging
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Type

from reflscan.models import Severity, StaticFinding

log = logging.getLogger(__name__)

PRAGMA_RE = re.compile(r"pragma\s+solidity\s+([^;]+);")
EXACT_VERSION_RE = re.compile(r"\d+\.\d+\.\d+")

_IMPACT_TO_SEVERITY: dict[str, Severity] = {
    "High": "high",
    "Medium": "medium",
    "Low": "low",
    "Informational": "low",
    "Optimization": "low",
}


class SlitherRunError(RuntimeError):
    """Slither tidak bisa dijalankan (tidak terpasang, gagal kompilasi, dll)."""


class DetectorNotFound(LookupError):
    """Nama detector tidak ada di registry."""


def registry() -> dict[str, Type[Any]]:
    """Peta nama publik -> class detector.

    Import di dalam fungsi supaya modul bisa diimpor tanpa Slither terpasang.
    """
    from reflscan.static_analysis.detectors.burn_pair_inflation import (
        BurnPairInflation,
    )
    from reflscan.static_analysis.detectors.reflection_unit_mismatch import (
        ReflectionUnitMismatch,
    )

    return {
        "unit_mismatch": ReflectionUnitMismatch,
        "reflection_unit_mismatch": ReflectionUnitMismatch,
        "burn_pair_inflation": BurnPairInflation,
        "reflection_burn_pair_inflation": BurnPairInflation,
    }


def pragma_version(contract_path: str | Path) -> str | None:
    """Isi direktif pragma solidity pada berkas .sol pertama, atau None."""
    path = Path(contract_path)
    files = [path] if path.is_file() else sorted(path.rglob("*.sol"))
    for file_path in files:
        try:
            text = file_path.read_text(encoding="utf-8")
        except OSError:  # pragma: no cover
            continue
        match = PRAGMA_RE.search(text)
        if match:
            return match.group(1).strip()
    return None


def exact_solc_version(contract_path: str | Path) -> str | None:
    """Versi solc persis (`x.y.z`) bila pragma-nya exact, selain itu None."""
    directive = pragma_version(contract_path)
    if directive is None:
        return None
    return directive if EXACT_VERSION_RE.fullmatch(directive) else None


@contextmanager
def solc_version_env(version: str | None) -> Iterator[None]:
    """Set `SOLC_VERSION` selama blok, lalu kembalikan nilai sebelumnya."""
    if version is None:
        yield
        return

    previous = os.environ.get("SOLC_VERSION")
    os.environ["SOLC_VERSION"] = version
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("SOLC_VERSION", None)
        else:
            os.environ["SOLC_VERSION"] = previous


def run_detector(contract_path: str | Path, detector_name: str) -> list[StaticFinding]:
    """Jalankan satu detector pada satu kontrak/direktori."""
    detectors = registry()
    if detector_name not in detectors:
        raise DetectorNotFound(
            f"detector tidak dikenal: {detector_name!r}; pilihan: {sorted(detectors)}"
        )

    slither_cls = _import_slither()
    target = str(contract_path)

    try:
        with solc_version_env(exact_solc_version(contract_path)):
            slither = slither_cls(target)
            slither.register_detector(detectors[detector_name])
            raw_results = slither.run_detectors()
    except Exception as exc:  # noqa: BLE001
        raise SlitherRunError(_explain(exc, contract_path)) from exc

    findings: list[StaticFinding] = []
    for per_detector in raw_results:
        for result in per_detector:
            finding = _to_finding(result)
            if finding is not None:
                findings.append(finding)

    log.info("detector %s pada %s -> %d finding", detector_name, target, len(findings))
    return findings


def run_detectors(
    contract_path: str | Path, detector_names: list[str]
) -> dict[str, list[StaticFinding]]:
    """Jalankan beberapa detector sekaligus; kunci = nama yang diminta."""
    return {name: run_detector(contract_path, name) for name in detector_names}


def _import_slither() -> Callable[..., Any]:
    try:
        from slither.slither import Slither
    except ImportError as exc:  # pragma: no cover
        raise SlitherRunError(
            "slither tidak terpasang; jalankan `pip install slither-analyzer==0.10.4`"
        ) from exc
    return Slither


def _explain(exc: Exception, contract_path: str | Path) -> str:
    """Pesan yang menyebut langkah perbaikan."""
    directive = pragma_version(contract_path)
    hint = ""
    if directive:
        exact = exact_solc_version(contract_path)
        if exact:
            hint = (
                f" (pragma solidity {directive}; jalankan `solc-select install {exact}` "
                f"lalu `solc-select use {exact}`, atau set SOLC_VERSION={exact})"
            )
        else:
            hint = (
                f" (pragma solidity {directive} berupa rentang, jadi tidak diselesaikan "
                "otomatis; pilih satu versi yang memenuhi rentang itu)"
            )
    return f"slither gagal pada {contract_path}: {type(exc).__name__}: {exc}{hint}"


def _to_finding(result: dict[str, Any]) -> StaticFinding | None:
    """Ubah satu dict hasil detector menjadi StaticFinding, atau None bila tak lengkap."""
    rule = result.get("check")
    if not isinstance(rule, str) or not rule:
        return None

    impact = result.get("impact")
    severity = _IMPACT_TO_SEVERITY.get(impact if isinstance(impact, str) else "", "low")

    extra = result.get("additional_fields")
    fields: dict[str, Any] = extra if isinstance(extra, dict) else {}

    location = fields.get("location", result.get("location"))
    if not isinstance(location, str) or not location:
        location = str(result.get("description", rule))

    evidence = fields.get("evidence", result.get("evidence"))
    signatures = fields.get("burn_signatures", result.get("burn_signatures"))

    return StaticFinding(
        rule=rule,
        severity=severity,
        location=location,
        evidence=evidence if isinstance(evidence, dict) else {},
        burn_signatures=(
            [str(item) for item in signatures] if isinstance(signatures, list) else []
        ),
    )


# Modul-level, bukan lokal: `static_analysis/__init__.py` mengimpornya.
# Tuple statis, bukan hasil registry(), supaya modul bisa diimpor tanpa Slither.
DETECTORS: tuple[str, ...] = (
    "unit_mismatch",
    "reflection_unit_mismatch",
    "burn_pair_inflation",
    "reflection_burn_pair_inflation",
)