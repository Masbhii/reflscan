"""Konfigurasi reflscan, dibaca dari environment variable dan file .env.

Tidak ada field untuk penyedia LLM: pipeline v2 deterministik, tanpa LLM.
Semua kredensial opsional — pipeline jalan tanpa key apa pun (RPC publik, provider
source keyless, enumerasi on-chain).
"""

from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # RPC: kosong = pool endpoint publik (rpc.py). Chain id selalu diverifikasi.
    bsc_rpc_url: str | None = None
    eth_rpc_url: str | None = None

    # Source: kosong = provider keyless saja (Sourcify, Blockscout).
    etherscan_api_key: str | None = None
    bscscan_api_key: str | None = None  # dipertahankan untuk kompatibilitas, belum dipakai
    birdeye_api_key: str | None = None

    db_path: Path = Path("reflscan.db")

    # Likuiditas dari Birdeye/DexScreener dalam USD; dulu bernama min_liquidity_bnb
    # padahal nilainya USD, sehingga ambang 10 terbaca "10 BNB".
    min_liquidity_usd: float = 10.0
    # Ambang reserve: WBNB di BSC, WETH di ETH. 10 WBNB di ETH menyaring hampir
    # semua pair, jadi ETH punya ambang sendiri.
    min_reserve_wbnb: float = 0.02
    eth_min_reserve_weth: float = 0.05

    max_candidates: int = 500
    max_volume_usd: float | None = None

    # Filter "token mati" (screen). Semua on-chain, semua best-effort.
    min_lp_burn_bps: int = 3_000
    max_swaps_window: int = 200
    min_tax_bps: int = 300

    # Harga gas yang dipakai gate ekonomi (`reflscan validate`). Ini ASUMSI operator,
    # bukan harga pasar: isi dengan angka yang berlaku saat Anda menjalankan test.
    gas_price_gwei: float = 5.0

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
    )

    def reserve_floor(self, chain: str) -> float:
        """Ambang reserve wrapped native per chain."""
        return self.eth_min_reserve_weth if chain == "eth" else self.min_reserve_wbnb


def load_settings() -> Settings:
    """Baca Settings, ubah error validasi menjadi SystemExit yang terbaca."""
    try:
        return Settings()
    except ValidationError as exc:
        problems = [
            f"{'.'.join(str(part) for part in err['loc']).upper()}: {err['msg']}"
            for err in exc.errors()
        ]
        raise SystemExit(
            "Konfigurasi tidak valid (lihat .env.example):\n  " + "\n  ".join(problems)
        ) from None


settings = load_settings()