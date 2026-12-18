from dex.registry import DEFAULT_PROTOCOLS


def test_protocols_are_disabled_by_default():
    assert DEFAULT_PROTOCOLS
    assert all(not protocol.enabled for protocol in DEFAULT_PROTOCOLS)