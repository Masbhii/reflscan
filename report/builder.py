"""Builder laporan: narasi Jinja2 deterministik dari `ExploitProof`.

Tidak ada model bahasa di sini: setiap kalimat dibentuk dari angka yang sudah dibuktikan
di fork (`STEP0..STEP3`), dan angka ekonomi dari `fork/economics.py`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jinja2 import Environment, PackageLoader

from reflscan.models import ExploitProof

_EMPTY = "-"
ENV: Environment | None = None


def _env() -> Environment:
    global ENV
    if ENV is None:
        ENV = Environment(
            loader=PackageLoader("reflscan", "report/templates"),
            autoescape=False,
            keep_trailing_newline=True,
        )
    return ENV


def _wei(value: int | None) -> str:
    return _EMPTY if value is None else str(value)


def _num(value: float | None, digits: int = 6) -> str:
    return _EMPTY if value is None else f"{value:.{digits}f}"


def build_report(proof: ExploitProof) -> dict[str, Any]:
    """Ubah satu `ExploitProof` menjadi dict laporan (tanpa None untuk `passed=True`)."""
    burn_variant = _EMPTY if proof.burn_variant is None else str(proof.burn_variant)
    steps = [
        (
            f"Pair {proof.pair} diperiksa: balanceOf(pair) {_wei(proof.pair_balance_wei)} wei, "
            f"reserve {_wei(proof.reserve_token_wei)} token / "
            f"{_num(proof.reserve_wbnb_wei / 1e18, 4)} WBNB, "
            f"pair_excluded={proof.pair_excluded}."
        ),
        (
            f"Burn #1: {_wei(proof.burn1_amount)} wei dari pair; "
            f"balanceOf(pair) setelah burn {_wei(proof.pair_balance_after_burn1)} wei; "
            f"sync() menimpa reserve pair dengan saldo itu."
        ),
        (
            f"Burn #2 (varian burn {burn_variant}): {_wei(proof.burn2_amount)} wei; "
            f"balanceOf(pair) melonjak ke {_wei(proof.inflated_pair_balance)} wei "
            f"(faktor {_num(proof.inflation_factor, 2)}x); sync() lagi."
        ),
        (
            f"Swap langsung ke pair: {_wei(proof.wbnb_received_wei)} wei WBNB keluar "
            f"({_num(proof.profit_ratio_vs_reserve, 6)} dari reserve), "
            f"amount0In terverifikasi {_wei(proof.amount0_in_verified)} wei, "
            f"sisa likuiditas {_EMPTY if proof.remaining_liquidity_bps is None else proof.remaining_liquidity_bps} bps, "
            f"pair_poisoned={proof.pair_poisoned}."
        ),
    ]

    return {
        "token": proof.token,
        "pair": proof.pair,
        "chain": proof.chain,
        "block": proof.block,
        "passed": proof.passed,
        "failure_reason": proof.failure_reason or _EMPTY,
        "pair_excluded": proof.pair_excluded,
        "burn_variant": burn_variant,
        "burn1_amount": _wei(proof.burn1_amount),
        "burn2_amount": _wei(proof.burn2_amount),
        "pair_balance_after_burn1": _wei(proof.pair_balance_after_burn1),
        "inflated_pair_balance": _wei(proof.inflated_pair_balance),
        "inflation_factor": _num(proof.inflation_factor, 2),
        "reserve_wbnb": _num(proof.reserve_wbnb_wei / 1e18, 4),
        "wbnb_received": _num(proof.wbnb_received_wei / 1e18 if proof.wbnb_received_wei is not None else None, 6),
        "wbnb_received_wei": _wei(proof.wbnb_received_wei),
        "profit_ratio_vs_reserve": _num(proof.profit_ratio_vs_reserve, 6),
        "pair_poisoned": proof.pair_poisoned,
        "swap_direction": proof.swap_direction or _EMPTY,
        # ── ekonomi (aturan `rules1`): gas, slippage, sisa likuiditas ──
        "gas_used": _wei(proof.gas_used),
        "gas_cost_wei": _wei(proof.gas_cost_wei),
        "net_profit_wei": _wei(proof.net_profit_wei),
        "slippage_bps": _wei(proof.slippage_bps),
        "remaining_liquidity_bps": _wei(proof.remaining_liquidity_bps),
        # ── bukti ──
        "exploit_steps": steps,
        "stdout_path": proof.stdout_path or _EMPTY,
        "stdout_tail": _tail(proof.stdout),
    }


def render_markdown(proof: ExploitProof) -> str:
    """Render `report.md.j2` dari `ExploitProof`; keluaran deterministik."""
    report = build_report(proof)
    return _env().get_template("report.md.j2").render(**report)


def write_report(proof: ExploitProof, path: Path) -> Path:
    """Tulis laporan markdown ke `path` (menimpa berkas lama)."""
    source = render_markdown(proof)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _tail(stdout: str, lines: int = 20) -> str:
    """Ambil 20 baris terakhir stdout; log lengkap dibaca dari `stdout_path`."""
    if not stdout:
        return _EMPTY
    return "\n".join(stdout.strip().splitlines()[-lines:])
