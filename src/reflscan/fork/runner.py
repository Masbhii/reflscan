"""Jalankan test Foundry di fork dan putuskan `passed` dari log mentah.

`passed=True` hanya datang dari sini, dan hanya bila tiga hal benar bersamaan:

1. `forge test` mencetak `[PASS] testTwoBurnDrain`,
2. log `STEP0..STEP3` lengkap sampai `STEP3_DONE` dan gate-nya lolos,
3. gate ekonomi lolos: profit > biaya gas, profit >= 95% reserve, sisa likuiditas <= 100 bps.

Tidak ada penandatanganan dan tidak ada penyiaran transaksi.
"""

import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from reflscan import rpc as rpc_pool
from reflscan.fork.economics import (
    gas_cost_wei,
    gwei_to_wei,
    is_profitable,
    net_profit_wei,
    remaining_liquidity_bps,
    slippage_bps,
    take_ratio_ok,
)
from reflscan.fork.generator import TEST_PATH, write_test
from reflscan.models import Chain, ExploitProof

# forge meng-indentasi log dengan dua spasi; terima spasi dan tab.
LOG_RE = re.compile(r"^[ \t]*STEP(\d)_([A-Z0-9_]+)[ \t]+(\d+)[ \t]*$", re.MULTILINE)
PASS_MARKER = "[PASS] testTwoBurnDrain"
FOUNDRY_DIR = "foundry"
MAX_REMAINING_BPS = 100
MISSING_BURN1_BALANCE = 10**18
INFLATION_TARGET = 1_000_000


class ForkRunError(RuntimeError):
    """`forge` tidak bisa dijalankan, atau test tidak menghasilkan output terbaca."""


def parse_step_logs(stdout: str) -> dict[str, int]:
    """Ambil `STEP<digit>_<NAMA> <uint>` dari stdout forge."""
    return {
        f"STEP{match.group(1)}_{match.group(2)}": int(match.group(3))
        for match in LOG_RE.finditer(stdout)
    }


def is_passed(
    logs: dict[str, int],
    forge_output: str,
    *,
    gas_price_wei: int,
) -> tuple[bool, str | None]:
    """Putuskan lulus/tidak beserta alasan pertama yang gagal."""
    if PASS_MARKER not in forge_output:
        return False, "forge_test_failed"

    if logs.get("STEP3_DONE") != 1:
        return False, "step3_not_done"

    if logs.get("STEP0_EXCLUDED_SOURCE") == 1 and logs.get("STEP0_PAIR_EXCLUDED") != 1:
        return False, "step0_pair_not_excluded"

    burn1 = logs.get("STEP1_BURN1_AMOUNT", 0)
    if burn1 <= 0:
        return False, "step1_burn1_amount_missing"

    if logs.get("STEP1_PAIR_BAL_AFTER_BURN1", MISSING_BURN1_BALANCE) > 2:
        return False, "step1_burn1_not_collapsed"

    if logs.get("STEP2_BURN2_AMOUNT", 0) <= 0:
        return False, "step2_burn2_amount_missing"

    if logs.get("STEP2_INFLATION_FACTOR", 0) < INFLATION_TARGET:
        return False, "step2_inflation_too_small"

    if logs.get("STEP3_K_CHECK_PASSED") != 1:
        return False, "step3_k_check_failed"

    if logs.get("STEP3_PAIR_POISONED") != 1:
        return False, "step3_pair_not_poisoned"

    received = logs.get("STEP3_WBNB_RECEIVED", 0)
    if received <= 0:
        return False, "step3_no_profit"

    reserve = logs.get("STEP3_RESERVE_WBNB_BEFORE_SWAP", 0)
    if reserve <= 0:
        return False, "step3_reserve_missing"

    if not take_ratio_ok(received, reserve):
        return False, "step3_profit_below_95pct_reserve"

    gas_used = logs.get("STEP3_GAS_USED", 0)
    if gas_used <= 0:
        return False, "step3_gas_missing"

    if not is_profitable(received, gas_used, gas_price_wei):
        return False, "step3_profit_below_gas"

    remaining = logs.get("STEP3_PAIR_BAL_WBNB_AFTER")
    if remaining is None:
        return False, "step3_remaining_liquidity_missing"

    if remaining_liquidity_bps(remaining, reserve) > MAX_REMAINING_BPS:
        return False, "step3_liquidity_remains"

    return True, None


def _fork_url(chain: str, explicit: str | None) -> str:
    """RPC fork: eksplisit, atau endpoint publik pertama untuk chain ini."""
    if explicit:
        return explicit
    listed = rpc_pool.candidates(chain)
    if not listed:
        raise ForkRunError(
            f"RPC URL untuk {chain} kosong; isi BSC_RPC_URL / ETH_RPC_URL di .env"
        )
    return listed[0]


FOUNDRY_BIN = Path.home() / ".foundry" / "bin"


def _resolve_forge(explicit: str) -> str:
    """Cari binary Foundry, bukan shim lain bernama `forge` (mis. Laravel Herd)."""
    for candidate in (
        explicit if explicit != "forge" else "",
        os.environ.get("FORGE_BIN", ""),
        str(FOUNDRY_BIN / ("forge.exe" if os.name == "nt" else "forge")),
        "/usr/local/bin/forge",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    if _is_laravel_forge(explicit):
        raise ForkRunError(
            f"`{explicit}` yang ditemukan bukan Foundry (shim Laravel Herd). "
            "Set FORGE_BIN ke path forge Foundry, atau beri --forge."
        )
    return explicit


def _is_laravel_forge(binary: str) -> bool:
    try:
        out = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    text = f"{out.stdout}{out.stderr}".lower()
    return "laravelzero" in text or "collision" in text


def run_fork_test(
    chain: Chain,
    *,
    token: str,
    pair: str,
    wbnb: str,
    block: int,
    burn_variant: int,
    rpc_url: str | None,
    gas_price_gwei: float,
    forge: str = "forge",
    project_root: Path = Path("."),
    timeout_s: int = 900,
) -> ExploitProof:
    """Render test, jalankan `forge test` di fork, lalu baca log menjadi `ExploitProof`."""
    if chain not in ("bsc", "eth"):
        raise ForkRunError(f"chain harus 'bsc' atau 'eth', bukan {chain!r}")
    resolved_rpc = _fork_url(chain, rpc_url)

    root = Path(project_root)
    test_path = root / TEST_PATH
    write_test(token, pair, wbnb, chain, block, burn_variant, path=test_path)

    cwd = root / FOUNDRY_DIR
    try:
        match_path = test_path.relative_to(cwd).as_posix()
    except ValueError as exc:  # pragma: no cover
        raise ForkRunError(f"{TEST_PATH} tidak berada di bawah {FOUNDRY_DIR}/") from exc

    forge_bin = _resolve_forge(forge)
    gas_price_wei = gwei_to_wei(gas_price_gwei)
    command = [forge_bin, "test", "--match-path", match_path, "-vvv"]
    env = {**os.environ, "FORK_RPC_URL": resolved_rpc}

    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ForkRunError(
            f"`{forge_bin}` tidak ditemukan; pasang Foundry (`foundryup`) atau beri --forge"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ForkRunError(
            f"`forge test` melewati batas {timeout_s} detik; fork {chain} terlalu lambat"
        ) from exc

    stdout = (completed.stdout or "") + (completed.stderr or "")
    logs = parse_step_logs(stdout)
    passed, failure_reason = is_passed(logs, stdout, gas_price_wei=gas_price_wei)
    stdout_path = _write_stdout(root, chain, pair, stdout)

    reserve = logs.get("STEP0_RESERVE_WBNB", 0)
    received = logs.get("STEP3_WBNB_RECEIVED", 0)
    gas_used = logs.get("STEP3_GAS_USED", 0)
    token_is_token0 = logs.get("STEP0_TOKEN_IS_TOKEN0", 0) == 1

    return ExploitProof(
        token=token,
        pair=pair,
        chain=chain,
        block=block,
        passed=passed,
        failure_reason=failure_reason,
        pair_excluded=logs.get("STEP0_PAIR_EXCLUDED", 0) == 1,
        pair_balance_wei=logs.get("STEP0_PAIR_BAL", 0),
        reserve_token_wei=logs.get("STEP0_RESERVE_TOKEN", 0),
        reserve_wbnb_wei=reserve,
        token_is_token0=token_is_token0,
        burn1_amount=logs.get("STEP1_BURN1_AMOUNT"),
        pair_balance_after_burn1=logs.get("STEP1_PAIR_BAL_AFTER_BURN1"),
        burn_variant=burn_variant,
        burn2_amount=logs.get("STEP2_BURN2_AMOUNT"),
        inflated_pair_balance=logs.get("STEP2_INFLATED_BAL"),
        inflation_factor=float(logs.get("STEP2_INFLATION_FACTOR", 0)),
        amount0_in_verified=logs.get("STEP3_AMOUNT0IN_VERIFIED"),
        wbnb_received_wei=received,
        profit_ratio_vs_reserve=(received / reserve) if reserve else None,
        pair_poisoned=logs.get("STEP3_PAIR_POISONED", 0) == 1,
        swap_direction="token0" if token_is_token0 else "token1",
        gas_used=gas_used or None,
        gas_cost_wei=gas_cost_wei(gas_used, gas_price_wei) if gas_used else None,
        net_profit_wei=(
            net_profit_wei(received, gas_used, gas_price_wei) if gas_used else None
        ),
        slippage_bps=(
            slippage_bps(logs.get("STEP3_WBNB_OUT", 0), reserve) if reserve else None
        ),
        remaining_liquidity_bps=(
            remaining_liquidity_bps(logs.get("STEP3_PAIR_BAL_WBNB_AFTER", 0), reserve)
            if reserve
            else None
        ),
        stdout=stdout,
        stdout_path=str(stdout_path),
    )


def _write_stdout(root: Path, chain: str, pair: str, stdout: str) -> Path:
    """Simpan stdout forge ke `logs/`, supaya setiap keputusan bisa dibaca ulang."""
    log_dir = root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = log_dir / f"validate_{chain}_{pair[:10].lower()}_{stamp}.log"
    path.write_text(stdout, encoding="utf-8")
    return path