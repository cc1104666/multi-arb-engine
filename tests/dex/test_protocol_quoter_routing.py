from datetime import datetime, timezone
from decimal import Decimal

import pytest
import sys
import types

# The registry only needs web3 when a configured RPC is probed; this test covers
# the missing-RPC branch and keeps the unit test independent of the web3 package.
fake_web3 = types.ModuleType("web3")
fake_web3.AsyncWeb3 = object
fake_web3.AsyncHTTPProvider = object
sys.modules.setdefault("web3", fake_web3)

from chains.evm.registry import EVMNetwork, EVMRegistry
from dex.arbitrage.models import Pool
import dex.arbitrage.quotes as quote_module
from dex.arbitrage.quotes import EVMQuoteProvider


class FakeQuoter:
    def __init__(self, rpc, address):
        self.address = address

    async def quote_exact_input(self, token_in, token_out, amount_in, fee_ppm):
        return int(self.address[-2:], 16) + amount_in + fee_ppm


@pytest.mark.asyncio
async def test_v3_quoter_is_selected_by_protocol(monkeypatch):
    monkeypatch.setattr(quote_module, "UniswapV3QuoterV2", FakeQuoter)
    provider = EVMQuoteProvider(object(), {
        "uniswap_v3": "0x0000000000000000000000000000000000000001",
        "pancakeswap_v3": "0x0000000000000000000000000000000000000002",
    })
    pool = Pool(
        chain="base", protocol="pancakeswap_v3", address="0xpool",
        family="concentrated_v3", token0="0xtoken0", token1="0xtoken1",
        decimals0=18, decimals1=6, fee_bps=Decimal("25"),
        tvl_usd=Decimal("100000"), token0_usd=Decimal("3000"),
        token1_usd=Decimal("1"), state={"liquidity_raw": "100"},
        state_updated_at=datetime.now(timezone.utc),
    )
    result = await provider.quote(pool, "0xtoken0", 1000)
    assert result == 2 + 1000 + 2500


@pytest.mark.asyncio
async def test_v3_quote_fails_closed_when_protocol_quoter_missing():
    provider = EVMQuoteProvider(object(), {"uniswap_v3": "0x0000000000000000000000000000000000000001"})
    pool = Pool(
        chain="base", protocol="pancakeswap_v3", address="0xpool",
        family="concentrated_v3", token0="0xtoken0", token1="0xtoken1",
        decimals0=18, decimals1=6, fee_bps=Decimal("25"),
        tvl_usd=Decimal("100000"), token0_usd=Decimal("3000"),
        token1_usd=Decimal("1"), state={"liquidity_raw": "100"},
        state_updated_at=datetime.now(timezone.utc),
    )
    with pytest.raises(RuntimeError, match="pancakeswap_v3"):
        await provider.quote(pool, "0xtoken0", 1000)


@pytest.mark.asyncio
async def test_evm_health_reports_missing_rpc_instead_of_hiding_chain():
    registry = EVMRegistry([
        EVMNetwork("ethereum", 1, ""),
        EVMNetwork("base", 8453, ""),
    ])
    result = await registry.health()
    assert result == [
        {"chain": "ethereum", "configured": False, "healthy": False, "error": "RPC_NOT_CONFIGURED"},
        {"chain": "base", "configured": False, "healthy": False, "error": "RPC_NOT_CONFIGURED"},
    ]


def test_v3_quoter_config_is_scoped_to_protocol():
    import yaml
    from pathlib import Path

    config = yaml.safe_load(Path("config/dex_quoters.yaml").read_text())["quoters"]
    assert config["ethereum"]["uniswap_v3"].lower() == "0x61ffe014ba17989e743c5f6cb21bf9697530b21e"
    assert config["base"]["pancakeswap_v3"].lower() == "0xb048bbc1ee6b733fff cfb9e9cef7375518e25997".replace(" ", "")
    assert config["bnb"]["pancakeswap_v3"] == config["base"]["pancakeswap_v3"]