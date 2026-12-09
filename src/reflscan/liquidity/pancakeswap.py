"""Likuiditas V2 (PancakeSwap di BSC, dipakai bersama oleh Uniswap di ETH).

ABI ditulis sebagai list Python (tanpa fetch), mengikuti kontrak V2 inti:

- Factory: `mapping(address => mapping(address => address)) public getPair;`
  sehingga getter-nya `getPair(address,address) returns (address)`, plus
  `allPairs(uint256)` / `allPairsLength()` untuk enumerasi tanpa API.
- Pair: `getReserves() public view returns (uint112, uint112, uint32)`,
  `token0()`, `token1()`.

Signature mengikuti spesifikasi v2: `reserve_in_wbnb(w3, pair_addr, wbnb)`.
WBNB dan WETH sama-sama 18 desimal, jadi `WBNB_DECIMALS` dipakai untuk keduanya.
"""

from typing import Any

from web3 import Web3

from reflscan.models import Chain, Pair

PANCAKESWAP_V2_FACTORY = "0xcA143Ce32Fe78f1f7019d7d551a6402fC5350c73"
PANCAKESWAP_V2_ROUTER = "0x10ED43C718714eb63d5aA57B78B54704E256024E"
WBNB_BSC = "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"
WBNB_DECIMALS = 18

FACTORY_ABI: list[dict[str, Any]] = [
    {
        "inputs": [
            {"internalType": "address", "name": "", "type": "address"},
            {"internalType": "address", "name": "", "type": "address"},
        ],
        "name": "getPair",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "name": "allPairs",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "allPairsLength",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
]

PAIR_ABI: list[dict[str, Any]] = [
    {
        "inputs": [],
        "name": "getReserves",
        "outputs": [
            {"internalType": "uint112", "name": "_reserve0", "type": "uint112"},
            {"internalType": "uint112", "name": "_reserve1", "type": "uint112"},
            {"internalType": "uint32", "name": "_blockTimestampLast", "type": "uint32"},
        ],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "token0",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "token1",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
]


ERC20_ABI: list[dict[str, Any]] = [
    {
        "inputs": [{"internalType": "address", "name": "account", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "decimals",
        "outputs": [{"internalType": "uint8", "name": "", "type": "uint8"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "totalSupply",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
]

# Batas atas `desync_bps`: 10.000 bps = 100% reserve. Dipakai saat reserve 0
# tetapi pair masih memegang token, supaya angkanya tetap bisa disimpan di REAL.
DESYNC_CAP_BPS = 10_000.0


def get_pair(w3: Web3, factory_addr: str, token: str, wbnb: str) -> str | None:
    """Alamat pair token/wbnb dari factory, atau None bila belum ada pair."""
    factory = w3.eth.contract(address=checksum(factory_addr), abi=FACTORY_ABI)
    pair = factory.functions.getPair(checksum(token), checksum(wbnb)).call()

    if not isinstance(pair, str) or is_zero_address(pair):
        return None

    return checksum(pair)


def get_reserves(w3: Web3, pair_addr: str) -> tuple[int, int]:
    """Reserve mentah (reserve0, reserve1) pair, sudah sebagai int."""
    pair = w3.eth.contract(address=checksum(pair_addr), abi=PAIR_ABI)
    reserves = pair.functions.getReserves().call()
    return int(reserves[0]), int(reserves[1])


def token_is_token0(w3: Web3, pair_addr: str, token: str) -> bool:
    """True bila `token` adalah token0 pair ini (menentukan sisi reserve)."""
    pair = w3.eth.contract(address=checksum(pair_addr), abi=PAIR_ABI)
    token0 = pair.functions.token0().call()
    return str(token0).lower() == token.lower()


def reserve_in_wbnb(w3: Web3, pair_addr: str, wbnb: str = WBNB_BSC) -> float:
    """Jumlah wrapped native yang terkunci di pair, dalam satuan token (bukan wei)."""
    on_token0_side = token_is_token0(w3, pair_addr, wbnb)
    reserve0, reserve1 = get_reserves(w3, pair_addr)

    reserve = reserve0 if on_token0_side else reserve1
    return reserve / 10**WBNB_DECIMALS


def pair_token_balance(w3: Web3, token_addr: str, pair_addr: str) -> int:
    """`balanceOf(pair)` token, dalam wei token."""
    token = w3.eth.contract(address=checksum(token_addr), abi=ERC20_ABI)
    return int(token.functions.balanceOf(checksum(pair_addr)).call())


def desync_bps(pair_balance_wei: int, reserve_token_wei: int) -> float:
    """Selisih `balanceOf(pair)` terhadap `reserve_token`, dalam basis poin.

    Di pair Uniswap V2 yang sehat, keduanya sama setelah setiap swap/`sync()`. Selisih
    yang menetap berarti accounting token tidak terikat pada transfer — perilaku token
    reflection/rebasing yang justru menjadi prasyarat serangan `burn -> sync`.

    Ini **sinyal screening**, bukan verdict: 0 bps tidak berarti aman, dan nilai besar
    tidak berarti bisa dieksploitasi. Fork test tetap satu-satunya sumber kebenaran.
    """
    if pair_balance_wei < 0 or reserve_token_wei < 0:
        raise ValueError(
            f"saldo/reserve tidak boleh negatif: {pair_balance_wei!r} / {reserve_token_wei!r}"
        )
    if reserve_token_wei == 0:
        return 0.0 if pair_balance_wei == 0 else DESYNC_CAP_BPS

    ratio = abs(pair_balance_wei - reserve_token_wei) * 10_000 / reserve_token_wei
    return float(min(ratio, DESYNC_CAP_BPS))


def read_pair(
    w3: Web3,
    *,
    pair: str,
    token: str,
    wbnb: str,
    chain: Chain,
) -> Pair:
    """Baca satu pair dan hasilkan model `Pair` lengkap untuk tahap screening.

    Pair yang tidak persis memuat token/wrapped native ditolak: reserve-nya tidak bisa
    diartikan sebagai "reserve wrapped", dan menerimanya akan menghasilkan angka
    likuiditas palsu.
    """
    pair_contract = w3.eth.contract(address=checksum(pair), abi=PAIR_ABI)
    token0 = str(pair_contract.functions.token0().call()).lower()
    token1 = str(pair_contract.functions.token1().call()).lower()
    wanted = {token.lower(), wbnb.lower()}

    if {token0, token1} != wanted:
        raise ValueError(
            f"pair {pair} bukan pasangan token/wrapped yang diminta ({token0}, {token1})"
        )

    reserve0, reserve1 = get_reserves(w3, pair)
    on_token0_side = token0 == token.lower()
    reserve_token = reserve0 if on_token0_side else reserve1
    reserve_wbnb_wei = reserve1 if on_token0_side else reserve0
    pair_balance = pair_token_balance(w3, token, pair)

    # WBNB dan WETH sama-sama 18 desimal; konstanta ini dipakai untuk keduanya.
    return Pair(
        address=checksum(pair),
        chain=chain,
        token=checksum(token),
        wbnb=checksum(wbnb),
        reserve_wbnb=reserve_wbnb_wei / 10**WBNB_DECIMALS,
        reserve_token=reserve_token,
        token_is_token0=on_token0_side,
        desync_bps=desync_bps(pair_balance, reserve_token),
    )


def get_wbnb_pair(
    w3: Web3, token: str, factory_addr: str = PANCAKESWAP_V2_FACTORY
) -> str | None:
    """Pair token terhadap WBNB di factory PancakeSwap V2."""
    return get_pair(w3, factory_addr, token, WBNB_BSC)


def checksum(address: str) -> str:
    """EIP-55 checksum, tahan terhadap alamat yang dikirim huruf kecil semua."""
    return str(Web3.to_checksum_address(address.lower()))


def is_zero_address(address: str) -> bool:
    try:
        return int(address, 16) == 0
    except ValueError:
        return False