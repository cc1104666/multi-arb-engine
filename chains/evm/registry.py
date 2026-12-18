from dataclasses import dataclass
from web3 import AsyncWeb3, AsyncHTTPProvider


@dataclass(frozen=True)
class EVMNetwork:
    key: str
    chain_id: int
    rpc_url: str


class EVMRegistry:
    def __init__(self, networks: list[EVMNetwork]):
        # Retain unconfigured networks so health can report them explicitly.
        self.networks = {n.key: n for n in networks}

    async def health(self) -> list[dict]:
        results = []
        for key, network in self.networks.items():
            if not network.rpc_url:
                results.append({"chain": key, "configured": False, "healthy": False,
                                "error": "RPC_NOT_CONFIGURED"})
                continue
            try:
                w3 = AsyncWeb3(AsyncHTTPProvider(network.rpc_url, request_kwargs={"timeout": 8}))
                chain_id = await w3.eth.chain_id
                block = await w3.eth.block_number
                results.append({"chain": key, "configured": True,
                                "healthy": chain_id == network.chain_id,
                                "chain_id": chain_id, "latest_block": block})
            except Exception as exc:
                results.append({"chain": key, "configured": True, "healthy": False,
                                "error": type(exc).__name__})
        return results