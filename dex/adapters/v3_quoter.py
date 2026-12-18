from __future__ import annotations

import re

from dex.adapters.evm_factory import EVMRPC

_MASK = (1 << 64) - 1
_ROTC = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
_ROUND = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A,
    0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
    0x8000000080008081, 0x8000000000008009, 0x000000000000008A,
    0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
    0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
    0x000000000000800A, 0x800000008000000A, 0x8000000080008081,
    0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]


def _rol(value: int, shift: int) -> int:
    if shift == 0:
        return value
    return ((value << shift) | (value >> (64 - shift))) & _MASK


def _keccak_f(state: list[int]) -> None:
    for rc in _ROUND:
        c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] ^= d[x]
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(state[x + 5 * y], _ROTC[x][y])
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = b[x + 5 * y] ^ ((~b[(x + 1) % 5 + 5 * y]) & b[(x + 2) % 5 + 5 * y])
        state[0] ^= rc


def _keccak256(data: bytes) -> bytes:
    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != rate - 1:
        padded.append(0)
    padded.append(0x80)
    state = [0] * 25
    for offset in range(0, len(padded), rate):
        block = padded[offset:offset + rate]
        for i in range(rate // 8):
            state[i] ^= int.from_bytes(block[i * 8:(i + 1) * 8], "little")
        _keccak_f(state)
    return b"".join(word.to_bytes(8, "little") for word in state)[:32]


class UniswapV3QuoterV2:
    """Read-only QuoterV2 adapter. Configure only verified deployment addresses."""

    SIGNATURE = "quoteExactInputSingle((address,address,uint256,uint24,uint160))"
    SELECTOR = _keccak256(SIGNATURE.encode())[:4].hex()

    def __init__(self, rpc: EVMRPC, quoter_address: str):
        if not re.fullmatch(r"0x[a-fA-F0-9]{40}", quoter_address):
            raise ValueError("invalid QuoterV2 address")
        self.rpc = rpc
        self.address = quoter_address.lower()

    async def quote_exact_input(
        self, token_in: str, token_out: str, amount_in: int, fee_ppm: int
    ) -> int:
        if amount_in <= 0:
            return 0
        for address in (token_in, token_out):
            if not re.fullmatch(r"0x[a-fA-F0-9]{40}", address):
                raise ValueError("invalid token address")
        words = [
            token_in[2:].lower().rjust(64, "0"),
            token_out[2:].lower().rjust(64, "0"),
            hex(amount_in)[2:].rjust(64, "0"),
            hex(fee_ppm)[2:].rjust(64, "0"),
            "0".rjust(64, "0"),
        ]
        data = "0x" + self.SELECTOR + "".join(words)
        result = await self.rpc.eth_call(self.address, data)
        raw = result[2:]
        if len(raw) < 64:
            raise ValueError("invalid QuoterV2 response")
        return int(raw[:64], 16)