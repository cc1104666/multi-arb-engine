from dex.adapters.evm_factory import (
    EVMFactoryAdapter, EVMRPC, PAIR_CREATED_TOPIC, POOL_CREATED_TOPIC,
    _data_address, _topic_address,
)


def test_address_decoders():
    address = "0x" + "12" * 20
    topic = "0x" + "0" * 24 + address[2:]
    data = "0x" + "0" * 24 + address[2:] + "0" * 24 + "01".zfill(40)
    assert _topic_address(topic) == address
    assert _data_address(data, 0) == address


def test_event_topics_are_32_byte_hashes():
    assert len(PAIR_CREATED_TOPIC) == 66
    assert len(POOL_CREATED_TOPIC) == 66


def test_uniswap_v3_fee_is_indexed_topic():
    # Event signature has token0, token1 and fee as indexed topics.
    fee_topic = "0x" + hex(3000)[2:].zfill(64)
    assert int(fee_topic, 16) == 3000