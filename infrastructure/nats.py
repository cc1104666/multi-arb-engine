from nats.aio.client import Client as NATS
from core.config.settings import settings

nats_client = NATS()

async def connect_nats() -> None:
    await nats_client.connect(servers=[settings.nats_url], connect_timeout=3, max_reconnect_attempts=5)