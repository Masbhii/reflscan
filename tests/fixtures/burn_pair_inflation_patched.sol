// SPDX-License-Identifier: MIT
// Fixture uji, ditulis sendiri. Versi "patched" dari ReflectionVulnerable:
//   - _burn ikut menyesuaikan _rTotal sehingga invarian unit terjaga
//   - burn dilindungi onlyOwner
// Pair tetap di-exclude di constructor, jadi satu-satunya alasan tidak lolos
// gate adalah bug inti dan kontrol akses yang sudah dibereskan.
pragma solidity 0.8.19;

interface IUniswapV2FactoryMinimal {
    function getPair(address tokenA, address tokenB) external view returns (address pair);
}

contract ReflectionPatched {
    string public name = "Reflection Patched";
    string public symbol = "RPAT";
    uint8 public constant decimals = 18;

    address public owner;
    address public factory;
    address public wbnb;

    uint256 private _tTotal;
    uint256 private _rTotal;

    mapping(address => uint256) private _rOwned;
    mapping(address => uint256) private _tOwned;
    mapping(address => bool) private _isExcludedFromReward;

    modifier onlyOwner() {
        require(msg.sender == owner, "not owner");
        _;
    }

    constructor(address factory_, address wbnb_) {
        owner = msg.sender;
        factory = factory_;
        wbnb = wbnb_;

        _tTotal = 1_000_000_000 * 10**18;
        _rTotal = type(uint256).max - (type(uint256).max % _tTotal);
        _rOwned[msg.sender] = _rTotal;

        address pair = IUniswapV2FactoryMinimal(factory_).getPair(address(this), wbnb_);
        if (pair != address(0)) {
            _isExcludedFromReward[pair] = true;
            _tOwned[pair] = 0;
        }
    }

    function totalSupply() public view returns (uint256) {
        return _tTotal;
    }

    function balanceOf(address account) public view returns (uint256) {
        if (_isExcludedFromReward[account]) {
            return _tOwned[account];
        }
        return tokenFromReflection(_rOwned[account]);
    }

    function tokenFromReflection(uint256 rAmount) public view returns (uint256) {
        return rAmount / _getRate();
    }

    function isExcludedFromReward(address account) public view returns (bool) {
        return _isExcludedFromReward[account];
    }

    function burn(address from, uint256 amount) public onlyOwner {
        _burn(from, amount);
    }

    /// Sinkron: _rTotal dikurangi bersama _rOwned dan _tTotal.
    function _burn(address account, uint256 amount) internal {
        uint256 rAmount = amount * _getRate();
        _rOwned[account] = _rOwned[account] - rAmount;
        _rTotal = _rTotal - rAmount;
        _tTotal = _tTotal - amount;
    }

    function _getRate() private view returns (uint256) {
        return _rTotal / _tTotal;
    }
}
