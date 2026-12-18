from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx
# Keccak-256 event topics from the canonical Solidity event signatures.
# Keeping these constants avoids a runtime dependency on an ABI codec for log scanning.
PAIR_CREATED_TOPIC = "0x0d3648bd0f6ba80134a33ba9275ac585d9d315f0ad8355cddefde31afa28d0e9"
POOL_CREATED_TOPIC = "0x783cca1c0412dd0d695e784568c96da2e9c22ff989357a2e8b1d9b2b4e6b7118"


def _topic_address(topic: str) -> str:
    return "0x" + topic[-40:].lower()


def _word(data: str, index: int = 0) -> str:
    raw = data[2:] if data.startswith("0x") else data
    start = index * 64
    return raw[start:start + 64].rjust(64, "0")


def _data_address(data: str, word_index: int = 0) -> str:
    return "0x" + _word(data, word_index)[-40:].lower()



@dataclass(frozen=True)
class DiscoveredPool:
    chain: str
    protocol: str
    family: str
    factory: str
    pool_address: str
    token0_address: str
    token1_address: str
    fee: int | None
    block_number: int
    tx_hash: str
    log_index: int


class EVMRPC:
    def __init__(self, url: str, timeout: float = 20.0):
        self.url = url
        self.client = httpx.AsyncClient(timeout=timeout)
        self._request_id = 0

    async def close(self) -> None:
        await self.client.aclose()

    async def call(self, method: str, params: list[Any]) -> Any:
        self._request_id += 1
        response = await self.client.post(self.url, json={
            "jsonrpc": "2.0", "id": self._request_id,
            "method": method, "params": params,
        })
        response.raise_for_status()
        payload = response.json()
        if payload.get("error"):
            raise RuntimeError(f"RPC {method} error: {payload['error']}")
        return payload["result"]

    async def block_number(self) -> int:
        return int(await self.call("eth_blockNumber", []), 16)

    async def code(self, address: str) -> str:
        return await self.call("eth_getCode", [address, "latest"])

    async def logs(self, address: str, topic: str, start: int, end: int) -> list[dict[str, Any]]:
        return await self.call("eth_getLogs", [{
            "address": address,
            "fromBlock": hex(start),
            "toBlock": hex(end),
            "topics": [topic],
        }])

    async def eth_call(self, to: str, data: str) -> str:
        return await self.call("eth_call", [{"to": to, "data": data}, "latest"])

    async def chain_id(self) -> int:
        return int(await self.call("eth_chainId", []), 16)


class EVMFactoryAdapter:
    def __init__(self, rpc: EVMRPC, chain: str, max_block_range: int = 1500):
        self.rpc = rpc
        self.chain = chain
        self.max_block_range = max_block_range

    async def verify_factory(self, factory: str) -> None:
        code = await self.rpc.code(factory)
        if not code or code == "0x":
            raise ValueError(f"No contract bytecode at configured factory {factory}")

    async def discover_range(
        self, *, protocol: str, family: str, factory: str,
        start_block: int, end_block: int,
    ) -> list[DiscoveredPool]:
        if end_block < start_block:
            return []
        event = "PairCreated" if family == "constant_product_v2" else "PoolCreated"
        topic = PAIR_CREATED_TOPIC if event == "PairCreated" else POOL_CREATED_TOPIC
        found: list[DiscoveredPool] = []
        cursor = start_block
        while cursor <= end_block:
            chunk_end = min(cursor + self.max_block_range - 1, end_block)
            logs = await self.rpc.logs(factory, topic, cursor, chunk_end)
            for log in logs:
                topics = log.get("topics", [])
                if len(topics) < 3:
                    continue
                token0, token1 = _topic_address(topics[1]), _topic_address(topics[2])
                if event == "PairCreated":
                    pool = _data_address(log.get("data", "0x"), 0)
                    fee = None
                else:
                    if len(topics) < 4:
                        continue
                    fee = int(topics[3], 16)
                    pool = _data_address(log.get("data", "0x"), 1)
                if pool == "0x" + "0" * 40 or token0 == token1:
                    continue
                found.append(DiscoveredPool(
                    chain=self.chain, protocol=protocol, family=family,
                    factory=factory.lower(), pool_address=pool,
                    token0_address=token0, token1_address=token1,
                    fee=fee, block_number=int(log["blockNumber"], 16),
                    tx_hash=log["transactionHash"],
                    log_index=int(log["logIndex"], 16),
                ))
            cursor = chunk_end + 1
            await asyncio.sleep(0)
        return found

    async def pool_state(self, pool_address: str, family: str) -> dict[str, Any]:
        if family == "constant_product_v2":
            raw = await self.rpc.eth_call(pool_address, "0x0902f1ac")
            data = raw[2:]
            if len(data) < 192:
                raise ValueError("invalid getReserves response")
            return {
                "reserve0_raw": str(int(data[0:64], 16)),
                "reserve1_raw": str(int(data[64:128], 16)),
                "block_timestamp_last": int(data[128:192], 16),
            }
        if family == "concentrated_v3":
            liquidity_raw, slot0_raw = await asyncio.gather(
                self.rpc.eth_call(pool_address, "0x1a686502"),
                self.rpc.eth_call(pool_address, "0x3850c7bd"),
            )
            liquidity = int(liquidity_raw, 16)
            slot = slot0_raw[2:]
            if len(slot) < 7 * 64:
                raise ValueError("invalid slot0 response")
            sqrt_price = int(slot[0:64], 16)
            tick_raw = int(slot[64:128], 16)
            tick = tick_raw - (1 << 256) if tick_raw >= (1 << 255) else tick_raw
            return {"liquidity_raw": str(liquidity),
                    "sqrt_price_x96": str(sqrt_price), "tick": tick}
        raise ValueError(f"unsupported pool family: {family}")

    async def token_metadata(self, address: str) -> dict[str, Any]:
        async def call(selector: str) -> str:
            return await self.rpc.eth_call(address, selector)

        async def decode_string(selector: str) -> str | None:
            try:
                result = await call(selector)
                raw = bytes.fromhex(result[2:])
                if len(raw) == 32:
                    return raw.rstrip(b"\x00").decode("utf-8", errors="replace") or None
                offset = int.from_bytes(raw[:32], "big")
                length = int.from_bytes(raw[offset:offset + 32], "big")
                return raw[offset + 32:offset + 32 + length].decode("utf-8", errors="replace")
            except Exception:
                return None

        try:
            decimals_raw = await call("0x313ce567")
            decimals = int(decimals_raw, 16)
            if decimals > 255:
                decimals = None
        except Exception:
            decimals = None
        symbol, name = await asyncio.gather(
            decode_string("0x95d89b41"), decode_string("0x06fdde03")
        )
        code = await self.rpc.code(address)
        return {"address": address.lower(), "symbol": symbol, "name": name,
                "decimals": decimals, "metadata_valid": bool(code and code != "0x" and decimals is not None)}