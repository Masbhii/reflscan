"""Hitungan ekonomi gate: gas, slippage, sisa likuiditas.

Semua fungsi murni (tanpa jaringan, tanpa state). Angka masukannya berasal dari log
`STEP0..STEP3` yang ditulis template di fork, bukan dari model bahasa.

Konstanta di sini sengaja eksplisit: `BPS = 10_000` dan `MIN_TAKE_BPS = 9_500`
(95% reserve, sesuai gate spesifikasi). Tidak ada asumsi tersembunyi.
"""

WEI_PER_GWEI = 10**9
BPS = 10_000
MIN_TAKE_BPS = 9_500


class EconomicsError(ValueError):
    """Masukan hitungan tidak masuk akal (reserve 0, nilai negatif, dsb)."""


def gwei_to_wei(gwei: float) -> int:
    """Harga gas dalam gwei → wei (dibulatkan ke wei terdekat)."""
    if gwei < 0:
        raise EconomicsError(f"harga gas tidak boleh negatif: {gwei!r}")
    return int(round(gwei * WEI_PER_GWEI))


def gas_cost_wei(gas_used: int, gas_price_wei: int) -> int:
    """Biaya gas = gas terpakai × harga gas per gas."""
    if gas_used < 0 or gas_price_wei < 0:
        raise EconomicsError(
            f"gas_used dan harga gas harus >= 0, bukan {gas_used!r} / {gas_price_wei!r}"
        )
    return gas_used * gas_price_wei


def net_profit_wei(profit_wei: int, gas_used: int, gas_price_wei: int) -> int:
    """Profit bersih setelah gas. Bisa negatif: itu artinya eksekusi merugi."""
    if profit_wei < 0:
        raise EconomicsError(f"profit tidak boleh negatif: {profit_wei!r}")
    return profit_wei - gas_cost_wei(gas_used, gas_price_wei)


def slippage_bps(taken_wei: int, reserve_wei: int) -> int:
    """Selisih `taken` terhadap reserve penuh, dalam basis poin.

    `taken = reserve - 1` → 0 bps (maksimum yang bisa diambil satu `swap`).
    `taken = reserve / 2` → 5000 bps.
    """
    if reserve_wei <= 0:
        raise EconomicsError(f"reserve harus > 0, bukan {reserve_wei!r}")
    if taken_wei < 0 or taken_wei > reserve_wei:
        raise EconomicsError(
            f"taken harus di 0..reserve, bukan {taken_wei!r} / {reserve_wei!r}"
        )
    return (reserve_wei - taken_wei) * BPS // reserve_wei


def remaining_liquidity_bps(remaining_wei: int, reserve_wei: int) -> int:
    """Sisa likuiditas di pool setelah swap, dalam basis poin dari reserve awal."""
    if reserve_wei <= 0:
        raise EconomicsError(f"reserve harus > 0, bukan {reserve_wei!r}")
    if remaining_wei < 0:
        raise EconomicsError(f"sisa likuiditas tidak boleh negatif: {remaining_wei!r}")
    return remaining_wei * BPS // reserve_wei


def is_profitable(
    profit_wei: int,
    gas_used: int,
    gas_price_wei: int,
    margin_bps: int = 0,
) -> bool:
    """Profit bersih > 0 dan margin bersih melewati `margin_bps` dari profit bruto."""
    if not 0 <= margin_bps <= BPS:
        raise EconomicsError(f"margin_bps harus 0..{BPS}, bukan {margin_bps!r}")
    net = net_profit_wei(profit_wei, gas_used, gas_price_wei)
    if net <= 0:
        return False
    return net * BPS >= profit_wei * margin_bps


def take_ratio_ok(profit_wei: int, reserve_wei: int) -> bool:
    """Profit minimal 95% reserve — gate yang sama dengan template (`reserve - 1`)."""
    if reserve_wei <= 0:
        raise EconomicsError(f"reserve harus > 0, bukan {reserve_wei!r}")
    return profit_wei * BPS >= reserve_wei * MIN_TAKE_BPS