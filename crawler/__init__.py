"""Sumber kandidat token.

Lima jalur, empat di antaranya tanpa API key:

- `onchain`      — enumerasi `allPairs` langsung dari factory (tanpa key)
- `sourcify`     — source terverifikasi dari Sourcify (tanpa key)
- `blockscout`   — source terverifikasi dari Blockscout (tanpa key)
- `dexscreener`  — pair + likuiditas (tanpa key)
- `birdeye`      — daftar token terurut likuiditas (butuh `BIRDEYE_API_KEY`)

`bscscan` adalah nama modul untuk klien Etherscan V2; host-nya `api.etherscan.io/v2`
dan dipakai untuk kedua chain (chainid 56 dan 1).
"""