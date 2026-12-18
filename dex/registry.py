from dataclasses import dataclass


@dataclass(frozen=True)
class ProtocolConfig:
    chain: str
    protocol: str
    family: str
    enabled: bool = False

# Addresses are intentionally not embedded here. Populate verified deployment
# addresses from official protocol deployment registries before enabling pool discovery.
DEFAULT_PROTOCOLS = [
    ProtocolConfig("ethereum", "uniswap_v2", "constant_product"),
    ProtocolConfig("ethereum", "uniswap_v3", "concentrated_liquidity"),
    ProtocolConfig("ethereum", "uniswap_v4", "hooks"),
    ProtocolConfig("arbitrum", "uniswap_v3", "concentrated_liquidity"),
    ProtocolConfig("arbitrum", "camelot", "protocol_specific"),
    ProtocolConfig("base", "uniswap_v3", "concentrated_liquidity"),
    ProtocolConfig("base", "aerodrome", "stable_and_volatile"),
    ProtocolConfig("bnb", "pancakeswap_v2", "constant_product"),
    ProtocolConfig("bnb", "pancakeswap_v3", "concentrated_liquidity"),
    ProtocolConfig("optimism", "uniswap_v3", "concentrated_liquidity"),
    ProtocolConfig("optimism", "velodrome", "stable_and_volatile"),
    ProtocolConfig("solana", "raydium", "protocol_specific"),
    ProtocolConfig("solana", "orca", "whirlpool"),
]