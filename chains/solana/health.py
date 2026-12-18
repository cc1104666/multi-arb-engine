import httpx


async def solana_health(rpc_url: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(rpc_url, json={"jsonrpc": "2.0", "id": 1,
                                                        "method": "getHealth"})
            response.raise_for_status()
            payload = response.json()
            return {"chain": "solana", "healthy": payload.get("result") == "ok",
                    "result": payload.get("result"), "error": payload.get("error")}
    except Exception as exc:
        return {"chain": "solana", "healthy": False, "error": type(exc).__name__}