from dex.config import load_dex_config


def test_enabled_evm_factories_are_valid_addresses():
    config = load_dex_config()
    enabled = [p for p in config.protocols if p.enabled]
    assert enabled
    assert all(p.factory and len(p.factory) == 42 for p in enabled)
    assert all(p.chain != "solana" for p in enabled)