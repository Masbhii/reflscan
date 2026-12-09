"""Rencana eksekusi read-only: calldata + `eth_call`/`estimateGas` pada state mainnet.

Batas paket berhenti di sini: modul-modul di bawah `reflscan.plan` membaca chain,
menyusun calldata, dan menyimulasikannya satu per satu dengan `eth_call`. Tidak ada
penandatanganan dan tidak ada penyiaran transaksi (lihat docs/ETHICS.md).
"""
